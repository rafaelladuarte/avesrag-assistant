"""Coleta das fontes de frequência do B16 (plano_frequencia.md §3 e etapa 1; plano_ciclo2.md, etapa 0.3).

Para as espécies com documento de busca (433), grava `avaliacao/frequencia_fontes.tsv` com as
contagens por fonte e a data da coleta, e imprime a cobertura e a correlação de Spearman:

- `wikiaves_fotos`: o número de fotos no WikiAves (`raw_wikiaves`, já no banco; vem como texto);
- `inat_br` e `inat_udi`: observações "research grade" do iNaturalist no Brasil (place 6878) e em
  Uberlândia (place 22472), por `observations/species_counts`;
- `gbif_br`: registros de ocorrência de aves no Brasil, todos os conjuntos do GBIF;
- `ebird_br` e `ebird_udi`: registros do eBird Observation Dataset no GBIF, no Brasil e na caixa
  de Uberlândia (a caixa do place 22472 do iNaturalist, maior que o município).

O casamento com o GBIF é pelo nome científico (`species/match`, só nível espécie). Quando o
eBird dá zero na caixa, tenta-se o nome da taxonomia do eBird (`raw_ebird`) como
`verbatimScientificName`; se ainda der zero, a espécie fica **`sem_dado`** (célula vazia), nunca
zero (lacuna L1). No iNaturalist, zero é zero: a espécie não tem observação no lugar.

As respostas HTTP ficam em `reports/frequencia/http_cache.json` (fora do git): rodar de novo não
chama as APIs. User-Agent genérico, sem dado pessoal; ~0,15 s entre chamadas ao GBIF e 1 s ao
iNaturalist.

    poetry run python scripts/frequencia_fontes.py
"""

from __future__ import annotations

import csv
import json
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from avesrag_builder.db.collections import SPECIES, SPECIES_RETRIEVAL_DOCS

from avesrag_assistant.db import get_db
from avesrag_assistant.settings import get_settings

USER_AGENT = "avesrag-pesquisa/0.1 (projeto academico, uso nao comercial)"
GBIF = "https://api.gbif.org/v1"
INAT = "https://api.inaturalist.org/v1"
EBIRD_DATASET = "4fa7b334-ce0d-4e88-aaae-2e0c138d049e"
AVES_GBIF = 212
AVES_INAT = 3
PLACE_BRASIL = 6878
PLACE_UDI = 22472
FONTES = ("wikiaves_fotos", "inat_br", "inat_udi", "gbif_br", "ebird_br", "ebird_udi")


class Http:
    def __init__(self, arquivo: Path):
        self.arquivo = arquivo
        self.dados = json.loads(arquivo.read_text(encoding="utf-8")) if arquivo.exists() else {}
        self.chamadas = 0

    def json(self, url: str, pausa: float) -> dict:
        if url in self.dados:
            return self.dados[url]
        pedido = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        for tentativa in range(3):
            try:
                with urllib.request.urlopen(pedido, timeout=60) as r:
                    dados = json.loads(r.read().decode("utf-8"))
                break
            except OSError:
                if tentativa == 2:
                    raise
                time.sleep(5 * (tentativa + 1))
        self.chamadas += 1
        self.dados[url] = dados
        if self.chamadas % 20 == 0:
            self.gravar()
        time.sleep(pausa)
        return dados

    def gravar(self) -> None:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.arquivo.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.dados), encoding="utf-8")
        tmp.replace(self.arquivo)


def url(base: str, caminho: str, **params) -> str:
    return f"{base}/{caminho}?{urllib.parse.urlencode(params, doseq=True)}"


def facetas_gbif(http: Http, **filtros) -> dict[int, int]:
    """speciesKey → registros, paginando as facetas."""
    contagens: dict[int, int] = {}
    offset, passo = 0, 1000
    while True:
        dados = http.json(
            url(
                GBIF,
                "occurrence/search",
                taxonKey=AVES_GBIF,
                limit=0,
                facet="speciesKey",
                facetLimit=passo,
                facetOffset=offset,
                **filtros,
            ),
            0.15,
        )
        valores = (dados.get("facets") or [{}])[0].get("counts") or []
        for v in valores:
            contagens[int(v["name"])] = int(v["count"])
        if len(valores) < passo:
            return contagens
        offset += passo


def contagem_gbif(http: Http, **filtros) -> int:
    dados = http.json(url(GBIF, "occurrence/search", limit=0, **filtros), 0.15)
    return int(dados.get("count") or 0)


def species_counts_inat(http: Http, place: int) -> dict[str, int]:
    """nome científico → observações research grade."""
    contagens: dict[str, int] = {}
    pagina = 1
    while True:
        dados = http.json(
            url(
                INAT,
                "observations/species_counts",
                place_id=place,
                taxon_id=AVES_INAT,
                quality_grade="research",
                per_page=500,
                page=pagina,
            ),
            1.0,
        )
        for r in dados.get("results") or []:
            contagens[r["taxon"]["name"]] = int(r["count"])
        if pagina * 500 >= int(dados.get("total_results") or 0):
            return contagens
        pagina += 1


def caixa_udi(http: Http) -> str:
    """O retângulo do place 22472 do iNaturalist em WKT (anti-horário, como o GBIF pede)."""
    dados = http.json(url(INAT, f"places/{PLACE_UDI}"), 1.0)
    coords = dados["results"][0]["bounding_box_geojson"]["coordinates"][0]
    xs, ys = [c[0] for c in coords], [c[1] for c in coords]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    return f"POLYGON(({x0} {y0},{x1} {y0},{x1} {y1},{x0} {y1},{x0} {y0}))"


