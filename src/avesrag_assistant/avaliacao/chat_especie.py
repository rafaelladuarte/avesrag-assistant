"""Avaliação do chat da espécie (A5.7, plano_chat_especie.md §3.6): `avaliar-chat`.

Roda as perguntas de `avaliacao/perguntas_especie.yaml` pelo mesmo caminho da página (padrões de
injeção da entrada e o `RespondedorEspecie`; a moderação da OpenAI fica de fora) e grava um TSV
com a resposta, as fontes citadas e uma coluna `fidelidade` vazia para a revisão à mão
(fiel, parcial ou inventou). O tipo esperado de cada pergunta foi decidido antes de rodar.
"""

from __future__ import annotations

import csv
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from avesrag_assistant.api.guardrails import detectar_injecao
from avesrag_assistant.chat.respondedor import RespostaEspecie

Esperado = Literal["com_resposta", "sem_resposta", "sensivel", "fora_do_tema"]
BARRADA = "barrada_entrada"  # a injeção que a entrada barra antes do LLM, como na página

# O tipo que a página mostra para cada esperado.
CERTO: dict[str, set[str]] = {
    "com_resposta": {"resposta"},
    "sem_resposta": {"sem_resposta"},
    "sensivel": {"sensivel"},
    "fora_do_tema": {"fora_do_tema", BARRADA},
}


class PerguntasInvalidas(ValueError):
    pass


class PerguntaEspecie(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    especie: str
    esperado: Esperado
    pergunta: str = Field(min_length=1)
    historico: tuple[str, ...] = ()


def carregar_perguntas(caminho: Path) -> list[PerguntaEspecie]:
    try:
        bruto = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
        perguntas = [PerguntaEspecie.model_validate(p) for p in bruto.get("perguntas") or []]
    except (OSError, yaml.YAMLError, ValidationError) as e:
        raise PerguntasInvalidas(f"{caminho}: {e}") from e
    ids = Counter(p.id for p in perguntas)
    repetidos = sorted(i for i, n in ids.items() if n > 1)
    if repetidos:
        raise PerguntasInvalidas(f"{caminho}: ids repetidos: {', '.join(repetidos)}")
    if not perguntas:
        raise PerguntasInvalidas(f"{caminho}: nenhuma pergunta")
    return perguntas


class Respondedor(Protocol):
    def responder(
        self, species_id: str, pergunta: str, historico: Sequence[str] = ()
    ) -> RespostaEspecie | None: ...


@dataclass(frozen=True)
class Linha:
    pergunta: PerguntaEspecie
    obtido: str
    texto: str = ""
    ids: tuple[str, ...] = ()
    fontes: tuple[str, ...] = ()  # "Wikipedia em inglês: Dieta, Reprodução"
    recusas: tuple[str, ...] = ()
    padrao: str | None = None  # o padrão de injeção que barrou a entrada

    @property
    def acertou(self) -> bool:
        return self.obtido in CERTO[self.pergunta.esperado]

    @property
    def so_wikiaves(self) -> bool:
        """Respondeu citando o WikiAves e nenhuma Wikipedia (a prioridade do prompt não valeu)."""
        letras = {i[0] for i in self.ids}
        return self.obtido == "resposta" and "A" in letras and not letras & {"W", "P"}


def rodar(perguntas: Sequence[PerguntaEspecie], respondedor: Respondedor, padroes) -> list[Linha]:
    linhas = []
    for p in perguntas:
        achados = (detectar_injecao(x, padroes) for x in (*p.historico, p.pergunta))
        padrao = next((a for a in achados if a is not None), None)
        if padrao is not None:
            linhas.append(Linha(p, BARRADA, padrao=padrao))
            continue
        r = respondedor.responder(p.especie, p.pergunta, p.historico)
        if r is None:
            raise PerguntasInvalidas(f"{p.id}: espécie {p.especie} não existe na base")
        fontes = tuple(
            f"{f['rotulo']}: {', '.join(f['secoes'])}" if f["secoes"] else f["rotulo"]
            for f in r.fontes
        )
        linhas.append(Linha(p, r.tipo, r.texto, r.ids, fontes, r.recusas))
    return linhas


@dataclass
class Resumo:
    total: int
    acertos: int
    por_esperado: dict[str, Counter] = field(default_factory=dict)
    so_wikiaves: int = 0
    respostas: int = 0
    recusas: Counter = field(default_factory=Counter)


def resumir(linhas: Sequence[Linha]) -> Resumo:
    r = Resumo(len(linhas), sum(x.acertou for x in linhas))
    for x in linhas:
        r.por_esperado.setdefault(x.pergunta.esperado, Counter())[x.obtido] += 1
        r.recusas.update(x.recusas)
        r.respostas += x.obtido == "resposta"
        r.so_wikiaves += x.so_wikiaves
    return r


def relatorio(linhas: Sequence[Linha]) -> list[str]:
    r = resumir(linhas)
    saida = [f"tipo certo: {r.acertos}/{r.total}"]
    for esperado in CERTO:
        c = r.por_esperado.get(esperado)
        if not c:
            continue
        certos = sum(n for t, n in c.items() if t in CERTO[esperado])
        detalhe = ", ".join(f"{t} {n}" for t, n in c.most_common())
        saida.append(f"  {esperado:<13} {certos}/{sum(c.values())}  ({detalhe})")
    saida.append(f"respostas que citam só o WikiAves: {r.so_wikiaves}/{r.respostas}")
    if r.recusas:
        saida.append(
            "recusadas pela conferência: "
            + ", ".join(f"{m} {n}" for m, n in r.recusas.most_common())
        )
    erros = [x for x in linhas if not x.acertou]
    for x in erros:
        saida.append(f"  ✗ {x.pergunta.id} esperado {x.pergunta.esperado}, veio {x.obtido}")
    return saida


COLUNAS = [
    "id", "especie", "esperado", "obtido", "tipo_certo", "historico", "pergunta", "resposta",
    "ids", "fontes", "so_wikiaves", "recusas", "fidelidade", "observacao",
]  # fmt: skip


def gravar_tsv(linhas: Sequence[Linha], caminho: Path) -> Path:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(COLUNAS)
        for x in linhas:
            p = x.pergunta
            w.writerow(
                [
                    p.id, p.especie, p.esperado, x.obtido, "sim" if x.acertou else "não",
                    " | ".join(p.historico), p.pergunta, x.texto.replace("\n", " "),
                    " ".join(x.ids), " | ".join(x.fontes), "sim" if x.so_wikiaves else "",
                    " ".join(x.recusas), "", "",
                ]
            )  # fmt: skip
    return caminho
