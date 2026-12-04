"""Nomes das collections e dos índices de busca que o assistant lê (e, na curadoria, grava).

Réplica de parte de `db/collections.py`, `docs/indices.py` e `docs/montar.py` do builder (o
assistant não depende dele para rodar). As collections e os índices são do builder: o assistant
só os usa. O teste `tests/test_replica_builder.py` confere os nomes e as chaves dos filtros
contra o builder, quando ele está ao lado.
"""

from __future__ import annotations

from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

from avesrag_assistant.comum.modelos import Atributos

RAW_WIKIAVES = "raw_wikiaves"
RAW_EBIRD = "raw_ebird"
RAW_COMMONS = "raw_commons"
RAW_INATURALIST = "raw_inaturalist"
RAW_WIKIPEDIA = "raw_wikipedia"
RAW_TEXTO_MANUAL = "raw_texto_manual"

SPECIES_REGISTRY = "species_registry"
SPECIES_EXTRACTIONS = "species_extractions"
SPECIES = "species"
SPECIES_RETRIEVAL_DOCS = "species_retrieval_docs"
SPECIES_IMAGE_DESCRIPTIONS = "species_image_descriptions"
SPECIES_V2 = "species_v2"
WIKIPEDIA_TRADUCOES = "wikipedia_traducoes"
SPECIES_OVERRIDES = "species_overrides"

# Os índices do Atlas Search na `species_retrieval_docs`, criados pelo `index` do builder.
INDICE_VETOR = "vetor_especies"
INDICE_TEXTO = "texto_especies"

# Atributos da ficha que não viram filtro: o número, a lista de pares (parte, cor), os objetos
# medidos (bico, forma) e a silhueta do retrato, que o índice não filtra como valor simples.
FORA_DOS_FILTROS = ("comprimento_cm", "cores_por_parte", "bico", "forma", "silhueta", "femea")
CHAVES_FILTRO = (
    *(nome for nome in Atributos.model_fields if nome not in FORA_DOS_FILTROS),
    "familia",
    "biomas",
)

# As seções do WikiAves que o chat da espécie lê (as mesmas do `extract`).
CAMPOS_WIKIAVES = ("caracteristicas", "alimentacao", "habitos", "reproducao")


def filtros(ficha: dict[str, Any]) -> dict[str, Any]:
    """Os `filtros` de um documento de busca, a partir da ficha (o mesmo cálculo do builder).

    As cores e as marcas são a união das duas plumagens (B19)."""
    atributos = ficha.get("atributos") or {}
    out = {k: atributos[k] for k in CHAVES_FILTRO if atributos.get(k)}
    femea = atributos.get("femea") or {}
    for nome in ("cores", "marcas"):
        if femea.get(nome):
            out[nome] = list(dict.fromkeys([*(out.get(nome) or []), *femea[nome]]))
    familia = (ficha.get("taxonomia") or {}).get("familia")
    if familia:
        out["familia"] = familia
    biomas = (ficha.get("ocorrencia") or {}).get("biomas")
    if biomas:
        out["biomas"] = list(biomas)
    return out


def garantir_indice_overrides(db: Database) -> None:
    """O índice único de `species_overrides` (idempotente; o mesmo que o builder cria)."""
    db[SPECIES_OVERRIDES].create_index(
        [("species_id", ASCENDING)], unique=True, name="species_id_unico"
    )
