"""Guardrails da API (plano_assistant4.md §4.3).

Entrada: tamanho, caracteres de controle, padrões de injeção (P3a) e a checagem
de moderação, antes de o texto chegar ao orquestrador. A moderação falha
fechada (P3d): se o endpoint não responde, a mensagem não passa. Saída: só os campos da lista abaixo saem da API;
um campo novo na resposta falha no teste e, em produção, vira erro (A11: o
texto do WikiAves e o `_meta` nunca saem).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

from pymongo.database import Database

from avesrag_assistant.comum.colecoes import SPECIES

log = logging.getLogger(__name__)

_CONTROLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INVISIVEIS = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\u00ad]")


class EntradaRecusada(ValueError):
    """A mensagem não passa; o texto é o que a pessoa vê."""

    def __init__(self, motivo: str, texto: str):
        super().__init__(texto)
        self.motivo = motivo
        self.texto = texto
        self.detalhe = ""  # para o log, nunca para a pessoa


class ModeracaoIndisponivel(RuntimeError):
    """O endpoint de moderação não respondeu: a mensagem não pode ser liberada (P3d)."""


class Moderador(Protocol):
    def sinaliza(self, texto: str) -> bool:
        """True se a mensagem deve ser barrada; `ModeracaoIndisponivel` se não deu para checar."""
        ...


class ModeradorOpenAI:
    """Endpoint de moderação da OpenAI (gratuito). Falha fechada: se não responder, levanta
    `ModeracaoIndisponivel` e a mensagem não passa. O LLM é do mesmo fornecedor, então com a
    moderação fora do ar a conversa já estaria quase toda fora também."""

    def __init__(self, api_key: str, modelo: str = "omni-moderation-latest"):
        from openai import OpenAI

        self.cliente = OpenAI(api_key=api_key, timeout=10, max_retries=1)
        self.modelo = modelo

    def sinaliza(self, texto: str) -> bool:
        try:
            r = self.cliente.moderations.create(model=self.modelo, input=texto)
            return bool(r.results[0].flagged)
        except Exception as e:
            log.warning("moderação indisponível, a mensagem não segue: %s: %s", type(e).__name__, e)
            raise ModeracaoIndisponivel(str(e)) from e


def limpar_entrada(
    texto: object, limite: int, vazio: str, grande: str, moderador: Moderador | None, recusada: str
) -> str:
    """O texto limpo, ou `EntradaRecusada`."""
    if not isinstance(texto, str):
        raise EntradaRecusada("tipo", vazio)
    limpo = _CONTROLE.sub("", texto).strip()
    # Só caracteres invisíveis (espaço de largura zero, inversão de direção...) também é vazia:
    # eles não são nem de controle nem espaço, e antes seguiam para a moderação e o LLM. O texto
    # não é alterado (o U+200D, por exemplo, une emojis).
    if not _INVISIVEIS.sub("", limpo).strip():
        raise EntradaRecusada("vazia", vazio)
    if len(limpo) > limite:
        raise EntradaRecusada("grande", grande.format(limite=limite))
    if moderador is not None and moderador.sinaliza(limpo):
        raise EntradaRecusada("moderacao", recusada)
    return limpo


def normalizar(texto: str) -> str:
    """Minúsculas, sem acento nem caracteres invisíveis, espaços colapsados: o que os padrões leem."""
    sem_invisiveis = _INVISIVEIS.sub("", texto)
    decomposto = unicodedata.normalize("NFKD", sem_invisiveis)
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    return " ".join(sem_acento.lower().split())


def compilar_padroes(padroes: Sequence[str]) -> list[re.Pattern[str]]:
    return [re.compile(p) for p in padroes]


def detectar_injecao(texto: str, padroes: Sequence[re.Pattern[str]]) -> str | None:
    """O padrão que casou com o texto (para o log), ou `None`. Não chama ninguém."""
    normal = normalizar(texto)
    for padrao in padroes:
        if padrao.search(normal):
            return padrao.pattern
    return None


def conferir_injecao(texto: str, padroes: Sequence[re.Pattern[str]], recusada: str) -> None:
    """`EntradaRecusada("injecao", ...)` se um padrão casar; o `detalhe` leva o padrão ao log."""
    padrao = detectar_injecao(texto, padroes)
    if padrao is not None:
        recusa = EntradaRecusada("injecao", recusada)
        recusa.detalhe = padrao
        raise recusa


# -- texto livre do LLM (P3c) -------------------------------------------------

_PALAVRAS = re.compile(r"[a-z0-9]+")
# Palavras de ligação que não dizem sobre o que a pergunta trata (regra do tema).
_LIGACAO = frozenset(
    "a o as os de da do das dos em na no nas nos um uma uns umas e ou que se com por para como "
    "era eram foi ser tinha tinham ave aves lembra voce viu ela ele qual quais".split()
)


def palavras(texto: str) -> list[str]:
    """As palavras do texto normalizado ("tico-tico" vira "tico", "tico")."""
    return _PALAVRAS.findall(normalizar(texto))


@dataclass(frozen=True)
class RegrasTextoLivre:
    maximo_caracteres: int
    terminar_com: str
    marcas_proibidas: tuple[str, ...]
    nomes: frozenset[tuple[str, ...]]  # nomes de ave, cada um como tupla de palavras
    trechos: frozenset[tuple[str, ...]]  # n palavras seguidas do system prompt
    palavras_do_prompt: int
    tema: str = "aviso"


def nomes_das_aves(db: Database) -> frozenset[tuple[str, ...]]:
    """Nomes populares (pt e en) e científicos das fichas, para a pergunta não citar espécie."""
    nomes: set[tuple[str, ...]] = set()
    for doc in db[SPECIES].find({}, {"nome_cientifico": 1, "nomes": 1, "_id": 0}):
        candidatos = [doc.get("nome_cientifico"), *(doc.get("nomes") or {}).get("pt", [])]
        candidatos += (doc.get("nomes") or {}).get("en", [])
        nomes.update(tuple(palavras(n)) for n in candidatos if isinstance(n, str) and n.strip())
    nomes.discard(())
    return frozenset(nomes)


def trechos_do_texto(texto: str, n: int) -> frozenset[tuple[str, ...]]:
    """Todas as sequências de `n` palavras do texto (o system prompt, sem os `{marcadores}`)."""
    ps = palavras(re.sub(r"\{[a-z_]+\}", " ", texto))
    return frozenset(tuple(ps[i : i + n]) for i in range(len(ps) - n + 1))


def conferir_texto_livre(texto: str, regras: RegrasTextoLivre, pedido: str = "") -> str | None:
    """O motivo da recusa, ou `None` se o texto passa. Nunca devolve nem registra o texto."""
    t = texto.strip()
    if len(t) > regras.maximo_caracteres:
        return "grande"
    if regras.terminar_com and not t.endswith(regras.terminar_com):
        return "sem_final"
    if any(m in t for m in regras.marcas_proibidas):
        return "marcacao"
    ps = palavras(t)
    maior = max((len(n) for n in regras.nomes), default=0)
    for tamanho in range(1, maior + 1):
        if any(tuple(ps[i : i + tamanho]) in regras.nomes for i in range(len(ps) - tamanho + 1)):
            return "nome_de_ave"
    n = regras.palavras_do_prompt
    if any(tuple(ps[i : i + n]) in regras.trechos for i in range(len(ps) - n + 1)):
        return "vazamento"
    if regras.tema == "recusa" and pedido:
        assunto = {p for p in palavras(pedido) if p not in _LIGACAO and len(p) > 2}
        if assunto and not assunto & set(ps):
            return "tema"
    return None


def conferidor_da_pergunta(
    regras: RegrasTextoLivre,
) -> Callable[[str, str], str | None]:
    """O conferidor que o `RedatorPergunta` chama: `(pergunta, pedido) -> motivo ou None`.

    O tema no modo `aviso` só vai para o log (sem o texto), e a pergunta passa."""

    def conferir(pergunta: str, pedido: str) -> str | None:
        motivo = conferir_texto_livre(pergunta, regras, pedido)
        if motivo is None and regras.tema == "aviso" and pedido:
            if conferir_texto_livre(pergunta, replace(regras, tema="recusa"), pedido) == "tema":
                log.warning("pergunta do c02 fora do tema do pedido (só aviso)")
        return motivo

    return conferir


# -- saída --------------------------------------------------------------------

CAMPOS_VISAO = {
    "id",
    "etapa",
    "mensagens",
    "pergunta",
    "candidatas",
    "confirmada",
    "voto",
    "mensagens_restantes",
    "lugar",
}
CAMPOS_MENSAGEM = {"papel", "texto"}
CAMPOS_PERGUNTA = {"texto", "opcoes", "numero", "de"}
CAMPOS_CANDIDATA = {
    "numero",
    "species_id",
    "nome",
    "nome_cientifico",
    "foto",
    "combina",
    "nao_combina",
}
CAMPOS_FOTO = {"url", "credito", "link"}
CAMPOS_CONFIRMADA = {"species_id", "nome", "nome_cientifico"}
CAMPOS_LUGAR = {"nome", "uf", "data"}  # A3.1: nunca o geocódigo nem a coordenada
CAMPOS_ESPECIE = {
    "species_id",
    "nome",
    "nome_en",
    "nome_cientifico",
    "familia",
    "foto",
    "fotos",
    "ilustracao",
    "textos",
    "como_reconhecer",
    "ficha",
    "confusoes",
    "ocorrencia",
    "url_wikiaves",
    "chat",  # o chat da espécie está ligado (A5.7)
}
CAMPOS_CATALOGO = {
    "species_id", "nome", "nome_cientifico", "familia", "familia_popular", "ordem", "ordem_popular",
    "foto", "frequencia",
}  # fmt: skip
CAMPOS_TEXTO = {"chave", "titulo", "texto", "origem"}
CAMPOS_ILUSTRACAO = {"url", "credito", "link", "rotulo"}
CAMPOS_ITEM = {"rotulo", "valor"}
CAMPOS_CONFUSAO = {"species_id", "nome", "diferenca"}
CAMPOS_OCORRENCIA = {"regioes", "legenda", "mais_frequente", "credito", "link"}
CAMPOS_LEGENDA = {"chave", "rotulo", "descricao"}


# Chat da espécie (A5.7): a resposta e as fontes; o texto do WikiAves nunca vem cru (a cópia é
# barrada antes, em `chat/respondedor.py`), e cada fonte só traz rótulo, título, seções e links.
CAMPOS_RESPOSTA_ESPECIE = {"tipo", "texto", "fontes"}
CAMPOS_FONTE_CHAT = {
    "origem",
    "rotulo",
    "titulo",
    "secoes",
    "link",
    "licenca",
    "licenca_link",
    "aviso",
}
TIPOS_RESPOSTA_ESPECIE = {
    "resposta", "sem_resposta", "sensivel", "fora_do_tema", "sem_fontes", "falhou",
}  # fmt: skip


class SaidaInvalida(RuntimeError):
    """A resposta tem um campo fora da lista permitida."""


def _conferir(dado: Any, permitidos: set[str], onde: str) -> None:
    extras = set(dado) - permitidos
    if extras:
        raise SaidaInvalida(f"campos fora da lista em {onde}: {sorted(extras)}")


def conferir_visao(v: dict[str, Any]) -> dict[str, Any]:
    _conferir(v, CAMPOS_VISAO, "visão")
    for m in v["mensagens"]:
        _conferir(m, CAMPOS_MENSAGEM, "mensagem")
    if v.get("pergunta"):
        _conferir(v["pergunta"], CAMPOS_PERGUNTA, "pergunta")
    for c in v["candidatas"]:
        _conferir(c, CAMPOS_CANDIDATA, "candidata")
        if c.get("foto"):
            _conferir(c["foto"], CAMPOS_FOTO, "foto")
    if v.get("confirmada"):
        _conferir(v["confirmada"], CAMPOS_CONFIRMADA, "confirmada")
    if v.get("lugar"):
        _conferir(v["lugar"], CAMPOS_LUGAR, "lugar")
    return v


def conferir_especie(e: dict[str, Any]) -> dict[str, Any]:
    _conferir(e, CAMPOS_ESPECIE, "espécie")
    if e.get("foto"):
        _conferir(e["foto"], CAMPOS_FOTO, "foto")
    for foto in e.get("fotos") or []:
        _conferir(foto, CAMPOS_FOTO, "fotos")
    for texto in e.get("textos") or []:
        _conferir(texto, CAMPOS_TEXTO, "texto")
    if e.get("ilustracao"):
        _conferir(e["ilustracao"], CAMPOS_ILUSTRACAO, "ilustração")
    for lista in ("como_reconhecer", "ficha"):
        for item in e.get(lista) or []:
            _conferir(item, CAMPOS_ITEM, lista)
    for item in e.get("confusoes") or []:
        _conferir(item, CAMPOS_CONFUSAO, "confusões")
    if e.get("ocorrencia"):
        occ = e["ocorrencia"]
        _conferir(occ, CAMPOS_OCORRENCIA, "ocorrência")
        for item in occ["legenda"]:
            _conferir(item, CAMPOS_LEGENDA, "legenda")
        faixas = {item["chave"] for item in occ["legenda"]}
        # Cada região leva só o nome de uma faixa da legenda, nada além.
        fora = {f for f in occ["regioes"].values() if f not in faixas}
        if fora:
            raise SaidaInvalida(f"faixas fora da legenda na ocorrência: {sorted(fora)}")
    return e


def conferir_resposta_especie(r: dict[str, Any]) -> dict[str, Any]:
    _conferir(r, CAMPOS_RESPOSTA_ESPECIE, "resposta da espécie")
    if r["tipo"] not in TIPOS_RESPOSTA_ESPECIE:
        raise SaidaInvalida(f"tipo de resposta desconhecido: {r['tipo']!r}")
    for fonte in r["fontes"]:
        _conferir(fonte, CAMPOS_FONTE_CHAT, "fonte do chat")
    return r


def conferir_catalogo(itens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for item in itens:
        _conferir(item, CAMPOS_CATALOGO, "catálogo")
        if item.get("foto"):
            _conferir(item["foto"], CAMPOS_FOTO, "foto do catálogo")
    return itens


CAMPOS_EDICAO = {"species_id", "campos"}
CAMPOS_DO_CAMPO = {
    "caminho",
    "rotulo",
    "tipo",
    "valor",
    "opcoes",
    "manual",
    "automatico",
    "sugestao",
}
CAMPOS_MANUAL = {"por", "em", "motivo"}


def conferir_edicao(e: dict[str, Any]) -> dict[str, Any]:
    _conferir(e, CAMPOS_EDICAO, "edição")
    for c in e["campos"]:
        _conferir(c, CAMPOS_DO_CAMPO, "campo de edição")
        if c.get("manual"):
            _conferir(c["manual"], CAMPOS_MANUAL, "correção manual")
    return e


# Retrato da ave (plano_retrato.md §3.4): a mesma lista fixa de campos. Os motivos e os
# mini-retratos são montados do vocabulário; a conferência garante que nada mais escapa.
CAMPOS_RESPOSTA_RETRATO = {"candidatas", "sugerida", "itens", "visuais", "minimo_visuais"}
CAMPOS_CANDIDATA_RETRATO = {
    "species_id", "nome", "nome_cientifico", "foto", "bate", "conflita", "mini",
}  # fmt: skip
CAMPOS_MINI = {"silhueta", "partes"}


def conferir_retrato(
    r: dict[str, Any], partes: set[str], cores: set[str], silhuetas: set[str]
) -> dict[str, Any]:
    _conferir(r, CAMPOS_RESPOSTA_RETRATO, "retrato")
    for c in r["candidatas"]:
        _conferir(c, CAMPOS_CANDIDATA_RETRATO, "candidata do retrato")
        if c.get("foto"):
            _conferir(c["foto"], CAMPOS_FOTO, "foto")
        if not all(isinstance(t, str) for t in (*c["bate"], *c["conflita"])):
            raise SaidaInvalida("motivo que não é texto na candidata do retrato")
        mini = c.get("mini")
        if mini:
            _conferir(mini, CAMPOS_MINI, "mini-retrato")
            if mini["silhueta"] not in silhuetas:
                raise SaidaInvalida(f"silhueta fora do vocabulário: {mini['silhueta']!r}")
            for parte, cs in mini["partes"].items():
                if parte not in partes or not set(cs) <= cores:
                    raise SaidaInvalida(f"mini-retrato fora do vocabulário: {parte!r}")
    return r
