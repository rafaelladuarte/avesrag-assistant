"""Cores por parte da frase do b04 contra as da ficha (B22, passo para a `species_v2`).

Para cada espécie com frase do b04 (`species_image_descriptions`), roda o extrator `c01` de
produção na frase e compara os pares parte-cor extraídos com `atributos.cores_por_parte` da
`species`, parte a parte:

- `igual`: as mesmas cores na parte;
- `acrescenta`: o b04 dá a cor da ficha e mais outra;
- `parcial`: o b04 dá só parte das cores da ficha (nenhuma nova);
- `diverge`: nenhuma cor em comum;
- `so_b04`: a ficha não tem a parte (o candidato a complemento);
- `so_ficha`: a frase não fala da parte.

    poetry run python scripts/comparar_b04_cores.py            # chama o c01 no que faltar no cache
    poetry run python scripts/comparar_b04_cores.py --so-cache

Saída em `reports/b04_cores/`: `pares.tsv` (uma linha por espécie e parte), `especies.tsv` e
`resumo.md`. Nada é gravado no banco.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from avesrag_assistant import vocabulario
from avesrag_assistant.avaliacao.casos import carregar_casos
from avesrag_assistant.db import get_db
from avesrag_assistant.llm.cache import ErroLLM
from avesrag_assistant.llm.extrator import criar_extrator
from avesrag_assistant.settings import get_settings

ORDEM_PARTES = (
    "cabeca", "olho", "garganta", "peito", "barriga", "dorso", "asas", "cauda", "bico", "pernas",
)  # fmt: skip
CLASSES = ("igual", "acrescenta", "parcial", "diverge", "so_b04", "so_ficha")


class SemCache(RuntimeError):
    pass


def por_parte(pares) -> dict[str, set[str]]:
    saida: dict[str, set[str]] = defaultdict(set)
    for p in pares or []:
        parte, cor = (p["parte"], p["cor"]) if isinstance(p, dict) else (p.parte, p.cor)
        saida[parte].add(cor)
    return saida


def classificar(ficha: set[str], b04: set[str]) -> str:
    if not ficha:
        return "so_b04"
    if not b04:
        return "so_ficha"
    if ficha == b04:
        return "igual"
    if not ficha & b04:
        return "diverge"
    return "acrescenta" if b04 - ficha else "parcial"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--so-cache", action="store_true", help="Não chama o LLM.")
    p.add_argument("--paralelo", type=int, default=8)
    p.add_argument("--saida", type=Path, default=None)
    args = p.parse_args()

    settings = get_settings()
    voc, regras = vocabulario.carregar()
    db = get_db()
    extrator = criar_extrator(settings, voc, regras)
    if args.so_cache:

        def recusar(pedido):  # noqa: ARG001
            raise SemCache("fora do cache")

        extrator.cache.fornecedor.gerar = recusar  # type: ignore[method-assign]

    casos = carregar_casos(settings.CONFIG_DIR.parent / "avaliacao" / "casos.yaml", voc, regras)
    uso = {c.esperada: c.uso for c in casos}

    fichas = {
        f["species_id"]: f
        for f in db.species.find(
            {}, {"species_id": 1, "nomes.pt": 1, "atributos.cores_por_parte": 1, "_prov": 1}
        )
    }
    frases = {
        d["species_id"]: d
        for d in db.species_image_descriptions.find({"status": "ok"})
        if d["species_id"] in fichas
    }
    versoes = Counter((d["versao"], d["modelo"]) for d in frases.values())
    print(f"frases do b04: {len(frases)} {dict(versoes)}", file=sys.stderr)

    def extrair(sid: str):
        try:
            return sid, extrator.extrair(frases[sid]["descricao"]), None
        except (ErroLLM, SemCache) as e:
            return sid, None, str(e)

    with ThreadPoolExecutor(args.paralelo) as ex:
        resultados = list(ex.map(extrair, sorted(frases)))

    saida = args.saida or settings.REPORTS_DIR / "b04_cores"
    saida.mkdir(parents=True, exist_ok=True)
    linhas, por_especie, falhas = [], [], []
    for sid, extracao, erro in resultados:
        if extracao is None:
            falhas.append((sid, erro))
            continue
        ficha = fichas[sid]
        cpp_ficha = por_parte(ficha.get("atributos", {}).get("cores_por_parte"))
        cpp_b04 = por_parte(extracao.atributos.cores_por_parte)
        fonte = (ficha.get("_prov", {}).get("atributos.cores_por_parte") or {}).get("fonte", "")
        contagem = Counter()
        for parte in ORDEM_PARTES:
            f, b = cpp_ficha.get(parte, set()), cpp_b04.get(parte, set())
            if not f and not b:
                continue
            classe = classificar(f, b)
            contagem[classe] += 1
            linhas.append({
                "species_id": sid,
                "nome": (ficha.get("nomes") or {}).get("pt", ""),
                "uso": uso.get(sid, ""),
                "parte": parte,
                "classe": classe,
                "ficha": ",".join(sorted(f)),
                "b04": ",".join(sorted(b)),
                "fonte_ficha": fonte,
            })  # fmt: skip
        por_especie.append({
            "species_id": sid,
            "nome": (ficha.get("nomes") or {}).get("pt", ""),
            "uso": uso.get(sid, ""),
            "partes_ficha": len(cpp_ficha),
            "partes_b04": len(cpp_b04),
            **{c: contagem[c] for c in CLASSES},
            "pares_b04": json.dumps(
                {k: sorted(v) for k, v in cpp_b04.items()}, ensure_ascii=False
            ),
            "frase": frases[sid]["descricao"],
        })  # fmt: skip

    for nome, dados in (("pares.tsv", linhas), ("especies.tsv", por_especie)):
        if dados:
            with open(saida / nome, "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(dados[0]), delimiter="\t")
                w.writeheader()
                w.writerows(dados)

    # Resumo
    tot = Counter(linha["classe"] for linha in linhas)
    por_parte_classe: dict[str, Counter] = defaultdict(Counter)
    for linha in linhas:
        por_parte_classe[linha["parte"]][linha["classe"]] += 1
    diverge_cor = Counter(
        (linha["parte"], linha["ficha"], linha["b04"]) for linha in linhas
        if linha["classe"] == "diverge"
    )  # fmt: skip
    n = len(por_especie)
    com_novo = sum(1 for e in por_especie if e["so_b04"])
    com_diverge = sum(1 for e in por_especie if e["diverge"])
    ficha_vazia = sum(1 for e in por_especie if e["partes_ficha"] == 0)
    media_f = sum(e["partes_ficha"] for e in por_especie) / max(n, 1)
    media_b = sum(e["partes_b04"] for e in por_especie) / max(n, 1)
    media_u = sum(e["partes_ficha"] + e["so_b04"] for e in por_especie) / max(n, 1)

    md = [
        "# Cores por parte: frase do b04 contra a ficha",
        "",
        f"Frases: {len(frases)} ({', '.join(f'{v} {m}: {q}' for (v, m), q in versoes.items())}); "
        f"extraídas pelo `c01` {extrator.prompt.versao}: {n}; falhas: {len(falhas)}. "
        f"Chamadas ao LLM: {extrator.cache.chamadas} "
        f"({extrator.cache.tokens_entrada} + {extrator.cache.tokens_saida} tokens).",
        "",
        f"- Partes por espécie: ficha {media_f:.1f}, b04 {media_b:.1f}, "
        f"ficha + partes novas do b04 {media_u:.1f}.",
        f"- Fichas sem nenhuma parte: {ficha_vazia}.",
        f"- Espécies com ao menos uma parte nova (`so_b04`): {com_novo} de {n}.",
        f"- Espécies com ao menos uma parte divergente: {com_diverge} de {n}.",
        "",
        "## Partes, por classe",
        "",
        "| parte | " + " | ".join(CLASSES) + " |",
        "|---|" + "---:|" * len(CLASSES),
    ]
    for parte in ORDEM_PARTES:
        c = por_parte_classe.get(parte, Counter())
        md.append(f"| {parte} | " + " | ".join(str(c[k]) for k in CLASSES) + " |")
    md.append("| **total** | " + " | ".join(f"**{tot[k]}**" for k in CLASSES) + " |")
    md += ["", "## Divergências mais comuns (parte: ficha → b04)", ""]
    for (parte, f, b), q in diverge_cor.most_common(25):
        md.append(f"- {parte}: {f} → {b} ({q})")
    if falhas:
        md += ["", "## Falhas", ""] + [f"- {s}: {e}" for s, e in falhas]
    (saida / "resumo.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
