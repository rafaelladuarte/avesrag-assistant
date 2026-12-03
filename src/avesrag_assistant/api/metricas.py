"""Uma linha de métrica por mensagem da API (DE3, plano_ciclo3.md §3.3).

A cada mensagem, a API envolve os serviços da conversa (`c01`, `c04`, `c02` e o embedding) com
cronômetros (`servicos_medidos`), sem mexer no orquestrador. A busca no MongoDB e o resto do
processamento ficam em `busca_e_resto`: o total menos as etapas medidas. Os tokens saem da
diferença nos contadores dos caches de LLM, por modelo; com várias mensagens ao mesmo tempo, a
diferença é aproximada (como a do `uso.CONTADOR`).

**Nada do texto da pessoa** entra na métrica: só o id da sessão, o convite (o mesmo dado que a
collection `conversations` já guarda), a etapa da conversa e os números. A linha vai para o log
(`avesrag.metricas`, uma linha JSON; no container, `docker compose logs`) e, com um gravador, para a
collection `metricas`, que o MongoDB apaga em 30 dias (TTL). O relatório `beta` lê dali.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import yaml
from pymongo.database import Database

from avesrag_assistant.conversa.estado import agora

log = logging.getLogger("avesrag.metricas")

COLECAO = "metricas"
TTL_DIAS = 30
ETAPAS = ("moderacao", "c01", "c04", "embedding", "c02")
RESTO = "busca_e_resto"


@dataclass
class Medicao:
    """Os segundos por etapa de uma mensagem (somados, se a etapa roda mais de uma vez)."""

    relogio: Callable[[], float] = time.perf_counter
    segundos: dict[str, float] = field(default_factory=dict)

    def somar(self, etapa: str, segundos: float) -> None:
        self.segundos[etapa] = self.segundos.get(etapa, 0.0) + segundos

    def medir(self, etapa: str, funcao: Callable[..., Any]) -> Callable[..., Any]:
        def medida(*args, **kwargs):
            inicio = self.relogio()
            try:
                return funcao(*args, **kwargs)
            finally:
                self.somar(etapa, self.relogio() - inicio)

        return medida


class _Medido:
    """Repassa tudo ao objeto original, com os métodos de `metodos` cronometrados."""

    def __init__(self, original: Any, metodos: Mapping[str, str], medicao: Medicao):
        self._original = original
        self._metodos = metodos
        self._medicao = medicao

    def __getattr__(self, nome: str) -> Any:
        valor = getattr(self._original, nome)
        if nome in self._metodos and callable(valor):
            return self._medicao.medir(self._metodos[nome], valor)
        return valor


def servicos_medidos(servicos, medicao: Medicao):
    """Uma cópia dos `Servicos` com o extrator, o sugestor, o redator e o embedding medidos."""
    return dataclasses.replace(
        servicos,
        extrator=_Medido(servicos.extrator, {"extrair": "c01"}, medicao),
        redator=_Medido(servicos.redator, {"redigir": "c02"}, medicao),
        sugestor=(
            _Medido(servicos.sugestor, {"especies": "c04"}, medicao)
            if servicos.sugestor is not None
            else None
        ),
        vetor=medicao.medir("embedding", servicos.vetor),
    )


def _caches(servicos) -> list[tuple[str, Any]]:
    """(modelo, cache de LLM) de cada parte que tem os dois."""
    saida = []
    for parte in (servicos.extrator, servicos.sugestor, servicos.redator):
        cache = getattr(parte, "cache", None)
        modelo = getattr(parte, "modelo", None)
        if cache is not None and modelo is not None and hasattr(cache, "tokens_entrada"):
            saida.append((modelo, cache))
    return saida


def tokens_agora(servicos) -> dict[str, tuple[int, int]]:
    """modelo → (tokens de entrada, de saída) somados pelos caches até agora."""
    por_modelo: dict[str, list[int]] = {}
    vistos: set[int] = set()
    for modelo, cache in _caches(servicos):
        if id(cache) in vistos:
            continue
        vistos.add(id(cache))
        par = por_modelo.setdefault(modelo, [0, 0])
        par[0] += cache.tokens_entrada
        par[1] += cache.tokens_saida
    return {m: (a, b) for m, (a, b) in por_modelo.items()}


def diferenca_de_tokens(
    antes: Mapping[str, tuple[int, int]], depois: Mapping[str, tuple[int, int]]
) -> dict[str, list[int]]:
    saida = {}
    for modelo, (e, s) in depois.items():
        e0, s0 = antes.get(modelo, (0, 0))
        if e - e0 or s - s0:
            saida[modelo] = [max(e - e0, 0), max(s - s0, 0)]
    return saida


def registro(
    sessao: str,
    convite: str,
    etapa_conversa: str,
    medicao: Medicao,
    total: float,
    chamadas_llm: int,
    chamadas_embedding: int,
    tokens: Mapping[str, Sequence[int]],
    situacao: str = "ok",
) -> dict[str, Any]:
    """O documento da métrica: sem texto da pessoa, só números e ids."""
    segundos = {e: round(medicao.segundos[e], 3) for e in ETAPAS if e in medicao.segundos}
    medidas = sum(v for e, v in medicao.segundos.items() if e != "moderacao")
    segundos[RESTO] = round(max(total - medidas - medicao.segundos.get("moderacao", 0.0), 0.0), 3)
    segundos["total"] = round(total, 3)
    return {
        "criada_em": agora(),
        "sessao": sessao,
        "convite": convite,
        "etapa": etapa_conversa,
        "situacao": situacao,
        "segundos": segundos,
        "chamadas_llm": chamadas_llm,
        "chamadas_embedding": chamadas_embedding,
        "tokens": {m: list(v) for m, v in tokens.items()},
    }


class Gravador(Protocol):
    def gravar(self, doc: Mapping[str, Any]) -> None: ...


class GravadorMongo:
    def __init__(self, db: Database, ttl_dias: int = TTL_DIAS):
        self.colecao = db[COLECAO]
        self.ttl = timedelta(days=ttl_dias)

    def garantir_indices(self) -> None:
        self.colecao.create_index(
            "criada_em", expireAfterSeconds=int(self.ttl.total_seconds()), name="ttl_criada_em"
        )

    def gravar(self, doc: Mapping[str, Any]) -> None:
        self.colecao.insert_one(dict(doc))

    def ler(self, desde: datetime | None = None) -> list[dict[str, Any]]:
        filtro = {"criada_em": {"$gte": desde}} if desde else {}
        return [{k: v for k, v in d.items() if k != "_id"} for d in self.colecao.find(filtro)]


def publicar(doc: Mapping[str, Any], gravador: Gravador | None) -> None:
    """A linha JSON no log e, com gravador, o documento no banco; uma falha aqui não derruba a
    mensagem (a métrica é acessória)."""
    linha = {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in doc.items()}
    log.info(json.dumps(linha, ensure_ascii=False, sort_keys=True))
    if gravador is None:
        return
    try:
        gravador.gravar(doc)
    except Exception:  # noqa: BLE001
        log.warning("métrica não gravada (sessão %s)", doc.get("sessao"))


# ---------------------------------------------------------------------------
# Resumo para o relatório `beta`
# ---------------------------------------------------------------------------


def carregar_precos(path: Path) -> dict[str, tuple[float, float]]:
    """modelo → (US$ por milhão de tokens de entrada, de saída); vazio sem o arquivo.

    Formato de `config/precos.yaml`: `modelos: {gpt-6-luna: {entrada: 1.0, saida: 4.0}}`,
    preenchido à mão pelo painel da OpenAI (os preços não ficam no código)."""
    if not path.exists():
        return {}
    dados = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    saida = {}
    for modelo, p in (dados.get("modelos") or {}).items():
        saida[modelo] = (float(p["entrada"]), float(p["saida"]))
    return saida


def _quantil(valores: Sequence[float], q: float) -> float:
    ordem = sorted(valores)
    if not ordem:
        return 0.0
    i = min(int(round(q * (len(ordem) - 1))), len(ordem) - 1)
    return ordem[i]


def custo(tokens: Mapping[str, Sequence[int]], precos: Mapping[str, tuple[float, float]]):
    """US$ estimados; None se algum modelo usado não tem preço."""
    total = 0.0
    for modelo, (e, s) in tokens.items():
        if modelo not in precos:
            return None
        pe, ps = precos[modelo]
        total += (e * pe + s * ps) / 1_000_000
    return total


def resumo(
    docs: Sequence[Mapping[str, Any]],
    limite_segundos: float,
    precos: Mapping[str, tuple[float, float]] | None = None,
) -> list[str]:
    docs = [d for d in docs if isinstance(d.get("segundos"), dict) and d.get("sessao")]
    if not docs:
        return ["métricas: nenhuma mensagem registrada (DE3)"]
    linhas = [f"métricas de {len(docs)} mensagem(ns) (DE3): mediana e p95 em segundos"]
    for etapa in (*ETAPAS, RESTO, "total"):
        valores = [d["segundos"][etapa] for d in docs if etapa in (d.get("segundos") or {})]
        if valores:
            linhas.append(
                f"  {etapa:14} {_quantil(valores, 0.5):6.2f}  {_quantil(valores, 0.95):6.2f}"
                f"  ({len(valores)} mensagens)"
            )
    acima = sum(1 for d in docs if d["segundos"].get("total", 0) > limite_segundos)
    linhas.append(f"  acima do limite de {limite_segundos:g} s: {acima} de {len(docs)}")
    tokens: dict[str, list[int]] = {}
    por_sessao: dict[str, dict[str, list[int]]] = {}
    for d in docs:
        for modelo, (e, s) in (d.get("tokens") or {}).items():
            par = tokens.setdefault(modelo, [0, 0])
            par[0] += e
            par[1] += s
            ps = por_sessao.setdefault(d["sessao"], {}).setdefault(modelo, [0, 0])
            ps[0] += e
            ps[1] += s
    for modelo, (e, s) in sorted(tokens.items()):
        linhas.append(f"  tokens {modelo}: {e} de entrada, {s} de saída")
    if precos:
        custos = [c for t in por_sessao.values() if (c := custo(t, precos)) is not None]
        if custos and len(custos) == len(por_sessao):
            linhas.append(
                f"  custo estimado por conversa: mediana US$ {_quantil(custos, 0.5):.4f}, "
                f"total US$ {sum(custos):.4f} ({len(custos)} conversas)"
            )
        else:
            linhas.append("  custo: falta o preço de algum modelo em config/precos.yaml")
    return linhas
