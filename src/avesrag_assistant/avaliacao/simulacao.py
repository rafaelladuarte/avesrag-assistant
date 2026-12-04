"""Usuário simulado: mede as perguntas sem pessoas (plano_assistant2.md §4.3, E4).

Para cada caso, a busca roda com a descrição e os atributos anotados; o código
escolhe a pergunta (`conversa.perguntas.escolher`), e o "usuário" responde com
o que está na ficha da espécie esperada, sem passar pelo LLM: o atributo entra
direto no estado. Nos atributos de `simulacao.um_valor` (onde estava, ambiente,
bico, tamanho), a resposta é um valor sorteado entre os da ficha; nos outros,
todos. Se a ficha não tem o dado, a resposta é "não sei". Depois de
cada resposta, a busca roda de novo. O resultado é a posição da esperada depois
de 0, 1, ..., `perguntas.maximo` perguntas; quando não há pergunta útil, a
posição fica a mesma até o fim.

Dois ruídos, e o sorteio é determinístico (a semente e o id do caso):

- **simples** (`ruido`): com essa probabilidade, uma resposta de cor troca uma
  das cores por uma vizinha (`simulacao.vizinhas`), e a de outro atributo vira
  "não sei";
- **calibrado** (`calibrado=True`): com a taxa de `simulacao.conflito` do
  atributo, medida nos formulários, a resposta é um valor que CONFLITA com a
  ficha (a cor vizinha que a ficha não tem, a faixa de tamanho ou de bico ao
  lado, outro valor do vocabulário); com `simulacao.nao_sei`, "não sei".

Com `resugerir` (H2 do `plano_recall_c04.md`), depois da última resposta o `c04` é chamado
de novo com a descrição e as respostas numa frase (`texto_com_respostas`), e a busca final usa
as sugestões novas; as posições antes disso ficam iguais. As respostas vêm da ficha da espécie
certa, então o ganho medido é um teto.

O relatório mostra também, por atributo, quantas respostas fizeram a esperada
subir ou cair, e quantos casos saíram do top 3 por causa das perguntas.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from pymongo.database import Database

from avesrag_assistant.avaliacao.casos import Caso
from avesrag_assistant.avaliacao.protocolo import TOP_META, acerto, intervalo_por_especie
from avesrag_assistant.avaliacao.rodar import posicao
from avesrag_assistant.busca.cache import CacheEmbeddings
from avesrag_assistant.busca.modelos import Consulta
from avesrag_assistant.busca.pontuacao import Ranking
from avesrag_assistant.busca.retriever import buscar, carregar_fichas
from avesrag_assistant.comum.modelos import Atributos
from avesrag_assistant.comum.regras_silhueta import RegrasSilhueta
from avesrag_assistant.comum.vocabulario import RegrasBico, Vocabulario
from avesrag_assistant.conversa.config import ConfigConversa, ConfigSimulacao
from avesrag_assistant.conversa.perguntas import (
    Pergunta,
    aplicar_resposta,
    escolher,
    valores_da_ficha,
)

NAO_SEI = "não sei"
# O que aconteceu com a resposta: "" (pela ficha), "vizinha", "conflito" ou "nao_sei".
Ruido = str


@dataclass
class Passo:
    pergunta: str  # a chave da pergunta (cores_por_parte:barriga, bico:comprimento, ...)
    ganho: float
    resposta: list[str]  # vazia = "não sei"
    ruido: Ruido = ""


@dataclass
class Simulado:
    caso: Caso
    posicoes: list[int | None] = field(default_factory=list)  # depois de 0, 1, ... perguntas
    passos: list[Passo] = field(default_factory=list)


def _universo(
    pergunta: Pergunta,
    vocabulario: Vocabulario,
    regras_bico: RegrasBico,
    silhueta: RegrasSilhueta | None = None,
) -> list[str]:
    """Os valores possíveis da resposta, na ordem do vocabulário (ou das regras do retrato)."""
    if pergunta.atributo in ("silhueta", "forma"):
        if silhueta is None:
            raise ValueError("a silhueta e a forma precisam das regras de silhueta")
        if pergunta.atributo == "silhueta":
            return silhueta.valores()
        return list(getattr(silhueta.arquivo.medidas, pergunta.parte).valores)
    if pergunta.atributo == "cores_por_parte":
        return vocabulario.valores("cores")
    if pergunta.atributo == "bico":
        return list(regras_bico.arquivo.dimensoes[pergunta.parte])
    return vocabulario.valores(pergunta.atributo)


ORDENADOS = ("tamanho", "bico", "forma")  # a faixa ao lado é o erro mais provável


def valor_conflitante(
    pergunta: Pergunta,
    da_ficha: Sequence[str],
    vocabulario: Vocabulario,
    regras_bico: RegrasBico,
    config: ConfigSimulacao,
    rng: random.Random,
    silhueta: RegrasSilhueta | None = None,
) -> str | None:
    """Um valor que conflita com a ficha, parecido com um erro de verdade; None se não há."""
    universo = _universo(pergunta, vocabulario, regras_bico, silhueta)
    fora = [v for v in universo if v not in da_ficha]
    if not fora:
        return None
    perto: list[str] = []
    if pergunta.atributo == "cores_por_parte":
        perto = [v for cor in da_ficha for v in config.vizinhas_de(cor) if v in fora]
    elif pergunta.atributo in ORDENADOS:
        indices = [universo.index(v) for v in da_ficha if v in universo]
        perto = [universo[j] for i in indices for j in (i - 1, i + 1) if 0 <= j < len(universo)]
        perto = [v for v in perto if v in fora]
    return rng.choice(sorted(set(perto)) or fora)


PARTES_LEGIVEIS = {
    "cabeca": "cabeça",
    "dorso": "costas",
    "olho": "olho",
    "garganta": "garganta",
    "peito": "peito",
    "barriga": "barriga",
    "asas": "asas",
    "cauda": "cauda",
    "bico": "bico",
    "pernas": "pernas",
}
ATRIBUTOS_LEGIVEIS = {
    "onde_estava": "onde estava",
    "o_que_fazia": "o que fazia",
    "silhueta": "parecia um(a)",
}


def _legivel(valor: str) -> str:
    return valor.replace("_", " ")


def frase_da_resposta(passo: Passo) -> str | None:
    """A resposta de um passo numa frase curta; None para "não sei"."""
    if not passo.resposta:
        return None
    valores = ", ".join(_legivel(v) for v in passo.resposta)
    atributo, _, detalhe = passo.pergunta.partition(":")
    if atributo == "cores_por_parte":
        return f"{PARTES_LEGIVEIS.get(detalhe, _legivel(detalhe))}: {valores}"
    if atributo == "bico":
        return f"bico: {valores}"
    if atributo == "forma":
        return f"{PARTES_LEGIVEIS.get(detalhe, _legivel(detalhe))}: {valores}"
    return f"{ATRIBUTOS_LEGIVEIS.get(atributo, _legivel(atributo))}: {valores}"


def texto_com_respostas(descricao: str, passos: Sequence[Passo]) -> str | None:
    """A descrição mais as respostas às perguntas; None se nenhuma resposta acrescentou nada."""
    frases = [f for f in (frase_da_resposta(p) for p in passos) if f]
    if not frases:
        return None
    return f"{descricao.strip()}\nRespostas a perguntas sobre a ave: {'; '.join(frases)}."


Resugerir = Callable[[str], Sequence[str]]  # texto → species_id sugeridos


def responder(
    pergunta: Pergunta,
    ficha: Atributos,
    regras_bico: RegrasBico,
    config: ConfigSimulacao,
    rng: random.Random,
    ruido: float = 0.0,
    calibrado: bool = False,
    vocabulario: Vocabulario | None = None,
    silhueta: RegrasSilhueta | None = None,
) -> tuple[list[str], Ruido]:
    """A resposta (vazia = "não sei") e o ruído que houve ("" se nenhum).

    `silhueta`: as regras do retrato, para o ruído da silhueta e da forma."""
    valores = valores_da_ficha(pergunta, ficha, regras_bico)
    if not valores:
        return [], ""  # a ficha não tem o dado
    if calibrado:
        if vocabulario is None:
            raise ValueError("o ruído calibrado precisa do vocabulário")
        sorteio = rng.random()
        taxa = config.taxa_conflito(pergunta.atributo)
        if sorteio < taxa:
            errado = valor_conflitante(
                pergunta, valores, vocabulario, regras_bico, config, rng, silhueta
            )
            if errado is not None:
                return [errado], "conflito"
        elif sorteio < taxa + config.nao_sei:
            return [], "nao_sei"
    if pergunta.atributo in config.um_valor:
        valores = [rng.choice(valores)]
    if calibrado or not ruido or rng.random() >= ruido:
        return valores, ""
    if pergunta.atributo == "cores_por_parte":
        i = rng.randrange(len(valores))
        vizinhas = config.vizinhas_de(valores[i])
        if vizinhas:
            trocada = [*valores[:i], rng.choice(vizinhas), *valores[i + 1 :]]
            return list(dict.fromkeys(trocada)), "vizinha"
    return [], "nao_sei"


def simular_caso(
    db: Database,
    caso: Caso,
    vetor: list[float],
    ranking: Ranking,
    vocabulario: Vocabulario,
    regras_bico: RegrasBico,
    conversa: ConfigConversa,
    ate: int,
    sugeridas: Sequence[str] = (),
    ruido: float = 0.0,
    semente: int = 0,
    calibrado: bool = False,
    prior: Callable[[str], float] | None = None,
    resugerir: Resugerir | None = None,
) -> Simulado:
    perguntas = conversa.perguntas
    rng = random.Random(f"{semente}:{caso.id}")
    # O usuário simulado responde sempre pela `species`, mesmo com `ranking.fichas` de
    # experimento: com a mesma ficha na resposta e na pontuação, a variante ganharia de si mesma.
    ficha_certa = carregar_fichas(db, [caso.esperada])[caso.esperada].atributos
    atributos = caso.atributos
    feitas: list[str] = []
    res = Simulado(caso=caso)
    while True:
        consulta = Consulta.model_construct(
            descricao=caso.descricao, atributos=atributos, recusadas=[]
        )
        candidatas = buscar(
            db,
            consulta,
            vetor,
            ranking,
            regras_bico,
            conversa.busca.modo,
            k=ate,
            sugeridas=sugeridas,
            prior=prior,
        )
        res.posicoes.append(posicao(candidatas, caso.esperada))
        if len(feitas) == perguntas.maximo:
            break
        primeiras = candidatas[: perguntas.candidatas]
        fichas = carregar_fichas(db, [c.species_id for c in primeiras], ranking.fichas)
        escolha = escolher(
            [(c.nota_final, fichas[c.species_id].atributos) for c in primeiras],
            atributos,
            perguntas,
            regras_bico,
            feitas,
        )
        if escolha is None:  # nenhuma pergunta útil: a posição fica a mesma
            faltam = perguntas.maximo - len(feitas)
            texto = texto_com_respostas(caso.descricao, res.passos) if resugerir else None
            if texto is not None and faltam:
                sugeridas = list(resugerir(texto))
                final = buscar(
                    db,
                    consulta,
                    vetor,
                    ranking,
                    regras_bico,
                    conversa.busca.modo,
                    k=ate,
                    sugeridas=sugeridas,
                    prior=prior,
                )
                res.posicoes += [res.posicoes[-1]] * (faltam - 1)
                res.posicoes.append(posicao(final, caso.esperada))
            else:
                res.posicoes += [res.posicoes[-1]] * faltam
            break
        resposta, tipo = responder(
            escolha.pergunta,
            ficha_certa,
            regras_bico,
            conversa.simulacao,
            rng,
            ruido,
            calibrado,
            vocabulario,
        )
        feitas.append(escolha.pergunta.chave)
        res.passos.append(Passo(escolha.pergunta.chave, escolha.ganho, resposta, tipo))
        atributos = aplicar_resposta(
            atributos, escolha.pergunta, resposta, vocabulario, regras_bico
        )
        if resugerir is not None and len(feitas) == perguntas.maximo:
            texto = texto_com_respostas(caso.descricao, res.passos)
            if texto is not None:
                sugeridas = list(resugerir(texto))
    return res


def simular(
    db: Database,
    casos: Sequence[Caso],
    cache: CacheEmbeddings,
    ranking: Ranking,
    vocabulario: Vocabulario,
    regras_bico: RegrasBico,
    conversa: ConfigConversa,
    sugeridas: Mapping[str, Sequence[str]] | None = None,
    ruido: float = 0.0,
    semente: int = 0,
    calibrado: bool = False,
    recusados: frozenset[str] = frozenset(),
    prior: Callable[[str], float] | None = None,
    resugerir: Resugerir | None = None,
) -> list[Simulado]:
    """Os casos alcançáveis já filtrados pelo chamador; posições até `vetor.especies`.

    `recusados`: casos que o `c01` marcou como fora do escopo (`--extrator`); ficam sem
    posição do começo ao fim, como erro.
    """
    vetores = cache.vetores([c.descricao for c in casos])
    vazias = [None] * (conversa.perguntas.maximo + 1)
    return [
        Simulado(caso=caso, posicoes=list(vazias))
        if caso.id in recusados
        else simular_caso(
            db,
            caso,
            vetor,
            ranking,
            vocabulario,
            regras_bico,
            conversa,
            ranking.vetor.especies,
            (sugeridas or {}).get(caso.id, ()),
            ruido,
            semente,
            calibrado,
            prior,
            resugerir,
        )
        for caso, vetor in zip(casos, vetores, strict=True)
    ]


# ---------------------------------------------------------------------------
# Relatório
# ---------------------------------------------------------------------------

GRUPOS = {
    "pessoas": lambda s: s.caso.origem == "foto",
    "outros": lambda s: s.caso.origem != "foto",
    "todos": lambda s: True,
}
TOPS = (1, 3, 5, 10)


def tabela(simulados: Sequence[Simulado]) -> list[str]:
    """Top 1, 3 e 10 por grupo, depois de 0, 1, ... perguntas."""
    n_passos = max((len(s.posicoes) for s in simulados), default=0)
    linhas = [
        f"{'grupo':<8} {'n':>3} {'perguntas':>9}" + "".join(f" {'top' + str(k):>6}" for k in TOPS)
    ]
    for grupo, filtro in GRUPOS.items():
        sims = [s for s in simulados if filtro(s)]
        if not sims:
            continue
        for i in range(n_passos):
            pos = [s.posicoes[i] for s in sims]
            tops = "".join(
                f" {sum(1 for p in pos if p is not None and p <= k) / len(pos):>6.0%}" for k in TOPS
            )
            linhas.append(f"{grupo:<8} {len(sims):>3} {i:>9}{tops}")
    return linhas


def _pos(p: int | None) -> float:
    return math.inf if p is None else p


def resumo_perguntas(simulados: Sequence[Simulado]) -> list[str]:
    """Por atributo: quantas perguntas, "não sei", conflitos e o efeito na esperada.

    A resposta "ajudou" se a esperada subiu depois dela e "atrapalhou" se caiu.
    """
    contagem: dict[str, list[int]] = {}
    for s in simulados:
        for i, p in enumerate(s.passos):
            atributo = p.pergunta.split(":")[0]
            c = contagem.setdefault(atributo, [0, 0, 0, 0, 0])
            antes, depois = _pos(s.posicoes[i]), _pos(s.posicoes[i + 1])
            c[0] += 1
            c[1] += not p.resposta
            c[2] += p.ruido == "conflito"
            c[3] += depois < antes
            c[4] += depois > antes
    return [
        f"{atributo}: {n} pergunta(s), {nao_sei} {NAO_SEI}, {conflito} conflitando; "
        f"ajudou {ajudou}, atrapalhou {atrapalhou}"
        for atributo, (n, nao_sei, conflito, ajudou, atrapalhou) in sorted(
            contagem.items(), key=lambda x: -x[1][0]
        )
    ]


def entradas_e_saidas(simulados: Sequence[Simulado], k: int = TOP_META) -> tuple[int, int]:
    """Quantos casos entraram no top k com as perguntas e quantos saíram dele."""
    entraram = saiu = 0
    for s in simulados:
        antes, depois = _pos(s.posicoes[0]), _pos(s.posicoes[-1])
        entraram += antes > k >= depois
        saiu += depois > k >= antes
    return entraram, saiu


def linhas_tsv(simulados: Sequence[Simulado]) -> list[list[str]]:
    n_passos = max((len(s.posicoes) for s in simulados), default=0)
    cab = ["caso", "esperada", "origem", *(f"pos_{i}" for i in range(n_passos)), "perguntas"]
    linhas = [cab]
    for s in simulados:
        passos = " | ".join(
            f"{p.pergunta}={','.join(p.resposta) or NAO_SEI}{f' ({p.ruido})' if p.ruido else ''}"
            for p in s.passos
        )
        pos = ["" if p is None else str(p) for p in s.posicoes]
        linhas.append([s.caso.id, s.caso.esperada, s.caso.origem, *pos, passos])
    return linhas


def tabela_sementes(por_semente: Mapping[int, Sequence[Simulado]], k: int = TOP_META) -> list[str]:
    """Top k por grupo e número de perguntas com várias sementes (plano_ciclo1.md §3.4).

    Mostra a média das sementes, a pior e a melhor, e o intervalo de 95% por bootstrap
    por espécie sobre o acerto médio de cada caso entre as sementes.
    """
    sementes = sorted(por_semente)
    if not sementes:
        return []
    base = por_semente[sementes[0]]
    n_passos = max((len(s.posicoes) for s in base), default=0)
    por_caso = {sem: {s.caso.id: s for s in por_semente[sem]} for sem in sementes}
    linhas = [
        f"{len(sementes)} sementes ({', '.join(map(str, sementes))}): top{k} médio, pior e melhor "
        "semente, e o intervalo de 95% por espécie"
    ]
    for grupo, filtro in GRUPOS.items():
        casos = [s.caso for s in base if filtro(s)]
        if not casos:
            continue
        for i in range(n_passos):
            taxas = [
                sum(acerto(por_caso[sem][c.id].posicoes[i], k) for c in casos) / len(casos)
                for sem in sementes
            ]
            valores = [
                (
                    c.esperada,
                    sum(acerto(por_caso[sem][c.id].posicoes[i], k) for sem in sementes)
                    / len(sementes),
                )
                for c in casos
            ]
            ic = intervalo_por_especie(valores)
            linhas.append(
                f"{grupo:<8} {len(casos):>3} {i:>2} perguntas: {sum(taxas) / len(taxas):.0%} "
                f"(sementes {min(taxas):.0%} a {max(taxas):.0%}); {ic.formatar() if ic else '-'}"
            )
    return linhas


def linhas_tsv_sementes(por_semente: Mapping[int, Sequence[Simulado]]) -> list[list[str]]:
    """O TSV com uma linha por caso e semente (a coluna `semente` vem primeiro)."""
    saida: list[list[str]] = []
    for sem in sorted(por_semente):
        linhas = linhas_tsv(por_semente[sem])
        if not saida:
            saida.append(["semente", *linhas[0]])
        saida += [[str(sem), *linha] for linha in linhas[1:]]
    return saida
