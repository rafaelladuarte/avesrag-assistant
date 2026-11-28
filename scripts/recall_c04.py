"""Recall do `c04`, etapa 0 do AS7 (plano_recall_c04.md §5; plano_ciclo2.md §4, etapa 0.2).

Nenhuma chamada a LLM nem a embedding: o fornecedor e o embedder são bloqueados, e o que não
estiver no cache fica de fora (e é contado). As 50 descrições de pessoas da calibração.

    poetry run python scripts/recall_c04.py importar     # repetições de 27/11 → cache (gpt-5.4)
    poetry run python scripts/recall_c04.py decompor     # recall @1/3/5/10, luna e gpt-5.4
    poetry run python scripts/recall_c04.py h3           # H3 offline: as vizinhas das sugeridas
    poetry run python scripts/recall_c04.py lista        # gera o prompt da H1b (lista fechada)

- **importar**: as respostas do `gpt-5.4` guardadas pelo `comparar_modelos.py` em 27/11
  (`reports/analise_falhas/modelos/c04_gpt-5.4_r{0,1,2}.json`, 31 casos, e
  `teste_c04_gpt-5.4_r0.json`, os outros 19) entram no `cache_llm.json` com a chave do prompt
  de experimento `config/prompts/experimentos/c04_base_gpt54/c04_candidatas.yaml`, amostra = repetição. O
  system, a entrada e o schema são os do `c04` 1.0, então a chave é a de um pedido igual.
- **decompor**: o recall bruto e casado, a união das amostras e o recall por espécie.
- **h3**: para cada descrição, as `m` espécies mais parecidas (pelas fichas) com cada sugerida
  são as **vizinhas**. Mede (1) em quantos casos não citados a certa está entre as vizinhas e
  (2) o top 3 sem perguntas, com os atributos do `c01` e do gabarito, com um bônus fixo de
  vizinha (0,1 a 0,5), contra o bônus 0, pela diferença pareada. É uma triagem: a H3 só segue
  para o `simular` (etapa 2) se aqui a certa aparecer entre as vizinhas e o top 3 subir.

Saída em `reports/recall_c04/`.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analise_falhas as af  # noqa: E402
from avesrag_builder.llm.base import Pedido  # noqa: E402

from avesrag_assistant import vocabulario  # noqa: E402
from avesrag_assistant.avaliacao import recall as rc  # noqa: E402
from avesrag_assistant.avaliacao.casos import carregar_casos, conferir_no_banco  # noqa: E402
from avesrag_assistant.avaliacao.protocolo import (  # noqa: E402
    acerto,
    atributos_do_extrator,
    diferenca_pareada,
    intervalo_por_especie,
)
from avesrag_assistant.avaliacao.rodar import posicao  # noqa: E402
from avesrag_assistant.busca import retriever  # noqa: E402
from avesrag_assistant.busca.cache import CacheEmbeddings  # noqa: E402
from avesrag_assistant.busca.modelos import AtributosObservados, Consulta  # noqa: E402
from avesrag_assistant.busca.pontuacao import (  # noqa: E402
    bonus_das_sugeridas,
    carregar_ranking,
    pontuar,
)
from avesrag_assistant.db import get_db  # noqa: E402
from avesrag_assistant.llm.cache import ARQUIVO_PADRAO, CacheLLM  # noqa: E402
from avesrag_assistant.llm.contratos import C04Candidatas  # noqa: E402
from avesrag_assistant.llm.extrator import criar_extrator  # noqa: E402
from avesrag_assistant.llm.prompts import carregar_prompt  # noqa: E402
from avesrag_assistant.llm.sugestor import Sugestor, indice_da_base  # noqa: E402
from avesrag_assistant.settings import get_settings  # noqa: E402

PROMPT_GPT54 = Path("prompts/experimentos/c04_base_gpt54/c04_candidatas.yaml")
MODELOS_DIR = Path("analise_falhas/modelos")
ATRIBUTOS_VISUAIS = ("tamanho", "cores", "cores_por_parte", "marcas", "cauda")
VIZINHAS_M = (3, 5, 10)
BONUS_VIZINHA = (0.1, 0.2, 0.3, 0.5)


class Contexto:
    def __init__(self) -> None:
        self.settings = s = get_settings()
        self.voc, self.regras = vocabulario.carregar()
        self.ranking = carregar_ranking(s.CONFIG_DIR / "ranking.yaml")
        todos = carregar_casos(s.AVALIACAO_DIR / "casos.yaml", self.voc, self.regras)
        self.db = get_db()
        fora = set(conferir_no_banco(self.db, todos).inalcancaveis)
        self.casos = [
            c
            for c in todos
            if c.uso == "calibracao" and c.origem == "foto" and c.esperada not in fora
        ]
        self.cache_llm = CacheLLM(s.REPORTS_DIR / ARQUIVO_PADRAO, af.FornecedorBloqueado())
        self.saida = s.REPORTS_DIR / "recall_c04"
        self.saida.mkdir(parents=True, exist_ok=True)

    def sugestor(self, caminho: Path) -> Sugestor:
        prompt = carregar_prompt(caminho, self.voc)
        return Sugestor(prompt, self.cache_llm, self.voc, self.regras, self.settings.LLM_MODEL)

    def producao(self) -> Sugestor:
        return self.sugestor(self.settings.CONFIG_DIR / "prompts" / "c04_candidatas.yaml")

    def gpt54(self) -> Sugestor:
        return self.sugestor(self.settings.CONFIG_DIR / PROMPT_GPT54)


# -- importar ----------------------------------------------------------------------------------


def cmd_importar(ctx: Contexto) -> None:
    sug = ctx.gpt54()
    producao = ctx.producao()
    if sug._system != producao._system or sug._schema != producao._schema:
        raise SystemExit("o prompt de experimento não tem o system e o schema do c04 1.0")
    por_id = {c.id: c for c in ctx.casos}
    pasta = ctx.settings.REPORTS_DIR / MODELOS_DIR
    arquivos = [(f"c04_gpt-5.4_r{r}.json", r) for r in range(3)] + [
        ("teste_c04_gpt-5.4_r0.json", 0)
    ]
    novos: dict[str, str] = {}
    contagem = {"importadas": 0, "ja_no_cache": 0, "com_erro": 0, "fora_dos_casos": 0}
    for nome, amostra in arquivos:
        dados = json.loads((pasta / nome).read_text(encoding="utf-8"))
        for caso_id, r in dados.items():
            caso = por_id.get(caso_id)
            if caso is None:
                contagem["fora_dos_casos"] += 1
                continue
            if r.get("erro") not in (None, "None") or not r.get("conteudo"):
                contagem["com_erro"] += 1
                continue
            C04Candidatas.model_validate_json(r["conteudo"])  # falha alto se inválida
            pedido = Pedido(
                id=f"chat:{sug.prompt.id}",
                modelo=sug.modelo,
                system=sug._system,
                entrada=sug.prompt.render_entrada(mensagem=caso.descricao.strip()),
                schema=sug._schema,
                temperatura=sug.prompt.temperatura,
            )
            chave = CacheLLM.chave(sug.prompt.id, sug.prompt.versao, pedido, amostra)
            if ctx.cache_llm.armazem.obter([chave]) or chave in novos:
                contagem["ja_no_cache"] += 1
                continue
            novos[chave] = r["conteudo"]
            contagem["importadas"] += 1
    if novos:
        ctx.cache_llm.armazem.gravar(novos)
    print(f"cache: {ctx.cache_llm.path}")
    print(" · ".join(f"{k} {v}" for k, v in contagem.items()))


# -- decompor ----------------------------------------------------------------------------------


def medir_do_cache(ctx: Contexto, sug: Sugestor, indice, amostras):
    """As linhas do recall só com o que está no cache; devolve também os pedidos que faltam."""
    linhas, faltam = [], []
    for amostra in amostras:
        for caso in ctx.casos:
            try:
                sugestao = sug.sugerir(caso.descricao, amostra)
            except af.CustoBloqueado:
                faltam.append((amostra, caso.id))
                continue
            linhas.append(rc.medir_caso(caso, sugestao, indice, amostra))
    return linhas, faltam


def cmd_decompor(ctx: Contexto) -> None:
    indice = indice_da_base(ctx.db)
    saida = [f"# Recall do c04 nas {len(ctx.casos)} descrições de pessoas (só cache)", ""]
    for nome, sug, amostras in (
        ("gpt-6-luna, c04 1.0 (produção)", ctx.producao(), (0,)),
        ("gpt-5.4, c04 1.0 (c04_base_gpt54)", ctx.gpt54(), (0, 1, 2)),
    ):
        linhas, faltam = medir_do_cache(ctx, sug, indice, amostras)
        saida += [f"## {nome}", "", "```"]
        saida += rc.relatorio(linhas)
        saida += ["```", ""]
        if faltam:
            por_amostra: dict[int, int] = {}
            for a, _ in faltam:
                por_amostra[a] = por_amostra.get(a, 0) + 1
            saida.append(
                "Fora do cache (não medidos): "
                + ", ".join(f"amostra {a}: {n}" for a, n in sorted(por_amostra.items()))
            )
            saida.append("")
        rc.gravar_tsv(linhas, ctx.saida / f"recall_{sug.modelo}.tsv")
    texto = "\n".join(saida)
    (ctx.saida / "decomposicao.md").write_text(texto + "\n", encoding="utf-8")
    print(texto)


# -- h3 ----------------------------------------------------------------------------------------


def observado_da_ficha(atributos) -> AtributosObservados:
    """Os atributos visuais de uma ficha como se alguém os tivesse descrito."""
    return AtributosObservados.model_construct(
        **{nome: getattr(atributos, nome) for nome in ATRIBUTOS_VISUAIS}
    )


def vizinhas_de(sid, universo, ranking, regras, m: int, memo) -> list[str]:
    if (sid, m) in memo:
        return memo[(sid, m)]
    if sid not in universo:
        memo[(sid, m)] = []
        return []
    obs = observado_da_ficha(universo[sid].atributos)
    notas = {
        outra: sum(d.pontos for d in pontuar(obs, f.atributos, ranking, regras))
        for outra, f in universo.items()
        if outra != sid
    }
    ordem = sorted((o for o, p in notas.items() if p > 0), key=lambda o: (-notas[o], o))
    memo[(sid, m)] = ordem[:m]
    return memo[(sid, m)]


def vizinhas_do_caso(sugeridas, universo, ranking, regras, m, memo) -> list[str]:
    saida: list[str] = []
    for s in sugeridas:
        saida += vizinhas_de(s, universo, ranking, regras, m, memo)
    return [v for v in dict.fromkeys(saida) if v not in set(sugeridas)]


def posicao_com_vizinhas(ctx, caso, vetor, sugeridas, vizinhas, bonus_vizinha, universo):
    """A posição da certa no `hibrido`, com as sugeridas e as vizinhas trazidas e bonificadas."""
    consulta = Consulta.model_construct(
        descricao=caso.descricao, atributos=caso.atributos, recusadas=[]
    )
    acertos = retriever.buscar_hibrido(ctx.db, consulta, vetor, ctx.ranking, ctx.regras, universo)
    bonus = bonus_das_sugeridas(sugeridas, ctx.ranking)
    extras_ids = list(bonus)
    if bonus_vizinha > 0:
        for v in vizinhas:
            bonus.setdefault(v, bonus_vizinha)
            extras_ids.append(v)
    if extras_ids:
        filtro = {"species_id": {"$in": list(dict.fromkeys(extras_ids))}}
        extras = retriever.buscar_vetor(
            ctx.db, vetor, ctx.ranking, (), filtro, len(extras_ids), retriever.SUGERIDAS
        )
        acertos = retriever.unir(acertos, extras)
    candidatas = retriever.montar_candidatas(
        ctx.db, acertos, caso.atributos, ctx.ranking, ctx.regras, ctx.ranking.vetor.especies, bonus
    )
    return posicao(candidatas, caso.esperada)


def cmd_h3(ctx: Contexto) -> None:
    indice = indice_da_base(ctx.db)
    sug = ctx.producao()
    sugeridas = {c.id: sug.especies(c.descricao, indice) for c in ctx.casos}
    universo = retriever.carregar_universo(ctx.db)
    memo: dict = {}
    saida = [f"# H3 offline: vizinhas das sugeridas ({len(ctx.casos)} descrições, c04 luna)", ""]

    # (1) a certa está entre as vizinhas?
    nao_citados = [c for c in ctx.casos if c.esperada not in sugeridas[c.id]]
    saida += [
        f"Casos em que o c04 não cita a certa: {len(nao_citados)}.",
        "",
        "| m (vizinhas por sugerida) | certa entre as vizinhas | vizinhas por caso (média) |",
        "| --- | --- | --- |",
    ]
    for m in VIZINHAS_M:
        viz = {
            c.id: vizinhas_do_caso(sugeridas[c.id], universo, ctx.ranking, ctx.regras, m, memo)
            for c in ctx.casos
        }
        achou = sum(1 for c in nao_citados if c.esperada in viz[c.id])
        media = sum(len(v) for v in viz.values()) / len(viz)
        saida.append(f"| {m} | {achou} de {len(nao_citados)} | {media:.1f} |")
    saida.append("")

    # (2) o top 3 sem perguntas com o bônus de vizinha
    cache_emb = CacheEmbeddings(
        ctx.settings.REPORTS_DIR / "cache_embeddings.json",
        af.EmbedderBloqueado(),
        ctx.settings.EMBEDDING_MODEL,
    )
    vetores = dict(
        zip(
            [c.id for c in ctx.casos],
            cache_emb.vetores([c.descricao for c in ctx.casos]),
            strict=True,
        )
    )
    extrator = criar_extrator(
        ctx.settings, ctx.voc, ctx.regras, fornecedor=af.FornecedorBloqueado()
    )
    com_extrator, recusados = atributos_do_extrator(ctx.casos, extrator)
    linhas_tsv = []
    for rotulo, casos in (("extrator", com_extrator), ("anotado", ctx.casos)):
        saida += [
            f"## Top 3 sem perguntas, atributos {rotulo}",
            "",
            "| m | bônus de vizinha | top 3 | diferença contra o bônus 0 | entraram / saíram |",
            "| --- | --- | --- | --- | --- |",
        ]
        base: dict[str, tuple[str, float]] = {}
        for c in casos:
            pos = (
                None
                if c.id in recusados and rotulo == "extrator"
                else posicao_com_vizinhas(ctx, c, vetores[c.id], sugeridas[c.id], [], 0, universo)
            )
            base[c.id] = (c.esperada, acerto(pos))
            linhas_tsv.append((rotulo, "-", 0, c.id, c.esperada, pos or ""))
        iv = intervalo_por_especie(list(base.values()))
        saida.append(f"| - | 0 | {iv.formatar()} | - | - |")
        for m in (3, 5):
            for b in BONUS_VIZINHA:
                variante: dict[str, tuple[str, float]] = {}
                for c in casos:
                    viz = vizinhas_do_caso(
                        sugeridas[c.id], universo, ctx.ranking, ctx.regras, m, memo
                    )
                    pos = (
                        None
                        if c.id in recusados and rotulo == "extrator"
                        else posicao_com_vizinhas(
                            ctx, c, vetores[c.id], sugeridas[c.id], viz, b, universo
                        )
                    )
                    variante[c.id] = (c.esperada, acerto(pos))
                    linhas_tsv.append((rotulo, m, b, c.id, c.esperada, pos or ""))
                cmp = diferenca_pareada(base, variante)
                saida.append(
                    f"| {m} | {b} | {cmp.b:.0%} | {cmp.diferenca.formatar(sinal=True)} | "
                    f"{cmp.entraram} / {cmp.sairam} |"
                )
        saida.append("")
    with (ctx.saida / "h3.tsv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(("atributos", "m", "bonus_vizinha", "caso", "esperada", "pos"))
        w.writerows(linhas_tsv)
    texto = "\n".join(saida)
    (ctx.saida / "h3.md").write_text(texto + "\n", encoding="utf-8")
    print(texto)


# -- lista (H1b) -------------------------------------------------------------------------------

SEMENTE_LISTA = 20261128
PROMPT_H1B = Path("prompts/experimentos/c04_h1b/c04_candidatas.yaml")
CABECALHO_H1B = """# EXPERIMENTO do ciclo 2 (plano_ciclo2.md, etapa 2.2; plano_recall_c04.md, H1b), fora da
# produção. Gerado por `scripts/recall_c04.py lista`: não edite à mão. É o c04 1.0 (mesmo modelo,
# o gpt-6-luna) com a lista fechada das espécies que têm documento de busca, só pelo nome popular
# (o primeiro de `nomes.pt`), numa ordem embaralhada de forma fixa (semente {semente}) para a
# ordem não ancorar a escolha. {n} espécies.
"""
REGRA_H1B = """  Escolha as espécies só desta lista de aves da região (nomes populares, em ordem
  aleatória), escrevendo o nome popular exatamente como na lista. Não sugira ave
  fora dela.
  {lista}

