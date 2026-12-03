"""Trava da cota gratuita nos experimentos com prompts fora da produção (plano_ciclo2.md §5).

Os experimentos do ciclo 2 rodam em modelos da cota gratuita diária da OpenAI (250 mil tokens
por dia nos modelos grandes, 2,5 milhões nos mini e nano). Passar dela é cobrado. O
`FornecedorComCota` envolve o fornecedor de verdade: antes de cada chamada, soma os tokens das
últimas 24 horas do grupo do modelo e para (`CotaPerto`) se a chamada pudesse passar do limite
de segurança; depois, registra os tokens em `reports/uso_tokens.json`. Um modelo fora da cota
gratuita (o `gpt-6-luna`, por exemplo) só passa com `permitir_pago`, que a CLI liga com `--pago`
depois da aprovação da usuária.

O registro começa, se ainda não existir, com os eventos de `analise_falhas/modelos/uso_tokens.json`
(o do `comparar_modelos.py` de 27/11), para a cota já gasta contar.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from avesrag_assistant.llm.base import ErroFornecedor, Fornecedor, Pedido, Resposta

GRUPOS = {
    "gpt-5.4": "grande",
    "gpt-4.1": "grande",
    "gpt-5.4-mini": "mini",
    "gpt-4.1-mini": "mini",
    "gpt-5.4-nano": "mini",
}
LIMITE_24H = {"grande": 235_000, "mini": 2_400_000}  # abaixo de 250 mil e de 2,5 milhões
MARGEM_CHAMADA = 8_000  # tokens que uma chamada pode somar (a H1a tem ~5.800)
ARQUIVO_USO = "uso_tokens.json"
ARQUIVO_ANTIGO = Path("analise_falhas") / "modelos" / "uso_tokens.json"


class CotaPerto(ErroFornecedor):
    """A próxima chamada poderia passar da cota gratuita: parar e retomar depois."""


class ModeloPago(ErroFornecedor):
    """O modelo não está na cota gratuita e o pago não foi liberado (`--pago`)."""


class RegistroDeUso:
    """Tokens por grupo de cota, com a hora, num arquivo JSON (`[[iso, grupo, tokens], ...]`)."""

    def __init__(self, arquivo: Path, antigo: Path | None = None):
        self.arquivo = arquivo
        if arquivo.exists():
            self.eventos = json.loads(arquivo.read_text(encoding="utf-8"))
        elif antigo is not None and antigo.exists():
            self.eventos = json.loads(antigo.read_text(encoding="utf-8"))
        else:
            self.eventos = []

    def ultimas_24h(self, grupo: str, agora: datetime) -> int:
        corte = agora - timedelta(hours=24)
        return sum(
            t
            for quando, g, t in self.eventos
            if g == grupo and datetime.fromisoformat(quando) > corte
        )

    def registrar(self, grupo: str, tokens: int, agora: datetime) -> None:
        self.eventos.append([agora.isoformat(), grupo, tokens])
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        temporario = self.arquivo.with_suffix(".tmp")
        temporario.write_text(json.dumps(self.eventos), encoding="utf-8")
        temporario.replace(self.arquivo)


class FornecedorComCota:
    def __init__(
        self,
        fornecedor: Fornecedor,
        registro: RegistroDeUso,
        permitir_pago: bool = False,
        relogio: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        self.fornecedor = fornecedor
        self.registro = registro
        self.permitir_pago = permitir_pago
        self.relogio = relogio
        self.nome = f"{getattr(fornecedor, 'nome', 'fornecedor')}+cota"

    def gerar(self, pedido: Pedido) -> Resposta:
        grupo = GRUPOS.get(pedido.modelo)
        agora = self.relogio()
        if grupo is None:
            if not self.permitir_pago:
                raise ModeloPago(
                    f"{pedido.modelo} não está na cota gratuita; rode com --pago só depois da "
                    "aprovação da usuária"
                )
        else:
            gasto = self.registro.ultimas_24h(grupo, agora)
            if gasto + MARGEM_CHAMADA > LIMITE_24H[grupo]:
                raise CotaPerto(
                    f"cota {grupo}: {gasto} tokens nas últimas 24 h (limite de segurança "
                    f"{LIMITE_24H[grupo]}); o cache guarda o que já foi feito: retome depois"
                )
        resposta = self.fornecedor.gerar(pedido)
        self.registro.registrar(
            grupo or f"pago:{pedido.modelo}",
            resposta.tokens_entrada + resposta.tokens_saida,
            agora,
        )
        return resposta


def fornecedor_com_cota(reports_dir: Path, fornecedor: Fornecedor, pago: bool) -> FornecedorComCota:
    registro = RegistroDeUso(reports_dir / ARQUIVO_USO, reports_dir / ARQUIVO_ANTIGO)
    return FornecedorComCota(fornecedor, registro, permitir_pago=pago)
