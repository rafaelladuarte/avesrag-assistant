"""Conferência de cópia do texto do WikiAves (A11), para a resposta do chat e para as notas.

Duas réguas (plano_chat_especie.md §10.6):

- `n` palavras seguidas **dentro de um mesmo pedaço** entre vírgulas, pontos e parênteses: pega a
  frase copiada ("os pais se revezam na criação dos filhotes") e deixa passar uma lista de fatos
  ("Brasil, Suriname, Guiana Francesa, Guiana, Venezuela e Colômbia"; "capoeiras, matas abertas e
  ciliares, áreas cultivadas, parques e jardins"), que não tem outro jeito de ser dita;
- `n_corrido` palavras seguidas **em qualquer caso**, atravessando a pontuação: pega a frase longa
  copiada que tem vírgulas no meio.

Antes era uma régua só, de 8 palavras atravessando a pontuação: nas 20 perguntas que só o
WikiAves responde, ela barrou sobretudo listas de lugares, materiais e medidas.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from avesrag_assistant.api.guardrails import palavras

# O que separa os pedaços: pontuação de frase e de lista (o hífen fica: "amarelo-dourada").
SEPARADORES = re.compile(r"[,;:.!?()\[\]\n\"“”«»]+|\s[–—]\s")


def _ngramas(ps: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(ps[i : i + n]) for i in range(len(ps) - n + 1)}


def _pedacos(texto: str) -> list[list[str]]:
    return [ps for p in SEPARADORES.split(texto) if (ps := palavras(p))]


@dataclass(frozen=True)
class IndiceCopia:
    n: int
    n_corrido: int
    por_pedaco: frozenset[tuple[str, ...]]
    corrido: frozenset[tuple[str, ...]]

    @property
    def vazio(self) -> bool:
        return not self.por_pedaco and not self.corrido


def indice_copia(original: str, n: int = 8, n_corrido: int = 12) -> IndiceCopia:
    por_pedaco: set[tuple[str, ...]] = set()
    for ps in _pedacos(original):
        por_pedaco |= _ngramas(ps, n)
    return IndiceCopia(
        n, n_corrido, frozenset(por_pedaco), frozenset(_ngramas(palavras(original), n_corrido))
    )


def trechos_copiados(texto: str, indice: IndiceCopia) -> list[str]:
    """As sequências do texto que repetem o original (vazia: não copiou)."""
    achados: list[str] = []
    for ps in _pedacos(texto):
        achados += [" ".join(g) for g in sorted(_ngramas(ps, indice.n) & indice.por_pedaco)]
    achados += [
        " ".join(g) for g in sorted(_ngramas(palavras(texto), indice.n_corrido) & indice.corrido)
    ]
    return list(dict.fromkeys(achados))
