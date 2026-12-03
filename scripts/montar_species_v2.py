"""Monta a `species_v2`: a `species` com as cores por parte completadas pelo b04 (B22, 03/12).

Regra (decisão da usuária, 03/12): **só completar**. Cada ficha é copiada como está; da frase
do b04 (pares parte-cor extraídos pelo `c01`, em `reports/b04_cores/especies.tsv`, saída do
`comparar_b04_cores.py`) entram só as partes que a ficha não tem. Nas partes que a ficha já
tem vale a ficha, e as divergências vão para `reports/b04_cores/divergencias.tsv`. As cores
novas entram também em `atributos.cores`, como no `fuse` (toda cor de `cores_por_parte` está
em `cores`). As fichas com `cores_por_parte` da curadoria (`_prov` `manual`, 99 em 03/12)
também são completadas, só nas partes que a curadoria não tem, e as aves do teste também
(decisões de 03/12).

O documento continua válido no modelo `Species` do builder; o `_prov` dos campos completados
diz `wikiaves+b04` e o método `complemento`. A collection é refeita do zero a cada execução.

    poetry run python scripts/comparar_b04_cores.py     # antes: extrai os pares (cache do c01)
    poetry run python scripts/montar_species_v2.py [--seco]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter

from avesrag_builder.core.models import Species
from avesrag_builder.db.collections import SPECIES, SPECIES_IMAGE_DESCRIPTIONS, SPECIES_V2
from pymongo import ASCENDING

from avesrag_assistant import vocabulario
from avesrag_assistant.db import get_db
from avesrag_assistant.settings import get_settings

PROMPT_B04 = "b04_descricao_imagem"
PROMPT_C01 = "c01_extrator@1.1"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--seco", action="store_true", help="Só mostra o que faria; não grava.")
    args = p.parse_args()

    settings = get_settings()
    voc, _ = vocabulario.carregar()
    ordem_parte = {x: i for i, x in enumerate(voc.partes())}
    ordem_cor = {x: i for i, x in enumerate(voc.valores("cores"))}
    pasta = settings.REPORTS_DIR / "b04_cores"
    db = get_db()

    with open(pasta / "especies.tsv", encoding="utf-8") as fh:
        linhas = {r["species_id"]: r for r in csv.DictReader(fh, delimiter="\t")}
    frases = {d["species_id"]: d for d in db[SPECIES_IMAGE_DESCRIPTIONS].find({"status": "ok"})}
    velhas = [s for s, r in linhas.items() if frases.get(s, {}).get("descricao") != r["frase"]]
    if velhas:
        sys.exit(f"especies.tsv desatualizado em {len(velhas)} espécies (ex.: {velhas[:3]}): "
                 "rode o comparar_b04_cores.py de novo")  # fmt: skip

    docs, divergencias, cont = [], [], Counter()
    for ficha in db[SPECIES].find().sort("species_id", ASCENDING):
        sid = ficha["species_id"]
        doc = dict(ficha)
        atributos = dict(doc.get("atributos") or {})
        prov = dict(doc.get("_prov") or {})
        linha = linhas.get(sid)
        cont["fichas"] += 1
        if linha is None:
            cont["sem_b04"] += 1
            docs.append(doc)
            continue
        if (prov.get("atributos.cores_por_parte") or {}).get("fonte") == "manual":
            cont["curadoria"] += 1

        atuais = list(atributos.get("cores_por_parte") or [])
        partes_ficha: dict[str, set[str]] = {}
        for item in atuais:
            partes_ficha.setdefault(item["parte"], set()).add(item["cor"])
        b04: dict[str, list[str]] = json.loads(linha["pares_b04"])
        novos = []
        for parte, cores in b04.items():
            if parte in partes_ficha:
                if set(cores) != partes_ficha[parte]:
                    divergencias.append({
                        "species_id": sid,
                        "nome": (ficha.get("nomes") or {}).get("pt", ""),
                        "parte": parte,
                        "ficha": ",".join(sorted(partes_ficha[parte])),
                        "b04": ",".join(sorted(cores)),
                        "frase": linha["frase"],
                    })  # fmt: skip
                continue
            novos += [{"parte": parte, "cor": c} for c in cores]
        if not novos:
            cont["sem_parte_nova"] += 1
            docs.append(doc)
            continue

        cont["completadas"] += 1
        cont["pares_novos"] += len(novos)
        pares = sorted(
            atuais + novos, key=lambda x: (ordem_parte.get(x["parte"], 99), ordem_cor[x["cor"]])
        )
        atributos["cores_por_parte"] = pares
        cores = set(atributos.get("cores") or []) | {x["cor"] for x in novos}
        cores_novas = cores - set(atributos.get("cores") or [])
        cont["cores_novas"] += len(cores_novas)
        atributos["cores"] = sorted(cores, key=lambda c: ordem_cor[c])
        versao_b04 = frases[sid]["versao"]
        ref = f"{PROMPT_B04}@{versao_b04}+{PROMPT_C01}"
        anterior = prov.get("atributos.cores_por_parte") or {}
        prov["atributos.cores_por_parte"] = {
            "fonte": f"{anterior['fonte']}+b04" if anterior else "b04",
            "metodo": "complemento",
            "ref": f"{anterior.get('ref')}+{ref}" if anterior.get("ref") else ref,
        }
        if cores_novas:
            anterior = prov.get("atributos.cores") or {}
            prov["atributos.cores"] = {
                "fonte": f"{anterior['fonte']}+b04" if anterior else "b04",
                "metodo": "complemento",
                "ref": f"{anterior.get('ref')}+{ref}" if anterior.get("ref") else ref,
            }
        doc["atributos"] = atributos
        doc["_prov"] = prov
        Species.from_mongo(doc)  # continua válida no modelo do builder
        docs.append(doc)

    with open(pasta / "divergencias.tsv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(divergencias[0]), delimiter="\t")
        w.writeheader()
        w.writerows(divergencias)

    print(dict(cont))
    print(f"divergências (ficha mantida): {len(divergencias)} → {pasta / 'divergencias.tsv'}")
    if args.seco:
        return
    db.drop_collection(SPECIES_V2)
    db[SPECIES_V2].insert_many(docs)
    db[SPECIES_V2].create_index([("species_id", ASCENDING)], unique=True, name="species_id_unico")
    print(f"{SPECIES_V2}: {db[SPECIES_V2].count_documents({})} documentos")


if __name__ == "__main__":
    main()
