"""Redator da pergunta (`c02_pergunta`, plano_assistant2.md §4.2).

O código escolhe o que perguntar (`conversa.perguntas`), e o LLM só redige. A
entrada são o pedido (do `conversa.yaml`) e os atributos já validados: o texto
da pessoa não entra. Uma pergunta sem "?" é recusada e pedida de novo; se o LLM
falhar, quem chama usa a pergunta de reserva (`reserva`).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

from avesrag_assistant.armazem import Armazem
from avesrag_assistant.busca.modelos import AtributosObservados
from avesrag_assistant.comum.vocabulario import RegrasBico, Vocabulario
from avesrag_assistant.llm.base import Pedido
from avesrag_assistant.llm.cache import ARQUIVO_PADRAO, CacheLLM, ErroLLM
from avesrag_assistant.llm.contratos import C02Pergunta, schema_do_contrato
from avesrag_assistant.llm.prompts import PromptChat, carregar_prompt
from avesrag_assistant.settings import Settings

log = logging.getLogger(__name__)


def reserva(pedido: str) -> str:
    """A pergunta fixa, para quando o LLM falhar."""
    return f"Você lembra {pedido}?"


def _validar(conteudo: str) -> str:
    pergunta = C02Pergunta.model_validate_json(conteudo).pergunta.strip()
    if not pergunta.endswith("?"):
        raise ValueError(f"a pergunta não termina com '?': {pergunta!r}")
    return pergunta


class RedatorPergunta:
    def __init__(
        self,
        prompt: PromptChat,
        cache: CacheLLM,
        vocabulario: Vocabulario,
        regras_bico: RegrasBico,
        modelo_padrao: str,
    ):
        if prompt.schema_nome != "C02Pergunta":
            raise ValueError(f"o redator usa o schema C02Pergunta, não {prompt.schema_nome}")
        self.prompt = prompt
        self.cache = cache
        self.modelo = prompt.modelo or modelo_padrao
        self._system = prompt.render_system(vocabulario, regras_bico)
        self._schema = schema_do_contrato("C02Pergunta", vocabulario, regras_bico)
        # Conferência do texto livre na saída (P3c): `(pergunta, pedido) -> motivo ou None`.
        # Quem monta a API a coloca; sem ela, vale só o "?" no fim.
        self.conferidor: Callable[[str, str], str | None] | None = None

    @property
    def system(self) -> str:
        """O system prompt já montado, para o conferidor reconhecer um vazamento dele."""
        return self._system

    def redigir(self, pedido: str, atributos: AtributosObservados) -> str:
        estado = json.dumps(atributos.model_dump(exclude_none=True), ensure_ascii=False)
        pedido_llm = Pedido(
            id=f"chat:{self.prompt.id}",
            modelo=self.modelo,
            system=self._system,
            entrada=self.prompt.render_entrada(pedido=pedido, estado=estado),
            schema=self._schema,
            temperatura=self.prompt.temperatura,
        )

        def validar(conteudo: str) -> str:
            pergunta = _validar(conteudo)
            motivo = self.conferidor(pergunta, pedido) if self.conferidor else None
            if motivo:
                log.warning("pergunta do c02 recusada (%s)", motivo)  # nunca o texto
                raise ValueError(f"pergunta recusada: {motivo}")
            return pergunta

        try:
            return self.cache.gerar(self.prompt.id, self.prompt.versao, pedido_llm, validar)
        except ValueError as e:  # a resposta já guardada no cache não passa nas regras de hoje
            raise ErroLLM(f"{self.prompt.id}: {e}") from e


def criar_redator(
    settings: Settings,
    vocabulario: Vocabulario,
    regras_bico: RegrasBico,
    armazem: Armazem | None = None,
) -> RedatorPergunta:
    """Redator com o prompt do `config/prompts/`, o fornecedor da OpenAI e o cache em `reports/`."""
    from avesrag_assistant.llm.openai import OpenAIFornecedor

    prompt = carregar_prompt(settings.CONFIG_DIR / "prompts" / "c02_pergunta.yaml", vocabulario)
    settings.require("OPENAI_API_KEY")
    fornecedor = OpenAIFornecedor(settings.OPENAI_API_KEY.get_secret_value())
    cache = CacheLLM(armazem or settings.REPORTS_DIR / ARQUIVO_PADRAO, fornecedor)
    return RedatorPergunta(prompt, cache, vocabulario, regras_bico, settings.LLM_MODEL)
