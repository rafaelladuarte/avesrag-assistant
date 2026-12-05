"""O lugar e o dia em que a pessoa viu a ave, como ficam na sessão (plano_ciclo4.md §3.1, L3).

Só o município e o dia: a coordenada que a página mandou é descartada no servidor, assim que o
município é achado, e nunca entra aqui.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# o Brasil não tem horário de verão desde 2019: o dia de Brasília é o UTC-3 (sem depender do
# tzdata do sistema, que a imagem do container não traz)
FUSO_BRASILIA = dt.timezone(dt.timedelta(hours=-3))
DIAS_PARA_TRAS = 30  # o limite das observações recentes do eBird (plano_ciclo4.md §3.1)


def hoje_no_brasil(agora: dt.datetime | None = None) -> dt.date:
    return (agora or dt.datetime.now(dt.UTC)).astimezone(FUSO_BRASILIA).date()


class Lugar(BaseModel):
    model_config = ConfigDict(extra="forbid")

    geocodigo: str = Field(pattern=r"^\d{7}$")
    nome: str
    uf: str = Field(pattern=r"^[A-Z]{2}$")
    origem: Literal["navegador", "digitado"]
    # o dia em que viu (padrão: hoje no fuso de Brasília), em texto AAAA-MM-DD, como o
    # `data_observacao`: o MongoDB não grava `datetime.date`
    data: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