def chave_gbif(http: Http, nome: str) -> int | None:
    dados = http.json(url(GBIF, "species/match", name=nome, kingdom="Animalia"), 0.15)
    if dados.get("matchType") == "NONE" or dados.get("rank") != "SPECIES":
        return None
    return dados.get("speciesKey") or dados.get("usageKey")


def postos(valores: list[float]) -> list[float]:
    ordem = sorted(range(len(valores)), key=lambda i: valores[i])
    r = [0.0] * len(valores)
    i = 0
    while i < len(ordem):
        j = i
        while j + 1 < len(ordem) and valores[ordem[j + 1]] == valores[ordem[i]]:
            j += 1
        for k in range(i, j + 1):
            r[ordem[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def spearman(a: list[float], b: list[float]) -> float:
    ra, rb = postos(a), postos(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb, strict=True))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else float("nan")


def main() -> None:
    settings = get_settings()
    db = get_db()
    http = Http(settings.REPORTS_DIR / "frequencia" / "http_cache.json")
    ids = sorted(db[SPECIES_RETRIEVAL_DOCS].distinct("species_id", {}))
    especies = {
        d["species_id"]: d["nome_cientifico"]
        for d in db[SPECIES].find(
            {"species_id": {"$in": ids}}, {"_id": 0, "species_id": 1, "nome_cientifico": 1}
        )
    }
    registro = {
        d["species_id"]: d.get("chaves") or {}
        for d in db["species_registry"].find(
            {"species_id": {"$in": ids}}, {"_id": 0, "species_id": 1, "chaves": 1}
        )
    }
    fotos = {}
    nome_ebird = {}
    for sid in ids:
        chaves = registro.get(sid, {})
        if (w := chaves.get("wikiaves")) and (doc := db["raw_wikiaves"].find_one({"_id": w})):
            texto = str(((doc.get("dados") or {}).get("lista") or {}).get("fotos") or "")
            digitos = "".join(ch for ch in texto if ch.isdigit())
            fotos[sid] = int(digitos) if digitos else None
        if (e := chaves.get("ebird")) and (doc := db["raw_ebird"].find_one({"_id": f"taxon:{e}"})):
            nome_ebird[sid] = doc["dados"]["sciName"]

    caixa = caixa_udi(http)
    print(f"caixa de Uberlândia: {caixa}")
    gbif_br = facetas_gbif(http, country="BR")
    ebird_br = facetas_gbif(http, country="BR", datasetKey=EBIRD_DATASET)
    ebird_udi = facetas_gbif(http, geometry=caixa, datasetKey=EBIRD_DATASET)
    inat_br = species_counts_inat(http, PLACE_BRASIL)
    inat_udi = species_counts_inat(http, PLACE_UDI)

    hoje = date.today().isoformat()
    linhas, notas = [], []
    for sid in ids:
        nome = especies[sid]
        chave = chave_gbif(http, nome)
        alternativo = nome_ebird.get(sid)
        if chave is None and alternativo and alternativo != nome:
            chave = chave_gbif(http, alternativo)
        udi = ebird_udi.get(chave, 0) if chave else 0
        via = ""
        if udi == 0 and alternativo:
            udi = contagem_gbif(
                http, datasetKey=EBIRD_DATASET, geometry=caixa, verbatimScientificName=alternativo
            )
            via = "verbatim" if udi else ""
        br_ebird = ebird_br.get(chave, 0) if chave else 0
        if br_ebird == 0 and alternativo:
            br_ebird = contagem_gbif(
                http, datasetKey=EBIRD_DATASET, country="BR", verbatimScientificName=alternativo
            )
        nomes_inat = (nome, alternativo) if alternativo else (nome,)
        linha = {
            "species_id": sid,
            "nome_cientifico": nome,
            "nome_ebird": alternativo or "",
            "gbif_key": chave or "",
            "wikiaves_fotos": fotos.get(sid, ""),
            "inat_br": max((inat_br.get(n, 0) for n in nomes_inat), default=0),
            "inat_udi": max((inat_udi.get(n, 0) for n in nomes_inat), default=0),
            "gbif_br": gbif_br.get(chave, "") if chave else "",
            "ebird_br": br_ebird or "",
            "ebird_udi": udi or "",  # zero vira sem_dado (L1)
            "ebird_udi_via": via,
            "coletado_em": hoje,
        }
        if not udi:
            notas.append(f"{sid} ({nome}{', eBird: ' + alternativo if alternativo else ''})")
        linhas.append(linha)
    http.gravar()

    destino = settings.AVALIACAO_DIR / "frequencia_fontes.tsv"
    with destino.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(linhas[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(linhas)

    print(f"{len(linhas)} espécies · {http.chamadas} chamada(s) HTTP novas · {destino}")
    for f in FONTES:
        com = [x for x in linhas if x[f] not in ("", 0)]
        valores = sorted(int(x[f]) for x in com)
        mediana = valores[len(valores) // 2] if valores else 0
        print(f"  {f:15} > 0 em {len(com)}/{len(linhas)} · mediana {mediana} · máx "
              f"{valores[-1] if valores else 0}")  # fmt: skip
    print("Spearman (só as espécies com valor nas duas):")
    for i, a in enumerate(FONTES):
        for b in FONTES[i + 1 :]:
            pares = [
                (float(x[a]), float(x[b]))
                for x in linhas
                if x[a] not in ("",) and x[b] not in ("",)
            ]
            if len(pares) > 2:
                rho = spearman([p[0] for p in pares], [p[1] for p in pares])
                print(f"  {a:15} × {b:15} ρ {rho:.2f} ({len(pares)})")
    print(f"eBird na caixa sem dado ({len(notas)}): " + "; ".join(notas))


if __name__ == "__main__":
    main()
