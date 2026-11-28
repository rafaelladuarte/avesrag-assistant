"""Prior de frequência do B16 (plano_frequencia.md §5): espécies mais comuns ganham um bônus.

A popularidade `p` ∈ [0, 1] de cada espécie sai de uma contagem por fonte
(`avaliacao/frequencia_fontes.tsv`), por um de dois métodos:

- `log`: `ln(1 + c) / ln(1 + c_máx)`, porque as contagens vão de 1 a milhares;
- `posto`: a posição relativa entre as espécies com dado (empates pela média), de 0 a 1.

A fonte `mistura` é a média das popularidades de `ebird_udi` e `wikiaves_fotos` pelo mesmo
método. Uma espécie sem dado (célula vazia na tabela, lacuna L1) ou fora da tabela recebe a
mediana: neutra, como o `sem_dado` da pontuação dos atributos. O bônus é `peso × p`, somado à
nota final pela reordenação (`busca/pontuacao.py`), num campo à parte (`bonus_frequencia`).

Funções puras, exceto `carregar_prior`, que lê o TSV.
"""

from __future__ import annotations

import csv
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

Fonte = Literal["ebird_udi", "wikiaves_fotos", "mistura"]
Metodo = Literal["log", "posto"]
FONTES_DA_MISTURA: tuple[str, str] = ("ebird_udi", "wikiaves_fotos")


@dataclass(frozen=True)
class Prior:
    """species_id → popularidade; `neutro` (a mediana) para quem não tem dado."""

    valores: Mapping[str, float] = field(default_factory=dict)
    neutro: float = 0.5

    def __call__(self, species_id: str) -> float:
        return self.valores.get(species_id, self.neutro)


def _mediana(valores: list[float]) -> float:
    if not valores:
        return 0.5
    ordem = sorted(valores)
    meio = len(ordem) // 2
    return ordem[meio] if len(ordem) % 2 else (ordem[meio - 1] + ordem[meio]) / 2


def _postos(contagens: Mapping[str, int]) -> dict[str, float]:
    if len(contagens) == 1:
        return dict.fromkeys(contagens, 1.0)
    ordem = sorted(contagens, key=lambda s: (contagens[s], s))
    saida: dict[str, float] = {}
    i = 0
    while i < len(ordem):
        j = i
        while j + 1 < len(ordem) and contagens[ordem[j + 1]] == contagens[ordem[i]]:
            j += 1
        for k in range(i, j + 1):
            saida[ordem[k]] = ((i + j) / 2) / (len(ordem) - 1)
        i = j + 1
    return saida


def popularidade(contagens: Mapping[str, int | None], metodo: Metodo) -> Prior:
    """A popularidade pela contagem de uma fonte; None = sem dado (fica com a mediana)."""
    com_dado = {s: c for s, c in contagens.items() if c is not None}
    if any(c < 0 for c in com_dado.values()):
        raise ValueError("contagem negativa")
    if not com_dado:
        return Prior({}, 0.5)
    if metodo == "log":
        maximo = max(com_dado.values())
        escala = math.log1p(maximo)
        valores = {s: (math.log1p(c) / escala if escala else 0.0) for s, c in com_dado.items()}
    elif metodo == "posto":
        valores = _postos(com_dado)
    else:
        raise ValueError(f"método desconhecido: {metodo!r}")
    return Prior(valores, _mediana(list(valores.values())))


def misturar(a: Prior, b: Prior, especies: list[str]) -> Prior:
    """A média das duas popularidades (cada uma com o seu neutro para quem não tem dado)."""
    valores = {s: (a(s) + b(s)) / 2 for s in especies}
    return Prior(valores, _mediana(list(valores.values())))


def ler_tabela(path: Path) -> dict[str, dict[str, int | None]]:
    """fonte → species_id → contagem (None na célula vazia)."""
    with Path(path).open(encoding="utf-8", newline="") as fh:
        linhas = list(csv.DictReader(fh, delimiter="\t"))
    fontes = (*FONTES_DA_MISTURA,)
    saida: dict[str, dict[str, int | None]] = {f: {} for f in fontes}
    for linha in linhas:
        for f in fontes:
            texto = (linha.get(f) or "").strip()
            saida[f][linha["species_id"]] = int(texto) if texto else None
    return saida


def carregar_prior(path: Path, fonte: Fonte, metodo: Metodo) -> Prior:
    tabela = ler_tabela(path)
    if fonte == "mistura":
        especies = sorted(set().union(*(tabela[f] for f in FONTES_DA_MISTURA)))
        return misturar(
            popularidade(tabela["ebird_udi"], metodo),
            popularidade(tabela["wikiaves_fotos"], metodo),
            especies,
        )
    if fonte not in tabela:
        raise ValueError(f"fonte desconhecida: {fonte!r}")
    return popularidade(tabela[fonte], metodo)
