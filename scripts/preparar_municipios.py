"""Municípios do Brasil para a localização (planos/plano_ciclo4.md §3.2, A3.1):
a malha e os nomes do IBGE -> `config/regiao/municipios.json.gz`.

A página manda a posição arredondada ou a cidade digitada, e o servidor acha o município por
ponto-em-polígono ou pelo nome, sem serviço externo (`regiao/municipios.py`). O arquivo fica só no
servidor: não é servido à página. A malha vem da API de malhas do IBGE (v3, qualidade
intermediária, TopoJSON, guardado como veio: os arcos são decodificados ao carregar) e os nomes e as
UFs, da API de localidades. Só a biblioteca padrão.

    poetry run python scripts/preparar_municipios.py
    poetry run python scripts/preparar_municipios.py --malha m.json --nomes n.json   # já baixados

Saída: {fonte, gerado_em, municipios: [[geocódigo, nome, UF, região imediata, nome dela], ...],
malha: TopoJSON}. A região imediata (05/12) é a do filtro "Onde" do "Explorar aves": a cidade conta
pelas listas do eBird da região dela, como no mapa da ficha.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import urllib.request
from pathlib import Path

URL_MALHA = (
    "https://servicodados.ibge.gov.br/api/v3/malhas/paises/BR"
    "?formato=application/json&qualidade=intermediaria&intrarregiao=municipio"
)
URL_NOMES = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios?view=nivelado"
SAIDA = Path(__file__).resolve().parents[1] / "config" / "regiao" / "municipios.json.gz"
FONTE = (
    "IBGE: malha municipal (API de malhas v3, qualidade intermediária) e nomes dos municípios "
    "(API de localidades v1)"
)


def baixar(url: str) -> object:
    with urllib.request.urlopen(url, timeout=120) as r:  # noqa: S310 (URL fixa do IBGE)
        return json.loads(r.read().decode("utf-8"))


def montar(malha: dict, nomes: list[dict]) -> dict:
    municipios = sorted(
        [
            str(m["municipio-id"]),
            m["municipio-nome"],
            m["UF-sigla"],
            str(m["regiao-imediata-id"]),
            m["regiao-imediata-nome"],
        ]
        for m in nomes
    )
    geometrias = next(iter(malha["objects"].values()))["geometries"]
    com_malha = {g["properties"]["codarea"] for g in geometrias}
    sem_malha = [m for m in municipios if m[0] not in com_malha]
    if len(sem_malha) > 5:  # a malha e a lista do IBGE divergem em 1 ou 2 (lagoas, criações novas)
        raise SystemExit(f"{len(sem_malha)} municípios sem malha: confira as duas fontes")
    return {
        "fonte": FONTE,
        "gerado_em": dt.date.today().isoformat(),
        "municipios": municipios,
        "malha": malha,
    }


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--malha", type=Path, help="TopoJSON da malha já baixado")
    args.add_argument("--nomes", type=Path, help="JSON da API de localidades já baixado")
    opcoes = args.parse_args()
    malha = json.loads(opcoes.malha.read_text("utf-8")) if opcoes.malha else baixar(URL_MALHA)
    nomes = json.loads(opcoes.nomes.read_text("utf-8")) if opcoes.nomes else baixar(URL_NOMES)
    dados = montar(malha, nomes)  # type: ignore[arg-type]
    SAIDA.parent.mkdir(parents=True, exist_ok=True)
    bruto = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    SAIDA.write_bytes(gzip.compress(bruto, mtime=0))
    print(f"{len(dados['municipios'])} municípios -> {SAIDA} ({SAIDA.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
