"""Leitura e validação de `config/regras_silhueta.yaml` (plano_retrato.md §3.1, NA2).

A silhueta é a forma geral da ave ("parecia um pombo, um gavião, uma garça"),
derivada da taxonomia: vale o gênero, depois a família, depois a ordem, depois o
`padrao`. Um alvo pode ter até 2 silhuetas. O arquivo se valida ao carregar, no
padrão de `core/regras_midia.py`.

Réplica de `core/regras_silhueta.py` do builder (o assistant não depende dele para rodar); o
teste `tests/test_replica_builder.py` confere que as duas cópias não se afastam.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from avesrag_assistant.comum.vocabulario import (
    VALOR_RE,
    VocabularioInvalido,
    erros_pydantic,
    ler_yaml,
)

MAXIMO_POR_ALVO = 2


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Silhueta(_Base):
    rotulo: str = Field(min_length=1)
    descricao: str = Field(min_length=1)


Alvo = str | list[str]


class Medida(_Base):
    """Uma proporção medida: os `cortes` crescentes separam os `valores`."""

    cortes: list[float] = Field(min_length=1)
    valores: list[str]
    margem: float = Field(default=0.0, ge=0)


class Medidas(_Base):
    cauda: Medida


class RegrasSilhuetaArquivo(_Base):
    versao: str
    padrao: str
    valores: dict[str, Silhueta] = Field(min_length=2)
    por_ordem: dict[str, Alvo] = Field(default_factory=dict)
    por_familia: dict[str, Alvo] = Field(default_factory=dict)
    por_genero: dict[str, Alvo] = Field(default_factory=dict)
    medidas: Medidas


def _lista(alvo: Alvo) -> list[str]:
    return [alvo] if isinstance(alvo, str) else list(alvo)


class RegrasSilhueta:
    """Regras da silhueta, conferidas ao carregar."""

    def __init__(self, arquivo: RegrasSilhuetaArquivo, origem: Path | str = "<memória>"):
        self.arquivo = arquivo
        self.origem = str(origem)
        self.versao = arquivo.versao
        erros: list[str] = []

        for valor in arquivo.valores:
            if not VALOR_RE.match(valor):
                erros.append(f"valores.{valor}: use letras minúsculas, números e _")
        if arquivo.padrao not in arquivo.valores:
            erros.append(f"padrao: {arquivo.padrao!r} não está em valores")

        for nivel in ("por_ordem", "por_familia", "por_genero"):
            for chave, alvo in getattr(arquivo, nivel).items():
                lista = _lista(alvo)
                if not 1 <= len(lista) <= MAXIMO_POR_ALVO:
                    erros.append(f"{nivel}.{chave}: use de 1 a {MAXIMO_POR_ALVO} silhuetas")
                if len(lista) != len(set(lista)):
                    erros.append(f"{nivel}.{chave}: silhueta repetida")
                for valor in lista:
                    if valor not in arquivo.valores:
                        erros.append(f"{nivel}.{chave}: {valor!r} não está em valores")

        for nome, medida in arquivo.medidas:
            if len(medida.valores) != len(medida.cortes) + 1:
                erros.append(f"medidas.{nome}: precisa de um valor a mais que os cortes")
            if medida.cortes != sorted(set(medida.cortes)):
                erros.append(f"medidas.{nome}.cortes: use números crescentes e sem repetição")
            if len(medida.valores) != len(set(medida.valores)):
                erros.append(f"medidas.{nome}.valores: valor repetido")
            for valor in medida.valores:
                if not VALOR_RE.match(valor):
                    erros.append(f"medidas.{nome}.valores: {valor!r} fora do padrão")

        if erros:
            raise VocabularioInvalido(self.origem, erros)

    def valores(self) -> list[str]:
        return list(self.arquivo.valores)

    def rotulo(self, valor: str) -> str:
        return self.arquivo.valores[valor].rotulo

    def silhuetas(
        self, ordem: str | None, familia: str | None = None, genero: str | None = None
    ) -> list[str]:
        """As silhuetas da espécie: o nível mais específico que tiver regra vence."""
        a = self.arquivo
        for chave, mapa in ((genero, a.por_genero), (familia, a.por_familia), (ordem, a.por_ordem)):
            if chave and chave in mapa:
                return _lista(mapa[chave])
        return [a.padrao]

    def da_taxonomia(self, taxonomia: dict | None) -> list[str]:
        """Atalho para o subdocumento `taxonomia` da ficha (`ordem`, `familia`, `genero`)."""
        t = taxonomia or {}
        return self.silhuetas(t.get("ordem"), t.get("familia"), t.get("genero"))

    def classe_medida(self, nome: str, razao: float) -> list[str]:
        """As classes da proporção medida: a do intervalo e, a menos da `margem` de um
        corte, também a vizinha (em ordem)."""
        medida: Medida = getattr(self.arquivo.medidas, nome)
        classes = set()
        for r in (razao - medida.margem, razao, razao + medida.margem):
            classes.add(sum(r >= corte for corte in medida.cortes))
        return [medida.valores[i] for i in sorted(classes)]


def carregar_regras_silhueta(path: Path | str) -> RegrasSilhueta:
    path = Path(path)
    data = ler_yaml(path)
    try:
        arquivo = RegrasSilhuetaArquivo.model_validate(data)
    except ValidationError as e:
        raise VocabularioInvalido(path, erros_pydantic(e)) from e
    return RegrasSilhueta(arquivo, origem=path)
