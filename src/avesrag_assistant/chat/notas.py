"""Notas do WikiAves para o chat da espécie (`c06_notas_wikiaves`, plano_chat_especie.md §10.6).

O chat copiava o WikiAves em perguntas que só ele responde (35% em ninho, ovos e filhotes): frases
curtas de fato, quase sem outro jeito de dizer. Aqui o texto de cada espécie vira, uma vez e fora
da conversa, uma lista de notas curtas com outras palavras, gravada em `wikiaves_notas`; o chat
usa as notas no lugar do original (`contexto.carregar_contexto(..., usar_notas=True)`), então o
LLM da conversa nunca vê o texto do WikiAves. A conferência de cópia da resposta continua, contra
o original, como rede de segurança.

Cada resultado é conferido: as seções têm de ser as do texto, e nada pode repetir o original
pelas réguas de `copia.py` (as mesmas da resposta do chat). Recusado, é pedido de novo com as sequências
copiadas no `aviso` e temperatura mais alta; se ainda sobrar cópia, só as notas que copiam saem
(`notas_tiradas`, para a revisão). Os números do original que não aparecem nas notas
não barram: ficam no documento (`numeros_faltando`), para a revisão.

Documento (um por espécie): `{_id: species_id, species_id, prompt, versao, modelo, input_hash,
secoes: [{secao, titulo, notas}], numeros_faltando: {secao: [...]}, notas_tiradas, tentativas,
gerado_em}`.
Idempotente: com o mesmo `input_hash` (texto, prompt e modelo) a espécie é pulada.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from pymongo.database import Database

from avesrag_assistant.armazem import Armazem
from avesrag_assistant.chat.contexto import SECOES_WIKIAVES
from avesrag_assistant.chat.copia import indice_copia, trechos_copiados
from avesrag_assistant.comum.vocabulario import RegrasBico, Vocabulario
from avesrag_assistant.llm.base import Fornecedor, Pedido
from avesrag_assistant.llm.cache import ARQUIVO_PADRAO, CacheLLM, ErroLLM
from avesrag_assistant.llm.contratos import C06NotasWikiaves, schema_do_contrato
from avesrag_assistant.llm.prompts import PromptChat, carregar_prompt
from avesrag_assistant.settings import Settings

log = logging.getLogger(__name__)

# Fora do builder de propósito: só o assistant escreve e lê esta collection (protótipo local).
COLECAO = "wikiaves_notas"
PALAVRAS_COPIA = 8  # as mesmas réguas da conferência da resposta do chat (ParametrosChat)
PALAVRAS_COPIA_CORRIDA = 12
TEMPERATURA_REFAZER = 0.8  # na segunda rodada, para o modelo trocar as palavras
MAXIMO_NOTA = 200
TITULOS = dict(SECOES_WIKIAVES)
NUMERO = re.compile(r"\d+(?:[.,]\d+)?")


class NotasRecusadas(ValueError):
    """As notas não passaram na conferência; o motivo nunca traz o texto."""


def _escapar(texto: str) -> str:
    return texto.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def formatar_texto(textos: Mapping[str, str]) -> str:
    """As seções não vazias, cada uma numa tag com a chave (o LLM devolve a mesma chave)."""
    partes = []
    for chave, titulo in SECOES_WIKIAVES:
        texto = (textos.get(chave) or "").strip()
        if texto:
            partes.append(f'<secao chave="{chave}" titulo="{titulo}">\n{_escapar(texto)}\n</secao>')
    return "\n".join(partes)


def formatar_aviso(copiados: Sequence[str]) -> str:
    if not copiados:
        return ""
    linhas = "\n".join(f'- "{c}"' for c in copiados[:12])
    return f"\n<aviso>\nEstas sequências repetiram o texto original:\n{linhas}\n</aviso>"


def numeros(texto: str) -> set[str]:
    return {n.replace(",", ".") for n in NUMERO.findall(texto)}


@dataclass(frozen=True)
class Conferencia:
    motivo: str | None = None
    copiados: tuple[str, ...] = ()  # as sequências repetidas, para o aviso da nova tentativa


def conferir_notas(
    saida: C06NotasWikiaves,
    textos: Mapping[str, str],
    n: int = PALAVRAS_COPIA,
    n_corrido: int = PALAVRAS_COPIA_CORRIDA,
) -> Conferencia:
    """Seções as mesmas do texto (sem repetir), notas curtas e nenhuma cópia de `n` palavras."""
    presentes = {c for c, _ in SECOES_WIKIAVES if (textos.get(c) or "").strip()}
    vistas = [s.secao for s in saida.secoes]
    if len(vistas) != len(set(vistas)):
        return Conferencia("secao_repetida")
    if set(vistas) - presentes:
        return Conferencia("secao_inventada")
    if presentes - set(vistas):
        return Conferencia("secao_faltando")
    if any(len(nota) > MAXIMO_NOTA for s in saida.secoes for nota in s.notas):
        return Conferencia("nota_longa")
    indice = indice_copia("\n".join(textos.get(c) or "" for c in presentes), n, n_corrido)
    copiados = [c for s in saida.secoes for nota in s.notas for c in trechos_copiados(nota, indice)]
    if copiados:
        return Conferencia("copia", tuple(dict.fromkeys(copiados)))
    return Conferencia()


def numeros_faltando(saida: C06NotasWikiaves, textos: Mapping[str, str]) -> dict[str, list[str]]:
    """Por seção, os números do original que não aparecem nas notas (para a revisão)."""
    faltando = {}
    for s in saida.secoes:
        falta = numeros(textos.get(s.secao) or "") - numeros(" ".join(s.notas))
        if falta:
            faltando[s.secao] = sorted(falta, key=lambda x: float(x))
    return faltando


@dataclass
class Resultado:
    species_id: str
    status: str  # "gerada", "pulada" (mesmo input_hash), "sem_texto", "falhou"
    recusas: list[str] = field(default_factory=list)
    tiradas: list[str] = field(default_factory=list)
    numeros_faltando: dict[str, list[str]] = field(default_factory=dict)


class GeradorNotas:
    def __init__(
        self,
        prompt: PromptChat,
        cache: CacheLLM,
        vocabulario: Vocabulario,
        regras_bico: RegrasBico,
        modelo_padrao: str,
    ):
        if prompt.schema_nome != "C06NotasWikiaves":
            raise ValueError(f"as notas usam o schema C06NotasWikiaves, não {prompt.schema_nome}")
        self.prompt = prompt
        self.cache = cache
        self.modelo = prompt.modelo or modelo_padrao
        self._system = prompt.render_system(vocabulario, regras_bico)
        self._schema = schema_do_contrato("C06NotasWikiaves", vocabulario, regras_bico)

    def pedido(self, nome: str, textos: Mapping[str, str], copiados: Sequence[str] = ()) -> Pedido:
        return Pedido(
            id=f"notas:{self.prompt.id}",
            modelo=self.modelo,
            system=self._system,
            entrada=self.prompt.render_entrada(
                ave=nome, texto=formatar_texto(textos), aviso=formatar_aviso(copiados)
            ),
            schema=self._schema,
            temperatura=TEMPERATURA_REFAZER if copiados else self.prompt.temperatura,
        )

    def input_hash(self, textos: Mapping[str, str]) -> str:
        bruto = json.dumps(
            [self.prompt.versao, self.modelo, self._system, formatar_texto(textos)],
            ensure_ascii=False,
        )
        return hashlib.sha256(bruto.encode()).hexdigest()

    def gerar(
        self, nome: str, textos: Mapping[str, str]
    ) -> tuple[C06NotasWikiaves | None, list[str], list[str]]:
        """As notas (ou None), os motivos das recusas e as notas tiradas por cópia.

        Duas rodadas: a normal e, se houve cópia, outra com as sequências no aviso e temperatura
        mais alta. Se ainda sobrar cópia, só as notas que copiam saem (ficam no documento, para a
        revisão): uma nota entre dezenas não deixa a ave sem notas.
        """
        recusas: list[str] = []
        copiados: list[str] = []
        ultima: list[C06NotasWikiaves] = []

        def validar(conteudo: str) -> C06NotasWikiaves:
            saida = C06NotasWikiaves.model_validate_json(conteudo)
            c = conferir_notas(saida, textos)
            if c.motivo:
                recusas.append(c.motivo)
                if c.motivo == "copia":
                    copiados[:] = list(c.copiados)
                    ultima[:] = [saida]
                raise NotasRecusadas(c.motivo)
            return saida

        for rodada in range(2):
            pedido = self.pedido(nome, textos, copiados if rodada else ())
            try:
                saida = self.cache.gerar(
                    self.prompt.id, self.prompt.versao, pedido, validar, refazer_invalida=True
                )
                return saida, recusas, []
            except (ErroLLM, ValueError):
                if not copiados:  # sem cópia (seção inventada, JSON ruim): o aviso não ajuda
                    break
        if not ultima:
            return None, recusas, []
        return tirar_copias(ultima[0], textos)


def tirar_copias(
    saida: C06NotasWikiaves, textos: Mapping[str, str]
) -> tuple[C06NotasWikiaves | None, list[str], list[str]]:
    """As notas sem as que copiam o original; None se a conferência ainda recusar."""
    indice = indice_copia(
        "\n".join(textos.get(c) or "" for c, _ in SECOES_WIKIAVES), PALAVRAS_COPIA,
        PALAVRAS_COPIA_CORRIDA,
    )  # fmt: skip
    tiradas: list[str] = []
    secoes = []
    for s in saida.secoes:
        ficam = []
        for nota in s.notas:
            (tiradas if trechos_copiados(nota, indice) else ficam).append(nota)
        secoes.append(s.model_copy(update={"notas": ficam}))
    limpa = saida.model_copy(update={"secoes": secoes})
    c = conferir_notas(limpa, textos)
    if c.motivo:
        return None, [c.motivo], tiradas
    return limpa, ["copia"], tiradas


def documento(
    species_id: str,
    gerador: GeradorNotas,
    saida: C06NotasWikiaves,
    textos: Mapping[str, str],
    recusas: Sequence[str],
    tiradas: Sequence[str] = (),
) -> dict[str, Any]:
    ordem = [c for c, _ in SECOES_WIKIAVES]
    secoes = sorted(saida.secoes, key=lambda s: ordem.index(s.secao))
    return {
        "_id": species_id,
        "species_id": species_id,
        "prompt": gerador.prompt.id,
        "versao": gerador.prompt.versao,
        "modelo": gerador.modelo,
        "input_hash": gerador.input_hash(textos),
        "secoes": [
            {"secao": s.secao, "titulo": TITULOS[s.secao], "notas": [n.strip() for n in s.notas]}
            for s in secoes
        ],
        "numeros_faltando": numeros_faltando(saida, textos),
        "notas_tiradas": list(tiradas),  # copiavam o original nas 2 rodadas
        "tentativas": len(recusas) + 1,
        "gerado_em": datetime.now(UTC),
    }


def gerar_notas(
    db: Database,
    species_ids: Iterable[str],
    gerador: GeradorNotas,
    nomes: Mapping[str, str],
    carregar_textos: Callable[[Database, str], tuple[dict[str, str], str | None]],
    refazer: bool = False,
) -> list[Resultado]:
    resultados = []
    for sid in species_ids:
        textos, _ = carregar_textos(db, sid)
        if not formatar_texto(textos):
            resultados.append(Resultado(sid, "sem_texto"))
            continue
        hash_ = gerador.input_hash(textos)
        atual = db[COLECAO].find_one({"_id": sid}, {"input_hash": 1})
        if not refazer and atual and atual.get("input_hash") == hash_:
            resultados.append(Resultado(sid, "pulada"))
            continue
        saida, recusas, tiradas = gerador.gerar(nomes.get(sid, sid), textos)
        if saida is None:
            log.warning("notas do WikiAves recusadas (%s): %s", sid, ", ".join(recusas))
            resultados.append(Resultado(sid, "falhou", recusas))
            continue
        doc = documento(sid, gerador, saida, textos, recusas, tiradas)
        db[COLECAO].replace_one({"_id": sid}, doc, upsert=True)
        resultados.append(Resultado(sid, "gerada", recusas, tiradas, doc["numeros_faltando"]))
    return resultados


def notas_da_especie(db: Database, species_id: str) -> dict[str, list[str]] | None:
    """secao → notas, ou None se a espécie não tem notas (o chat usa o texto original)."""
    doc = db[COLECAO].find_one({"_id": species_id}, {"secoes": 1})
    if not doc:
        return None
    return {s["secao"]: list(s["notas"]) for s in doc.get("secoes") or []}


def criar_gerador(
    settings: Settings,
    vocabulario: Vocabulario,
    regras_bico: RegrasBico,
    armazem: Armazem | None = None,
    fornecedor: Fornecedor | None = None,
) -> GeradorNotas:
    from avesrag_assistant.llm.openai import OpenAIFornecedor

    prompt = carregar_prompt(
        settings.CONFIG_DIR / "prompts" / "c06_notas_wikiaves.yaml", vocabulario
    )
    if fornecedor is None:
        settings.require("OPENAI_API_KEY")
        fornecedor = OpenAIFornecedor(settings.OPENAI_API_KEY.get_secret_value())
    cache = CacheLLM(armazem or settings.REPORTS_DIR / ARQUIVO_PADRAO, fornecedor)
    return GeradorNotas(prompt, cache, vocabulario, regras_bico, settings.LLM_MODEL)
