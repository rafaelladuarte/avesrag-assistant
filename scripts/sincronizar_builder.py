"""Copia do builder os arquivos de configuração que o assistant lê (`config/compartilhado/`).

O vocabulário, as regras de bico, de silhueta e de mídia e as faixas do mapa de ocorrência são
do builder: ele monta as fichas com eles, e o assistant precisa dos mesmos valores para ler as
fichas. O assistant roda sem o builder (num container), então leva uma cópia. Rode este script
depois de mudar um desses arquivos no builder; o teste `tests/test_replica_builder.py` falha
enquanto as cópias estiverem diferentes (e é pulado sem o builder ao lado). Uso:

    poetry run python scripts/sincronizar_builder.py [--conferir] [--builder ../avesrag-dataset-builder]
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
BUILDER = RAIZ.parent / "avesrag-dataset-builder"
DESTINO = RAIZ / "config" / "compartilhado"

ARQUIVOS = (
    "vocabulario.yaml",
    "regras_bico.yaml",
    "regras_silhueta.yaml",
    "regras_midia.yaml",
    "ocorrencia.yaml",
)


def diferentes(builder: Path = BUILDER, destino: Path = DESTINO) -> list[str]:
    """Os arquivos cuja cópia não é igual à do builder (ou não existe)."""
    saida = []
    for nome in ARQUIVOS:
        copia = destino / nome
        if not copia.exists() or copia.read_bytes() != (builder / "config" / nome).read_bytes():
            saida.append(nome)
    return saida


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--builder", type=Path, default=BUILDER)
    parser.add_argument("--conferir", action="store_true", help="só confere, sem copiar")
    args = parser.parse_args()
    if not (args.builder / "config").is_dir():
        print(f"Não achei o config/ do builder em {args.builder}.", file=sys.stderr)
        return 2
    mudaram = diferentes(args.builder)
    if args.conferir:
        for nome in mudaram:
            print(f"diferente: {nome}")
        return 1 if mudaram else 0
    DESTINO.mkdir(parents=True, exist_ok=True)
    for nome in mudaram:
        shutil.copyfile(args.builder / "config" / nome, DESTINO / nome)
        print(f"copiado: {nome}")
    if not mudaram:
        print("Tudo igual ao builder.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
