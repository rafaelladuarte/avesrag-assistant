"""Erros do extrator `c01` por tipo, contra o gabarito e contra a ficha (plano_ciclo2.md, etapa 0.1).

Nas descrições de pessoas da calibração, compara o que o `c01` extraiu (pelo cache) com o
gabarito anotado, item a item, e classifica cada diferença. Para cada item a mais ou a menos,
diz também o que a ficha da espécie certa acha dele (`bate`, `conflita`, `sem_dado`), porque um
"erro" contra o gabarito pode bater na ficha, e o contrário. Mede ainda:

- os pontos da espécie certa com os atributos do `c01` e com os do gabarito, no ranking de
  produção e com `cores.inclui_partes` (D9);
- a precisão e a cobertura do `c01` (o E1 de 24/11), com e sem a equivalência de cores do C2;
- o alcance da D9 nas fichas da busca: quantas têm a cor de uma parte em `cores_por_parte` e
  não em `cores`.

    poetry run python scripts/erros_c01.py                       # c01 de produção, só cache
    poetry run python scripts/erros_c01.py --prompt <yaml>       # uma variante, só cache
    poetry run python scripts/erros_c01.py --prompt <yaml> --chamar   # com a trava da cota

Saída em `reports/ciclo2/` (`erros_c01[_<versão>].md` e `.tsv`).
"""

from __future__ import annotations

import argparse
import csv
import sys
import unicodedata
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analise_falhas as af  # noqa: E402

from avesrag_assistant import vocabulario  # noqa: E402
from avesrag_assistant.avaliacao.casos import carregar_casos, conferir_no_banco  # noqa: E402
from avesrag_assistant.avaliacao.extrator import comparar, itens, linhas_acerto  # noqa: E402
from avesrag_assistant.busca import retriever  # noqa: E402
from avesrag_assistant.busca.modelos import AtributosObservados, Bico, CorPorParte  # noqa: E402
from avesrag_assistant.busca.pontuacao import (  # noqa: E402
    ConfigCores,
    carregar_ranking,
    pontuar,
)
from avesrag_assistant.db import get_db  # noqa: E402
from avesrag_assistant.llm.cota import fornecedor_com_cota  # noqa: E402
from avesrag_assistant.llm.extrator import criar_extrator  # noqa: E402
from avesrag_assistant.settings import get_settings  # noqa: E402

PARTES_NUAS = ("olho", "bico", "pernas")
PADROES = ("listrado", "pintado")
# Radicais das cores no texto (sem acento, minúsculo); a checagem é aproximada.
RADICAIS = {
    "preto": ("pret", "negr"),
    "branco": ("branc",),
    "cinza": ("cinz",),
    "marrom": ("marrom", "marron", "castanh", "caramel"),
    "bege": ("bege", "creme"),
    "amarelo": ("amarel", "dourad"),
    "laranja": ("laranj",),
    "vermelho": ("vermelh",),
    "verde": ("verd",),
    "azul": ("azul", "azui"),
    "roxo": ("rox",),
    "rosa": ("rosa", "rosad"),
}


def sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def cor_no_texto(cor: str, texto: str) -> bool:
    return any(r in sem_acento(texto) for r in RADICAIS.get(cor, (cor,)))


def classificar(item, extraido: AtributosObservados, gabarito: AtributosObservados, texto: str,
                a_mais: bool) -> str:  # fmt: skip
    nome, valor = item
    if not a_mais:
        if nome == "marcas" and valor in PADROES:
            return "padrao_perdido"
        return f"{nome}_faltando"
    if nome == "cores":
        partes = {p.parte for p in extraido.cores_por_parte or [] if p.cor == valor}
        if partes and partes <= set(PARTES_NUAS):
            return "cor_de_parte_nua_em_cores"
        if valor in {p.cor for p in gabarito.cores_por_parte or []}:
            return "cor_da_parte_em_cores"
        return "cor_a_mais" if cor_no_texto(valor, texto) else "cor_sem_palavra_no_texto"
    if nome == "cores_por_parte":
        _, cor = valor.split(":", 1)
        return "parte_a_mais" if cor_no_texto(cor, texto) else "cor_sem_palavra_no_texto"
    return f"{nome}_a_mais"


