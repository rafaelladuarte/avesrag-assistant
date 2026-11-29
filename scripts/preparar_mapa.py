"""Desenho do mapa "Onde ocorre no Brasil" (planos/plano_mapa.md §3.2): a malha das 510
regiões geográficas imediatas do IBGE -> `web/static/mapa_regioes.json`.

A malha vem da API de malhas do IBGE (v3, qualidade mínima) em TopoJSON, em que cada
fronteira é um arco compartilhado pelas duas regiões vizinhas. Simplificar os arcos (e não
cada região) mantém as vizinhas encostadas, sem frestas nem sobreposição. A projeção é
equirretangular com o cosseno da latitude média (a escala de um mapa de página, não de
medição). Só a biblioteca padrão.

    poetry run python scripts/preparar_mapa.py                       # baixa a malha
    poetry run python scripts/preparar_mapa.py --entrada malha.json  # usa um arquivo já baixado

Saída: {fonte, largura, altura, regioes: {código: caminho SVG}, ufs: caminho das divisas}.
"""

from __future__ import annotations

import argparse
import json
import math
import urllib.request
from pathlib import Path

URL = (
    "https://servicodados.ibge.gov.br/api/v3/malhas/paises/BR"
    "?formato=application/json&qualidade=minima&intrarregiao=regiao-imediata"
)
SAIDA = Path(__file__).resolve().parents[1] / "src/avesrag_assistant/web/static/mapa_regioes.json"
FONTE = "IBGE, malha das regiões geográficas imediatas (API de malhas v3, qualidade mínima)"
LARGURA = 1000
LATITUDE_MEDIA = -15.0
TOLERANCIA = 0.9  # em unidades do desenho (1/1000 da largura)

Ponto = tuple[float, float]


def decodificar_arcos(topo: dict) -> list[list[Ponto]]:
    """Os arcos do TopoJSON (deltas quantizados) em longitude e latitude."""
    (sx, sy), (tx, ty) = topo["transform"]["scale"], topo["transform"]["translate"]
    arcos = []
    for arco in topo["arcs"]:
        x = y = 0
        pontos = []
        for dx, dy in arco:
            x, y = x + dx, y + dy
            pontos.append((x * sx + tx, y * sy + ty))
        arcos.append(pontos)
    return arcos


def projetar(arcos: list[list[Ponto]]) -> tuple[list[list[Ponto]], int]:
    """Longitude e latitude -> coordenadas do desenho, com o norte em cima. Devolve a altura."""
    lons = [p[0] for a in arcos for p in a]
    lats = [p[1] for a in arcos for p in a]
    cos = math.cos(math.radians(LATITUDE_MEDIA))
    k = LARGURA / ((max(lons) - min(lons)) * cos)
    lon0, lat1 = min(lons), max(lats)
    projetados = [[((lon - lon0) * cos * k, (lat1 - lat) * k) for lon, lat in a] for a in arcos]
    return projetados, math.ceil((lat1 - min(lats)) * k)


def _distancia(p: Ponto, a: Ponto, b: Ponto) -> float:
    (x, y), (x1, y1), (x2, y2) = p, a, b
    dx, dy = x2 - x1, y2 - y1
    if dx == dy == 0:
        return math.hypot(x - x1, y - y1)
    return abs(dy * x - dx * y + x2 * y1 - y2 * x1) / math.hypot(dx, dy)


def douglas_peucker(pontos: list[Ponto], tolerancia: float) -> list[Ponto]:
    """Simplifica uma linha mantendo as pontas (iterativo, sem limite de recursão)."""
    if len(pontos) < 3:
        return list(pontos)
    manter = [False] * len(pontos)
    manter[0] = manter[-1] = True
    pilha = [(0, len(pontos) - 1)]
    while pilha:
        i, j = pilha.pop()
        maior, indice = 0.0, -1
        for k in range(i + 1, j):
            d = _distancia(pontos[k], pontos[i], pontos[j])
            if d > maior:
                maior, indice = d, k
        if indice >= 0 and maior > tolerancia:
            manter[indice] = True
            pilha.extend([(i, indice), (indice, j)])
    return [p for p, m in zip(pontos, manter, strict=True) if m]


