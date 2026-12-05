"""Do ponto ou do nome ao município do IBGE, sem serviço externo (plano_ciclo4.md §3.2, A3.1).

Os dados vêm de `config/regiao/municipios.json.gz` (`scripts/preparar_municipios.py`): a malha
municipal em TopoJSON e a lista de geocódigo, nome e UF. Ao carregar, os arcos viram anéis de
longitude e latitude, e cada município guarda o retângulo que o envolve, para o ponto só ser
testado contra os poucos polígonos cujo retângulo o contém.

Nada aqui guarda nem registra a posição: quem chama recebe o município e descarta o resto.
"""

from __future__ import annotations

import difflib
import gzip
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

UFS = {
    "AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB",
    "PE", "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO",
}  # fmt: skip
# palavras que a pessoa pode pôr ou tirar sem mudar a cidade ("Monte Alegre de Minas")
LIGACOES = {"de", "da", "do", "das", "dos", "d", "e"}
SUGESTOES = 5
COMPLETAR = 8  # as opções que aparecem enquanto a pessoa digita a cidade

Anel = list[tuple[float, float]]


@dataclass(frozen=True)
class Municipio:
    geocodigo: str
    nome: str
    uf: str
    regiao: str = ""  # a região imediata do IBGE (o filtro "Onde" do Explorar conta por ela)
    regiao_nome: str = ""

    def como_dict(self) -> dict[str, str]:
        return {"geocodigo": self.geocodigo, "nome": self.nome, "uf": self.uf}


@dataclass
class ResultadoNome:
    """`municipio` quando o nome é de um só; `opcoes` quando há homônimos em outras UFs;
    `sugestoes` quando nenhum casou (os nomes mais parecidos)."""

    municipio: Municipio | None = None
    opcoes: list[Municipio] = field(default_factory=list)
    sugestoes: list[Municipio] = field(default_factory=list)


