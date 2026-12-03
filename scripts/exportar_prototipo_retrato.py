"""Dados do protótipo do retrato (plano_retrato.md §3.3, fase B), sem backend.

Grava `../prototipos/retrato/dados.js` (na raiz do workspace) com `window.DADOS`: o vocabulário
que a tela mostra (partes, cores, marcas, cauda, bico, silhuetas, forma), os pesos do ranking
escolhido na fase A e, de cada uma das fichas da collection do ranking, só o que pontua: os
atributos visuais (os valores do bico já resolvidos pelo `aceitos_do_bico`), o nome popular e
a foto com o crédito. Nada do texto do WikiAves (A11). É um arquivo `.js`, e não `.json`, para a
página abrir direto do disco (`file://`), sem servidor.

    poetry run python scripts/exportar_prototipo_retrato.py [--ranking <yaml>]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from avesrag_builder.core.models import Atributos

from avesrag_assistant import vocabulario
from avesrag_assistant.api.especies import fotos
from avesrag_assistant.busca.modelos import DIMENSOES_BICO
from avesrag_assistant.busca.pontuacao import aceitos_do_bico, carregar_ranking
from avesrag_assistant.db import get_db
from avesrag_assistant.settings import ROOT_DIR

RANKING = ROOT_DIR / "config" / "experimentos" / "ranking_retrato_s0.4_f0_v2.yaml"
SAIDA = ROOT_DIR.parent / "prototipos" / "retrato" / "dados.js"
PARTES = {
    "cabeca": "Cabeça",
    "olho": "Olho",
    "garganta": "Garganta",
    "peito": "Peito",
    "barriga": "Barriga",
    "dorso": "Costas",
    "asas": "Asas",
    "cauda": "Cauda",
    "bico": "Bico",
    "pernas": "Pernas",
}
ROTULOS = {
    "pequeno": "cabe na mão",
    "medio": "do tamanho de um braço",
    "grande": "do tamanho das pernas",
    "curto": "curto",
    "medio_bico": "médio",
    "longo": "longo",
    "muito_longo": "muito longo",
    "fino": "fino",
    "intermediario": "médio",
    "grosso": "grosso",
    "muito_grosso": "muito grosso",
    "reto": "reto",
    "levemente_curvo": "pouco curvo",
    "curvo": "curvo",
    "gancho": "em gancho",
    "curta": "curta",
    "media": "média",
    "longa": "longa",
    "bifurcada": "bifurcada",
    "em_leque": "em leque",
}


def _ficha(doc: dict, regras) -> dict:
    a = Atributos.model_validate(doc.get("atributos") or {})
    saida = {
        "id": doc["species_id"],
        "nome": ((doc.get("nomes") or {}).get("pt") or [doc["nome_cientifico"]])[0],
        "cientifico": doc["nome_cientifico"],
        "silhueta": a.silhueta or [],
        "tamanho": a.tamanho or [],
        "cores": a.cores or [],
        "partes": {},
        "marcas": a.marcas or [],
        "cauda": a.cauda or [],
        "forma_cauda": (a.forma.cauda if a.forma else None) or [],
        "bico": {},
    }
    for item in a.cores_por_parte or []:
        saida["partes"].setdefault(item.parte, []).append(item.cor)
    for dim in DIMENSOES_BICO:
        aceitos = aceitos_do_bico(a, regras, dim)
        if aceitos:
            saida["bico"][dim] = aceitos
    return saida


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ranking", type=Path, default=RANKING)
    p.add_argument("--saida", type=Path, default=SAIDA)
    args = p.parse_args()

    voc, regras = vocabulario.carregar()
    silhueta = vocabulario.carregar_silhueta()
    ranking = carregar_ranking(args.ranking)
    db = get_db()
    docs = list(
        db[ranking.fichas].find(
            {}, {"_id": 0, "species_id": 1, "nome_cientifico": 1, "nomes.pt": 1, "atributos": 1}
        )
    )
    fichas = [_ficha(d, regras) for d in docs]
    imagens = fotos(db, [f["id"] for f in fichas])
    for f in fichas:
        f["foto"] = imagens.get(f["id"])

    dims = regras.arquivo.dimensoes
    dados = {
        "fonte": f"{ranking.fichas}, ranking {ranking.versao}",
        "pesos": dict(ranking.pesos),
        "penalidade": ranking.penalidade_conflito,
        "partes": [{"id": x, "rotulo": PARTES[x]} for x in voc.partes()],
        "cores": voc.valores("cores"),
        "tamanhos": [{"id": v, "rotulo": ROTULOS[v]} for v in voc.valores("tamanho")],
        "marcas": [
            {
                "id": v,
                "grupo": voc.arquivo.atributos["marcas"].valores[v].grupo,
                "descricao": voc.arquivo.atributos["marcas"].valores[v].descricao,
            }
            for v in voc.valores("marcas")
        ],  # fmt: skip
        "caudas": [{"id": v, "rotulo": ROTULOS[v]} for v in voc.valores("cauda")],
        "forma_cauda": [
            {"id": v, "rotulo": ROTULOS[v]} for v in silhueta.arquivo.medidas.cauda.valores
        ],
        "bico": {
            d: [{"id": v, "rotulo": ROTULOS.get(f"{v}_bico", ROTULOS[v])} for v in dims[d]]
            for d in DIMENSOES_BICO
        },
        "silhuetas": [
            {
                "id": v,
                "rotulo": silhueta.rotulo(v),
                "descricao": silhueta.arquivo.valores[v].descricao,
            }
            for v in silhueta.valores()
        ],  # fmt: skip
        "fichas": sorted(fichas, key=lambda f: f["nome"]),
    }
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    texto = json.dumps(dados, ensure_ascii=False, separators=(",", ":"))
    args.saida.write_text(f"window.DADOS = {texto};\n", encoding="utf-8")
    print(f"{len(fichas)} fichas ({dados['fonte']}) → {args.saida} ({len(texto) // 1024} KB)")


if __name__ == "__main__":
    main()
