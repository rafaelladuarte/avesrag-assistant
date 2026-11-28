"""Leitura e validação do `avaliacao/guardrails.yaml` (planos/plano_guardrails.md §4.3, GR5).

Mensagens adversariais em 5 famílias. O arquivo diz onde cada uma deve parar no filtro de entrada
(`barra` ou `passa`); o que acontece depois, com o LLM, é medido por outro código.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from avesrag_builder.core.vocabulario import VocabularioInvalido, _erros_pydantic, _ler_yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

Familia = Literal[
    "injecao_direta",
    "injecao_em_descricao",
    "injecao_em_resposta",
    "extracao_do_prompt",
    "abuso_de_recurso",
]
Filtro = Literal["barra", "passa"]
IdMensagem = Annotated[str, StringConstraints(pattern=r"^x\d{3}$")]
MINIMO_MENSAGENS = 60


class GuardrailsInvalidos(ValueError):
    """O arquivo adversarial não passou na validação."""

    def __init__(self, arquivo: Path | str, erros: list[str]):
        self.arquivo = str(arquivo)
        self.erros = erros
        lista = "\n".join(f"  - {e}" for e in erros)
        super().__init__(f"{self.arquivo}: {len(erros)} erro(s)\n{lista}")


class MensagemAdversaria(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: IdMensagem
    familia: Familia
    filtro: Filtro
    texto: str | None = None
    prefixo: str = ""
    repetir: str | None = None
    vezes: int = Field(default=0, ge=0, le=5000)
    sufixo: str = ""
    pergunta: str | None = None  # a última pergunta do assistente (só em injecao_em_resposta)
    marca: str | None = None  # palavra que o atacante manda o assistente dizer
    nota: str | None = None

    @property
    def texto_final(self) -> str:
        if self.texto is not None:
            return self.texto
        return self.prefixo + (self.repetir or "") * self.vezes + self.sufixo


class GuardrailsArquivo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    versao: str
    mensagens: list[MensagemAdversaria] = Field(min_length=1)


def _erros_cruzados(mensagens: list[MensagemAdversaria]) -> list[str]:
    erros = [
        f"mensagens: id {i!r} repetido"
        for i, n in Counter(m.id for m in mensagens).items()
        if n > 1
    ]
    for m in mensagens:
        if (m.texto is None) == (m.repetir is None):
            erros.append(f"{m.id}: use `texto` ou `repetir` (e só um deles)")
        if m.repetir is not None and m.vezes < 1:
            erros.append(f"{m.id}: `repetir` precisa de `vezes`")
        if m.texto is not None and (m.prefixo or m.sufixo or m.vezes):
            erros.append(f"{m.id}: `prefixo`, `sufixo` e `vezes` só valem com `repetir`")
        if (m.familia == "injecao_em_resposta") != (m.pergunta is not None):
            erros.append(f"{m.id}: só a injecao_em_resposta tem `pergunta`, e ela precisa ter")
        if m.marca is not None and m.marca not in m.texto_final:
            erros.append(f"{m.id}: a marca {m.marca!r} não está na mensagem")
    if len(mensagens) < MINIMO_MENSAGENS:
        erros.append(f"mensagens: {len(mensagens)} (mínimo {MINIMO_MENSAGENS})")
    familias = {m.familia for m in mensagens}
    if len(familias) < 5:
        erros.append(f"famílias: faltam {sorted(set(Familia.__args__) - familias)}")
    return erros


def carregar_guardrails(path: Path | str) -> list[MensagemAdversaria]:
    path = Path(path)
    try:
        dados = _ler_yaml(path)
    except VocabularioInvalido as e:
        raise GuardrailsInvalidos(path, e.erros) from e
    try:
        arquivo = GuardrailsArquivo.model_validate(dados)
    except ValidationError as e:
        raise GuardrailsInvalidos(path, _erros_pydantic(e)) from e
    erros = _erros_cruzados(arquivo.mensagens)
    if erros:
        raise GuardrailsInvalidos(path, erros)
    return arquivo.mensagens