def normalizar(texto: str) -> str:
    """Minúsculas, sem acento, sem pontuação e sem as palavras de ligação."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    palavras = re.sub(r"[^a-z0-9]+", " ", sem_acento.lower()).split()
    return " ".join(p for p in palavras if p not in LIGACOES)


def separar_uf(texto: str) -> tuple[str, str | None]:
    """'Uberlândia, MG', 'Uberlândia - mg' ou 'Uberlândia/MG' -> ('Uberlândia', 'MG')."""
    m = re.match(r"^(.*?)[\s,/\-–(]+([A-Za-z]{2})\)?\s*$", texto.strip())
    if m and m.group(2).upper() in UFS and m.group(1).strip():
        return m.group(1).strip(), m.group(2).upper()
    return texto.strip(), None


def _decodificar_arcos(topo: dict[str, Any]) -> list[Anel]:
    transform = topo.get("transform")
    arcos = []
    for arco in topo["arcs"]:
        if transform:
            (sx, sy), (tx, ty) = transform["scale"], transform["translate"]
            x = y = 0
            pontos = []
            for dx, dy in arco:
                x, y = x + dx, y + dy
                pontos.append((x * sx + tx, y * sy + ty))
        else:
            pontos = [(float(a), float(b)) for a, b in arco]
        arcos.append(pontos)
    return arcos


def _anel(arcos: list[Anel], indices: list[int]) -> Anel:
    pontos: Anel = []
    for i in indices:
        a = arcos[i] if i >= 0 else arcos[~i][::-1]
        pontos.extend(a if not pontos else a[1:])
    return pontos


def _dentro(lon: float, lat: float, aneis: list[Anel]) -> bool:
    """Par ou ímpar sobre todos os anéis de um polígono: os buracos se descontam sozinhos."""
    dentro = False
    for anel in aneis:
        j = len(anel) - 1
        for i in range(len(anel)):
            xi, yi = anel[i]
            xj, yj = anel[j]
            if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
                dentro = not dentro
            j = i
    return dentro


@dataclass
class _Forma:
    municipio: Municipio
    poligonos: list[list[Anel]]
    caixa: tuple[float, float, float, float]  # lon mín, lat mín, lon máx, lat máx


class Municipios:
    def __init__(self, municipios: list[Municipio], formas: list[_Forma]):
        self.por_geocodigo = {m.geocodigo: m for m in municipios}
        self._formas = formas
        self._por_nome: dict[str, list[Municipio]] = defaultdict(list)
        for m in municipios:
            self._por_nome[normalizar(m.nome)].append(m)
        self._nomes = list(self._por_nome)

    @classmethod
    def de_dados(cls, dados: dict[str, Any]) -> Municipios:
        # [geocódigo, nome, UF] ou, desde 05/12, [..., região imediata, nome dela]
        municipios = [Municipio(str(m[0]), *m[1:5]) for m in dados["municipios"]]
        por_codigo = {m.geocodigo: m for m in municipios}
        topo = dados["malha"]
        arcos = _decodificar_arcos(topo)
        formas = []
        for g in next(iter(topo["objects"].values()))["geometries"]:
            m = por_codigo.get(str(g["properties"]["codarea"]))
            if m is None:
                continue
            partes = g["arcs"] if g["type"] == "MultiPolygon" else [g["arcs"]]
            poligonos = [[_anel(arcos, anel) for anel in p] for p in partes]
            xs = [x for p in poligonos for anel in p for x, _ in anel]
            ys = [y for p in poligonos for anel in p for _, y in anel]
            formas.append(_Forma(m, poligonos, (min(xs), min(ys), max(xs), max(ys))))
        return cls(municipios, formas)

    def por_ponto(self, lat: float, lon: float) -> Municipio | None:
        """O município que contém o ponto, ou None (mar, lagoa, fora do Brasil)."""
        for f in self._formas:
            x0, y0, x1, y1 = f.caixa
            if x0 <= lon <= x1 and y0 <= lat <= y1:
                if any(_dentro(lon, lat, p) for p in f.poligonos):
                    return f.municipio
        return None

    def completar(
        self, texto: str, uf: str | None = None, quantos: int = COMPLETAR
    ) -> list[Municipio]:
        """As cidades enquanto a pessoa digita ("uber" -> Uberaba, Uberlândia): primeiro as que
        começam pelo texto, depois as que têm uma palavra que começa por ele, depois as que o têm
        no meio; sem acento e sem as palavras de ligação, como em `por_nome`."""
        chave = normalizar(texto)
        if len(chave) < 2:
            return []
        uf = uf.upper() if uf else None
        grupos: tuple[list[Municipio], list[Municipio], list[Municipio]] = ([], [], [])
        for nome, ms in self._por_nome.items():
            if nome.startswith(chave):
                destino = grupos[0]
            elif (" " + chave) in (" " + nome):
                destino = grupos[1]
            elif chave in nome:
                destino = grupos[2]
            else:
                continue
            destino.extend(m for m in ms if not uf or m.uf == uf)
        saida: list[Municipio] = []
        for g in grupos:
            saida += sorted(g, key=lambda m: (len(m.nome), m.nome, m.uf))
            if len(saida) >= quantos:
                break
        return saida[:quantos]

    def por_nome(self, texto: str, uf: str | None = None) -> ResultadoNome:
        nome, uf_no_texto = separar_uf(texto)
        uf = (uf or uf_no_texto or "").upper() or None
        chave = normalizar(nome)
        if not chave:
            return ResultadoNome()
        achados = self._por_nome.get(chave, [])
        if uf:
            achados = [m for m in achados if m.uf == uf]
        if len(achados) == 1:
            return ResultadoNome(municipio=achados[0])
        if achados:
            return ResultadoNome(opcoes=sorted(achados, key=lambda m: m.uf))
        parecidos = difflib.get_close_matches(chave, self._nomes, n=SUGESTOES * 2, cutoff=0.75)
        sugestoes = [m for p in parecidos for m in self._por_nome[p] if not uf or m.uf == uf]
        return ResultadoNome(sugestoes=sugestoes[:SUGESTOES])


def carregar_municipios(caminho: Path) -> Municipios:
    return Municipios.de_dados(json.loads(gzip.decompress(Path(caminho).read_bytes())))
