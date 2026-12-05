"""Fila de revisão das fichas novas do Triângulo Mineiro (K4, plano_ciclo3b.md, etapa 4).

As novas são as espécies da `species` que não estão na foto das 433 tirada antes da etapa 3
(`species_antes_wikipedia.json`, do `diff_fichas.py` do builder): as do Triângulo e as dos
sinônimos (B1). Uma linha por espécie, com os atributos que a busca usa, a origem de cada um
(WikiAves, Wikipedia, regra), a foto e os sinais de coerência do `revisar-fichas`
(`avaliacao/revisao.py::coerencia`, a mesma régua das antigas). A prioridade é a do sinal
mais forte; ficha que não está apta vai para o topo, com o que falta. Só lê o banco.

    poetry run python scripts/fila_novas.py [--foto <json>] [--saida <tsv>]
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from avesrag_builder.core.regras_fusao import carregar_regras_fusao

from avesrag_assistant import vocabulario
from avesrag_assistant.avaliacao import revisao
from avesrag_assistant.comum.colecoes import SPECIES
from avesrag_assistant.db import get_db
from avesrag_assistant.settings import get_settings

RAIZ = Path(__file__).resolve().parents[1]
FOTO = (
    RAIZ.parent / "avesrag-dataset-builder" / "reports" / "ciclo3b" / "species_antes_wikipedia.json"
)
SAIDA = RAIZ / "reports" / "ciclo3b" / "etapa4" / "fila_novas.tsv"

# Atributos mostrados na fila, na ordem; a origem sai do `_prov` de cada um.
CAMPOS = (
    "tamanho",
    "comprimento_cm",
    "cores",
    "cores_por_parte",
    "femea",
    "marcas",
    "cauda",
    "bico_tipo",
    "silhueta",
    "ambiente",
    "onde_estava",
    "grupo",
)
SEM_SINAL = "sem_sinal"


def _valor(v: Any) -> str:
    if v is None or v == [] or v == {}:
        return ""
    if isinstance(v, list) and v and isinstance(v[0], dict) and "parte" in v[0]:
        return ", ".join(f"{x['parte']}:{x['cor']}" for x in v)
    if isinstance(v, dict):
        return "; ".join(f"{k}: {_valor(x)}" for k, x in v.items())
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    return str(v)


def _origem(prov: dict[str, Any], caminho: str) -> str:
    p = prov.get(caminho) or {}
    return "/".join(x for x in (p.get("fonte"), p.get("metodo")) if x)


def montar(db: Any, foto: Path) -> list[dict[str, str]]:
    settings = get_settings()
    voc, _ = vocabulario.carregar()
    regras = carregar_regras_fusao(settings.builder_config_dir / "regras_fusao.yaml", voc)
    antes = set(json.loads(foto.read_text(encoding="utf-8")))
    fichas = {k: f for k, f in revisao.reunir_fichas(db, regras).items() if k not in antes}
    docs = {
        d["species_id"]: d
        for d in db[SPECIES].find(
            {"species_id": {"$in": list(fichas)}}, {"species_id": 1, "_prov": 1}
        )
    }
    sinais: dict[str, list[revisao.Linha]] = defaultdict(list)
    for linha in revisao.coerencia(fichas.values(), regras):
        sinais[linha.species_id].append(linha)

    linhas = []
    for sid, f in fichas.items():
        prov = docs[sid].get("_prov") or {}
        proprios = sinais[sid]
        if f.status != "apta":
            prioridade = revisao.ALTA
        elif proprios:
            prioridade = min((x.prioridade for x in proprios), key=revisao.ORDEM_PRIORIDADE.get)
        else:
            prioridade = revisao.BAIXA
        motivo = [f"não apta: falta {', '.join(f.faltas)}"] if f.status != "apta" else []
        motivo += [
            f"{x.tipo} ({x.campo.removeprefix('atributos.')}): {x.detalhe}" for x in proprios
        ]
        linha = {
            "prioridade": prioridade,
            "species_id": sid,
            "nome": f.nome,
            "nome_cientifico": f.nome_cientifico,
            "familia": f.familia,
            "status_ficha": f.status,
            "sinais": ", ".join(x.tipo for x in proprios) or SEM_SINAL,
            "motivo": " | ".join(motivo),
            "sugestao": " | ".join(x.sugestao for x in proprios if x.sugestao),
            "foto": _origem(prov, "midia.foto"),
        }
        for campo in CAMPOS:
            linha[campo] = _valor(f.atributos.get(campo))
            linha[f"{campo}_origem"] = _origem(prov, f"atributos.{campo}")
        linha["revisado"] = ""
        linha["observacao"] = ""
        linhas.append(linha)
    linhas.sort(
        key=lambda x: (
            revisao.ORDEM_PRIORIDADE[x["prioridade"]],
            -len([s for s in x["sinais"].split(", ") if s != SEM_SINAL]),
            x["familia"],
            x["nome"].casefold(),
        )
    )
    return linhas


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--foto", type=Path, default=FOTO, help="foto das fichas antes da etapa 3")
    ap.add_argument("--saida", type=Path, default=SAIDA)
    args = ap.parse_args()
    linhas = montar(get_db(), args.foto)
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    with args.saida.open("w", encoding="utf-8", newline="") as arq:
        w = csv.DictWriter(arq, fieldnames=list(linhas[0]), delimiter="\t")
        w.writeheader()
        w.writerows(linhas)
    print(f"{len(linhas)} fichas novas -> {args.saida}")
    print("  prioridade:", dict(Counter(x["prioridade"] for x in linhas)))
    print("  status:", dict(Counter(x["status_ficha"] for x in linhas)))
    print("  foto:", dict(Counter(x["foto"] for x in linhas)))
    sinais = Counter(s for x in linhas for s in x["sinais"].split(", ") if s != SEM_SINAL)
    print("  sinais:", dict(sinais.most_common()))
    print("  fêmea separada:", sum(1 for x in linhas if x["femea"]))
    wiki = Counter(c for x in linhas for c in CAMPOS if "wikipedia" in x[f"{c}_origem"])
    print("  campos com a Wikipedia:", dict(wiki.most_common()))


if __name__ == "__main__":
    main()
