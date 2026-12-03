"""Teto do "retrato falado" (NA1, BACKLOGS.md §3.8), sem construir a tela.

Simula uma pessoa que preenche o retrato inteiro: o tamanho, a cor de cada parte do corpo, as
marcas, a cauda e o bico (as perguntas de `config/conversa.yaml`, todas de uma vez, em vez de 3
escolhidas pelo código). As respostas vêm da ficha da espécie certa, com o ruído calibrado
pelos formulários (resposta que conflita com a ficha e "não sei", `simulacao.conflito` e
`simulacao.nao_sei`), como no `simular --calibrado`; a parte que a ficha não tem fica "não vi".

Cenários, nos mesmos casos (o top 3 de cada um, média de 3 sementes, IC 95% por espécie):

- `texto+retrato`: a descrição (vetor, sugestões do c04 e atributos do c01, tudo do cache) e
  o retrato completo;
- `texto+retrato_metade`: idem, com cada item do retrato preenchido com chance de 50%;
- `so_retrato`: sem a descrição; o vetor é o de uma frase montada com as respostas, e não há
  sugestões do c04 (que pediriam chamadas pagas);
- `so_retrato_metade`.

É um teto otimista: a pessoa "vê" a ficha, então o retrato nunca contradiz a ficha além do
ruído medido. Se nem o teto passar bem da conversa de hoje, o problema está nas fichas.

Fase A do plano_retrato.md (§3.2): `--conversa config/experimentos/conversa_retrato.yaml` põe a
silhueta e a cauda medida entre os itens do retrato, e `--ranking` escolhe os pesos e a collection
das fichas (`config/experimentos/ranking_retrato_*.yaml`). A pessoa simulada responde sempre pela
`species`. `--cenarios so_retrato,so_retrato_metade` pula os cenários com texto.

Uso: poetry run python scripts/teto_retrato.py [--uso teste] [--tsv reports/retrato/teto.tsv]
         [--conversa <yaml>] [--ranking <yaml>] [--cenarios a,b]
Custo: só os embeddings das frases do `so_retrato` que ainda não estão no cache (frações de
centavo); o c01 e o c04 saem do cache das medições do ciclo 1.
"""

from __future__ import annotations

import argparse
import csv
import random
from collections import defaultdict
from pathlib import Path

from avesrag_assistant import vocabulario
from avesrag_assistant.avaliacao.casos import carregar_casos, conferir_no_banco
from avesrag_assistant.avaliacao.protocolo import intervalo_por_especie
from avesrag_assistant.avaliacao.rodar import posicao
from avesrag_assistant.avaliacao.simulacao import Passo, frase_da_resposta, responder
from avesrag_assistant.busca.cache import criar_cache
from avesrag_assistant.busca.modelos import AtributosObservados, Consulta
from avesrag_assistant.busca.pontuacao import carregar_ranking
from avesrag_assistant.busca.retriever import buscar, carregar_fichas
from avesrag_assistant.cli import (
    _caminho_ranking,
    _com_extrator,
    _prior_do_ranking,
    _sugeridas_dos_casos,
    _sugestor_de,
)
from avesrag_assistant.conversa.config import carregar_conversa
from avesrag_assistant.conversa.perguntas import aplicar_resposta, opcoes
from avesrag_assistant.db import get_db
from avesrag_assistant.llm.sugestor import indice_da_base
from avesrag_assistant.settings import get_settings

SEMENTES = (0, 1, 2)
CENARIOS = ("texto+retrato", "texto+retrato_metade", "so_retrato", "so_retrato_metade")


def preencher(atributos, ficha, conversa, voc, regras, rng, chance, silhueta=None):
    """O retrato: todas as perguntas possíveis, cada uma respondida com a `chance`."""
    passos = []
    for pergunta in list(opcoes(conversa.perguntas, atributos)):
        if rng.random() >= chance:
            continue
        resposta, tipo = responder(
            pergunta,
            ficha,
            regras,
            conversa.simulacao,
            rng,
            calibrado=True,
            vocabulario=voc,
            silhueta=silhueta,
        )
        passos.append(Passo(pergunta.chave, 0.0, resposta, tipo))
        atributos = aplicar_resposta(atributos, pergunta, resposta, voc, regras, silhueta)
    return atributos, passos


