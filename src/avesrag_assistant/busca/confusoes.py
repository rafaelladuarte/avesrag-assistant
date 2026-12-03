"""As espécies com que uma ave pode ser confundida, e o que as separa (planos/plano_telas.md §3).

Funções puras: nada de Mongo nem de rede. O comando `confusoes` lê as fichas e os vetores da
aparência, chama `vizinhas_de_todas` e grava `config/confusoes_geradas.yaml`, que a API só lê.

A nota de um par (A, B), para B como vizinha de A (§3.1):

1. **tamanho:** com o `comprimento_cm` dos dois, B só entra se a diferença for de até
   `tolerancia_tamanho` do tamanho de A;
2. **atributos visuais:** os pontos do `pontuar`, com a ficha de A como se fosse a descrição
   (só tamanho, cores, cores por parte, marcas e cauda);
3. **vetor da aparência:** `peso_vetor × (cosseno − centro_vetor)`;
4. **parentesco:** só a mesma ordem (`mesma_ordem`), com `bonus_genero` e `bonus_familia`;
5. **cor e bico:** `peso_cor` × a parte das cores em comum, `peso_partes` pela cor parte a parte
   (cabeça, peito, barriga, dorso...) e `bonus_bico` no mesmo tipo de bico.

Só a H3 (os atributos sozinhos) põe o murucututu ao lado do bem-te-vi; só o vetor põe a
ariramba-preta ao lado do joão-de-barro. Juntos, com o tamanho como filtro, dão as vizinhas que
uma pessoa reconhece (teste de 29/11 no plano).

A frase da diferença (§3.2) sai só da ficha: tamanho, bico, a cor de uma parte, uma marca ou a
cauda, no máximo duas, juntas por "e". Sem diferença, a vizinha não aparece.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from avesrag_assistant.busca.modelos import AtributosObservados
from avesrag_assistant.busca.pontuacao import Ranking, pontuar
from avesrag_assistant.comum.modelos import Atributos

# Privados no builder (Q6): o mesmo leitor que recusa chave duplicada.
from avesrag_assistant.comum.vocabulario import RegrasBico, erros_pydantic, ler_yaml

ATRIBUTOS_VISUAIS = ("tamanho", "cores", "cores_por_parte", "marcas", "cauda")


class ConfusoesInvalidas(ValueError):
    def __init__(self, origem: str, erros: Sequence[str]):
        self.erros = list(erros)
        super().__init__(f"{origem}: " + "; ".join(self.erros))


# ---------------------------------------------------------------------------
# config/confusoes.yaml
# ---------------------------------------------------------------------------


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ConfigAmostra(_Base):
    vistas: int = Field(ge=0)
    sorteadas: int = Field(ge=0)
    semente: int


class Parametros(_Base):
    tolerancia_tamanho: float = Field(gt=0)
    mesma_ordem: bool  # True: a vizinha precisa ser da mesma ordem (a revisão de 29/11)
    peso_vetor: float = Field(ge=0)
    centro_vetor: float = Field(ge=-1, le=1)
    peso_cor: float = Field(ge=0)  # × a parte das cores que as duas fichas têm em comum (0 a 1)
    peso_partes: float = Field(ge=0)  # × (partes do corpo com a mesma cor / partes comparadas − ½)
    bonus_genero: float = Field(ge=0)
    bonus_familia: float = Field(ge=0)
    bonus_bico: float = Field(ge=0)  # mesmo `bico_tipo` (o tipo segue a família e a dieta)
    nota_minima: float
    maximo: int = Field(ge=1)
    amostra: ConfigAmostra


class ConfigConfusoes(_Base):
    versao: str
    parametros: Parametros
    # species_id → as vizinhas escritas à mão, que substituem as geradas; [] esconde a seção.
    manual: dict[str, list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _manual_coerente(self) -> ConfigConfusoes:
        for sid, vizinhas in self.manual.items():
            if sid in vizinhas:
                raise ValueError(f"manual.{sid}: a ave não pode ser vizinha dela mesma")
            if len(vizinhas) != len(set(vizinhas)):
                raise ValueError(f"manual.{sid}: vizinha repetida")
            if len(vizinhas) > self.parametros.maximo:
                raise ValueError(f"manual.{sid}: mais que {self.parametros.maximo} vizinhas")
        return self


def carregar_config(path: Path | str) -> ConfigConfusoes:
    path = Path(path)
    try:
        return ConfigConfusoes.model_validate(ler_yaml(path))
    except ValidationError as e:
        raise ConfusoesInvalidas(str(path), erros_pydantic(e)) from None


# ---------------------------------------------------------------------------
# A nota de um par
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Especie:
    species_id: str
    nome: str
    familia: str | None
    ordem: str | None
    atributos: Atributos
    genero: str | None = None  # a 1ª palavra do nome científico


def observado_da_ficha(atributos: Atributos) -> AtributosObservados:
    """Os atributos visuais de uma ficha como se alguém os tivesse descrito."""
    return AtributosObservados.model_construct(
        **{nome: getattr(atributos, nome) for nome in ATRIBUTOS_VISUAIS}
    )


def tamanho_compativel(a: Atributos, b: Atributos, tolerancia: float) -> bool:
    """Sem a medida de uma das duas, o filtro não vale."""
    if not a.comprimento_cm or not b.comprimento_cm:
        return True
    return abs(b.comprimento_cm - a.comprimento_cm) <= tolerancia * a.comprimento_cm


def cores_da_ave(atributos: Atributos) -> set[str]:
    """Todas as cores da ficha: as gerais e as de cada parte."""
    return set(atributos.cores or []) | {p.cor for p in atributos.cores_por_parte or []}


def parte_em_comum(a: set[str], b: set[str]) -> float:
    """Jaccard: 1 com as mesmas cores, 0 sem nenhuma em comum (ou sem dado)."""
    return len(a & b) / len(a | b) if a and b else 0.0


# As partes grandes, que a pessoa vê de longe; olho, bico e pernas ficam de fora.
PARTES_DO_CORPO = ("cabeca", "garganta", "peito", "barriga", "dorso", "asas", "cauda")


def cores_por_parte_do_corpo(atributos: Atributos) -> dict[str, set[str]]:
    saida: dict[str, set[str]] = {}
    for item in atributos.cores_por_parte or []:
        if item.parte in PARTES_DO_CORPO:
            saida.setdefault(item.parte, set()).add(item.cor)
    return saida


def partes_que_batem(a: Atributos, b: Atributos) -> float | None:
    """Das partes do corpo que as duas fichas descrevem, a fração com alguma cor em comum.

    O campo `cores` lista todas as cores da ave, sem dizer qual predomina: a maria-ferrugem tem
    "vermelho" e parecia o príncipe, que tem a barriga vermelha (a dela é marrom). A comparação
    por parte pega isso; é a maioria que conta, porque aves que se confundem costumam diferir em
    uma parte (o dorso da garça-moura e o da garça-branca-grande). None: nenhuma parte em comum."""
    pa, pb = cores_por_parte_do_corpo(a), cores_por_parte_do_corpo(b)
    comuns = pa.keys() & pb.keys()
    if not comuns:
        return None
    return sum(1 for parte in comuns if pa[parte] & pb[parte]) / len(comuns)


def nota_do_par(
    a: Especie,
    b: Especie,
    semelhanca: float | None,
    p: Parametros,
    ranking: Ranking,
    regras_bico: RegrasBico,
    observado: AtributosObservados | None = None,
) -> float | None:
    """A nota de B como vizinha de A; None quando a ordem ou o tamanho tiram B da lista.

    Revisão de 29/11 (plano_telas.md §10.4): fora da ordem, as vizinhas eram quase todas ruins
    (gavião-peneira ao lado da alma-de-gato); dentro da família, as ruins eram as de outra cor
    (gavião-peneira ao lado do gavião-carijó). Daí a ordem como filtro, o parentesco e a cor
    com mais peso."""
    if p.mesma_ordem and (not a.ordem or a.ordem != b.ordem):
        return None
    if not tamanho_compativel(a.atributos, b.atributos, p.tolerancia_tamanho):
        return None
    obs = observado or observado_da_ficha(a.atributos)
    nota = sum(d.pontos for d in pontuar(obs, b.atributos, ranking, regras_bico))
    if semelhanca is not None:
        nota += p.peso_vetor * (semelhanca - p.centro_vetor)
    nota += p.peso_cor * parte_em_comum(cores_da_ave(a.atributos), cores_da_ave(b.atributos))
    fracao = partes_que_batem(a.atributos, b.atributos)
    if fracao is not None:
        nota += p.peso_partes * (fracao - 0.5)
    if a.genero and a.genero == b.genero:
        nota += p.bonus_genero
    if a.familia and a.familia == b.familia:
        nota += p.bonus_familia
    if a.atributos.bico_tipo and a.atributos.bico_tipo == b.atributos.bico_tipo:
        nota += p.bonus_bico
    return nota


# ---------------------------------------------------------------------------
# A frase da diferença
# ---------------------------------------------------------------------------

# parte → (artigo, nome, feminino, plural). Um valor novo de `partes` no vocabulário sem
# entrada aqui faz o teste falhar, em vez de virar uma frase errada na tela.
PARTES: dict[str, tuple[str, str, bool, bool]] = {
    "cabeca": ("a", "cabeça", True, False),
    "olho": ("o", "olho", False, False),
    "garganta": ("a", "garganta", True, False),
    "peito": ("o", "peito", False, False),
    "barriga": ("a", "barriga", True, False),
    "dorso": ("o", "dorso", False, False),
    "asas": ("as", "asas", True, True),
    "cauda": ("a", "cauda", True, False),
    "bico": ("o", "bico", False, False),
    "pernas": ("as", "pernas", True, True),
}

# cor → (masculino, feminino, masculino plural, feminino plural).
CORES: dict[str, tuple[str, str, str, str]] = {
    "preto": ("preto", "preta", "pretos", "pretas"),
    "branco": ("branco", "branca", "brancos", "brancas"),
    "cinza": ("cinza", "cinza", "cinza", "cinza"),
    "marrom": ("marrom", "marrom", "marrons", "marrons"),
    "bege": ("bege", "bege", "bege", "bege"),
    "amarelo": ("amarelo", "amarela", "amarelos", "amarelas"),
    "laranja": ("laranja", "laranja", "laranja", "laranja"),
    "vermelho": ("vermelho", "vermelha", "vermelhos", "vermelhas"),
    "verde": ("verde", "verde", "verdes", "verdes"),
    "azul": ("azul", "azul", "azuis", "azuis"),
    "roxo": ("roxo", "roxa", "roxos", "roxas"),
    "rosa": ("rosa", "rosa", "rosa", "rosa"),
}

MARCAS: dict[str, str] = {
    "mascara": "tem máscara",
    "sobrancelha": "tem sobrancelha",
    "topete": "tem topete",
    "capuz": "tem capuz",
    "anel_no_olho": "tem anel em volta do olho",
    "pele_nua": "tem a cabeça ou o pescoço sem penas",
    "coleira": "tem coleira",
    "garganta_contrastante": "tem a garganta de outra cor",
    "mancha_no_peito": "tem mancha no peito",
    "listrado": "é listrado",
    "pintado": "é pintado",
    "faixa_na_asa": "tem faixa na asa",
    "cauda_com_branco": "tem branco na cauda",
}

CAUDAS: dict[str, str] = {
    "curta": "tem a cauda curta",
    "longa": "tem a cauda longa",
    "bifurcada": "tem a cauda bifurcada",
    "em_leque": "tem a cauda em leque",
}

# dimensão do bico → (o que diz o degrau acima, o que diz o degrau abaixo)
BICO = {"comprimento": ("mais longo", "mais curto"), "espessura": ("mais grosso", "mais fino")}

RAZAO_TAMANHO = 1.2  # a partir daqui, "é maior"
RAZAO_TAMANHO_BEM = 1.5  # a partir daqui, "é bem maior"


def _cor(cor: str, feminino: bool, plural: bool) -> str:
    formas = CORES.get(cor)
    if formas is None:
        return cor.replace("_", " ")
    return formas[2 * plural + feminino]


def _juntar(itens: Sequence[str]) -> str:
    if len(itens) <= 1:
        return "".join(itens)
    return ", ".join(itens[:-1]) + " e " + itens[-1]


def _diferenca_tamanho(a: Atributos, b: Atributos) -> str | None:
    if not a.comprimento_cm or not b.comprimento_cm:
        return None
    razao = b.comprimento_cm / a.comprimento_cm
    if razao >= RAZAO_TAMANHO_BEM:
        return "é bem maior"
    if razao >= RAZAO_TAMANHO:
        return "é maior"
    if razao <= 1 / RAZAO_TAMANHO_BEM:
        return "é bem menor"
    if razao <= 1 / RAZAO_TAMANHO:
        return "é menor"
    return None


def _diferenca_bico(a: Atributos, b: Atributos, regras_bico: RegrasBico) -> str | None:
    """Só o bico medido (AVONET): o perfil do tipo é genérico demais para comparar duas aves."""
    if a.bico is None or b.bico is None:
        return None
    partes = []
    for dimensao, (acima, abaixo) in BICO.items():
        va, vb = getattr(a.bico, dimensao), getattr(b.bico, dimensao)
        if va is None or vb is None or vb in regras_bico.equivalentes(dimensao, va):
            continue
        escala = regras_bico.arquivo.medidas[dimensao].valores
        degraus = escala.index(vb) - escala.index(va)
        texto = acima if degraus > 0 else abaixo
        partes.append(("bem " if abs(degraus) >= 2 else "") + texto)
    return f"tem o bico {_juntar(partes)}" if partes else None


def _diferenca_cor(a: Atributos, b: Atributos) -> str | None:
    """A primeira parte que as duas fichas descrevem com cores sem nenhuma em comum."""
    cores_a: dict[str, list[str]] = {}
    for item in a.cores_por_parte or []:
        cores_a.setdefault(item.parte, []).append(item.cor)
    cores_b: dict[str, list[str]] = {}
    for item in b.cores_por_parte or []:
        cores_b.setdefault(item.parte, []).append(item.cor)
    for parte in PARTES:
        if parte in cores_a and parte in cores_b and not set(cores_a[parte]) & set(cores_b[parte]):
            artigo, nome, feminino, plural = PARTES[parte]
            cores = [_cor(c, feminino, plural) for c in cores_b[parte][:2]]
            return f"tem {artigo} {nome} {_juntar(cores)}"
    return None


def _diferenca_lista(
    a: list[str] | None, b: list[str] | None, frases: Mapping[str, str]
) -> str | None:
    """Um valor de B que A não tem. Sem o dado em A, não se sabe: nada."""
    if not a or not b:
        return None
    for valor in frases:
        if valor in b and valor not in a:
            return frases[valor]
    return None


def diferencas(a: Atributos, b: Atributos, regras_bico: RegrasBico) -> list[str]:
    """O que B tem de diferente de A: primeiro a cor e as marcas, que é o que a pessoa vê (revisão
    de 29/11, plano_telas.md §10.4); o tamanho e o bico só depois."""
    cor = _diferenca_cor(a, b)
    candidatas = [
        cor,
        _diferenca_lista(a.marcas, b.marcas, MARCAS),
        _diferenca_lista(a.cauda, b.cauda, CAUDAS),
        _diferenca_tamanho(a, b),
        # sem "tem o bico cinza e o bico mais curto": a cor do bico já fala dele
        None if cor and cor.startswith("tem o bico ") else _diferenca_bico(a, b, regras_bico),
    ]
    return [c for c in candidatas if c]


def frase(a: Atributos, b: Atributos, regras_bico: RegrasBico, maximo: int = 2) -> str | None:
    """A diferença que a página mostra depois de "Nome, que ..."; None quando não há."""
    itens = diferencas(a, b, regras_bico)[:maximo]
    if not itens:
        return None
    # "tem o bico mais grosso e a garganta branca", sem repetir o "tem"
    for i in range(1, len(itens)):
        if itens[i].startswith("tem ") and itens[i - 1].startswith("tem "):
            itens[i] = itens[i].removeprefix("tem ")
    return " e ".join(itens)


# ---------------------------------------------------------------------------
# As vizinhas de todas as aves
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Vizinha:
    species_id: str
    nome: str
    diferenca: str
    nota: float | None  # None nas manuais
    origem: str  # "gerada" | "manual"


Semelhanca = Callable[[str, str], float | None]


def vizinhas_de(
    a: Especie,
    especies: Sequence[Especie],
    semelhanca: Semelhanca,
    p: Parametros,
    ranking: Ranking,
    regras_bico: RegrasBico,
) -> list[Vizinha]:
    """As `maximo` de maior nota, acima da mínima e com uma diferença que dê para dizer."""
    obs = observado_da_ficha(a.atributos)
    notas = []
    for b in especies:
        if b.species_id == a.species_id:
            continue
        nota = nota_do_par(
            a, b, semelhanca(a.species_id, b.species_id), p, ranking, regras_bico, obs
        )
        if nota is not None and nota >= p.nota_minima:
            notas.append((nota, b))
    notas.sort(key=lambda x: (-x[0], x[1].species_id))
    saida: list[Vizinha] = []
    for nota, b in notas:
        texto = frase(a.atributos, b.atributos, regras_bico)
        if texto:
            saida.append(Vizinha(b.species_id, b.nome, texto, round(nota, 3), "gerada"))
        if len(saida) == p.maximo:
            break
    return saida


def vizinhas_manuais(
    a: Especie, ids: Sequence[str], por_id: Mapping[str, Especie], regras_bico: RegrasBico
) -> tuple[list[Vizinha], list[str]]:
    """As vizinhas escritas à mão, com a frase do código; devolve também as que faltam."""
    saida, faltam = [], []
    for sid in ids:
        b = por_id.get(sid)
        if b is None:
            faltam.append(sid)
            continue
        texto = frase(a.atributos, b.atributos, regras_bico)
        if texto:  # sem diferença na ficha, nem a manual aparece
            saida.append(Vizinha(b.species_id, b.nome, texto, None, "manual"))
    return saida, faltam


@dataclass
class Resultado:
    vizinhas: dict[str, list[Vizinha]]
    manual_sem_ficha: dict[str, list[str]]  # species_id → vizinhas manuais que não estão na base


def vizinhas_de_todas(
    especies: Sequence[Especie],
    semelhanca: Semelhanca,
    config: ConfigConfusoes,
    ranking: Ranking,
    regras_bico: RegrasBico,
) -> Resultado:
    por_id = {e.species_id: e for e in especies}
    vizinhas: dict[str, list[Vizinha]] = {}
    sem_ficha: dict[str, list[str]] = {}
    for sid in config.manual:
        if sid not in por_id:
            sem_ficha[sid] = [sid]
    for a in sorted(especies, key=lambda e: e.species_id):
        if a.species_id in config.manual:
            lista, faltam = vizinhas_manuais(a, config.manual[a.species_id], por_id, regras_bico)
            if faltam:
                sem_ficha[a.species_id] = faltam
        else:
            lista = vizinhas_de(a, especies, semelhanca, config.parametros, ranking, regras_bico)
        vizinhas[a.species_id] = lista
    return Resultado(vizinhas, sem_ficha)


# ---------------------------------------------------------------------------
# Arquivo gerado e amostra para a revisão
# ---------------------------------------------------------------------------


def para_yaml(resultado: Resultado, config: ConfigConfusoes, gerado_em: str) -> dict:
    return {
        "versao_config": config.versao,
        "gerado_em": gerado_em,
        "especies": {
            sid: [
                {
                    "species_id": v.species_id,
                    "nome": v.nome,
                    "diferenca": v.diferenca,
                    "origem": v.origem,
                    **({"nota": v.nota} if v.nota is not None else {}),
                }
                for v in lista
            ]
            for sid, lista in resultado.vizinhas.items()
            if lista
        },
    }


def escolher_amostra(
    especies: Sequence[Especie],
    vistas: Mapping[str, int],
    fora: set[str],
    amostra: ConfigAmostra,
) -> list[tuple[str, str]]:
    """(species_id, "vista" | "sorteada"): as mais vistas nos casos e sessões e um sorteio.

    As de `fora` (as 15 aves de D a F, com as fichas congeladas) nunca entram."""
    elegiveis = sorted(e.species_id for e in especies if e.species_id not in fora)
    mais_vistas = sorted((s for s in elegiveis if vistas.get(s)), key=lambda s: (-vistas[s], s))[
        : amostra.vistas
    ]
    resto = [s for s in elegiveis if s not in set(mais_vistas)]
    sorteadas = random.Random(amostra.semente).sample(resto, min(amostra.sorteadas, len(resto)))
    return [(s, "vista") for s in mais_vistas] + [(s, "sorteada") for s in sorted(sorteadas)]


COLUNAS_AMOSTRA = [
    "grupo",
    "ave",
    "species_id",
    "posicao",
    "vizinha",
    "vizinha_id",
    "origem",
    "nota",
    "diferenca",
    "avaliacao",
    "observacao",
]


def linhas_amostra(
    escolhidas: Sequence[tuple[str, str]],
    resultado: Resultado,
    por_id: Mapping[str, Especie],
) -> list[dict[str, str]]:
    linhas = []
    for sid, grupo in escolhidas:
        lista = resultado.vizinhas.get(sid) or []
        base = {
            "grupo": grupo,
            "ave": por_id[sid].nome,
            "species_id": sid,
            "avaliacao": "",
            "observacao": "",
        }
        if not lista:
            linhas.append(base | {"posicao": "0", "vizinha": "(nenhuma)"})
        for i, v in enumerate(lista, 1):
            linhas.append(
                base
                | {
                    "posicao": str(i),
                    "vizinha": v.nome,
                    "vizinha_id": v.species_id,
                    "origem": v.origem,
                    "nota": "" if v.nota is None else f"{v.nota:.2f}",
                    "diferenca": v.diferenca,
                }
            )
    return linhas
