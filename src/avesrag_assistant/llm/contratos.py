"""Contratos de saída dos prompts do chat, gerados do vocabulário e das regras de bico.

Os valores aceitos viram `Literal`, então o JSON Schema estrito enviado ao LLM
já os traz como `enum` e a validação Pydantic confere de novo (Modelo de Dados >
Contratos do chat). Depois da validação, os atributos passam ao
`AtributosObservados` do retriever (`validar_atributos`), o mesmo objeto do
gabarito do `casos.yaml`.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from avesrag_assistant.busca.modelos import ATRIBUTOS_LISTA, DIMENSOES_BICO
from avesrag_assistant.comum.contratos import schema_estrito
from avesrag_assistant.comum.vocabulario import RegrasBico, Vocabulario

# Tamanho máximo da descrição reescrita (o prompt pede bem menos).
LIMITE_DESCRICAO = 800


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Local(_Base):
    texto: str = Field(min_length=1)


def _literal(valores: list[str]) -> Any:
    return Literal[tuple(valores)]  # type: ignore[valid-type]


def _modelo_atributos(voc: Vocabulario, regras: RegrasBico) -> type[BaseModel]:
    dimensoes = regras.arquivo.dimensoes
    bico = create_model(
        "BicoC01",
        __base__=_Base,
        **{d: (_literal(dimensoes[d]) | None, ...) for d in DIMENSOES_BICO},
        extra=(list[_literal(dimensoes["extra"])] | None, ...),
    )
    cor_por_parte = create_model(
        "CorPorParteC01",
        __base__=_Base,
        parte=(_literal(voc.partes()), ...),
        cor=(_literal(voc.valores(voc.arquivo.cores_por_parte.cor)), ...),
    )
    campos: dict[str, Any] = {
        nome: (list[_literal(voc.valores(nome))] | None, ...) for nome in ATRIBUTOS_LISTA
    }
    campos["cores_por_parte"] = (list[cor_por_parte] | None, ...)
    campos["bico"] = (bico | None, ...)
    return create_model("AtributosC01", __base__=_Base, **campos)


def contrato_c01(voc: Vocabulario, regras: RegrasBico) -> type[BaseModel]:
    """O modelo da saída do `c01_extrator` para este vocabulário."""
    return create_model(
        "C01Extrator",
        __base__=_Base,
        fora_de_escopo=(bool, ...),
        local=(Local | None, ...),
        data_observacao=(str | None, ...),  # AAAA-MM-DD, quando a pessoa disse
        atributos=(_modelo_atributos(voc, regras), ...),
        descricao_para_busca=(str, Field(min_length=1, max_length=LIMITE_DESCRICAO)),
    )


class C02Pergunta(_Base):
    pergunta: str = Field(min_length=1, max_length=300)


class EspecieSugerida(_Base):
    nome_popular: str = Field(min_length=1)
    nome_cientifico: str = Field(min_length=1)


class C04Candidatas(_Base):
    """Espécies que o LLM sugere para a descrição, da mais provável para a menos."""

    especies: list[EspecieSugerida] = Field(max_length=10)


# Tamanho máximo da resposta do chat da espécie (o prompt pede até 600 caracteres).
LIMITE_RESPOSTA_ESPECIE = 900


class C05Especie(_Base):
    """Resposta do chat da espécie (plano_chat_especie.md §3.2)."""

    resposta: str = Field(max_length=LIMITE_RESPOSTA_ESPECIE)
    fontes: list[str] = Field(max_length=12)  # os ids dos trechos usados (W1, P2, A3, F)
    sem_resposta: bool
    sensivel: bool
    fora_do_tema: bool


# As seções do WikiAves que o chat da espécie lê (chat/contexto.py, SECOES_WIKIAVES).
SecaoWikiaves = Literal[
    "caracteristicas", "alimentacao", "reproducao", "habitos", "distribuicao_geografica"
]  # fmt: skip


class SecaoNotas(_Base):
    secao: SecaoWikiaves
    notas: list[str] = Field(max_length=80)  # notas curtas, com outras palavras


class C06NotasWikiaves(_Base):
    """As notas de uma espécie feitas a partir do WikiAves (plano_chat_especie.md §10.6)."""

    secoes: list[SecaoNotas] = Field(max_length=5)


@lru_cache
def _schemas(voc: Vocabulario, regras: RegrasBico) -> dict[str, type[BaseModel]]:
    return {
        "C01Extrator": contrato_c01(voc, regras),
        "C02Pergunta": C02Pergunta,
        "C04Candidatas": C04Candidatas,
        "C05Especie": C05Especie,
        "C06NotasWikiaves": C06NotasWikiaves,
    }


def contrato(nome: str, voc: Vocabulario, regras: RegrasBico) -> type[BaseModel]:
    return _schemas(voc, regras)[nome]


def schema_do_contrato(nome: str, voc: Vocabulario, regras: RegrasBico) -> dict[str, Any]:
    """`{"name", "strict", "schema"}` no formato `json_schema` da OpenAI."""
    return schema_estrito(contrato(nome, voc, regras))


# Nome do schema → placeholders que a `entrada` do prompt tem de ter.
ENTRADAS = {
    "C01Extrator": {"estado", "pergunta", "mensagem"},
    "C02Pergunta": {"pedido", "estado"},
    "C04Candidatas": {"mensagem"},
    "C05Especie": {"ave", "fontes", "historico", "pergunta"},
    "C06NotasWikiaves": {"ave", "texto", "aviso"},
}