def so_o_item(item) -> AtributosObservados:
    nome, valor = item
    if nome == "cores_por_parte":
        parte, cor = valor.split(":", 1)
        return AtributosObservados.model_construct(
            cores_por_parte=[CorPorParte(parte=parte, cor=cor)]
        )
    if nome == "bico":
        dim, v = valor.split(":", 1)
        bico = Bico(extra=[v]) if dim == "extra" else Bico(**{dim: v})
        return AtributosObservados.model_construct(bico=bico)
    return AtributosObservados.model_construct(**{nome: [valor]})


def na_ficha(item, ficha, ranking, regras) -> str:
    detalhes = pontuar(so_o_item(item), ficha, ranking, regras)
    return detalhes[0].resultado if detalhes else "sem_dado"


def pontos(atributos, ficha, ranking, regras) -> float:
    return sum(d.pontos for d in pontuar(atributos, ficha, ranking, regras))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--prompt", type=Path, help="Prompt de experimento do c01.")
    p.add_argument("--chamar", action="store_true", help="Chama o LLM (com a trava da cota).")
    args = p.parse_args()

    settings = get_settings()
    voc, regras = vocabulario.carregar()
    ranking = carregar_ranking(settings.CONFIG_DIR / "ranking.yaml")
    ranking_d9 = ranking.model_copy(update={"cores": ConfigCores(inclui_partes=True)})
    todos = carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras)
    db = get_db()
    fora = set(conferir_no_banco(db, todos).inalcancaveis)
    casos = [
        c for c in todos if c.uso == "calibracao" and c.origem == "foto" and c.esperada not in fora
    ]
    if args.chamar:
        from avesrag_builder.llm.openai import OpenAIFornecedor

        settings.require("OPENAI_API_KEY")
        real = OpenAIFornecedor(settings.OPENAI_API_KEY.get_secret_value())
        fornecedor = fornecedor_com_cota(settings.REPORTS_DIR, real, pago=False)
    else:
        fornecedor = af.FornecedorBloqueado()
    extrator = criar_extrator(settings, voc, regras, prompt_path=args.prompt, fornecedor=fornecedor)
    universo = retriever.carregar_universo(db)
    fichas = {c.esperada: universo[c.esperada].atributos for c in casos}

    extraidos, recusados = {}, []
    for c in casos:
        ex = extrator.extrair(c.descricao)
        if ex.fora_de_escopo:
            recusados.append(c.id)
        extraidos[c.id] = ex.atributos

    tipos: Counter[str] = Counter()
    tipos_ficha: Counter[tuple[str, str]] = Counter()
    linhas = []
    por_caso = []
    for c in casos:
        ext, gab, ficha = extraidos[c.id], c.atributos, fichas[c.esperada]
        e, g = itens(ext), itens(gab)
        for item, a_mais in [(i, True) for i in sorted(e - g)] + [
            (i, False) for i in sorted(g - e)
        ]:
            tipo = classificar(item, ext, gab, c.descricao, a_mais)
            efeito = na_ficha(item, ficha, ranking, regras)
            efeito_d9 = na_ficha(item, ficha, ranking_d9, regras)
            tipos[tipo] += 1
            tipos_ficha[(tipo, efeito)] += 1
            linhas.append(
                (c.id, c.esperada, "a_mais" if a_mais else "faltando", item[0], item[1], tipo,
                 efeito, efeito_d9)
            )  # fmt: skip
        por_caso.append(
            (
                c.id,
                c.esperada,
                pontos(gab, ficha, ranking, regras),
                pontos(ext, ficha, ranking, regras),
                pontos(gab, ficha, ranking_d9, regras),
                pontos(ext, ficha, ranking_d9, regras),
            )
        )

    alcance_nuas = alcance_todas = 0
    for f in universo.values():
        cores = set(f.atributos.cores or [])
        cpp = f.atributos.cores_por_parte or []
        if any(x.parte in PARTES_NUAS and x.cor not in cores for x in cpp):
            alcance_nuas += 1
        if any(x.cor not in cores for x in cpp):
            alcance_todas += 1

    versao = extrator.prompt.versao
    titulo = f"# Erros do c01 {versao} ({extrator.modelo}) nas {len(casos)} descrições de pessoas"
    saida = [titulo, ""]
    if extrator.cache.chamadas:
        saida.append(
            f"Chamadas ao LLM: {extrator.cache.chamadas} "
            f"({extrator.cache.tokens_entrada} + {extrator.cache.tokens_saida} tokens)."
        )
    saida += [f"Recusados (fora do escopo): {len(recusados)} {recusados or ''}", ""]
    saida += ["## Precisão e cobertura (E1)", "", "Sem a equivalência de cores:", "", "```"]
    saida += list(linhas_acerto(comparar(casos, extraidos)))
    saida += ["```", "", "Com a equivalência de cores do C2:", "", "```"]
    saida += list(linhas_acerto(comparar(casos, extraidos, cores_equivalentes=True)))
    saida += ["```", "", "## Diferenças contra o gabarito, por tipo", ""]
    saida += [
        "| tipo | itens | na ficha: bate | conflita | sem dado |",
        "| --- | --- | --- | --- | --- |",
    ]
    for tipo, n in tipos.most_common():
        saida.append(
            f"| {tipo} | {n} | {tipos_ficha[(tipo, 'bate')]} | {tipos_ficha[(tipo, 'conflita')]} "
            f"| {tipos_ficha[(tipo, 'sem_dado')]} |"
        )
    piores = [x for x in por_caso if x[3] < x[2] - 1e-9]
    melhores = [x for x in por_caso if x[3] > x[2] + 1e-9]
    soma = lambda i: sum(x[i] for x in por_caso)  # noqa: E731
    saida += [
        "",
        "## Pontos da espécie certa (soma nos casos)",
        "",
        "| ranking | gabarito | c01 | casos em que o c01 perde | ganha |",
        "| --- | --- | --- | --- | --- |",
        f"| produção ({ranking.versao}) | {soma(2):.2f} | {soma(3):.2f} | {len(piores)} | "
        f"{len(melhores)} |",
        f"| com cores.inclui_partes (D9) | {soma(4):.2f} | {soma(5):.2f} | "
        f"{sum(1 for x in por_caso if x[5] < x[4] - 1e-9)} | "
        f"{sum(1 for x in por_caso if x[5] > x[4] + 1e-9)} |",
        "",
        "Casos em que o c01 perde pontos na ficha certa (produção): "
        + ", ".join(
            f"{x[0]} ({x[3] - x[2]:+.2f})" for x in sorted(piores, key=lambda x: x[3] - x[2])
        ),
        "",
        "## Alcance da D9 nas fichas da busca",
        "",
        f"- {alcance_nuas} de {len(universo)} fichas têm a cor de olho, bico ou pernas em "
        "`cores_por_parte` e não em `cores`;",
        f"- {alcance_todas} de {len(universo)} têm alguma cor de `cores_por_parte` fora de `cores`.",
    ]
    destino = settings.REPORTS_DIR / "ciclo2"
    destino.mkdir(parents=True, exist_ok=True)
    sufixo = "" if args.prompt is None else f"_{versao}"
    (destino / f"erros_c01{sufixo}.md").write_text("\n".join(saida) + "\n", encoding="utf-8")
    with (destino / f"erros_c01{sufixo}.tsv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(("caso", "esperada", "lado", "atributo", "valor", "tipo", "ficha", "ficha_d9"))
        w.writerows(linhas)
    print("\n".join(saida))


if __name__ == "__main__":
    main()
