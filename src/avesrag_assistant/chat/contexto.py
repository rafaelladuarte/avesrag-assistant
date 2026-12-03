"""As fontes de uma espécie para o chat (plano_chat_especie.md §3.1).

Cada fonte vira uma lista de trechos com um id curto, na ordem de prioridade:

- `W1`, `W2`...: a Wikipedia em inglês traduzida (`wikipedia_traducoes`), seção a seção;
- `P1`, `P2`...: a Wikipedia em português (`raw_wikipedia`), sem as seções de referência;
- `A1`...: o WikiAves (`raw_wikiaves`, com o texto colado à mão por cima, como no `extract`);
- `F`: um resumo da ficha (`species`).

Passando de `limite` caracteres, saem primeiro as seções em português (das últimas para as
primeiras), depois as últimas da tradução; o WikiAves e a ficha ficam. As funções de montagem
são puras; só `carregar_contexto` lê o banco.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pymongo.database import Database

from avesrag_assistant.comum.colecoes import (
    CAMPOS_WIKIAVES,
    RAW_TEXTO_MANUAL,
    RAW_WIKIAVES,
    RAW_WIKIPEDIA,
    SPECIES,
    SPECIES_REGISTRY,
    WIKIPEDIA_TRADUCOES,
)

# Origens dos trechos (a página mostra o rótulo, o LLM vê a origem no atributo do trecho).
WIKIPEDIA_EN = "wikipedia_en_traduzida"
WIKIPEDIA_PT = "wikipedia_pt"
WIKIAVES = "wikiaves"
FICHA = "ficha"

# Seções do WikiAves, com o título que o LLM e a página veem.
SECOES_WIKIAVES = (
    ("caracteristicas", "Características"),
    ("alimentacao", "Alimentação"),
    ("reproducao", "Reprodução"),
    ("habitos", "Hábitos"),
    ("distribuicao_geografica", "Distribuição geográfica"),
)
# A tradução guarda o grupo de cada seção; `outros` são listas e notas soltas.
GRUPOS_FORA = frozenset({"outros"})


@dataclass(frozen=True)
class Trecho:
    id: str
    origem: str
    secao: str
    texto: str


@dataclass(frozen=True)
class Fonte:
    """O que a página mostra embaixo da resposta (nunca passa pelo LLM)."""

    origem: str
    titulo: str
    link: str | None
    licenca: str | None = None
    licenca_link: str | None = None
    revisao: str | None = None


@dataclass
class Contexto:
    species_id: str
    nome: str
    nome_cientifico: str
    trechos: list[Trecho] = field(default_factory=list)
    fontes: dict[str, Fonte] = field(default_factory=dict)  # origem → fonte
    cortados: int = 0  # trechos que saíram pelo limite
    # O texto original do WikiAves quando os trechos A são as notas (wikiaves_notas): a conferência
    # de cópia compara a resposta com o original, não com as notas.
    original_wikiaves: str | None = None

    @property
    def texto_wikiaves(self) -> str:
        """Para a conferência de cópia na saída (A11)."""
        if self.original_wikiaves is not None:
            return self.original_wikiaves
        return "\n".join(t.texto for t in self.trechos if t.origem == WIKIAVES)

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(t.id for t in self.trechos)

    def trecho(self, id_: str) -> Trecho | None:
        return next((t for t in self.trechos if t.id == id_), None)


# ---------------------------------------------------------------------------
# Montagem (funções puras)
# ---------------------------------------------------------------------------


def _limpo(texto: Any) -> str:
    return texto.strip() if isinstance(texto, str) else ""


def trechos_traducao(secoes: Sequence[Mapping[str, Any]]) -> list[Trecho]:
    """As seções da tradução, sem as do grupo `outros`; a introdução sem título vira "Introdução"."""
    saida = []
    for s in secoes:
        texto = _limpo(s.get("texto_pt"))
        if not texto or s.get("grupo") in GRUPOS_FORA:
            continue
        titulo = _limpo(s.get("titulo_pt")) or "Introdução"
        saida.append(Trecho(f"W{len(saida) + 1}", WIKIPEDIA_EN, titulo, texto))
    return saida


def trechos_wikipedia_pt(
    secoes: Sequence[Mapping[str, Any]], ignorar: Iterable[str]
) -> list[Trecho]:
    """As seções do artigo em português com texto, menos as de referência (`ignorar`)."""
    fora = {t.strip().lower() for t in ignorar}
    saida = []
    for s in secoes:
        texto = _limpo(s.get("texto"))
        titulo = _limpo(s.get("titulo")) or "Introdução"
        if not texto or titulo.lower() in fora:
            continue
        saida.append(Trecho(f"P{len(saida) + 1}", WIKIPEDIA_PT, titulo, texto))
    return saida


def trechos_wikiaves(
    textos: Mapping[str, str], notas: Mapping[str, Sequence[str]] | None = None
) -> list[Trecho]:
    """Um trecho por seção. Com `notas` (de `wikiaves_notas`), a seção que tem notas entra com
    elas, uma por linha, no lugar do texto original."""
    saida = []
    for chave, titulo in SECOES_WIKIAVES:
        texto = _limpo(textos.get(chave))
        if notas is not None and chave in notas:
            texto = "\n".join(f"- {n.strip()}" for n in notas[chave] if n.strip())
        if texto:
            saida.append(Trecho(f"A{len(saida) + 1}", WIKIAVES, titulo, texto))
    return saida


def _rotulo(valor: Any) -> str:
    if isinstance(valor, list):
        return ", ".join(_rotulo(v) for v in valor)
    return str(valor).replace("_", " ")


def trecho_ficha(doc: Mapping[str, Any]) -> Trecho | None:
    """Um resumo da ficha em linhas curtas: o que os textos às vezes não dizem (nomes, medidas)."""
    nomes = (doc.get("nomes") or {}).get("pt") or []
    a = doc.get("atributos") or {}
    taxo = doc.get("taxonomia") or {}
    linhas = []
    if len(nomes) > 1:
        linhas.append(f"Outros nomes populares: {', '.join(nomes[1:])}")
    if taxo.get("familia"):
        linhas.append(f"Família: {taxo['familia']}")
    if a.get("comprimento_cm"):
        linhas.append(f"Comprimento: {a['comprimento_cm']:g} cm")
    massa = (doc.get("perfil") or {}).get("massa_g")
    if massa:
        linhas.append(f"Massa: {massa:g} g")
    if a.get("cores_por_parte"):
        pares = [f"{_rotulo(p['parte'])} {_rotulo(p['cor'])}" for p in a["cores_por_parte"]]
        linhas.append(f"Cores por parte: {'; '.join(pares)}")
    for chave, rotulo in (("ambiente", "Ambiente"), ("o_que_fazia", "Comportamento"),
                          ("grupo", "Costuma andar"), ("cauda", "Cauda")):  # fmt: skip
        if a.get(chave):
            linhas.append(f"{rotulo}: {_rotulo(a[chave])}")
    if doc.get("iucn"):
        linhas.append(f"Categoria na IUCN: {doc['iucn']}")
    if not linhas:
        return None
    return Trecho("F", FICHA, "Ficha do AvesRAG", "\n".join(linhas))


def cortar(trechos: list[Trecho], limite: int) -> tuple[list[Trecho], int]:
    """Tira trechos até a soma dos textos caber em `limite`: primeiro os da Wikipedia em
    português, do último para o primeiro, depois os da tradução, também do último. O WikiAves e
    a ficha nunca saem. Devolve os trechos na ordem original e quantos saíram."""
    restantes = list(trechos)
    total = sum(len(t.texto) for t in restantes)
    cortados = 0
    for origem in (WIKIPEDIA_PT, WIKIPEDIA_EN):
        for t in reversed([t for t in restantes if t.origem == origem]):
            if total <= limite:
                break
            restantes.remove(t)
            total -= len(t.texto)
            cortados += 1
    return restantes, cortados


def formatar_fontes(trechos: Sequence[Trecho]) -> str:
    """O bloco `<fontes>` do prompt. O texto entra escapado o bastante para não fechar a tag."""

    def esc(s: str) -> str:
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    return "\n".join(
        f'<trecho id="{t.id}" origem="{t.origem}" secao="{esc(t.secao)}">\n{esc(t.texto)}\n</trecho>'
        for t in trechos
    )


def montar(
    doc_especie: Mapping[str, Any],
    traducao: Sequence[Mapping[str, Any]] | None,
    artigo_en: Mapping[str, Any] | None,
    artigo_pt: Mapping[str, Any] | None,
    licenca: tuple[str | None, str | None],
    textos_wikiaves: Mapping[str, str],
    url_wikiaves: str | None,
    ignorar_pt: Iterable[str],
    limite: int,
    notas_wikiaves: Mapping[str, Sequence[str]] | None = None,
) -> Contexto:
    """O contexto de uma espécie a partir do que já foi lido do banco."""
    nomes = (doc_especie.get("nomes") or {}).get("pt") or [doc_especie["nome_cientifico"]]
    trechos = [
        *(trechos_traducao(traducao) if traducao else []),
        *(trechos_wikipedia_pt(artigo_pt.get("secoes") or [], ignorar_pt) if artigo_pt else []),
        *trechos_wikiaves(textos_wikiaves, notas_wikiaves),
    ]
    ficha = trecho_ficha(doc_especie)
    if ficha is not None:
        trechos.append(ficha)
    trechos, cortados = cortar(trechos, limite)
    origens = {t.origem for t in trechos}
    nome_licenca, link_licenca = licenca
    fontes: dict[str, Fonte] = {}
    if WIKIPEDIA_EN in origens and artigo_en:
        fontes[WIKIPEDIA_EN] = Fonte(
            WIKIPEDIA_EN, str(artigo_en.get("titulo") or ""), artigo_en.get("url"),
            nome_licenca, link_licenca, str(artigo_en.get("revid") or "") or None,
        )  # fmt: skip
    if WIKIPEDIA_PT in origens and artigo_pt:
        fontes[WIKIPEDIA_PT] = Fonte(
            WIKIPEDIA_PT, str(artigo_pt.get("titulo") or ""), artigo_pt.get("url"),
            nome_licenca, link_licenca, str(artigo_pt.get("revid") or "") or None,
        )  # fmt: skip
    if WIKIAVES in origens:
        fontes[WIKIAVES] = Fonte(WIKIAVES, nomes[0], url_wikiaves)
    if FICHA in origens:
        fontes[FICHA] = Fonte(FICHA, "Ficha do AvesRAG", None)
    return Contexto(
        species_id=doc_especie["species_id"],
        nome=nomes[0],
        nome_cientifico=doc_especie["nome_cientifico"],
        trechos=trechos,
        fontes=fontes,
        cortados=cortados,
        original_wikiaves=(
            "\n".join(_limpo(textos_wikiaves.get(c)) for c, _ in SECOES_WIKIAVES)
            if notas_wikiaves is not None
            else None
        ),
    )


# ---------------------------------------------------------------------------
# Leitura do banco
# ---------------------------------------------------------------------------


def textos_wikiaves(db: Database, species_id: str) -> tuple[dict[str, str], str | None]:
    """As 5 seções do WikiAves da espécie (com o texto colado à mão, como no `extract`) e o link
    da página; vazias se a página não foi coletada."""
    registro = db[SPECIES_REGISTRY].find_one({"species_id": species_id}, {"chaves.wikiaves": 1})
    chave = ((registro or {}).get("chaves") or {}).get("wikiaves")
    if not chave:
        return {}, None
    pagina = (db[RAW_WIKIAVES].find_one({"_id": chave}, {"dados.pagina": 1}) or {}).get(
        "dados", {}
    ).get("pagina") or {}
    manual = (db[RAW_TEXTO_MANUAL].find_one({"_id": species_id}, {"dados": 1}) or {}).get(
        "dados"
    ) or {}
    textos = mesclar_textos(pagina, manual)
    textos = {**textos, "distribuicao_geografica": pagina.get("distribuicao_geografica") or ""}
    return textos, pagina.get("url")


def mesclar_textos(pagina: dict[str, Any], manual: dict[str, Any]) -> dict[str, str]:
    """Campo a campo: o texto colado à mão (`raw_texto_manual`) vale quando não é vazio; senão, o
    da página coletada do WikiAves. A mesma regra do `extract` do builder (`mesclar_textos`)."""
    return {c: (manual.get(c) or "").strip() or pagina.get(c) or "" for c in CAMPOS_WIKIAVES}


def traducao_do_artigo(db: Database, qid: str) -> list[dict[str, Any]] | None:
    """As seções traduzidas do artigo em inglês, na ordem, juntando as partes; None se faltar
    alguma parte ou alguma estiver com erro. A mesma leitura do `traducao` do builder."""
    docs = sorted(
        db[WIKIPEDIA_TRADUCOES].find({"qid": qid, "lingua_origem": "en"}),
        key=lambda d: d["parte"],
    )
    if not docs or len(docs) != docs[0]["partes"] or any(d["status"] != "ok" for d in docs):
        return None
    return [s for d in docs for s in d["secoes"]]


def carregar_contexto(
    db: Database,
    species_id: str,
    ignorar_pt: Iterable[str],
    limite: int,
    usar_notas: bool = False,
) -> Contexto | None:
    """O contexto da espécie, ou None se ela não existe na `species`. Com `usar_notas`, as notas
    de `wikiaves_notas` entram no lugar do texto do WikiAves, se a espécie tiver."""
    from avesrag_assistant.chat.notas import notas_da_especie

    doc = db[SPECIES].find_one(
        {"species_id": species_id},
        {"_id": 0, "species_id": 1, "nome_cientifico": 1, "nomes": 1, "taxonomia": 1,
         "atributos": 1, "perfil.massa_g": 1, "iucn": 1},
    )  # fmt: skip
    if doc is None:
        return None
    wiki = db[RAW_WIKIPEDIA].find_one({"dados.nomes": doc["nome_cientifico"]})
    dados = (wiki or {}).get("dados") or {}
    artigos = dados.get("artigos") or {}
    qid = str(wiki["_id"]).split(":", 1)[1] if wiki else None
    traducao = traducao_do_artigo(db, qid) if qid else None
    textos, url_wikiaves = textos_wikiaves(db, species_id)
    return montar(
        doc,
        traducao,
        artigos.get("en"),
        artigos.get("pt"),
        (dados.get("licenca"), dados.get("licenca_url")),
        textos,
        url_wikiaves,
        ignorar_pt,
        limite,
        notas_da_especie(db, species_id) if usar_notas else None,
    )
