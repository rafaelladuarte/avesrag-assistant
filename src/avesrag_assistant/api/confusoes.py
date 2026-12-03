"""O "Pode ser confundido com" da ficha (A5.1, planos/plano_telas.md §3.4).

A API só lê `config/confusoes_geradas.yaml`, uma vez por processo: as vizinhas e as frases são
geradas fora dela pelo comando `confusoes` (sem custo nem latência no servidor). A página recebe só
`species_id`, `nome` e `diferenca` de cada vizinha.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from avesrag_assistant.api.config import ConfigInvalida


class _Vizinha(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)  # `origem` e `nota` ficam no arquivo

    species_id: str = Field(min_length=1)
    nome: str = Field(min_length=1)
    diferenca: str = Field(min_length=1)


class _Arquivo(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    especies: dict[str, list[_Vizinha]]


def carregar_confusoes(path: Path) -> dict[str, list[dict[str, str]]]:
    """species_id → [{species_id, nome, diferenca}], na ordem do arquivo."""
    try:
        bruto = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        arquivo = _Arquivo.model_validate(bruto)
    except FileNotFoundError as e:
        raise ConfigInvalida(
            f"{path} não encontrado (gere com `avesrag-assistant confusoes`)"
        ) from e
    except (yaml.YAMLError, ValidationError) as e:
        raise ConfigInvalida(f"{path}: {e}") from e
    return {
        sid: [v.model_dump() for v in vizinhas]
        for sid, vizinhas in arquivo.especies.items()
        if vizinhas
    }
