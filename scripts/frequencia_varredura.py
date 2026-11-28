"""Varredura do prior de frequência do B16 (plano_frequencia.md, etapas 3 e 4; plano_ciclo2.md, etapa 3).

Só a calibração e só o cache: o `c01` (extrator de produção), o `c04` (as sugestões do
`gpt-6-luna`) e os embeddings saem do cache, com o fornecedor e o embedder bloqueados. A base
é o ranking de produção (1.5): nada do AS8 nem do AS7 foi adotado (plano_ciclo2.md §10).

    poetry run python scripts/frequencia_varredura.py avaliar
    poetry run python scripts/frequencia_varredura.py simular --combinacao 0.2:ebird_udi:log ...

- **avaliar**: as 30 combinações (pesos 0; 0,1; 0,2; 0,3; 0,5 × fontes `ebird_udi`,
  `wikiaves_fotos`, `mistura` × métodos `log`, `posto`), sem perguntas, com o top 3 das
  pessoas, a diferença pareada contra o peso 0 e o top 3 por faixa de popularidade.
- **simular**: as combinações pedidas, com 3 sementes e ruído calibrado, gravando um TSV por
  combinação em `reports/frequencia/` no formato do `simular` (para o `comparar` contra
  `reports/ciclo1/cal_simular_ext.tsv`) e um ranking de experimento em `config/experimentos/`.

As faixas da calibração são os tercis do número de fotos no WikiAves entre as 433 espécies
(como no sorteio das sessões). Saída em `reports/frequencia/`.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analise_falhas as af  # noqa: E402

from avesrag_assistant import vocabulario  # noqa: E402
from avesrag_assistant.avaliacao.casos import carregar_casos, conferir_no_banco  # noqa: E402
from avesrag_assistant.avaliacao.protocolo import (  # noqa: E402
    acerto,
    atributos_do_extrator,
    diferenca_pareada,
    intervalo_por_especie,
)
from avesrag_assistant.avaliacao.rodar import rodar  # noqa: E402
from avesrag_assistant.avaliacao.simulacao import linhas_tsv_sementes, simular  # noqa: E402
from avesrag_assistant.busca.cache import CacheEmbeddings  # noqa: E402
from avesrag_assistant.busca.frequencia import carregar_prior  # noqa: E402
from avesrag_assistant.busca.pontuacao import ConfigFrequencia, carregar_ranking  # noqa: E402
from avesrag_assistant.conversa.config import carregar_conversa  # noqa: E402
from avesrag_assistant.db import get_db  # noqa: E402
from avesrag_assistant.llm.extrator import criar_extrator  # noqa: E402
from avesrag_assistant.llm.sugestor import criar_sugestor, indice_da_base  # noqa: E402
from avesrag_assistant.settings import get_settings  # noqa: E402

PESOS = (0.0, 0.1, 0.2, 0.3, 0.5)
FONTES = ("ebird_udi", "wikiaves_fotos", "mistura")
METODOS = ("log", "posto")
SEMENTES = (0, 1, 2)
FAIXAS = ("comum", "intermediaria", "pouco_conhecida")


class Contexto:
    def __init__(self) -> None:
        self.settings = s = get_settings()
        self.voc, self.regras = vocabulario.carregar()
        self.ranking = carregar_ranking(s.CONFIG_DIR / "ranking.yaml")
        self.conversa = carregar_conversa(s.CONFIG_DIR / "conversa.yaml", self.voc)
        todos = carregar_casos(s.AVALIACAO_DIR / "casos.yaml", self.voc, self.regras)
        self.db = get_db()
        self.inalcancaveis = conferir_no_banco(self.db, todos).inalcancaveis
        calibracao = [
            c for c in todos if c.uso == "calibracao" and c.esperada not in self.inalcancaveis
        ]
        extrator = criar_extrator(s, self.voc, self.regras, fornecedor=af.FornecedorBloqueado())
        self.casos, self.recusados = atributos_do_extrator(calibracao, extrator)
        sugestor = criar_sugestor(s, self.voc, self.regras, fornecedor=af.FornecedorBloqueado())
        indice = indice_da_base(self.db)
        self.sugeridas = {c.id: sugestor.especies(c.descricao, indice) for c in self.casos}
        self.cache = CacheEmbeddings(
            s.REPORTS_DIR / "cache_embeddings.json", af.EmbedderBloqueado(), s.EMBEDDING_MODEL
        )
        self.tabela = s.AVALIACAO_DIR / "frequencia_fontes.tsv"
        self.faixa = faixas_do_wikiaves(self.tabela)
        self.saida = s.REPORTS_DIR / "frequencia"
        self.saida.mkdir(parents=True, exist_ok=True)

    def variante(self, peso: float, fonte: str, metodo: str):
        if peso == 0:
            return self.ranking, None
        r = self.ranking.model_copy(
            update={
                "versao": f"1.6-freq-{peso:g}-{fonte}-{metodo}",
                "frequencia": ConfigFrequencia(peso=peso, fonte=fonte, metodo=metodo),
            }
        )
        return r, carregar_prior(self.tabela, fonte, metodo)


def faixas_do_wikiaves(tabela: Path) -> dict[str, str]:
    with tabela.open(encoding="utf-8") as fh:
        linhas = list(csv.DictReader(fh, delimiter="\t"))
    ordem = sorted(linhas, key=lambda x: int(x["wikiaves_fotos"] or 0), reverse=True)
    n = len(ordem)
    return {x["species_id"]: FAIXAS[min(3 * i // n, 2)] for i, x in enumerate(ordem)}


def _pessoas(ctx, casos):
    return [c for c in casos if c.origem == "foto"]


def cmd_avaliar(ctx: Contexto) -> None:
    pessoas = _pessoas(ctx, ctx.casos)
    faixa_casos = {f: sum(1 for c in pessoas if ctx.faixa.get(c.esperada) == f) for f in FAIXAS}
    base = None
    linhas_md = [
        f"# Varredura do prior de frequência, sem perguntas ({len(pessoas)} pessoas, extrator)",
        "",
        "Faixas (tercis do WikiAves) nas pessoas: "
        + ", ".join(f"{f} {n}" for f, n in faixa_casos.items()),
        "",
        "| peso | fonte | método | top 3 pessoas | diferença contra o peso 0 | entram / saem | "
        "top 3 todos (66) | por faixa (comum / interm. / pouco) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    tsv = []
    combinacoes = [(0.0, "-", "-")] + [
        (p, f, m) for p in PESOS[1:] for f in FONTES for m in METODOS
    ]
    for peso, fonte, metodo in combinacoes:
        ranking, prior = ctx.variante(peso, fonte, metodo)
        av = rodar(
            ctx.db,
            ctx.casos,
            ctx.cache,
            ranking,
            ctx.regras,
            ("hibrido",),
            ctx.inalcancaveis,
            ctx.sugeridas,
            ctx.recusados,
            prior,
        )
        acertos = {
            r.caso.id: (r.caso.esperada, acerto(r.posicoes["hibrido"]))
            for r in av.resultados
            if r.alcancavel
        }
        so_pessoas = {c.id: acertos[c.id] for c in pessoas if c.id in acertos}
        if base is None:
            base = so_pessoas
        iv = intervalo_por_especie(list(so_pessoas.values()))
        cmp = diferenca_pareada(base, so_pessoas)
        todos = sum(v for _, v in acertos.values()) / len(acertos)
        por_faixa = []
        for f in FAIXAS:
            da = [v for c, (e, v) in so_pessoas.items() if ctx.faixa.get(e) == f]
            por_faixa.append(f"{sum(da):.0f}/{len(da)}" if da else "-")
        linhas_md.append(
            f"| {peso:g} | {fonte} | {metodo} | {iv.valor:.0%} | "
            f"{cmp.diferenca.formatar(sinal=True) if peso else '-'} | "
            f"{cmp.entraram} / {cmp.sairam} | {todos:.0%} | {' / '.join(por_faixa)} |"
        )
        for c, (e, v) in so_pessoas.items():
            tsv.append((peso, fonte, metodo, c, e, ctx.faixa.get(e, ""), int(v)))
        print(linhas_md[-1], flush=True)
    (ctx.saida / "varredura.md").write_text("\n".join(linhas_md) + "\n", encoding="utf-8")
    with (ctx.saida / "varredura.tsv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(("peso", "fonte", "metodo", "caso", "esperada", "faixa", "top3"))
        w.writerows(tsv)
    print(f"relatório: {ctx.saida / 'varredura.md'}")


def gravar_ranking(ctx: Contexto, peso: float, fonte: str, metodo: str) -> Path:
    base = (ctx.settings.CONFIG_DIR / "ranking.yaml").read_text(encoding="utf-8")
    corpo = base[base.index('versao: "1.5"') :].replace(
        'versao: "1.5"', f'versao: "1.6-freq-{peso:g}-{fonte}-{metodo}"', 1
    )
    secao = yaml.safe_dump({"frequencia": {"peso": peso, "fonte": fonte, "metodo": metodo}})
    texto = (
        "# EXPERIMENTO do ciclo 2 (B16, plano_frequencia.md), fora da produção: o ranking 1.5 com\n"
        "# o prior de frequência. Gerado por scripts/frequencia_varredura.py simular.\n"
        + corpo.rstrip("\n")
        + "\n\n"
        + secao
    )
    destino = (
        ctx.settings.CONFIG_DIR
        / "experimentos"
        / f"ranking_1.6_freq_{peso:g}_{fonte}_{metodo}.yaml"
    )
    destino.write_text(texto, encoding="utf-8")
    carregar_ranking(destino)  # confere
    return destino


def cmd_simular(ctx: Contexto, combinacoes: list[str], sementes=SEMENTES) -> None:
    for texto in combinacoes:
        peso_s, fonte, metodo = texto.split(":")
        peso = float(peso_s)
        ranking, prior = ctx.variante(peso, fonte, metodo)
        por_semente = {
            s: simular(
                ctx.db,
                ctx.casos,
                ctx.cache,
                ranking,
                ctx.voc,
                ctx.regras,
                ctx.conversa,
                ctx.sugeridas,
                0.0,
                s,
                True,
                ctx.recusados,
                prior,
            )
            for s in sementes
        }
        sufixo = "" if tuple(sementes) == SEMENTES else "_s" + "".join(map(str, sementes))
        destino = ctx.saida / f"simular_ext_{peso:g}_{fonte}_{metodo}{sufixo}.tsv"
        with destino.open("w", encoding="utf-8", newline="") as fh:
            csv.writer(fh, delimiter="\t", lineterminator="\n").writerows(
                linhas_tsv_sementes(por_semente)
            )
        yaml_path = gravar_ranking(ctx, peso, fonte, metodo) if peso else None
        print(f"{texto}: {destino}" + (f" · {yaml_path.name}" if yaml_path else ""), flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("cmd", choices=("avaliar", "simular"))
    p.add_argument("--combinacao", action="append", default=[], help="peso:fonte:metodo")
    p.add_argument("--sementes", default="0,1,2", help="sementes do simular (padrão 0,1,2)")
    args = p.parse_args()
    ctx = Contexto()
    if args.cmd == "avaliar":
        cmd_avaliar(ctx)
    else:
        cmd_simular(ctx, args.combinacao, tuple(int(x) for x in args.sementes.split(",")))


if __name__ == "__main__":
    main()
