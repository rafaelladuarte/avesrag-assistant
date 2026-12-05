"""A sessão do retrato (plano_retrato.md §3.4): o retrato, a sequência de toques e a confirmação.

Fica na mesma collection das conversas (`conversations`, com TTL em `expira_em`), marcada com
`tipo: retrato`; em arquivo, numa pasta própria (`reports/sessoes/retratos/`). O texto da caixa
fica só aqui, com o mesmo TTL, e nunca entra no resumo do relatório do beta.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pymongo.database import Database

from avesrag_assistant.api.sessoes import CONVERSATIONS
from avesrag_assistant.conversa.estado import agora
from avesrag_assistant.regiao.modelos import Lugar

TIPO = "retrato"


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Toque(_Base):
    """Um pedido de candidatas: o que mudou no retrato e o que a tela mostrou depois."""

    em: datetime = Field(default_factory=agora)
    mudou: list[str] = Field(default_factory=list)  # chaves dos itens ("parte:peito", ...)
    sugerida_antes: str | None = None  # a parte que pulsava quando a pessoa mudou o retrato
    itens: int = 0  # itens preenchidos depois do toque
    sugerida: str | None = None  # a que passou a pulsar
    top: list[str] = Field(default_factory=list)  # species_id das candidatas, na ordem


class SessaoRetrato(_Base):
    id: str
    convite: str
    tipo: Literal["retrato"] = TIPO
    versao: str = ""  # a versão do retrato.yaml
    retrato: dict[str, Any] | None = None  # o último, sem o texto da caixa
    texto: str | None = None  # a caixa, com o TTL da sessão; nunca vai para o resumo
    sugeridas: list[str] = Field(default_factory=list)  # do c04, para o texto de agora
    textos: int = 0  # textos novos mandados ao c04
    toques: list[Toque] = Field(default_factory=list)
    lugar: Lugar | None = None  # A3.1: o município e o dia confirmados na página
    confirmada: str | None = None
    posicao_confirmada: int | None = None  # 1 = a primeira do último retrato; None = fora
    itens_na_confirmacao: int | None = None
    # os itens do último retrato contra a ficha da confirmada ("cores_por_parte:peito:amarelo");
    # só valores do vocabulário. Dão o conflito real por item (plano_retrato.md §3.5)
    bateram: list[str] = Field(default_factory=list)
    conflitaram: list[str] = Field(default_factory=list)
    voto: Literal["ajudou", "nao_ajudou"] | None = None
    chamadas_llm: int = 0
    chamadas_embedding: int = 0
    criada_em: datetime = Field(default_factory=agora)
    atualizada_em: datetime = Field(default_factory=agora)

    def ultimo_top(self) -> list[str]:
        return self.toques[-1].top if self.toques else []


class RepositorioRetratos(Protocol):
    def carregar(self, sessao: str) -> SessaoRetrato:
        """Levanta FileNotFoundError se não existe (ou já expirou)."""
        ...

    def salvar(self, sessao: SessaoRetrato) -> None: ...

    def todas(self) -> list[SessaoRetrato]: ...


def _caminho(diretorio: Path, sessao: str) -> Path:
    if not sessao.isalnum():
        raise ValueError(f"id de sessão inválido: {sessao!r} (só letras e números)")
    return diretorio / f"{sessao}.json"


class RetratosArquivo:
    def __init__(self, diretorio: Path):
        self.diretorio = Path(diretorio)

    def carregar(self, sessao: str) -> SessaoRetrato:
        path = _caminho(self.diretorio, sessao)
        if not path.exists():
            raise FileNotFoundError(f"retrato {sessao!r} não encontrado")
        return SessaoRetrato.model_validate_json(path.read_text(encoding="utf-8"))

    def salvar(self, sessao: SessaoRetrato) -> None:
        sessao.atualizada_em = agora()
        destino = _caminho(self.diretorio, sessao.id)
        self.diretorio.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.diretorio, prefix=f".{sessao.id}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(sessao.model_dump_json(indent=2))
            os.replace(tmp, destino)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def todas(self) -> list[SessaoRetrato]:
        saida = []
        for path in sorted(self.diretorio.glob("*.json")) if self.diretorio.exists() else []:
            try:
                saida.append(SessaoRetrato.model_validate_json(path.read_text(encoding="utf-8")))
            except ValidationError:
                continue
        return saida


class RetratosMongo:
    def __init__(self, db: Database, ttl_dias: int):
        self.colecao = db[CONVERSATIONS]
        self.ttl = timedelta(days=ttl_dias)

    def carregar(self, sessao: str) -> SessaoRetrato:
        doc = self.colecao.find_one({"_id": sessao, "tipo": TIPO})
        if doc is None:
            raise FileNotFoundError(f"retrato {sessao!r} não encontrado")
        doc.pop("_id")
        doc.pop("expira_em", None)
        return SessaoRetrato.model_validate(doc)

    def salvar(self, sessao: SessaoRetrato) -> None:
        sessao.atualizada_em = agora()
        doc = sessao.model_dump()
        doc["expira_em"] = sessao.atualizada_em + self.ttl
        self.colecao.replace_one({"_id": sessao.id}, {"_id": sessao.id, **doc}, upsert=True)

    def todas(self) -> list[SessaoRetrato]:
        saida = []
        for doc in self.colecao.find({"tipo": TIPO}):
            doc = dict(doc)
            doc.pop("_id", None)
            doc.pop("expira_em", None)
            try:
                saida.append(SessaoRetrato.model_validate(doc))
            except ValidationError:
                continue
        return saida
