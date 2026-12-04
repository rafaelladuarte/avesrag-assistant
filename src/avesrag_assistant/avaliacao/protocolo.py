"""Protocolo de medição do ciclo 1 (planos/plano_ciclo1.md §3.3 e §3.4).

- **Extrator** (`atributos_do_extrator`): os atributos iniciais de cada caso vêm do
  `c01` sobre a descrição, no lugar do gabarito anotado, como na conversa. Os casos
  que o `c01` marca como fora do escopo contam como erro: o sistema real recusaria a
  mensagem.
- **Intervalo** (`intervalo_por_especie`): o intervalo de 95% de uma taxa de acerto
  por bootstrap **por espécie**. As descrições da mesma ave vêm da mesma foto e não
  são independentes; sorteando casos soltos, o intervalo sairia estreito demais.
- **Comparação pareada** (`diferenca_pareada`): a diferença entre duas medições dos
  mesmos casos, com o intervalo pelo mesmo bootstrap por espécie, aplicado à
  diferença caso a caso. É bem mais sensível que comparar dois intervalos.
- **TSVs** (`ler_acertos`): lê o relatório do `avaliar` (`pos_<modo>`) ou do
  `simular` (`pos_<n>`, uma linha por caso e semente) como o acerto por caso, de 0 a
  1 (a média das sementes).

Funções puras, sem banco e sem rede, exceto `atributos_do_extrator`, que chama o
extrator recebido (pelo cache dele).
"""

from __future__ import annotations

import csv
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from avesrag_assistant.avaliacao.casos import Caso

REAMOSTRAGENS = 2000
SEMENTE_BOOTSTRAP = 20261128
NIVEL = 0.95
# A meta do piloto: a espécie certa entre as 5 candidatas apresentadas (Visão, 03/12; era o top 3).
# O top 3 continua relatado ao lado, para comparar com o histórico.
TOP_META = 5
TOP_HISTORICO = 3


# ---------------------------------------------------------------------------
# Extrator
# ---------------------------------------------------------------------------


class _Extrator(Protocol):
    def extrair(self, mensagem: str, atributos=None, descricao=None, pergunta=None): ...


def atributos_do_extrator(
    casos: Sequence[Caso], extrator: _Extrator
) -> tuple[list[Caso], frozenset[str]]:
    """Os casos com os atributos do `c01` e os ids dos que ele recusou (fora do escopo)."""
    saida, recusados = [], set()
    for caso in casos:
        ex = extrator.extrair(caso.descricao)
        if ex.fora_de_escopo:
            recusados.add(caso.id)
        saida.append(caso.model_copy(update={"atributos": ex.atributos}))
    return saida, frozenset(recusados)


# ---------------------------------------------------------------------------
# Intervalos
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Intervalo:
    valor: float  # a taxa (ou a diferença) nos dados
    baixo: float
    alto: float
    n: int  # casos
    especies: int

    def formatar(self, sinal: bool = False) -> str:
        fmt = "{:+.0%}" if sinal else "{:.0%}"
        return (
            f"{fmt.format(self.valor)} (IC 95% {fmt.format(self.baixo)} a "
            f"{fmt.format(self.alto)}; {self.n} casos, {self.especies} espécies)"
        )


def _por_especie(valores: Sequence[tuple[str, float]]) -> dict[str, list[float]]:
    grupos: dict[str, list[float]] = {}
    for especie, valor in valores:
        grupos.setdefault(especie, []).append(valor)
    return grupos


def _bootstrap(
    grupos: Mapping[str, Sequence[float]], reamostragens: int, semente: int
) -> list[float]:
    """As médias por caso de `reamostragens` sorteios de espécies com reposição."""
    rng = random.Random(semente)
    chaves = sorted(grupos)
    medias = []
    for _ in range(reamostragens):
        soma = n = 0.0
        for chave in rng.choices(chaves, k=len(chaves)):
            soma += sum(grupos[chave])
            n += len(grupos[chave])
        medias.append(soma / n)
    return sorted(medias)


def _quantis(medias: Sequence[float], nivel: float) -> tuple[float, float]:
    a = (1 - nivel) / 2
    i = int(a * (len(medias) - 1))
    j = int((1 - a) * (len(medias) - 1))
    return medias[i], medias[j]


def intervalo_por_especie(
    valores: Sequence[tuple[str, float]],
    reamostragens: int = REAMOSTRAGENS,
    semente: int = SEMENTE_BOOTSTRAP,
    nivel: float = NIVEL,
) -> Intervalo | None:
    """`valores`: (espécie esperada, acerto de 0 a 1) por caso. None sem casos."""
    if not valores:
        return None
    grupos = _por_especie(valores)
    valor = sum(v for _, v in valores) / len(valores)
    if len(grupos) == 1:  # uma espécie só: não há o que reamostrar
        return Intervalo(valor, valor, valor, len(valores), 1)
    baixo, alto = _quantis(_bootstrap(grupos, reamostragens, semente), nivel)
    return Intervalo(valor, baixo, alto, len(valores), len(grupos))


