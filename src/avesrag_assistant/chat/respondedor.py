"""Respostas do chat da espécie (`c05_especie`, plano_chat_especie.md §3.2 e §3.4).

O código monta as fontes da espécie (`contexto.py`), o LLM responde só com elas, e a resposta
passa por uma conferência antes de chegar à página: ids de fonte que existem, tamanho, nada de
marcação nem letra de outro alfabeto, nenhuma cópia do texto do WikiAves (A11, as réguas de `copia.py`) e nenhum trecho do
system prompt. Recusada, a resposta é pedida de novo (dentro do `CacheLLM`); se falhar de novo,
vale um texto fixo. As perguntas sensíveis e as fora do tema recebem textos fixos do
`config/api.yaml`. Nada do texto da pessoa vai para o log.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from avesrag_assistant.api.guardrails import palavras, trechos_do_texto
from avesrag_assistant.armazem import Armazem
from avesrag_assistant.chat.contexto import (
    FICHA,
    WIKIAVES,
    WIKIPEDIA_EN,
    WIKIPEDIA_PT,
    Contexto,
    formatar_fontes,
)
from avesrag_assistant.chat.copia import IndiceCopia, indice_copia, trechos_copiados
from avesrag_assistant.comum.vocabulario import RegrasBico, Vocabulario
from avesrag_assistant.llm.base import Fornecedor, Pedido
from avesrag_assistant.llm.cache import ARQUIVO_PADRAO, CacheLLM, ErroLLM
from avesrag_assistant.llm.contratos import C05Especie, schema_do_contrato
from avesrag_assistant.llm.prompts import PromptChat, carregar_prompt
from avesrag_assistant.settings import Settings

log = logging.getLogger(__name__)

Tipo = Literal["resposta", "sem_resposta", "sensivel", "fora_do_tema", "sem_fontes", "falhou"]

ROTULOS = {
    WIKIPEDIA_EN: "Wikipedia em inglês",
    WIKIPEDIA_PT: "Wikipedia em português",
    WIKIAVES: "WikiAves",
    FICHA: "Ficha do AvesRAG",
}
AVISO_TRADUCAO = "tradução automática por IA"


@dataclass(frozen=True)
class TextosChat:
    sensivel: str
    fora_do_tema: str
    sem_fontes: str
    falhou: str
    sem_resposta: str


@dataclass(frozen=True)
class ParametrosChat:
    textos: TextosChat
    maximo_resposta: int = 700
    marcas_proibidas: tuple[str, ...] = ("http", "www.", "`", "<", ">", "{", "}", "|")
    palavras_copia: int = (
        8  # palavras seguidas do WikiAves num mesmo pedaço da frase (A11, copia.py)
    )
    palavras_copia_corrida: int = 12  # palavras seguidas, atravessando vírgulas e pontos
    palavras_do_prompt: int = 6  # palavras seguidas do system prompt que contam como vazamento


@dataclass(frozen=True)
class RespostaEspecie:
    tipo: Tipo
    texto: str
    fontes: list[dict[str, Any]] = field(default_factory=list)
    # Só para a avaliação (`avaliar-chat`), nunca para a página: os ids citados e os motivos das
    # respostas recusadas pela conferência antes desta.
    ids: tuple[str, ...] = ()
    recusas: tuple[str, ...] = ()

    def para_api(self) -> dict[str, Any]:
        return {"tipo": self.tipo, "texto": self.texto, "fontes": self.fontes}


# Na segunda rodada, depois de uma recusa que pede reescrita: com temperatura 0, repetir o mesmo
# pedido devolve a mesma resposta (na ema, "Como é o ninho?" copiou o WikiAves nas 2 tentativas).
AVISO_REESCRITA = (
    "\n<aviso>\nUma resposta anterior a esta pergunta repetiu frases das fontes palavra por "
    "palavra ou marcou as fontes no texto. Escreva de novo, com outras palavras e outra ordem, "
    "sem ids nem colchetes no texto.\n</aviso>\n"
)
REESCREVER = {"copia_wikiaves", "id_no_texto", "vazamento"}

# Um id de trecho no texto da resposta (os ids vão só no campo `fontes`).
ID_NO_TEXTO = re.compile(r"\b[WPA]\d{1,2}\b|\bfontes?\s*:", re.IGNORECASE)


def fora_do_alfabeto(texto: str) -> bool:
    """Uma letra que não é latina: na avaliação, uma palavra em hebraico apareceu no meio da
    resposta em português ("come בעיקר frutas")."""
    return any(c.isalpha() and not unicodedata.name(c, "").startswith("LATIN") for c in texto)


class RespostaRecusada(ValueError):
    """A resposta do LLM não passou na conferência; o motivo nunca traz o texto."""


def formatar_historico(historico: Sequence[str]) -> str:
    if not historico:
        return "nenhuma"
    return "\n".join(f"{i}. {p}" for i, p in enumerate(historico, 1))


def conferir_resposta(
    saida: C05Especie,
    contexto: Contexto,
    parametros: ParametrosChat,
    copia: IndiceCopia,
    trechos_prompt: frozenset[tuple[str, ...]],
) -> str | None:
    """O motivo da recusa, ou None se a resposta passa. Sensível, fora do tema e sem resposta
    passam sempre: o texto delas é o fixo, não o do LLM."""
    if saida.sensivel or saida.fora_do_tema or saida.sem_resposta:
        return None  # o texto delas é o fixo, não o do LLM
    texto = saida.resposta.strip()
    if not texto:
        return "vazia"
    if ID_NO_TEXTO.search(texto):
        return "id_no_texto"
    if len(texto) > parametros.maximo_resposta:
        return "grande"
    if any(m in texto for m in parametros.marcas_proibidas):
        return "marcacao"
    if fora_do_alfabeto(texto):
        return "alfabeto"
    if not saida.fontes:
        return "sem_fonte"
    if set(saida.fontes) - contexto.ids:
        return "fonte_inventada"
    if trechos_copiados(texto, copia):
        return "copia_wikiaves"
    ps = palavras(texto)
    n = parametros.palavras_do_prompt
    if any(tuple(ps[i : i + n]) in trechos_prompt for i in range(len(ps) - n + 1)):
        return "vazamento"
    return None


def fontes_para_pagina(ids: Sequence[str], contexto: Contexto) -> list[dict[str, Any]]:
    """As fontes usadas, agrupadas por origem, na ordem de prioridade, com as seções citadas."""
    secoes: dict[str, list[str]] = {}
    for id_ in ids:
        t = contexto.trecho(id_)
        if t is not None and t.secao not in secoes.setdefault(t.origem, []):
            secoes[t.origem].append(t.secao)
    saida = []
    for origem in (WIKIPEDIA_EN, WIKIPEDIA_PT, WIKIAVES, FICHA):
        if origem not in secoes or origem not in contexto.fontes:
            continue
        f = contexto.fontes[origem]
        saida.append(
            {
                "origem": origem,
                "rotulo": ROTULOS[origem],
                "titulo": f.titulo,
                "secoes": [] if origem == FICHA else secoes[origem],
                "link": f.link,
                "licenca": f.licenca,
                "licenca_link": f.licenca_link,
                "aviso": AVISO_TRADUCAO if origem == WIKIPEDIA_EN else None,
            }
        )
    return saida


class RespondedorEspecie:
    def __init__(
        self,
        prompt: PromptChat,
        cache: CacheLLM,
        vocabulario: Vocabulario,
        regras_bico: RegrasBico,
        modelo_padrao: str,
        carregar: Callable[[str], Contexto | None],
        parametros: ParametrosChat,
    ):
        if prompt.schema_nome != "C05Especie":
            raise ValueError(f"o chat da espécie usa o schema C05Especie, não {prompt.schema_nome}")
        self.prompt = prompt
        self.cache = cache
        self.modelo = prompt.modelo or modelo_padrao
        self.carregar = carregar
        self.parametros = parametros
        self._system = prompt.render_system(vocabulario, regras_bico)
        self._schema = schema_do_contrato("C05Especie", vocabulario, regras_bico)
        self._trechos_prompt = trechos_do_texto(self._system, parametros.palavras_do_prompt)
        self._contextos: dict[str, Contexto | None] = {}

    def contexto(self, species_id: str) -> Contexto | None:
        """Lido uma vez por espécie e guardado no processo (a base não muda no ar)."""
        if species_id not in self._contextos:
            self._contextos[species_id] = self.carregar(species_id)
        return self._contextos[species_id]

    def pedido(
        self, contexto: Contexto, pergunta: str, historico: Sequence[str], reescrever: bool = False
    ) -> Pedido:
        entrada = self.prompt.render_entrada(
            ave=f"{contexto.nome} ({contexto.nome_cientifico})",
            fontes=formatar_fontes(contexto.trechos),
            historico=formatar_historico(historico),
            pergunta=pergunta.strip(),
        )
        return Pedido(
            id=f"chat:{self.prompt.id}",
            modelo=self.modelo,
            system=self._system,
            entrada=entrada + AVISO_REESCRITA if reescrever else entrada,
            schema=self._schema,
            temperatura=self.prompt.temperatura,
        )

    def responder(
        self, species_id: str, pergunta: str, historico: Sequence[str] = ()
    ) -> RespostaEspecie | None:
        """A resposta, ou None se a espécie não existe."""
        contexto = self.contexto(species_id)
        if contexto is None:
            return None
        textos = self.parametros.textos
        if not any(t.origem != FICHA for t in contexto.trechos):
            return RespostaEspecie("sem_fontes", textos.sem_fontes)
        p = self.parametros
        trechos_wa = indice_copia(
            contexto.texto_wikiaves, p.palavras_copia, p.palavras_copia_corrida
        )
        recusas: list[str] = []

        def validar(conteudo: str) -> C05Especie:
            saida = C05Especie.model_validate_json(conteudo)
            motivo = conferir_resposta(
                saida, contexto, self.parametros, trechos_wa, self._trechos_prompt
            )
            if motivo:
                log.warning("resposta do c05 recusada (%s, %s)", motivo, species_id)
                recusas.append(motivo)
                raise RespostaRecusada(motivo)
            return saida

        def gerar(reescrever: bool) -> C05Especie:
            return self.cache.gerar(
                self.prompt.id,
                self.prompt.versao,
                self.pedido(contexto, pergunta, historico, reescrever),
                validar,
                refazer_invalida=True,
            )

        try:
            try:
                saida = gerar(False)
            except (ErroLLM, ValueError):
                if not REESCREVER & set(recusas):
                    raise
                saida = gerar(True)  # outro pedido (outra chave no cache), com o aviso
        except (ErroLLM, ValueError) as e:
            log.warning(
                "chat da espécie sem resposta válida (%s): %s", species_id, type(e).__name__
            )
            return RespostaEspecie("falhou", textos.falhou, recusas=tuple(recusas))
        extra = {"ids": tuple(saida.fontes), "recusas": tuple(recusas)}
        if saida.sensivel:
            return RespostaEspecie("sensivel", textos.sensivel, **extra)
        if saida.fora_do_tema:
            return RespostaEspecie("fora_do_tema", textos.fora_do_tema, **extra)
        if saida.sem_resposta:
            return RespostaEspecie("sem_resposta", textos.sem_resposta, **extra)
        return RespostaEspecie(
            "resposta", saida.resposta.strip(), fontes_para_pagina(saida.fontes, contexto), **extra
        )


def criar_respondedor(
    settings: Settings,
    vocabulario: Vocabulario,
    regras_bico: RegrasBico,
    carregar: Callable[[str], Contexto | None],
    parametros: ParametrosChat,
    armazem: Armazem | None = None,
    fornecedor: Fornecedor | None = None,
) -> RespondedorEspecie:
    """Com o prompt do `config/prompts/`, o fornecedor da OpenAI e o cache em `reports/`."""
    from avesrag_assistant.llm.openai import OpenAIFornecedor

    prompt = carregar_prompt(settings.CONFIG_DIR / "prompts" / "c05_especie.yaml", vocabulario)
    if fornecedor is None:
        settings.require("OPENAI_API_KEY")
        fornecedor = OpenAIFornecedor(settings.OPENAI_API_KEY.get_secret_value())
    cache = CacheLLM(armazem or settings.REPORTS_DIR / ARQUIVO_PADRAO, fornecedor)
    return RespondedorEspecie(
        prompt, cache, vocabulario, regras_bico, settings.LLM_MODEL, carregar, parametros
    )
