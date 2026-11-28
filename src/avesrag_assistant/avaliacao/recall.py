"""Recall do `c04`: em quantas descrições a espécie certa está entre as sugeridas
(plano_recall_c04.md §4; plano_ciclo2.md, etapa 0).

- **bruto@k**: a certa está entre as `k` primeiras sugestões, contando as que não casam com a
  base (elas ocupam lugar na lista do LLM);
- **casado@k**: a certa está entre as `k` primeiras espécies **casadas** com a base, sem
  repetidas, que é a lista que chega ao ranking;
- a **união** das amostras: a certa aparece em alguma das repetições.

Funções puras: o sugestor e o índice chegam prontos; sem banco e sem rede.
"""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from avesrag_assistant.avaliacao.casos import Caso
from avesrag_assistant.avaliacao.protocolo import intervalo_por_especie
from avesrag_assistant.llm.contratos import C04Candidatas
from avesrag_assistant.llm.sugestor import casar

KS = (1, 3, 5, 10)


class _Sugestor(Protocol):
    def sugerir(self, mensagem: str, amostra: int = 0) -> C04Candidatas: ...


@dataclass(frozen=True)
class Linha:
    amostra: int
    caso: str
    esperada: str
    sugestoes: int  # nomes devolvidos pelo LLM
    sem_casamento: int  # desses, os que não casam com a base
    pos_bruta: int | None  # 1 = primeira; None = a certa não foi citada
    pos_casada: int | None
    casadas: tuple[str, ...]  # species_id casados, na ordem, sem repetidas


def medir_caso(caso: Caso, sugestao: C04Candidatas, indice: Mapping[str, str], amostra: int):
    ids = casar(sugestao, indice)
    casadas = tuple(dict.fromkeys(i for i in ids if i))
    pos_bruta = next((n for n, sid in enumerate(ids, start=1) if sid == caso.esperada), None)
    pos_casada = casadas.index(caso.esperada) + 1 if caso.esperada in casadas else None
    return Linha(
        amostra=amostra,
        caso=caso.id,
        esperada=caso.esperada,
        sugestoes=len(ids),
        sem_casamento=sum(1 for i in ids if i is None),
        pos_bruta=pos_bruta,
        pos_casada=pos_casada,
        casadas=casadas,
    )


def medir(
    casos: Sequence[Caso],
    sugestor: _Sugestor,
    indice: Mapping[str, str],
    amostras: Sequence[int] = (0,),
) -> list[Linha]:
    return [
        medir_caso(caso, sugestor.sugerir(caso.descricao, amostra), indice, amostra)
        for amostra in amostras
        for caso in casos
    ]


def _ate(pos: int | None, k: int) -> float:
    return 1.0 if pos is not None and pos <= k else 0.0


def taxa(linhas: Sequence[Linha], k: int, casada: bool = True) -> float | None:
    if not linhas:
        return None
    return sum(_ate(x.pos_casada if casada else x.pos_bruta, k) for x in linhas) / len(linhas)


def uniao(linhas: Sequence[Linha], k: int) -> dict[str, tuple[str, float]]:
    """caso → (espécie, 1 se a certa está entre as `k` casadas de **alguma** amostra)."""
    saida: dict[str, tuple[str, float]] = {}
    for x in linhas:
        atual = saida.get(x.caso, (x.esperada, 0.0))[1]
        saida[x.caso] = (x.esperada, max(atual, _ate(x.pos_casada, k)))
    return saida


def por_especie(linhas: Sequence[Linha], k: int = 10) -> dict[str, tuple[int, int]]:
    """espécie → (linhas com a certa entre as `k` casadas, linhas)."""
    saida: dict[str, list[int]] = {}
    for x in linhas:
        par = saida.setdefault(x.esperada, [0, 0])
        par[0] += int(_ate(x.pos_casada, k))
        par[1] += 1
    return {e: (a, n) for e, (a, n) in sorted(saida.items())}


def relatorio(linhas: Sequence[Linha]) -> list[str]:
    if not linhas:
        return ["nenhum caso."]
    amostras = sorted({x.amostra for x in linhas})
    saida = [
        "amostra  casos  sugestões/caso  sem casamento  "
        + "  ".join(f"@{k} bruto/casado" for k in KS)
    ]
    for a in amostras:
        da = [x for x in linhas if x.amostra == a]
        media = sum(x.sugestoes for x in da) / len(da)
        sem = sum(x.sem_casamento for x in da)
        taxas = "  ".join(
            f"{taxa(da, k, casada=False):>6.0%}/{taxa(da, k):<6.0%}".ljust(
                len(f"@{k} bruto/casado")
            )
            for k in KS
        )
        saida.append(f"{a:>7}  {len(da):>5}  {media:>14.1f}  {sem:>13}  {taxas}")
    if len(amostras) > 1:
        for k in (3, 10):
            u = uniao(linhas, k)
            saida.append(
                f"união das {len(amostras)} amostras, casado@{k}: "
                f"{sum(v for _, v in u.values()) / len(u):.0%} ({len(u)} casos)"
            )
    primeira = [x for x in linhas if x.amostra == amostras[0]]
    if iv := intervalo_por_especie([(x.esperada, _ate(x.pos_casada, 10)) for x in primeira]):
        saida.append(f"casado@10 da amostra {amostras[0]}: {iv.formatar()}")
    saida.append("por espécie (casado@10, todas as amostras):")
    for especie, (a, n) in por_especie(linhas).items():
        saida.append(f"  {especie:40} {a}/{n}")
    return saida


CABECALHO = (
    "amostra",
    "caso",
    "esperada",
    "sugestoes",
    "sem_casamento",
    "pos_bruta",
    "pos_casada",
    "casadas",
)


def gravar_tsv(linhas: Sequence[Linha], caminho: Path) -> Path:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(CABECALHO)
        for x in linhas:
            w.writerow(
                (
                    x.amostra,
                    x.caso,
                    x.esperada,
                    x.sugestoes,
                    x.sem_casamento,
                    x.pos_bruta or "",
                    x.pos_casada or "",
                    " ".join(x.casadas),
                )
            )
    return caminho