def simplificar_arco(pontos: list[Ponto], tolerancia: float) -> list[Ponto]:
    """Um arco fechado (uma ilha inteira) é dividido no ponto mais distante do início, para
    o Douglas-Peucker não o reduzir a um segmento."""
    if len(pontos) > 3 and pontos[0] == pontos[-1]:
        meio = max(range(len(pontos)), key=lambda k: math.dist(pontos[0], pontos[k]))
        ida = douglas_peucker(pontos[: meio + 1], tolerancia)
        volta = douglas_peucker(pontos[meio:], tolerancia)
        return ida + volta[1:]
    return douglas_peucker(pontos, tolerancia)


def _arco(arcos: list[list[Ponto]], indice: int) -> list[Ponto]:
    return arcos[indice] if indice >= 0 else arcos[~indice][::-1]


def anel(arcos: list[list[Ponto]], indices: list[int]) -> list[Ponto]:
    pontos: list[Ponto] = []
    for i in indices:
        a = _arco(arcos, i)
        pontos.extend(a if not pontos else a[1:])
    return pontos


def caminho(linhas: list[list[Ponto]], fechar: bool) -> str:
    """Pontos -> caminho SVG com coordenadas inteiras relativas (o menor texto)."""
    partes = []
    for pontos in linhas:
        inteiros = []
        for x, y in pontos:
            p = (round(x), round(y))
            if not inteiros or p != inteiros[-1]:
                inteiros.append(p)
        if fechar and len(inteiros) > 1 and inteiros[0] == inteiros[-1]:
            inteiros.pop()
        if len(inteiros) < (3 if fechar else 2):
            continue
        (x0, y0), resto = inteiros[0], inteiros[1:]
        texto = f"M{x0} {y0}l"
        anterior = (x0, y0)
        deltas = []
        for x, y in resto:
            deltas.append(f"{x - anterior[0]} {y - anterior[1]}")
            anterior = (x, y)
        partes.append(texto + " ".join(deltas).replace(" -", "-") + ("z" if fechar else ""))
    return "".join(partes)


def montar(topo: dict, tolerancia: float = TOLERANCIA) -> dict:
    objeto = next(iter(topo["objects"].values()))
    arcos, altura = projetar(decodificar_arcos(topo))
    arcos = [simplificar_arco(a, tolerancia) for a in arcos]

    regioes: dict[str, str] = {}
    ufs_do_arco: dict[int, set[str]] = {}
    for geometria in objeto["geometries"]:
        codigo = str(geometria["properties"]["codarea"])
        poligonos = (
            geometria["arcs"] if geometria["type"] == "MultiPolygon" else [geometria["arcs"]]
        )
        aneis = []
        for poligono in poligonos:
            for indices in poligono:
                aneis.append(anel(arcos, indices))
                for i in indices:
                    ufs_do_arco.setdefault(i if i >= 0 else ~i, set()).add(codigo[:2])
        regioes[codigo] = caminho(aneis, fechar=True)

    # Divisas: arcos entre regiões de UFs diferentes; o contorno do país (arco de uma
    # região só) fica com o traço de cada região.
    divisas = [arcos[i] for i, ufs in sorted(ufs_do_arco.items()) if len(ufs) > 1]
    return {
        "fonte": FONTE,
        "largura": LARGURA,
        "altura": altura,
        "regioes": dict(sorted(regioes.items())),
        "ufs": caminho(divisas, fechar=False),
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--entrada", type=Path, help="TopoJSON já baixado (senão, baixa da API)")
    p.add_argument("--saida", type=Path, default=SAIDA)
    p.add_argument("--tolerancia", type=float, default=TOLERANCIA)
    args = p.parse_args()
    if args.entrada:
        topo = json.loads(args.entrada.read_text(encoding="utf-8"))
    else:
        with urllib.request.urlopen(URL, timeout=60) as r:  # noqa: S310 (URL fixa do IBGE)
            topo = json.load(r)
    mapa = montar(topo, args.tolerancia)
    texto = json.dumps(mapa, ensure_ascii=False, separators=(",", ":"))
    args.saida.write_text(texto, encoding="utf-8")
    print(f"{len(mapa['regioes'])} regiões, {len(texto.encode()) / 1024:.0f} KB -> {args.saida}")


if __name__ == "__main__":
    main()
