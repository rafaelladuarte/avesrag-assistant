"""O mapa "Onde ocorre no Brasil" da ficha (planos/plano_mapa.md §3.2, A5.4).

A frequência vem pronta do builder (`species.ocorrencia`, etapa `ocorrencia`): cada região
imediata já tem a sua faixa. Aqui ela vira o que a página desenha: a faixa por região (o
desenho é `web/static/mapa_regioes.json`, carregado quando a ficha abre), a legenda, as
regiões de "Mais frequente em" e o crédito. Os cortes da legenda são lidos do
`config/ocorrencia.yaml` do builder (pelo `BUILDER_DIR`), para não ficarem em dois lugares.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from avesrag_assistant.api.config import ConfigInvalida

SEM_REGISTRO = "sem_registro"
SEM_DADOS = "sem_dados"
LINK_DOI = "https://doi.org/"


def _pct(x: float) -> str:
    return f"{x * 100:g}%"


def carregar_legenda(path: Path) -> list[dict[str, str]]:
    """As faixas do `ocorrencia.yaml` do builder -> [{chave, rotulo, descricao}], da mais
    frequente para "sem dados", no texto da legenda."""
    try:
        bruto = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        faixas = [(f["nome"], float(f["minimo"])) for f in bruto["faixas"]]
        minimo_listas = int(bruto["minimo_listas"]["regiao"])
    except FileNotFoundError as e:
        raise ConfigInvalida(f"{path} não encontrado") from e
    except (yaml.YAMLError, KeyError, TypeError, ValueError) as e:
        raise ConfigInvalida(f"{path}: {e}") from e
    legenda = []
    teto = None
    for nome, minimo in faixas:
        if teto is None:
            descricao = f"em {_pct(minimo)} das listas ou mais"
        elif minimo > 0:
            descricao = f"em {_pct(minimo)} a {_pct(teto)} das listas"
        else:
            descricao = f"em menos de {_pct(teto)} das listas"
        legenda.append({"chave": nome, "rotulo": nome.capitalize(), "descricao": descricao})
        teto = minimo
    legenda.append(
        {"chave": SEM_REGISTRO, "rotulo": "Sem registro", "descricao": "nenhuma lista com a ave"}
    )
    legenda.append(
        {
            "chave": SEM_DADOS,
            "rotulo": "Dados insuficientes",
            "descricao": f"menos de {minimo_listas} listas na região",
        }
    )
    return legenda


def credito(fonte: Mapping[str, Any]) -> str:
    periodo = str(fonte.get("periodo") or "").replace("-", " a ")
    return (
        f"Frequência: eBird, via GBIF (doi.org/{fonte['doi']}), {fonte['licenca']}"
        + (f", listas de {periodo}" if periodo else "")
        + ". Mapa: IBGE."
    )


def ocorrencia_publica(
    occ: Mapping[str, Any] | None, legenda: Sequence[Mapping[str, str]]
) -> dict[str, Any] | None:
    """`species.ocorrencia` -> a seção do mapa; None sem dado (a seção some)."""
    if not occ or not occ.get("regioes") or not occ.get("fonte") or not legenda:
        return None
    conhecidas = {f["chave"] for f in legenda}
    regioes = {
        cod: r["faixa"]
        for cod, r in sorted(occ["regioes"].items())
        if r.get("faixa") in conhecidas and r["faixa"] != SEM_DADOS  # ausente = sem dados
    }
    fonte = occ["fonte"]
    return {
        "regioes": regioes,
        "legenda": [dict(f) for f in legenda],
        "mais_frequente": [f"{d['nome']} ({d['uf']})" for d in occ.get("mais_frequente") or []],
        "credito": credito(fonte),
        "link": LINK_DOI + fonte["doi"],
    }
