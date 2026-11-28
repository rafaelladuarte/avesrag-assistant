"""Replay das sessões moderadas de 24/11 (plano_frequencia.md §6 e etapa 0.2; plano_ciclo2.md, etapa 0.3).

Para cada sessão concluída com ave, refaz a busca da conversa (`hibrido`, com as sugestões
guardadas) com o estado do fim dela: a descrição juntada, os atributos finais (validados de
novo contra o vocabulário) e as sugeridas do `c04`, sem as recusadas, para medir a posição da
espécie certa. Não chama o LLM. Os embeddings vêm do cache; os que faltarem só são pedidos com
`--permitir-embeddings` (frações de centavo).

É a **verificação de dano às aves raras** do B16 (D7): rodar com o ranking de hoje dá a linha de
base, com as fichas já corrigidas desde 24/11 (os 22% de 24/11 são de antes); rodar com um
ranking de experimento (`--ranking`, com a seção `frequencia`) dá a variante. A faixa de
popularidade vem de `avaliacao/especies_sessoes.csv`.

    poetry run python scripts/replay_sessoes.py                          # linha de base
    poetry run python scripts/replay_sessoes.py --ranking <yaml> --tsv reports/frequencia/x.tsv
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analise_falhas as af  # noqa: E402

from avesrag_assistant import vocabulario  # noqa: E402
from avesrag_assistant.avaliacao.rodar import posicao  # noqa: E402
from avesrag_assistant.avaliacao.sessoes import carregar_moderadas  # noqa: E402
from avesrag_assistant.busca.cache import CacheEmbeddings, criar_cache  # noqa: E402
from avesrag_assistant.busca.frequencia import carregar_prior  # noqa: E402
from avesrag_assistant.busca.modelos import Consulta, validar_atributos  # noqa: E402
from avesrag_assistant.busca.pontuacao import carregar_ranking  # noqa: E402
from avesrag_assistant.busca.retriever import buscar  # noqa: E402
from avesrag_assistant.conversa.config import carregar_conversa  # noqa: E402
from avesrag_assistant.db import get_db  # noqa: E402
from avesrag_assistant.settings import get_settings  # noqa: E402

FAIXAS = ("comum", "intermediaria", "pouco_conhecida")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ranking", type=Path, help="Ranking de experimento (padrão: o de produção).")
    p.add_argument("--tsv", type=Path, help="Saída (padrão: reports/frequencia/base_replay.tsv).")
    p.add_argument("--permitir-embeddings", action="store_true")
    args = p.parse_args()

    settings = get_settings()
    voc, regras = vocabulario.carregar()
    ranking = carregar_ranking(args.ranking or settings.CONFIG_DIR / "ranking.yaml")
    conversa = carregar_conversa(settings.CONFIG_DIR / "conversa.yaml", voc)
    prior = None
    if ranking.peso_frequencia:
        f = ranking.frequencia
        prior = carregar_prior(settings.AVALIACAO_DIR / "frequencia_fontes.tsv", f.fonte, f.metodo)
    with (settings.AVALIACAO_DIR / "especies_sessoes.csv").open(encoding="utf-8") as fh:
        faixa = {r["species_id"]: r["popularidade"] for r in csv.DictReader(fh)}
    if args.permitir_embeddings:
        cache = criar_cache(settings)
    else:
        cache = CacheEmbeddings(
            settings.REPORTS_DIR / "cache_embeddings.json",
            af.EmbedderBloqueado(),
            settings.EMBEDDING_MODEL,
        )
    db = get_db()
    # Só as aves S (fora da calibração), concluídas: as 18 sessões válidas do ciclo 1.
    sessoes = [
        e
        for e in carregar_moderadas(settings.REPORTS_DIR / "sessoes")
        if e.etapa == "fim" and (e.ave or "").startswith("S")
    ]

    linhas, faltam = [], []
    for e in sessoes:
        descricao = " ".join(e.descricoes) or "ave"
        try:
            vetor = cache.vetor(descricao)
        except af.CustoBloqueado:
            faltam.append(e.id)
            continue
        consulta = Consulta.model_construct(
            descricao=descricao, atributos=validar_atributos(e.atributos, voc, regras), recusadas=[]
        )
        candidatas = buscar(
            db,
            consulta,
            vetor,
            ranking,
            regras,
            conversa.busca.modo,
            k=ranking.vetor.especies,
            sugeridas=e.sugeridas,
            prior=prior,
        )
        pos = posicao(candidatas, e.esperada)
        original = (
            e.buscas[-1].index(e.esperada) + 1 if e.buscas and e.esperada in e.buscas[-1] else None
        )
        linhas.append(
            {
                "sessao": e.id,
                "ave": e.ave,
                "esperada": e.esperada,
                "faixa": faixa.get(e.esperada, ""),
                "pos": pos or "",
                "top3": int(pos is not None and pos <= 3),
                "pos_na_sessao": original or "",
                "acertou_na_sessao": int(e.confirmada == e.esperada),
            }
        )

    destino = args.tsv or settings.REPORTS_DIR / "frequencia" / "base_replay.tsv"
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(linhas[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(linhas)

    rotulo = ranking.versao + (
        f" (frequência {ranking.frequencia.peso:g} {ranking.frequencia.fonte}/"
        f"{ranking.frequencia.metodo})"
        if ranking.peso_frequencia
        else ""
    )
    print(f"ranking {rotulo} · {len(linhas)} sessões · {cache.chamadas} embedding(s) novo(s)")
    if faltam:
        print(f"sem embedding no cache (fora): {', '.join(faltam)}")
    total = sum(x["top3"] for x in linhas)
    print(f"top 3: {total}/{len(linhas)} ({total / len(linhas):.0%})")
    for f in FAIXAS:
        da = [x for x in linhas if x["faixa"] == f]
        if da:
            n = sum(x["top3"] for x in da)
            print(
                f"  {f:16} {n}/{len(da)}  "
                + ", ".join(f"{x['ave']}:{x['pos'] or '>40'}" for x in da)
            )
    print(f"relatório: {destino}")


if __name__ == "__main__":
    main()