def acerto(posicao: int | None, k: int = TOP_META) -> float:
    return 1.0 if posicao is not None and posicao <= k else 0.0


# ---------------------------------------------------------------------------
# Comparação pareada
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Comparacao:
    diferenca: Intervalo  # B − A
    a: float
    b: float
    entraram: int  # casos que B acerta e A não (na média das sementes, de 0 para 1)
    sairam: int
    so_em_a: int  # casos que só um dos dois TSVs tem (ficam de fora)
    so_em_b: int


def diferenca_pareada(
    a: Mapping[str, tuple[str, float]],
    b: Mapping[str, tuple[str, float]],
    reamostragens: int = REAMOSTRAGENS,
    semente: int = SEMENTE_BOOTSTRAP,
    nivel: float = NIVEL,
) -> Comparacao:
    """`a` e `b`: caso → (espécie esperada, acerto). Só os casos dos dois entram."""
    comuns = sorted(set(a) & set(b))
    if not comuns:
        raise ValueError("os dois relatórios não têm nenhum caso em comum")
    for caso in comuns:
        if a[caso][0] != b[caso][0]:
            raise ValueError(f"{caso}: espécie esperada diferente nos dois relatórios")
    deltas = [(a[c][0], b[c][1] - a[c][1]) for c in comuns]
    grupos = _por_especie(deltas)
    valor = sum(d for _, d in deltas) / len(deltas)
    if len(grupos) == 1:
        baixo = alto = valor
    else:
        baixo, alto = _quantis(_bootstrap(grupos, reamostragens, semente), nivel)
    return Comparacao(
        diferenca=Intervalo(valor, baixo, alto, len(comuns), len(grupos)),
        a=sum(a[c][1] for c in comuns) / len(comuns),
        b=sum(b[c][1] for c in comuns) / len(comuns),
        entraram=sum(1 for c in comuns if b[c][1] > a[c][1]),
        sairam=sum(1 for c in comuns if b[c][1] < a[c][1]),
        so_em_a=len(set(a) - set(b)),
        so_em_b=len(set(b) - set(a)),
    )


def decidir(comparacao: Comparacao) -> str:
    """A regra de adoção do §3.4: o intervalo da diferença todo acima de zero."""
    d = comparacao.diferenca
    if d.baixo > 0:
        return "adota: o intervalo da diferença fica todo acima de zero"
    if d.alto < 0:
        return "piora: o intervalo da diferença fica todo abaixo de zero"
    return "sem efeito: o intervalo da diferença cruza o zero (não adota)"


# ---------------------------------------------------------------------------
# Leitura dos TSVs
# ---------------------------------------------------------------------------


def _posicao(texto: str) -> int | None:
    texto = (texto or "").strip()
    return int(texto) if texto.isdigit() else None  # vazio ou ">40": fora


def coluna_padrao(cabecalho: Sequence[str]) -> str:
    """`pos_hibrido` no relatório do `avaliar`; a última `pos_<n>` no do `simular`."""
    if "pos_hibrido" in cabecalho:
        return "pos_hibrido"
    numeradas = [c for c in cabecalho if c.startswith("pos_") and c[4:].isdigit()]
    if numeradas:
        return max(numeradas, key=lambda c: int(c[4:]))
    raise ValueError("o relatório não tem pos_hibrido nem pos_<n>: diga a coluna com --coluna")


def ler_acertos(
    path: Path,
    coluna: str | None = None,
    k: int = TOP_META,
    filtro: Callable[[Mapping[str, str]], bool] | None = None,
) -> tuple[dict[str, tuple[str, float]], str]:
    """caso → (espécie esperada, acerto médio entre as linhas do caso) e a coluna usada.

    Lê o `avaliacao.tsv` (uma linha por caso; os inalcançáveis ficam de fora) e o
    `simulacao.tsv` (uma linha por caso, ou por caso e semente com `--sementes`).
    """
    with path.open(encoding="utf-8", newline="") as fh:
        leitor = csv.DictReader(fh, delimiter="\t")
        cab = leitor.fieldnames or []
        coluna = coluna or coluna_padrao(cab)
        if coluna not in cab:
            raise ValueError(f"{path}: não há a coluna {coluna!r}")
        somas: dict[str, list[float]] = {}
        especies: dict[str, str] = {}
        for linha in leitor:
            if linha.get("alcancavel") == "nao":
                continue
            if filtro is not None and not filtro(linha):
                continue
            caso = linha["caso"]
            especies[caso] = linha["esperada"]
            somas.setdefault(caso, []).append(acerto(_posicao(linha[coluna]), k))
    return {c: (especies[c], sum(v) / len(v)) for c, v in somas.items()}, coluna
