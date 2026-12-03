"""Vocabulário, regras de bico e de silhueta, lidos de `config/compartilhado/`.

Os arquivos são cópias dos do builder (`scripts/sincronizar_builder.py`), e os leitores são a
réplica dos dele (`avesrag_assistant.comum`), que validam o conteúdo ao carregar.
"""

from pathlib import Path

from avesrag_assistant.comum.regras_silhueta import RegrasSilhueta, carregar_regras_silhueta
from avesrag_assistant.comum.vocabulario import (
    RegrasBico,
    Vocabulario,
    carregar_regras_bico,
    carregar_vocabulario,
)
from avesrag_assistant.settings import get_settings


def carregar(config_dir: Path | None = None) -> tuple[Vocabulario, RegrasBico]:
    """Lê o `vocabulario.yaml` e o `regras_bico.yaml` de `config/compartilhado/`."""
    pasta = config_dir or get_settings().compartilhado_dir
    vocabulario = carregar_vocabulario(pasta / "vocabulario.yaml")
    regras_bico = carregar_regras_bico(pasta / "regras_bico.yaml", vocabulario)
    return vocabulario, regras_bico


def carregar_silhueta(config_dir: Path | None = None) -> RegrasSilhueta:
    """Lê o `regras_silhueta.yaml` de `config/compartilhado/` (o retrato, plano_retrato.md)."""
    pasta = config_dir or get_settings().compartilhado_dir
    return carregar_regras_silhueta(pasta / "regras_silhueta.yaml")
