"""Acerto do extrator contra o gabarito do `casos.yaml` (plano_assistant2.md §3, E1).

Cada atributo vira itens comparáveis: um valor de lista, um par parte–cor, uma
dimensão do bico. Precisão é a fração do extraído que está no gabarito;
cobertura, a fração do gabarito que foi extraída.

Com `cores_equivalentes` (plano_ciclo2.md, C2 e D9), uma cor em `cores` conta como certa se
está no `cores` **ou** no `cores_por_parte` do outro lado: o gabarito seguiu a regra do prompt
1.1 (a cor do bico, do olho e das pernas só em `cores_por_parte`), e o vocabulário diz que
`cores` inclui as partes nuas. Sem a opção, o E1 de 24/11 fica reprodutível.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from avesrag_assistant.avaliacao.casos import Caso
from avesrag_assistant.busca.modelos import ATRIBUTOS_LISTA, DIMENSOES_BICO, AtributosObservados

Item = tuple[str, str]  # (atributo, valor legível)


def itens(atributos: AtributosObservados) -> set[Item]:
    saida: set[Item] = set()
    for nome in ATRIBUTOS_LISTA:
        saida |= {(nome, v) for v in getattr(atributos, nome) or []}
    saida |= {("cores_por_parte", f"{p.parte}:{p.cor}") for p in atributos.cores_por_parte or []}
    if atributos.bico is not None:
        for dim in DIMENSOES_BICO:
            if valor := getattr(atributos.bico, dim):
                saida.add(("bico", f"{dim}:{valor}"))
        saida |= {("bico", f"extra:{v}") for v in atributos.bico.extra or []}
    return saida


@dataclass(frozen=True)
class Acerto:
    extraidos: int
    esperados: int
    certos: int

    @property
    def precisao(self) -> float | None:
        return self.certos / self.extraidos if self.extraidos else None

    @property
    def cobertura(self) -> float | None:
        return self.certos / self.esperados if self.esperados else None


def _cores_aceitas(atributos: AtributosObservados) -> set[str]:
    """As cores de `cores` e de `cores_por_parte`."""
    return set(atributos.cores or []) | {p.cor for p in atributos.cores_por_parte or []}


@dataclass(frozen=True)
class AcertoEquivalente(Acerto):
    """`cores` com a equivalência: os certos da cobertura são contados à parte."""

    certos_cobertura: int = 0

    @property
    def cobertura(self) -> float | None:
        return self.certos_cobertura / self.esperados if self.esperados else None


def comparar(
    casos: Sequence[Caso],
    extraidos: Mapping[str, AtributosObservados],
    cores_equivalentes: bool = False,
) -> dict[str, Acerto]:
    """Acerto por atributo e no total (`"total"`), nos casos com extração.

    Com `cores_equivalentes`, o atributo `cores` é medido como no cabeçalho do módulo: a
    precisão aceita a cor que o gabarito tem em qualquer parte, e a cobertura, a cor do
    gabarito que o extrator pôs em qualquer parte."""
    ext, esp, ok = Counter(), Counter(), Counter()
    for caso in casos:
        if caso.id not in extraidos:
            continue
        extraido = extraidos[caso.id]
        e, g = itens(extraido), itens(caso.atributos)
        for nome, _ in e:
            ext[nome] += 1
        for nome, _ in g:
            esp[nome] += 1
        if not cores_equivalentes:
            for nome, _ in e & g:
                ok[nome] += 1
            continue
        for nome, _ in (e & g) - {i for i in e if i[0] == "cores"}:
            ok[nome] += 1
        do_gabarito, do_extrator = _cores_aceitas(caso.atributos), _cores_aceitas(extraido)
        certas_ext = sum(1 for n, v in e if n == "cores" and v in do_gabarito)
        certas_gab = sum(1 for n, v in g if n == "cores" and v in do_extrator)
        # precisão e cobertura de `cores` usam contagens diferentes: guarda a da precisão em
        # `ok` e corrige a cobertura com os esperados equivalentes
        ok["cores"] += certas_ext
        ok["_cores_cobertura"] += certas_gab
    cobertura_cores = ok.pop("_cores_cobertura", None)
    nomes = sorted(set(ext) | set(esp))
    saida = {n: Acerto(ext[n], esp[n], ok[n]) for n in nomes}
    saida["total"] = Acerto(sum(ext.values()), sum(esp.values()), sum(ok.values()))
    if cobertura_cores is not None:
        saida["cores"] = AcertoEquivalente(ext["cores"], esp["cores"], ok["cores"], cobertura_cores)
        total = saida["total"]
        saida["total"] = AcertoEquivalente(
            total.extraidos,
            total.esperados,
            total.certos,
            total.certos - ok["cores"] + cobertura_cores,
        )
    return saida


def diferencas(caso: Caso, extraido: AtributosObservados) -> tuple[list[Item], list[Item]]:
    """(a mais, a menos) do extraído em relação ao gabarito, para o relatório por caso."""
    e, g = itens(extraido), itens(caso.atributos)
    return sorted(e - g), sorted(g - e)


def linhas_acerto(acertos: Mapping[str, Acerto]) -> Iterable[str]:
    def pct(x: float | None) -> str:
        return "   -" if x is None else f"{x:4.0%}"

    yield f"{'atributo':16} {'extraídos':>9} {'gabarito':>8} {'certos':>6}  precisão  cobertura"
    for nome, a in acertos.items():
        yield (
            f"{nome:16} {a.extraidos:9} {a.esperados:8} {a.certos:6}  "
            f"{pct(a.precisao):>8}  {pct(a.cobertura):>9}"
        )
