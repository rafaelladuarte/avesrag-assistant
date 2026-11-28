"""Pausa do beta: um sinalizador que derruba o uso sem reiniciar nem refazer o deploy.

`avesrag-assistant pausa ligar` grava o sinalizador; a API o lê (com um cache curto) e, enquanto
ele existir, responde 503 a tudo que passa pelo convite e mostra uma página de aviso no lugar da
conversa. Privacidade, créditos e a saúde seguem abertos. Onde fica o sinalizador acompanha o
armazenamento: o MongoDB na hospedagem (vale para todas as instâncias) e um arquivo em `reports/`
no `servir` local. Só quem tem acesso ao banco ou à pasta consegue ligar ou desligar.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel
from pymongo.database import Database

log = logging.getLogger(__name__)

COLECAO = "beta_estado"
ID_DA_PAUSA = "pausa"


class EstadoDaPausa(BaseModel):
    motivo: str
    desde: datetime


class Pausa(Protocol):
    def estado(self) -> EstadoDaPausa | None: ...

    def ligar(self, motivo: str) -> EstadoDaPausa: ...

    def desligar(self) -> bool: ...


def _agora() -> datetime:
    return datetime.now(UTC)


class PausaArquivo:
    def __init__(self, caminho: Path | str):
        self.caminho = Path(caminho)

    def estado(self) -> EstadoDaPausa | None:
        if not self.caminho.exists():
            return None
        return EstadoDaPausa.model_validate_json(self.caminho.read_text(encoding="utf-8"))

    def ligar(self, motivo: str) -> EstadoDaPausa:
        e = EstadoDaPausa(motivo=motivo, desde=_agora())
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.caminho.with_suffix(".tmp")
        tmp.write_text(e.model_dump_json(), encoding="utf-8")
        tmp.replace(self.caminho)  # troca inteira: o servidor nunca lê um arquivo pela metade
        return e

    def desligar(self) -> bool:
        existia = self.caminho.exists()
        self.caminho.unlink(missing_ok=True)
        return existia


class PausaMongo:
    def __init__(self, db: Database):
        self.colecao = db[COLECAO]

    def estado(self) -> EstadoDaPausa | None:
        doc = self.colecao.find_one({"_id": ID_DA_PAUSA})
        if doc is None:
            return None
        desde = doc["desde"]
        return EstadoDaPausa(
            motivo=doc.get("motivo", ""),
            desde=desde if desde.tzinfo else desde.replace(tzinfo=UTC),
        )

    def ligar(self, motivo: str) -> EstadoDaPausa:
        e = EstadoDaPausa(motivo=motivo, desde=_agora())
        self.colecao.replace_one(
            {"_id": ID_DA_PAUSA},
            {"_id": ID_DA_PAUSA, "motivo": e.motivo, "desde": e.desde},
            upsert=True,
        )
        return e

    def desligar(self) -> bool:
        return self.colecao.delete_one({"_id": ID_DA_PAUSA}).deleted_count > 0


class PausaComCache:
    """Lê o sinalizador no máximo a cada `segundos`, para não pesar em toda requisição.

    Se a leitura falhar (banco fora do ar, arquivo ilegível), vale o último valor conhecido; sem
    nenhum, a API segue aberta (com o banco fora, o resto da API já não funciona). O erro vai
    para o log. `ligar` e `desligar` valem na hora, para quem os chamou."""

    def __init__(
        self,
        pausa: Pausa,
        segundos: float = 5.0,
        relogio: Callable[[], float] = time.monotonic,
    ):
        self.pausa = pausa
        self.segundos = segundos
        self.relogio = relogio
        self._trava = threading.Lock()
        self._valor: EstadoDaPausa | None = None
        self._lido_em: float | None = None

    def estado(self) -> EstadoDaPausa | None:
        with self._trava:
            agora = self.relogio()
            if self._lido_em is not None and agora - self._lido_em < self.segundos:
                return self._valor
            try:
                self._valor = self.pausa.estado()
            except Exception as e:  # noqa: BLE001 - qualquer falha de leitura vira o último valor
                log.warning("não consegui ler o sinalizador de pausa: %s: %s", type(e).__name__, e)
            self._lido_em = agora
            return self._valor

    def ligar(self, motivo: str) -> EstadoDaPausa:
        e = self.pausa.ligar(motivo)
        with self._trava:
            self._valor, self._lido_em = e, self.relogio()
        return e

    def desligar(self) -> bool:
        antes = self.pausa.desligar()
        with self._trava:
            self._valor, self._lido_em = None, self.relogio()
        return antes


def descrever(e: EstadoDaPausa | None) -> str:
    if e is None:
        return "o beta está no ar (sem pausa)"
    desde = e.desde.astimezone(UTC).strftime("%d/%m/%Y %H:%M UTC")
    return f"o beta está PAUSADO desde {desde}" + (f": {e.motivo}" if e.motivo else "")


__all__ = [
    "COLECAO",
    "EstadoDaPausa",
    "Pausa",
    "PausaArquivo",
    "PausaComCache",
    "PausaMongo",
    "descrever",
]
