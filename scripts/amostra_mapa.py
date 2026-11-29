"""Folha de conferência do mapa de ocorrência (plano_mapa.md, passo 5 e aceite M7).

Desenha, numa página HTML só, o mapa de cada espécie da amostra com as faixas gravadas na
ficha (`species.ocorrencia.regioes`), os biomas e o "Mais frequente em", para a revisão de
bom senso: o bem-te-vi em quase todo o país, as amazônicas no Norte, as do Sul no Sul.
Lê o banco local (MONGODB_URI do .env do assistant) e o `web/static/mapa_regioes.json`.

    poetry run python scripts/amostra_mapa.py [--saida reports/ocorrencia/amostra_mapa.html]
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

from avesrag_builder.db.collections import SPECIES

from avesrag_assistant.db import get_db

RAIZ = Path(__file__).resolve().parents[1]
MAPA = RAIZ / "src/avesrag_assistant/web/static/mapa_regioes.json"

# As mais vistas nos casos de calibração e algumas de distribuição conhecida.
AMOSTRA = [
    ("sp_pitangus_sulphuratus", "todo o país"),
    ("sp_coragyps_atratus", "todo o país"),
    ("sp_furnarius_rufus", "Sul, Sudeste e Centro-Oeste; pouco na Amazônia"),
    ("sp_rupornis_magnirostris", "todo o país"),
    ("sp_dacnis_cayana", "Amazônia e Mata Atlântica"),
    ("sp_pyrocephalus_rubinus", "Sul e Centro-Oeste (migrante)"),
    ("sp_theristicus_caudatus", "campos do Centro-Oeste e do Sul"),
    ("sp_monasa_nigrifrons", "Amazônia e Brasil central"),
    ("sp_cyanocorax_cristatellus", "Cerrado"),
    ("sp_antilophia_galeata", "Cerrado"),
    ("sp_alipiopsitta_xanthops", "Cerrado"),
    ("sp_ara_ararauna", "Amazônia, Cerrado e Pantanal"),
    ("sp_crax_fasciolata", "Pantanal e Cerrado"),
    ("sp_paroaria_dominicana", "Caatinga"),
    ("sp_cyanocorax_cyanopogon", "Nordeste"),
    ("sp_ramphocelus_carbo", "Amazônia e Brasil central"),
    ("sp_tyrannopsis_sulphurea", "Amazônia (buritizais)"),
    ("sp_cyanocorax_chrysops", "Sul e Pantanal"),
    ("sp_turdus_amaurochalinus", "Sul e Sudeste"),
    ("sp_amazona_vinacea", "Mata Atlântica do Sul"),
]

CORES = {
    "comum": "#1f3d27",
    "frequente": "#3f7a4c",
    "ocasional": "#8db88f",
    "rara": "#d3e4cf",
    "sem_registro": "#ffffff",
    "sem_dados": "url(#hachura)",
}
ROTULOS = {
    "comum": "Comum (30% das listas ou mais)",
    "frequente": "Frequente (10 a 30%)",
    "ocasional": "Ocasional (2 a 10%)",
    "rara": "Rara (menos de 2%)",
    "sem_registro": "Sem registro",
    "sem_dados": "Dados insuficientes",
}


def svg(mapa: dict, faixas: dict[str, str]) -> str:
    caminhos = "".join(
        f'<path d="{d}" fill="{CORES[faixas.get(cod, "sem_dados")]}"/>'
        for cod, d in mapa["regioes"].items()
    )
    return (
        f'<svg viewBox="0 0 {mapa["largura"]} {mapa["altura"]}" role="img">'
        '<defs><pattern id="hachura" width="8" height="8" patternUnits="userSpaceOnUse" '
        'patternTransform="rotate(45)"><rect width="8" height="8" fill="#f3efe6"/>'
        '<line x1="0" y1="0" x2="0" y2="8" stroke="#cfc6b4" stroke-width="3"/></pattern></defs>'
        f'<g stroke="#cfc6b4" stroke-width="0.6" stroke-linejoin="round">{caminhos}</g>'
        f'<path d="{mapa["ufs"]}" fill="none" stroke="#6f675a" stroke-width="1.4"/></svg>'
    )


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--saida", type=Path, default=RAIZ / "reports/ocorrencia/amostra_mapa.html")
    args = p.parse_args()
    mapa = json.loads(MAPA.read_text(encoding="utf-8"))
    db = get_db()
    docs = {
        d["species_id"]: d
        for d in db[SPECIES].find(
            {"species_id": {"$in": [s for s, _ in AMOSTRA]}},
            {"species_id": 1, "nomes.pt": 1, "nome_cientifico": 1, "ocorrencia": 1},
        )
    }
    cartoes = []
    for sid, esperado in AMOSTRA:
        d = docs.get(sid)
        if not d or not (d.get("ocorrencia") or {}).get("regioes"):
            cartoes.append(f"<figure><figcaption>{sid}: sem ocorrência</figcaption></figure>")
            continue
        occ = d["ocorrencia"]
        faixas = {cod: r["faixa"] for cod, r in occ["regioes"].items()}
        destaque = "; ".join(
            f"{x['nome']} ({x['uf']}) {x['frequencia']:.0%}" for x in occ.get("mais_frequente", [])
        )
        nome = html.escape(d["nomes"]["pt"][0])
        cartoes.append(
            "<figure>"
            + svg(mapa, faixas)
            + f"<figcaption><b>{nome}</b> <i>{html.escape(d['nome_cientifico'])}</i><br>"
            f"Esperado: {html.escape(esperado)}<br>"
            f"Biomas: {html.escape(', '.join(occ.get('biomas') or []) or '—')}<br>"
            f"Mais frequente em: {html.escape(destaque or '—')}</figcaption></figure>"
        )
    legenda = (
        "".join(
            f'<span><svg width="14" height="14"><rect width="14" height="14" fill="{c}" '
            f'stroke="#cfc6b4"/></svg>{ROTULOS[f]}</span>'
            for f, c in CORES.items()
            if f != "sem_dados"
        )
        + '<span><svg width="14" height="14"><rect width="14" height="14" fill="#f3efe6" stroke="#cfc6b4"/><path d="M0 14L14 0" stroke="#cfc6b4" stroke-width="3"/></svg>Dados insuficientes</span>'
    )
    pagina = f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<title>Amostra do mapa de ocorrência</title><style>
body {{ font: 13px/1.4 system-ui, sans-serif; margin: 16px; background: #f6f1e7; color: #1f2a24; }}
h1 {{ font-size: 18px; margin: 0 0 6px; }}
.legenda {{ display: flex; flex-wrap: wrap; gap: 6px 16px; margin: 0 0 12px; }}
.legenda span {{ display: inline-flex; gap: 6px; align-items: center; }}
.grade {{ display: grid; grid-template-columns: repeat(5, 1fr); gap: 12px; }}
figure {{ margin: 0; background: #fff; border: 1px solid #e2dacb; border-radius: 8px; padding: 8px; }}
figure svg {{ width: 100%; height: auto; display: block; }}
figcaption {{ margin-top: 6px; }}
</style></head><body>
<h1>Amostra do mapa de ocorrência: frequência no eBird (GBIF, 2016 a 2025) por região imediata</h1>
<div class="legenda">{legenda}</div>
<div class="grade">{"".join(cartoes)}</div></body></html>"""
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    args.saida.write_text(pagina, encoding="utf-8")
    print(args.saida)


if __name__ == "__main__":
    main()