"""


def cmd_lista(ctx: Contexto) -> None:
    import random

    ids = sorted(ctx.db["species_retrieval_docs"].distinct("species_id", {}))
    docs = {
        d["species_id"]: d
        for d in ctx.db["species"].find(
            {"species_id": {"$in": ids}}, {"_id": 0, "species_id": 1, "nomes.pt": 1}
        )
    }
    nomes = []
    for sid in ids:
        pt = ((docs.get(sid) or {}).get("nomes") or {}).get("pt") or []
        if pt:
            nomes.append(pt[0])
    nomes = list(dict.fromkeys(nomes))
    random.Random(SEMENTE_LISTA).shuffle(nomes)
    lista = "; ".join(nomes).replace("{", "{{").replace("}", "}}")
    base = (ctx.settings.CONFIG_DIR / "prompts" / "c04_candidatas.yaml").read_text(encoding="utf-8")
    corpo = base[base.index("id: c04_candidatas") :]
    corpo = corpo.replace('versao: "1.0"', 'versao: "2.0-h1b"', 1)
    marca = "  Devolva até 10 espécies"
    if corpo.count(marca) != 1:
        raise SystemExit("o c04 1.0 mudou: não achei onde pôr a lista")
    corpo = corpo.replace(marca, REGRA_H1B.format(lista=lista) + marca, 1)
    destino = ctx.settings.CONFIG_DIR / PROMPT_H1B
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(
        CABECALHO_H1B.format(semente=SEMENTE_LISTA, n=len(nomes)) + corpo, encoding="utf-8"
    )
    sug = ctx.sugestor(destino)
    print(f"{destino}: {len(nomes)} nomes; system com {len(sug._system)} caracteres "
          f"(~{len(sug._system) // 3.3:.0f} tokens)")  # fmt: skip


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("cmd", choices=("importar", "decompor", "h3", "lista"))
    args = p.parse_args()
    ctx = Contexto()
    comandos = {
        "importar": cmd_importar,
        "decompor": cmd_decompor,
        "h3": cmd_h3,
        "lista": cmd_lista,
    }
    comandos[args.cmd](ctx)


if __name__ == "__main__":
    main()
