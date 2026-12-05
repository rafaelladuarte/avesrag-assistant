"""`config/retrato.yaml`: o ranking, a sugestão da próxima parte, os limites e os rótulos do retrato.

Validado ao carregar contra o vocabulário, as regras do bico e o `regras_silhueta.yaml` do
builder: um rótulo faltando ou um valor que o vocabulário não tem falha indicando o caminho.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt, ValidationError

from avesrag_assistant.busca.modelos import DIMENSOES_BICO
from avesrag_assistant.busca.retriever import MODOS, Modo
from avesrag_assistant.comum.regras_silhueta import RegrasSilhueta
from avesrag_assistant.comum.vocabulario import (
    RegrasBico,
    Vocabulario,
    VocabularioInvalido,
    erros_pydantic,
    ler_yaml,
)
from avesrag_assistant.conversa.config import ConfigPerguntas

PERGUNTAVEIS = ("silhueta", "tamanho", "cores_por_parte", "marcas", "cauda", "bico")


class RetratoInvalido(ValueError):
    """O `retrato.yaml` não passou na validação."""

    def __init__(self, arquivo: Path | str, erros: list[str]):
        self.arquivo = str(arquivo)
        self.erros = erros
        lista = "\n".join(f"  - {e}" for e in erros)
        super().__init__(f"{self.arquivo}: {len(erros)} erro(s)\n{lista}")


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConfigSugestao(_Base):
    candidatas: PositiveInt
    temperatura: PositiveFloat
    ganho_minimo: float = Field(ge=0, le=1)
    perguntaveis: list[str] = Field(min_length=1)
    partes: list[str] = Field(min_length=1)


class ConfigTexto(_Base):
    caracteres: PositiveInt


class ConfigLimites(_Base):
    retratos_por_convite_por_dia: PositiveInt
    textos_por_retrato: int = Field(ge=0)
    buscas_por_retrato: PositiveInt
    buscas_por_ip_por_minuto: PositiveInt


class Textos(_Base):
    invalido: str
    texto_grande: str
    texto_recusado: str
    limite_retratos: str
    limite_textos: str
    limite_buscas: str
    fora_da_lista: str
    nao_encontrado: str


class Rotulos(_Base):
    partes: dict[str, str]
    tamanho: dict[str, str]
    tamanho_curto: dict[str, str]
    marcas: dict[str, str]
    grupos_marcas: dict[str, str]
    cauda: dict[str, str]  # os formatos que a tela oferece (o comprimento vem de `forma_cauda`)
    forma_cauda: dict[str, str]
    bico: dict[str, dict[str, str]]
    dimensoes_bico: dict[str, str]


FORMAS = ("m", "f", "mp", "fp")  # gênero e número: masculino, feminino, e os plurais


class Concordancia(_Base):
    """O gênero e o número de cada parte e as formas das cores ("cabeça preta", "asas pretas")."""

    partes: dict[str, str]
    cores: dict[str, dict[str, str]] = Field(default_factory=dict)

    def cor(self, parte: str, cor: str) -> str:
        """A cor concordando com a parte; sem a forma, a do vocabulário (masculino singular)."""
        forma = self.partes.get(parte, "m")
        return self.cores.get(cor, {}).get(forma, cor)


class ConfigRetrato(_Base):
    versao: str = Field(min_length=1)
    ranking: str = Field(min_length=1)
    modo: Modo
    candidatas: PositiveInt
    apresentadas: PositiveInt = 5  # as que a tela mostra antes do "Ver mais"
    mini_retratos: int = Field(ge=0)
    minimo_visuais: int = Field(ge=0)
    sugestao: ConfigSugestao
    texto: ConfigTexto
    limites: ConfigLimites
    textos: Textos
    rotulos: Rotulos
    concordancia: Concordancia

    def perguntas(self) -> ConfigPerguntas:
        """A sugestão no formato da escolha de pergunta da conversa (`perguntas.escolher`)."""
        s = self.sugestao
        return ConfigPerguntas.model_construct(
            maximo=0, candidatas=s.candidatas, temperatura=s.temperatura,
            ganho_minimo=s.ganho_minimo, perguntaveis=list(s.perguntaveis),
            partes=list(s.partes), parar_com_peso=None, pedidos={}, nomes_partes={},
        )  # fmt: skip


def _faltam(onde: str, esperados: list[str], dados: dict[str, object]) -> list[str]:
    erros = [f"{onde}: falta o rótulo de {v!r}" for v in esperados if v not in dados]
    erros += [f"{onde}: {v!r} não está no vocabulário" for v in dados if v not in esperados]
    return erros


def _conferir(
    cfg: ConfigRetrato, voc: Vocabulario, regras: RegrasBico, silhueta: RegrasSilhueta
) -> list[str]:
    erros: list[str] = []
    if cfg.modo not in MODOS:
        erros.append(f"modo: {cfg.modo!r} não é um dos modos ({', '.join(MODOS)})")
    if cfg.mini_retratos > cfg.candidatas:
        erros.append("mini_retratos: maior que candidatas")
    if cfg.apresentadas > cfg.candidatas:
        erros.append("apresentadas: maior que candidatas")
    partes = voc.partes()
    erros += [
        f"sugestao.perguntaveis: {p!r} não é uma pergunta do retrato ({', '.join(PERGUNTAVEIS)})"
        for p in cfg.sugestao.perguntaveis
        if p not in PERGUNTAVEIS
    ]
    erros += [
        f"sugestao.partes: {p!r} não está no vocabulário"
        for p in cfg.sugestao.partes
        if p not in partes
    ]
    r = cfg.rotulos
    erros += _faltam("rotulos.partes", partes, r.partes)
    erros += _faltam("rotulos.tamanho", voc.valores("tamanho"), r.tamanho)
    erros += _faltam("rotulos.tamanho_curto", voc.valores("tamanho"), r.tamanho_curto)
    erros += _faltam("rotulos.marcas", voc.valores("marcas"), r.marcas)
    grupos = sorted({v.grupo for v in voc.arquivo.atributos["marcas"].valores.values()})
    erros += _faltam("rotulos.grupos_marcas", grupos, r.grupos_marcas)
    erros += [
        f"rotulos.cauda: {v!r} não está no vocabulário"
        for v in r.cauda
        if not voc.contem("cauda", v)
    ]
    erros += _faltam(
        "rotulos.forma_cauda", list(silhueta.arquivo.medidas.cauda.valores), r.forma_cauda
    )
    dims = regras.arquivo.dimensoes
    erros += _faltam("rotulos.dimensoes_bico", list(DIMENSOES_BICO), r.dimensoes_bico)
    for dim in DIMENSOES_BICO:
        erros += _faltam(f"rotulos.bico.{dim}", list(dims[dim]), r.bico.get(dim, {}))
    erros += [f"rotulos.bico: {d!r} não é uma dimensão" for d in r.bico if d not in DIMENSOES_BICO]
    c = cfg.concordancia
    erros += _faltam("concordancia.partes", partes, c.partes)
    erros += [
        f"concordancia.partes.{p}: {f!r} não é uma forma ({', '.join(FORMAS)})"
        for p, f in c.partes.items()
        if f not in FORMAS
    ]
    cores = voc.valores(voc.arquivo.cores_por_parte.cor)
    erros += [
        f"concordancia.cores: {v!r} não está no vocabulário" for v in c.cores if v not in cores
    ]
    erros += [
        f"concordancia.cores.{v}: {f!r} não é uma forma ({', '.join(FORMAS)})"
        for v, formas in c.cores.items()
        for f in formas
        if f not in FORMAS
    ]
    return erros


def carregar_retrato(
    path: Path | str, voc: Vocabulario, regras: RegrasBico, silhueta: RegrasSilhueta
) -> ConfigRetrato:
    path = Path(path)
    try:
        dados = ler_yaml(path)
    except VocabularioInvalido as e:
        raise RetratoInvalido(path, e.erros) from e
    try:
        cfg = ConfigRetrato.model_validate(dados)
    except ValidationError as e:
        raise RetratoInvalido(path, erros_pydantic(e)) from e
    erros = _conferir(cfg, voc, regras, silhueta)
    if erros:
        raise RetratoInvalido(path, erros)
    return cfg
