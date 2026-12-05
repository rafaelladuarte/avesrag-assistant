"""Fotos e ficha pública de uma espécie (plano_assistant4.md §5.4).

A ficha mostra só atributos e mídia com licença aberta: nada do texto do
WikiAves (A11), nada do `_meta` nem da evidência da extração, e a foto do
WikiAves nunca aparece (B8). O WikiAves entra só como link.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from pymongo.database import Database

from avesrag_assistant.api.exibicao import exibir as _texto
from avesrag_assistant.api.exibicao import exibir_iucn, exibir_massa
from avesrag_assistant.api.guardrails import conferir_catalogo, conferir_especie
from avesrag_assistant.api.ocorrencia import ocorrencia_publica
from avesrag_assistant.comum.colecoes import SPECIES, SPECIES_RETRIEVAL_DOCS

# Os textos da ficha: (chave, título, campo manual na ficha, domínio do documento de busca).
TEXTOS = (
    ("descricao", "Descrição", "descricao", "aparencia"),
    ("comportamento", "Comportamento e ambiente", "comportamento", "comportamento_ambiente"),
    ("voz", "Voz e hábitos", "voz", "voz_habitos"),
)
RODAPE_ILUSTRACAO = "Ilustração gerada por IA · Bird Album · CC BY 4.0"


# (parte, cor) -> (nome da parte, cor concordando): "dorso", "preto" -> "Costas", "pretas".
# A página usa a do retrato (os mesmos rótulos e a concordância do `config/retrato.yaml`).
ParteECor = Callable[[str, str], tuple[str, str]]


def parte_e_cor_simples(parte: str, cor: str) -> tuple[str, str]:
    return _texto(parte).capitalize(), _texto(cor)


def _lista(valores: Sequence[Any] | None) -> str:
    return ", ".join(_texto(v) for v in valores or [])


def _foto(f: dict[str, Any] | None, miniatura: bool = False) -> dict[str, str] | None:
    """O que a página precisa de uma foto: imagem, crédito e link da origem."""
    if not f:
        return None
    url = f["url"]
    if miniatura and "inaturalist-open-data" in url:
        url = url.replace("/medium.", "/small.")  # 240 px, para as listas
    return {"url": url, "credito": f["credito"], "link": f["link"]}


def fotos(db: Database, species_ids: Sequence[str]) -> dict[str, dict[str, str]]:
    """species_id → {url, credito, link}, das espécies que têm `midia.foto`."""
    cursor = db[SPECIES].find(
        {"species_id": {"$in": list(species_ids)}}, {"_id": 0, "species_id": 1, "midia.foto": 1}
    )
    saida = {}
    for d in cursor:
        foto = _foto((d.get("midia") or {}).get("foto"))
        if foto:
            saida[d["species_id"]] = foto
    return saida


def _femea(femea: dict[str, Any], parte_e_cor: ParteECor = parte_e_cor_simples) -> str:
    """A plumagem da fêmea numa linha: as cores, as cores por parte e as marcas (B19)."""
    partes = []
    if femea.get("cores"):
        partes.append(_lista(femea["cores"]))
    pares = [
        " ".join(parte_e_cor(p["parte"], p["cor"])).lower()
        for p in femea.get("cores_por_parte") or []
    ]
    if pares:
        partes.append(", ".join(pares))
    if femea.get("marcas"):
        partes.append(_lista(femea["marcas"]))
    return "; ".join(partes).capitalize()


def _como_reconhecer(
    atributos: dict[str, Any], parte_e_cor: ParteECor = parte_e_cor_simples
) -> list[dict[str, str]]:
    """Os campos de cor são a plumagem de referência; com `femea`, ela é a do macho (B19)."""
    itens = []
    femea = atributos.get("femea")
    if atributos.get("cores"):
        rotulo = "Cores do macho" if femea else "Cores"
        itens.append({"rotulo": rotulo, "valor": _lista(atributos["cores"])})
    for p in atributos.get("cores_por_parte") or []:
        rotulo, cor = parte_e_cor(p["parte"], p["cor"])
        itens.append({"rotulo": rotulo, "valor": cor})
    if atributos.get("marcas"):
        itens.append({"rotulo": "Marcas", "valor": _lista(atributos["marcas"])})
    if atributos.get("cauda"):
        # o formato; a cor da cauda, quando há, já vem de cores_por_parte com o rótulo "Cauda"
        itens.append({"rotulo": "Formato da cauda", "valor": _lista(atributos["cauda"])})
    if femea and (texto := _femea(femea, parte_e_cor)):
        itens.append({"rotulo": "Fêmea", "valor": texto})
    return itens


def _ficha(doc: dict[str, Any]) -> list[dict[str, str]]:
    atributos = doc.get("atributos") or {}
    itens = []
    tamanho = _lista(atributos.get("tamanho"))
    if atributos.get("comprimento_cm"):
        cm = f"{atributos['comprimento_cm']:g} cm"
        tamanho = f"{tamanho} ({cm})" if tamanho else cm
    if tamanho:
        itens.append({"rotulo": "Tamanho", "valor": tamanho})
    perfil = doc.get("perfil") or {}
    if perfil.get("massa_g"):
        itens.append({"rotulo": "Peso", "valor": exibir_massa(perfil["massa_g"])})
    if perfil.get("dieta"):
        itens.append({"rotulo": "Dieta", "valor": perfil["dieta"].capitalize()})
    taxonomia = doc.get("taxonomia") or {}
    if taxonomia.get("familia"):
        itens.append({"rotulo": "Família", "valor": taxonomia["familia"]})
    if taxonomia.get("ordem"):
        itens.append({"rotulo": "Ordem", "valor": taxonomia["ordem"]})
    if atributos.get("ambiente"):
        itens.append({"rotulo": "Ambiente", "valor": _lista(atributos["ambiente"])})
    # Os biomas onde a ave é frequente no eBird (etapa `ocorrencia` do builder, A5.4).
    biomas = (doc.get("ocorrencia") or {}).get("biomas")
    if biomas:
        itens.append({"rotulo": "Biomas", "valor": ", ".join(biomas)})
    if doc.get("iucn"):
        itens.append({"rotulo": "Conservação", "valor": exibir_iucn(doc["iucn"])})
    return itens


def quantas_na_busca(db: Database) -> int:
    """As espécies com documento de busca: as que a conversa pode sugerir."""
    return len(db[SPECIES_RETRIEVAL_DOCS].distinct("species_id", {}))


def textos_gerados(db: Database, species_id: str) -> dict[str, str]:
    """domínio → o texto que foi para o embedding (gerado pelo LLM a partir do WikiAves)."""
    docs = db[SPECIES_RETRIEVAL_DOCS].find(
        {"species_id": {"$in": [species_id]}}, {"_id": 0, "dominio": 1, "texto": 1}
    )
    return {d["dominio"]: d["texto"] for d in docs if d.get("texto")}


def _textos(doc: dict[str, Any], gerados: Mapping[str, str]) -> list[dict[str, str]]:
    """O texto escrito na curadoria vence o gerado; cada um diz a sua origem."""
    saida = []
    for chave, titulo, campo, dominio in TEXTOS:
        if doc.get(campo):
            saida.append(
                {"chave": chave, "titulo": titulo, "texto": doc[campo], "origem": "manual"}
            )
        elif gerados.get(dominio):
            saida.append(
                {"chave": chave, "titulo": titulo, "texto": gerados[dominio], "origem": "ia"}
            )
    return saida


def ficha_publica(
    db: Database,
    species_id: str,
    exibir_gerados: bool = True,
    confusoes: Sequence[Mapping[str, str]] = (),
    legenda_ocorrencia: Sequence[Mapping[str, str]] = (),
    parte_e_cor: ParteECor = parte_e_cor_simples,
) -> dict[str, Any] | None:
    """`confusoes`: as vizinhas do "Pode ser confundido com" (A5.1), já prontas.
    `legenda_ocorrencia`: as faixas do mapa (`api/ocorrencia.py`); sem ela, o mapa some."""
    doc = db[SPECIES].find_one(
        {"species_id": species_id},
        {
            "_id": 0,
            "species_id": 1,
            "nome_cientifico": 1,
            "nomes": 1,
            "taxonomia": 1,
            "iucn": 1,
            "atributos": 1,
            "perfil": 1,
            "descricao": 1,
            "comportamento": 1,
            "voz": 1,
            "midia": 1,
            "ocorrencia": 1,
        },
    )
    if doc is None:
        return None
    midia = doc.get("midia") or {}
    ilustracao = midia.get("ilustracao")
    galeria = midia.get("fotos") or ([midia["foto"]] if midia.get("foto") else [])
    saida = {
        "species_id": doc["species_id"],
        "nome": ((doc.get("nomes") or {}).get("pt") or [doc["nome_cientifico"]])[0],
        "nome_en": ((doc.get("nomes") or {}).get("en") or [None])[0],
        "nome_cientifico": doc["nome_cientifico"],
        "familia": (doc.get("taxonomia") or {}).get("familia"),
        "foto": _foto(midia.get("foto")),
        "fotos": [_foto(f) for f in galeria],
        "ilustracao": (
            {
                "url": ilustracao["url"],
                "credito": ilustracao["credito"],
                "link": ilustracao["link"],
                "rotulo": RODAPE_ILUSTRACAO,
            }
            if ilustracao
            else None
        ),
        "textos": _textos(doc, textos_gerados(db, species_id) if exibir_gerados else {}),
        "como_reconhecer": _como_reconhecer(doc.get("atributos") or {}, parte_e_cor),
        "ficha": _ficha(doc),
        "confusoes": [
            {"species_id": c["species_id"], "nome": c["nome"], "diferenca": c["diferenca"]}
            for c in confusoes
        ],
        "ocorrencia": ocorrencia_publica(doc.get("ocorrencia"), legenda_ocorrencia),
        "url_wikiaves": midia.get("url_wikiaves"),
    }
    return conferir_especie(saida)


def frequencia_na_regiao(
    ocorrencia: Mapping[str, Any] | None, regioes: Sequence[str]
) -> float | None:
    """A fração das listas do eBird das `regioes` que registram a ave (somando as regiões), com 4
    casas; None sem lista nenhuma nelas (sem dado não é zero)."""
    por_regiao = (ocorrencia or {}).get("regioes") or {}
    listas = total = 0
    for codigo in regioes:
        r = por_regiao.get(codigo) or {}
        listas += r.get("listas") or 0
        total += r.get("total") or 0
    return round(listas / total, 4) if total else None


def catalogo(
    db: Database,
    familias: Mapping[str, str],
    ordens: Mapping[str, str] | None = None,
    regioes: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """As espécies aptas, para o "Explorar aves": nome, ordem, família (com os nomes populares, para
    a lateral) e uma miniatura, por ordem de nome. Sem nome popular, fica o científico."""
    ordens = ordens or {}
    cursor = db[SPECIES].find(
        {"_meta.dq_status": "apta"},
        {"_id": 0, "species_id": 1, "nome_cientifico": 1, "nomes.pt": 1, "taxonomia.familia": 1}
        | {"taxonomia.ordem": 1}
        | ({"ocorrencia.regioes": 1} if regioes else {})
        | {"midia.foto": 1},
    )
    itens = []
    for d in cursor:
        familia = (d.get("taxonomia") or {}).get("familia") or ""
        ordem = (d.get("taxonomia") or {}).get("ordem") or ""
        itens.append(
            {
                "species_id": d["species_id"],
                "nome": ((d.get("nomes") or {}).get("pt") or [d["nome_cientifico"]])[0],
                "nome_cientifico": d["nome_cientifico"],
                "familia": familia,
                "familia_popular": familias.get(familia, familia),
                "ordem": ordem,
                "ordem_popular": ordens.get(ordem, ordem),
                "frequencia": frequencia_na_regiao(d.get("ocorrencia"), regioes),
                "foto": _foto((d.get("midia") or {}).get("foto"), miniatura=True),
            }
        )
    itens.sort(key=lambda i: (i["nome"].casefold(), i["nome_cientifico"]))
    return conferir_catalogo(itens)
