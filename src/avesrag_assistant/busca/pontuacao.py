"""Reordenação das candidatas pelos atributos observados (plano_assistant1.md §3.2).

Funções puras: nada de Mongo nem de rede. Cada atributo informado vira itens
comparados com a ficha da espécie (`Atributos` do builder):

- `bate` (valor 1, ou 0,5 para a cor vista em outra parte do corpo);
- `conflita`: a ficha tem o dado, mas não o valor informado;
- `sem_dado`: a ficha não tem o dado. É neutro, porque a fonte pode só não ter citado.

O atributo bate se algum item bateu, e ganha `peso × soma / itens com dado`.
Só conflita se nenhum item bateu, e perde `peso × penalidade_conflito`. Os
pesos e a penalidade vêm de `config/ranking.yaml`, validado ao carregar.

As espécies sugeridas pelo LLM (`c04_candidatas`) ganham um bônus pela posição
na lista (`ranking.sugestoes`), somado à nota final: é um ponto a mais, nunca um
filtro, como o eBird.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveFloat,
    PositiveInt,
    ValidationError,
    field_validator,
    model_validator,
)

from avesrag_assistant.busca.modelos import (
    ATRIBUTOS_LISTA,
    ATRIBUTOS_RETRATO,
    DIMENSOES_BICO,
    DIMENSOES_FORMA,
    AtributosObservados,
    Bico,
    CorPorParte,
    DetalheAtributo,
    Forma,
)
from avesrag_assistant.comum.modelos import ATRIBUTOS_DE_PLUMAGEM, Atributos

# Privados no builder: reaproveitados para não copiar o leitor que recusa chave duplicada.
from avesrag_assistant.comum.vocabulario import (
    RegrasBico,
    VocabularioInvalido,
    erros_pydantic,
    ler_yaml,
)

# Valor de um item: None = sem_dado; 0 = conflita; > 0 = bate.
CONFLITO = 0.0
MEIO = 0.5
Item = tuple[str, float | None]


# ---------------------------------------------------------------------------
# config/ranking.yaml
# ---------------------------------------------------------------------------


class RankingInvalido(ValueError):
    """O `ranking.yaml` não passou na validação."""

    def __init__(self, arquivo: Path | str, erros: list[str]):
        self.arquivo = str(arquivo)
        self.erros = erros
        lista = "\n".join(f"  - {e}" for e in erros)
        super().__init__(f"{self.arquivo}: {len(erros)} erro(s)\n{lista}")


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConfigVetor(_Base):
    peso: PositiveFloat
    candidatos: PositiveInt  # numCandidates do $vectorSearch
    documentos: PositiveInt  # limit do $vectorSearch
    especies: PositiveInt  # espécies que seguem para a reordenação
    # true: a busca vê também os documentos com `ativo: false` (o `descricao_imagem` do b04,
    # B22). Só nos rankings de experimento, até a medição decidir.
    incluir_inativos: bool = False
    # true: a busca roda só com os ativos e, depois, os documentos inativos só podem subir a
    # nota das espécies que já vieram (a maior nota vale); não trazem espécies novas.
    reforco_inativos: bool = False

    @model_validator(mode="after")
    def _ordem(self) -> Self:
        if not self.especies <= self.documentos <= self.candidatos:
            raise ValueError("esperado especies ≤ documentos ≤ candidatos")
        if self.incluir_inativos and self.reforco_inativos:
            raise ValueError("incluir_inativos e reforco_inativos não valem juntos")
        return self


# O índice de busca não filtra as dimensões do bico (só tem o `bico_tipo`) nem os atributos
# do retrato (a silhueta e a forma ficam fora dos `filtros` dos documentos).
FORA_DO_HIBRIDO = ("bico", *ATRIBUTOS_RETRATO)


class NivelHibrido(_Base):
    """Uma busca extra do modo `hibrido`: os atributos deste nível viram filtro."""

    nome: str = Field(min_length=1)
    atributos: Literal["todos"] | list[str] = Field(min_length=1)

    @field_validator("atributos")
    @classmethod
    def _atributos_conhecidos(cls, v: Literal["todos"] | list[str]) -> Literal["todos"] | list[str]:
        if v == "todos":
            return v
        conhecidos = set(AtributosObservados.model_fields)
        erros = []
        if desconhecidos := sorted(set(v) - conhecidos):
            erros.append(f"atributos desconhecidos: {desconhecidos}")
        if fora := sorted(set(v) & set(FORA_DO_HIBRIDO)):
            erros.append(f"o índice não filtra {fora}")
        if len(set(v)) != len(v):
            erros.append("atributo repetido")
        if erros:
            raise ValueError("; ".join(erros))
        return v

    def campos(self) -> tuple[str, ...]:
        """Os campos do `AtributosObservados` que este nível usa como filtro."""
        if self.atributos == "todos":
            return tuple(c for c in AtributosObservados.model_fields if c not in FORA_DO_HIBRIDO)
        return tuple(self.atributos)


class ConfigHibrido(_Base):
    especies: PositiveInt  # espécies que cada nível acrescenta, no máximo
    niveis: list[NivelHibrido] = Field(min_length=1)  # do mais estrito ao mais solto
    # Espécies que entram pelos pontos dos atributos, contados em todas as fichas
    # da busca, sem passar pelo vetor; 0 desliga.
    atributos: int = Field(default=0, ge=0)

    @field_validator("niveis")
    @classmethod
    def _nomes_unicos(cls, v: list[NivelHibrido]) -> list[NivelHibrido]:
        nomes = [n.nome for n in v]
        if repetidos := sorted({n for n in nomes if nomes.count(n) > 1}):
            raise ValueError(f"níveis com o mesmo nome: {repetidos}")
        return v


class ConfigSugestoes(_Base):
    bonus: PositiveFloat  # bônus da primeira sugerida
    maximo: PositiveInt  # sugestões consideradas; a da posição i ganha bonus × (1 − i/maximo)


class ConfigFrequencia(_Base):
    """Prior de frequência (B16, plano_frequencia.md §5): `peso × popularidade` na nota final."""

    peso: float = Field(ge=0)  # 0 desliga
    fonte: Literal["ebird_udi", "wikiaves_fotos", "mistura"] = "ebird_udi"
    metodo: Literal["log", "posto"] = "log"


class ConfigCores(_Base):
    # Com `true`, as cores informadas em `cores` são comparadas com as de `ficha.cores` e as
    # de `ficha.cores_por_parte`: o vocabulário diz que `cores` inclui as partes nuas, mas as
    # fichas e o prompt do `c01` nem sempre seguem isso (plano_ciclo2.md, D9).
    inclui_partes: bool = False


class Ranking(_Base):
    versao: str = Field(min_length=1)
    vetor: ConfigVetor
    penalidade_conflito: float = Field(ge=0)
    pesos: dict[str, PositiveFloat]
    hibrido: ConfigHibrido | None = None  # só o modo `hibrido` usa
    sugestoes: ConfigSugestoes | None = None  # sem a seção, as sugestões do LLM são ignoradas
    cores: ConfigCores | None = None  # sem a seção, `cores` compara só com `ficha.cores`
    frequencia: ConfigFrequencia | None = None  # sem a seção (ou com peso 0), sem prior
    # Collection das fichas que a reordenação e a escolha da pergunta leem: `species` (produção)
    # ou `species_v2` (B22, 03/12: cores por parte completadas pelo b04; só em experimento).
    # Os filtros dos níveis do `hibrido` vêm dos documentos de busca e não mudam com ela.
    fichas: Literal["species", "species_v2"] = "species"

    @property
    def peso_frequencia(self) -> float:
        return self.frequencia.peso if self.frequencia is not None else 0.0

    @property
    def cores_inclui_partes(self) -> bool:
        return self.cores is not None and self.cores.inclui_partes

    @field_validator("pesos")
    @classmethod
    def _um_peso_por_atributo(cls, v: dict[str, float]) -> dict[str, float]:
        # Os atributos do retrato são opcionais: sem peso, não pontuam (a produção não os usa).
        conhecidos = set(AtributosObservados.model_fields)
        esperados = conhecidos - set(ATRIBUTOS_RETRATO)
        erros = []
        if faltando := sorted(esperados - set(v)):
            erros.append(f"faltam pesos para {faltando}")
        if sobrando := sorted(set(v) - conhecidos):
            erros.append(f"atributos desconhecidos: {sobrando}")
        if erros:
            raise ValueError("; ".join(erros))
        return v


def carregar_ranking(path: Path | str) -> Ranking:
    path = Path(path)
    try:
        dados = ler_yaml(path)
    except VocabularioInvalido as e:
        raise RankingInvalido(path, e.erros) from e
    try:
        return Ranking.model_validate(dados)
    except ValidationError as e:
        raise RankingInvalido(path, erros_pydantic(e)) from e


# ---------------------------------------------------------------------------
# Itens por atributo
# ---------------------------------------------------------------------------


def _itens_lista(informados: list[str], ficha: list[str] | None) -> list[Item]:
    if not ficha:
        return [(v, None) for v in informados]
    return [(v, 1.0 if v in ficha else CONFLITO) for v in informados]


def _itens_tamanho(informados: list[str], ficha: list[str] | None) -> list[Item]:
    # A ficha traz duas faixas perto dos cortes: basta haver interseção.
    rotulo = "/".join(informados)
    if not ficha:
        return [(rotulo, None)]
    return [(rotulo, 1.0 if set(informados) & set(ficha) else CONFLITO)]


def _itens_cores_por_parte(informados: list[CorPorParte], ficha: Atributos) -> list[Item]:
    pares = {(p.parte, p.cor) for p in ficha.cores_por_parte or []}
    cores_da_parte: dict[str, set[str]] = {}
    for parte, cor in pares:
        cores_da_parte.setdefault(parte, set()).add(cor)
    cores_vistas = {cor for _, cor in pares} | set(ficha.cores or [])

    itens: list[Item] = []
    for item in informados:
        rotulo = f"{item.parte}:{item.cor}"
        if (item.parte, item.cor) in pares:
            valor = 1.0
        elif item.parte in cores_da_parte:
            valor = CONFLITO  # a ficha descreve a parte com outra cor
        elif item.cor in cores_vistas:
            valor = MEIO  # a cor existe na ave, mas a ficha não diz onde
        else:
            valor = None
        itens.append((rotulo, valor))
    return itens


def aceitos_do_bico(ficha: Atributos, regras_bico: RegrasBico, dimensao: str) -> list[str] | None:
    """Valores que a ficha aceita numa dimensão do bico; `None` = a ficha não diz.

    Comprimento e espessura medidos (`ficha.bico`, do AVONET) valem para a espécie, junto com os
    valores que as pessoas não distinguem (`equivalentes` no YAML); sem eles, e
    na curvatura e no extra, vale o perfil do `bico_tipo`."""
    if ficha.bico is not None and dimensao in ("comprimento", "espessura"):
        medido = getattr(ficha.bico, dimensao)
        if medido is not None:
            return regras_bico.equivalentes(dimensao, medido)
    if ficha.bico_tipo is None:
        return None
    return list(getattr(regras_bico.perfil(ficha.bico_tipo), dimensao))


def _itens_bico(informado: Bico, ficha: Atributos, regras_bico: RegrasBico) -> list[Item]:
    pedidos = [(d, getattr(informado, d)) for d in DIMENSOES_BICO if getattr(informado, d)]
    pedidos += [("extra", v) for v in informado.extra or []]
    itens: list[Item] = []
    for dim, valor in pedidos:
        aceitos = aceitos_do_bico(ficha, regras_bico, dim)
        if aceitos is None or (dim == "extra" and not aceitos):
            itens.append((f"{dim}:{valor}", None))  # a ficha não diz, ou o perfil não define extra
        else:
            itens.append((f"{dim}:{valor}", 1.0 if valor in aceitos else CONFLITO))
    return itens


def _itens_forma(informado: Forma, ficha: Atributos) -> list[Item]:
    """Proporção vista contra a medida da ficha (que traz as duas classes perto de um corte)."""
    itens: list[Item] = []
    for dim in DIMENSOES_FORMA:
        valor = getattr(informado, dim)
        if valor is None:
            continue
        aceitos = getattr(ficha.forma, dim) if ficha.forma is not None else None
        if not aceitos:
            itens.append((f"{dim}:{valor}", None))
        else:
            itens.append((f"{dim}:{valor}", 1.0 if valor in aceitos else CONFLITO))
    return itens


def cores_da_ficha(ficha: Atributos, inclui_partes: bool) -> list[str] | None:
    """As cores com que `cores` é comparado: `ficha.cores` e, com `inclui_partes`, as cores
    de `ficha.cores_por_parte` (sem repetir, na ordem). None quando a ficha não tem nenhuma."""
    if not inclui_partes:
        return ficha.cores
    cores = list(ficha.cores or []) + [p.cor for p in ficha.cores_por_parte or []]
    return list(dict.fromkeys(cores)) or None


def _itens(
    nome: str,
    atributos: AtributosObservados,
    ficha: Atributos,
    regras_bico: RegrasBico,
    cores_inclui_partes: bool = False,
) -> list[Item]:
    valor = getattr(atributos, nome)
    if nome == "cores":
        return _itens_lista(valor, cores_da_ficha(ficha, cores_inclui_partes))
    if nome == "tamanho":
        return _itens_tamanho(valor, ficha.tamanho)
    if nome in ATRIBUTOS_LISTA:
        return _itens_lista(valor, getattr(ficha, nome))
    if nome == "cores_por_parte":
        return _itens_cores_por_parte(valor, ficha)
    if nome == "bico":
        return _itens_bico(valor, ficha, regras_bico)
    if nome == "silhueta":
        return _itens_tamanho(valor, ficha.silhueta)  # basta haver interseção, como no tamanho
    if nome == "forma":
        return _itens_forma(valor, ficha)
    raise KeyError(f"atributo sem regra de pontuação: {nome!r}")


def _agregar(nome: str, itens: list[Item], peso: float, penalidade: float) -> DetalheAtributo:
    com_dado = [(rotulo, v) for rotulo, v in itens if v is not None]
    bateram = [rotulo for rotulo, v in com_dado if v > 0]
    conflitaram = [rotulo for rotulo, v in com_dado if v == CONFLITO]
    if not com_dado:
        resultado, pontos = "sem_dado", 0.0
    elif bateram:
        resultado = "bate"
        pontos = peso * sum(v for _, v in com_dado) / len(com_dado)
    else:
        resultado, pontos = "conflita", -peso * penalidade
    return DetalheAtributo(
        atributo=nome,
        resultado=resultado,
        pontos=pontos,
        bateram=bateram,
        conflitaram=conflitaram,
    )


def plumagens(ficha: Atributos) -> list[Atributos]:
    """A ficha como está (a plumagem de referência) e, se houver `femea`, a ficha com as cores,
    as cores por parte e as marcas da fêmea no lugar (B19). O que a fêmea não traz fica o da
    referência: o texto pode dizer só em que ela difere."""
    if ficha.femea is None:
        return [ficha]
    troca = {
        nome: getattr(ficha.femea, nome)
        for nome in ATRIBUTOS_DE_PLUMAGEM
        if getattr(ficha.femea, nome) is not None
    }
    return [ficha, ficha.model_copy(update=troca)]


def _pontuar_uma(
    atributos: AtributosObservados, ficha: Atributos, ranking: Ranking, regras_bico: RegrasBico
) -> list[DetalheAtributo]:
    return [
        _agregar(
            nome,
            _itens(nome, atributos, ficha, regras_bico, ranking.cores_inclui_partes),
            ranking.pesos[nome],
            ranking.penalidade_conflito,
        )
        for nome in atributos.informados()
        if nome in ranking.pesos
    ]


def pontuar(
    atributos: AtributosObservados,
    ficha: Atributos,
    ranking: Ranking,
    regras_bico: RegrasBico,
) -> list[DetalheAtributo]:
    """Um detalhe por atributo informado, na ordem dos campos (o do retrato sem peso no
    ranking fica de fora).

    Com a plumagem da fêmea na ficha (B19), a descrição é comparada com cada plumagem e vale
    a que soma mais pontos; no empate, a de referência."""
    melhor: list[DetalheAtributo] | None = None
    for plumagem in plumagens(ficha):
        detalhes = _pontuar_uma(atributos, plumagem, ranking, regras_bico)
        if melhor is None or sum(d.pontos for d in detalhes) > sum(d.pontos for d in melhor):
            melhor = detalhes
    return melhor or []


def melhores_por_atributos(
    universo: Mapping[str, Atributos],
    atributos: AtributosObservados,
    ranking: Ranking,
    regras_bico: RegrasBico,
    n: int,
) -> list[str]:
    """As `n` espécies do `universo` com mais pontos nos atributos (só as com pontos > 0).

    O empate é desfeito pelo `species_id`.
    """
    if n <= 0 or not atributos.informados():
        return []
    pontos = {
        sid: sum(d.pontos for d in pontuar(atributos, ficha, ranking, regras_bico))
        for sid, ficha in universo.items()
    }
    ordem = sorted((sid for sid, p in pontos.items() if p > 0), key=lambda s: (-pontos[s], s))
    return ordem[:n]


# ---------------------------------------------------------------------------
# Nota final e reordenação
# ---------------------------------------------------------------------------


def normalizar(notas: dict[str, float]) -> dict[str, float]:
    """Min-max entre as candidatas; se todas forem iguais, todas valem 1."""
    if not notas:
        return {}
    menor, maior = min(notas.values()), max(notas.values())
    if maior == menor:
        return {chave: 1.0 for chave in notas}
    return {chave: (n - menor) / (maior - menor) for chave, n in notas.items()}


def bonus_das_sugeridas(sugeridas: Sequence[str], ranking: Ranking) -> dict[str, float]:
    """species_id → bônus, pela posição na lista sem repetidas; vazio sem `ranking.sugestoes`."""
    config = ranking.sugestoes
    if config is None:
        return {}
    unicas = list(dict.fromkeys(sugeridas))[: config.maximo]
    return {sid: config.bonus * (1 - i / config.maximo) for i, sid in enumerate(unicas)}


@dataclass(frozen=True)
class Entrada:
    species_id: str
    nota_vetor: float
    ficha: Atributos


@dataclass(frozen=True)
class Pontuada:
    species_id: str
    nota_vetor: float
    nota_vetor_normalizada: float
    pontos: float
    nota_final: float
    detalhes: list[DetalheAtributo] = field(default_factory=list)
    bonus: float = 0.0
    bonus_frequencia: float = 0.0


def reordenar(
    entradas: Sequence[Entrada],
    atributos: AtributosObservados,
    ranking: Ranking,
    regras_bico: RegrasBico,
    bonus: Mapping[str, float] | None = None,
    prior: Callable[[str], float] | None = None,
) -> list[Pontuada]:
    """`nota_final = peso_vetor × nota normalizada + Σ pontos + bônus + bônus de frequência`,
    da maior para a menor.

    `bonus`: species_id → bônus de sugerida (`bonus_das_sugeridas`).
    `prior`: species_id → popularidade de 0 a 1 (`busca/frequencia.py`); o bônus de frequência é
    `ranking.frequencia.peso × prior(species_id)`, e fica 0 sem prior ou com peso 0.

    O empate é desfeito pelo `species_id`, para o resultado ser estável.
    """
    normalizadas = normalizar({e.species_id: e.nota_vetor for e in entradas})
    pontuadas = []
    for e in entradas:
        detalhes = pontuar(atributos, e.ficha, ranking, regras_bico)
        pontos = sum(d.pontos for d in detalhes)
        norm = normalizadas[e.species_id]
        extra = (bonus or {}).get(e.species_id, 0.0)
        peso_freq = ranking.peso_frequencia
        frequencia = peso_freq * prior(e.species_id) if prior is not None and peso_freq else 0.0
        pontuadas.append(
            Pontuada(
                species_id=e.species_id,
                nota_vetor=e.nota_vetor,
                nota_vetor_normalizada=norm,
                pontos=pontos,
                nota_final=ranking.vetor.peso * norm + pontos + extra + frequencia,
                detalhes=detalhes,
                bonus=extra,
                bonus_frequencia=frequencia,
            )
        )
    return sorted(pontuadas, key=lambda p: (-p.nota_final, p.species_id))
