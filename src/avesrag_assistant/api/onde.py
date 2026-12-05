"""O filtro "Onde" do "Explorar aves" (05/12): as aves da base com listas do eBird num estado ou na
região de uma cidade, e a frequência delas ali.

A cidade conta pela região imediata do IBGE (como o mapa da ficha): a ficha publicada só traz o eBird
por região (`species.ocorrencia.regioes`, {listas, total}), e o dado por município fica no builder.
O estado soma as regiões imediatas dele (o código da região começa pelo da UF). A frequência é a
fração das listas do lugar que registram a ave; `total` é o número de listas da região, o mesmo em
todas as fichas.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import Any

from pymongo.database import Database

from avesrag_assistant.comum.colecoes import SPECIES
from avesrag_assistant.regiao.municipios import Municipios

GUARDADOS = 64  # os últimos lugares pedidos, em memória (a base não muda no ar)


class LugarDesconhecido(ValueError):
    pass


def frequencias(db: Database, regioes: Sequence[str]) -> tuple[dict[str, float], int]:
    """species_id → fração das listas das `regioes` que registram a ave (só as que têm alguma),
    e o total de listas do lugar."""
    projecao = {"_id": 0, "species_id": 1} | {f"ocorrencia.regioes.{r}": 1 for r in regioes}
    totais: dict[str, int] = {}
    listas: dict[str, int] = {}
    for d in db[SPECIES].find({"_meta.dq_status": "apta"}, projecao):
        por_regiao = ((d.get("ocorrencia") or {}).get("regioes")) or {}
        soma = 0
        for codigo, r in por_regiao.items():
            totais[codigo] = r.get("total") or 0
            soma += r.get("listas") or 0
        if soma:
            listas[d["species_id"]] = soma
    total = sum(totais.values())
    if not total:
        return {}, 0
    return {sid: round(n / total, 4) for sid, n in listas.items()}, total


class Onde:
    def __init__(self, db: Database, municipios: Municipios, regioes_do_escopo: Sequence[str]):
        self.db = db
        self.municipios = municipios
        self.escopo = set(regioes_do_escopo)
        self.codigo_da_uf: dict[str, str] = {}
        self.regioes_da_uf: dict[str, set[str]] = {}
        for m in municipios.por_geocodigo.values():
            self.codigo_da_uf.setdefault(m.uf, m.geocodigo[:2])
            if m.regiao:
                self.regioes_da_uf.setdefault(m.uf, set()).add(m.regiao)
        self._guardados: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._trava = threading.Lock()

    def buscar(self, uf: Any = None, geocodigo: Any = None) -> dict[str, Any]:
        if isinstance(geocodigo, str) and geocodigo:
            m = self.municipios.por_geocodigo.get(geocodigo)
            if m is None or not m.regiao:
                raise LugarDesconhecido("município desconhecido")
            chave = ("regiao", m.regiao)
            regioes = [m.regiao]
            lugar = {"tipo": "cidade", "geocodigo": m.geocodigo, "nome": m.nome, "uf": m.uf,
                     "regiao": m.regiao_nome}  # fmt: skip
        elif isinstance(uf, str) and uf.upper() in self.regioes_da_uf:
            uf = uf.upper()
            chave = ("uf", uf)
            regioes = sorted(self.regioes_da_uf[uf])
            lugar = {"tipo": "uf", "uf": uf}
        else:
            raise LugarDesconhecido("lugar inválido")
        with self._trava:
            pronto = self._guardados.get(chave)
            if pronto is not None:
                self._guardados.move_to_end(chave)
        if pronto is None:
            freq, total = frequencias(self.db, regioes)
            pronto = {"frequencias": freq, "listas": total}
            with self._trava:
                self._guardados[chave] = pronto
                while len(self._guardados) > GUARDADOS:
                    self._guardados.popitem(last=False)
        return {
            "lugar": lugar,
            "no_escopo": any(r in self.escopo for r in regioes),
            "listas": pronto["listas"],
            "frequencias": pronto["frequencias"],
        }