def _frase(passo, silhueta):
    """A frase do passo, com o rótulo em português da silhueta ("garça ou socó")."""
    if passo.pergunta == "silhueta" and passo.resposta:
        return "parecia um(a): " + ", ".join(silhueta.rotulo(v) for v in passo.resposta)
    return frase_da_resposta(passo)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--uso", default="teste")
    ap.add_argument("--tsv", type=Path, default=Path("reports/retrato/teto.tsv"))
    ap.add_argument("--conversa", type=Path, default=None)
    ap.add_argument("--ranking", type=Path, default=None)
    ap.add_argument("--cenarios", default=",".join(CENARIOS))
    args = ap.parse_args()
    cenarios = [c for c in args.cenarios.split(",") if c]
    if desconhecidos := set(cenarios) - set(CENARIOS):
        ap.error(f"cenários desconhecidos: {sorted(desconhecidos)}")

    settings = get_settings()
    voc, regras = vocabulario.carregar()
    silhueta = vocabulario.carregar_silhueta()
    ranking = carregar_ranking(_caminho_ranking(settings, args.ranking))
    conversa = carregar_conversa(args.conversa or settings.CONFIG_DIR / "conversa.yaml", voc)
    casos = [
        c
        for c in carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras)
        if c.uso == args.uso and c.origem == "foto"
    ]
    db = get_db()
    inalcancaveis = conferir_no_banco(db, casos).inalcancaveis
    casos = [c for c in casos if c.esperada not in inalcancaveis]
    cache = criar_cache(settings)
    prior = _prior_do_ranking(settings, ranking)
    if any(c.startswith("texto") for c in cenarios):
        casos_ext, recusados = _com_extrator(settings, voc, regras, casos, True)
        sugestor = _sugestor_de(settings, voc, regras, None)
        sugeridas = _sugeridas_dos_casos(sugestor, casos_ext, indice_da_base(db), None, 0)
        vetores = dict(
            zip([c.id for c in casos], cache.vetores([c.descricao for c in casos]), strict=True)
        )
    else:  # só o retrato: a descrição não entra, e nada de c01 nem c04
        casos_ext, recusados, sugeridas, vetores = casos, set(), {}, {}
    fichas = carregar_fichas(db, sorted({c.esperada for c in casos}))
    k = ranking.vetor.especies

    def candidatas(descricao, atributos, vetor, sugs):
        consulta = Consulta.model_construct(descricao=descricao, atributos=atributos, recusadas=[])
        return buscar(db, consulta, vetor, ranking, regras, conversa.busca.modo, k=k,
                      sugeridas=sugs, prior=prior)  # fmt: skip

    linhas = []
    for caso in casos_ext:
        if caso.id in recusados:
            continue
        ficha = fichas[caso.esperada].atributos
        for semente in SEMENTES:
            for cenario in cenarios:
                rng = random.Random(f"retrato:{semente}:{caso.id}:{cenario}")
                chance = 0.5 if cenario.endswith("metade") else 1.0
                if cenario.startswith("texto"):
                    atributos, _ = preencher(caso.atributos, ficha, conversa, voc, regras, rng,
                                             chance, silhueta)  # fmt: skip
                    cands = candidatas(
                        caso.descricao, atributos, vetores[caso.id], sugeridas.get(caso.id, ())
                    )
                else:
                    vazio = AtributosObservados.model_construct()
                    atributos, passos = preencher(vazio, ficha, conversa, voc, regras, rng, chance,
                                                  silhueta)  # fmt: skip
                    frases = [f for f in (_frase(p, silhueta) for p in passos) if f]
                    texto = "Ave. " + "; ".join(frases) + "." if frases else "Ave."
                    cands = candidatas(texto, atributos, cache.vetor(texto), ())
                p = posicao(cands, caso.esperada)
                linhas.append([cenario, semente, caso.id, caso.esperada, "" if p is None else p])

    args.tsv.parent.mkdir(parents=True, exist_ok=True)
    with args.tsv.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(["cenario", "semente", "caso", "esperada", "posicao"])
        w.writerows(linhas)

    print(f"{len(casos_ext)} casos ({args.uso}, origem foto), {len(recusados)} recusados pelo c01")
    grupos = (
        (("D a F", "p"), ("T1 a T3", "t"), ("todos", ""))
        if args.uso == "teste"
        else ((args.uso, ""),)
    )
    for nome, pre in grupos:
        for cenario in cenarios:
            por_caso = defaultdict(list)
            for c, _s, cid, esp, p in linhas:
                if c == cenario and cid.startswith(pre):
                    por_caso[(cid, esp)].append(1.0 if p != "" and p <= 3 else 0.0)
            valores = [(esp, sum(v) / len(v)) for (_, esp), v in por_caso.items()]
            i = intervalo_por_especie(valores)
            if i:
                print(f"  {nome:<8} {cenario:<22} top3 {i.formatar()}")
    print(f"tsv: {args.tsv}")


if __name__ == "__main__":
    main()
