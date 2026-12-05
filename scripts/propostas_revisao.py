"""Propostas para os itens da revisão do ciclo 3b em que "corrigir" não diz o valor.

Lê `reports/revisao/propostas_pendentes.json` (do `aplicar_revisao.py`), os bicos marcados na
fila das fichas novas (K4) e as linhas da D4 que voltaram sem decisão, e grava
`reports/revisao/propostas.tsv`: uma linha por item, com o valor de hoje, a proposta (o valor
final do campo), o porquê e as evidências das fontes. A proposta sai de regras simples, nunca de
um LLM:

- conflito com uma descrição: acrescenta o que a pessoa disse só se alguma fonte também disser
  (o `b01` no WikiAves ou na Wikipedia, o `b02`, as partes do `b04` na `species_v2`); senão,
  mantém a ficha;
- cores demais: tira as cores que não estão nas partes, na fêmea nem na Wikipedia;
- sem cor por parte: os pares da Wikipedia e do `b04`, uma cor por parte, só com cores da ficha;
- bico: o tipo mais comum entre as outras espécies do gênero na base (senão, da família);
- tamanho discordante: as duas faixas (a do comprimento e a da massa);
- troca de cor de uma parte (Wikipedia + pessoas): a troca, com a frase da Wikipedia.

A revisão é pela aba "Propostas" do `revisao_pendencias.py`; o `aplicar_revisao.py --propostas`
grava o que for aceito.

    poetry run python scripts/propostas_revisao.py
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

from avesrag_assistant.comum.colecoes import SPECIES
from avesrag_assistant.db import get_db

RAIZ = Path(__file__).resolve().parents[1]
BUILDER = RAIZ.parent / "avesrag-dataset-builder"
PENDENTES = RAIZ / "reports" / "revisao" / "propostas_pendentes.json"
FILA_NOVAS = RAIZ / "reports" / "ciclo3b" / "etapa4" / "fila_novas.tsv"
D4 = BUILDER / "reports" / "fuse_curadoria_rever.tsv"
SAIDA = RAIZ / "reports" / "revisao" / "propostas.tsv"
REMOVER = "(remover)"
COLUNAS = [
    "id",
    "species_id",
    "nome",
    "tipo",
    "campo",
    "valor_atual",
    "proposta",
    "por_que",
    "evidencias",
    "decisao",
    "observacao",
]
COMPRIMENTO = {"pequeno": (0, 20), "medio": (20, 70), "grande": (70, 1000)}


# -- notação dos valores (a mesma que o aplicar_revisao.py lê) -----------------------------


def texto(campo: str, valor: Any) -> str:
    if valor is None:
        return REMOVER
    if campo == "atributos.cores_por_parte":
        return ", ".join(f"{p['parte']}:{p['cor']}" for p in valor)
    if isinstance(valor, list):
        return ", ".join(valor)
    return str(valor)


# -- fontes ---------------------------------------------------------------------------------


class Fontes:
    def __init__(self, db) -> None:
        self.db = db

    def ficha(self, sid: str) -> dict[str, Any]:
        doc = self.db[SPECIES].find_one(
            {"species_id": sid}, {"atributos": 1, "taxonomia": 1, "nomes": 1, "perfil": 1}
        )
        return doc or {}

    def extracao(self, sid: str, prompt: str, fonte: str | None = None) -> dict[str, Any]:
        _id = f"{sid}:{prompt}" + (f":{fonte}" if fonte else "")
        doc = self.db.species_extractions.find_one({"_id": _id}, {"saida": 1}) or {}
        return doc.get("saida") or {}

    def valores(self, saida: dict[str, Any], campo: str) -> dict[str, str]:
        """{valor: evidência} de um campo de lista do `b01` ou do `b02`."""
        return {i["valor"]: i.get("evidencia", "") for i in saida.get(campo) or []}

    def pares(self, saida: dict[str, Any], prefixo: str = "") -> dict[str, tuple[str, str]]:
        """{parte: (cor, evidência)} das cores por parte do `b01` (a primeira cor de cada parte)."""
        out: dict[str, tuple[str, str]] = {}
        for i in saida.get(f"{prefixo}cores_por_parte") or []:
            out.setdefault(i["parte"], (i["cor"], i.get("evidencia", "")))
        return out

    def b04(self, sid: str) -> tuple[str, dict[str, str]]:
        """A frase do b04 e as partes que a `species_v2` ganhou dela."""
        frase = (self.db.species_image_descriptions.find_one({"species_id": sid}) or {}).get(
            "descricao", ""
        )
        v2 = self.db.species_v2.find_one({"species_id": sid}, {"atributos.cores_por_parte": 1})
        partes = {
            p["parte"]: p["cor"]
            for p in ((v2 or {}).get("atributos") or {}).get("cores_por_parte") or []
        }
        return frase, partes

    def bico_do_genero(self, sid: str) -> tuple[str | None, str]:
        """O tipo mais comum entre as outras espécies do gênero; a família só como evidência."""
        tax = self.ficha(sid).get("taxonomia") or {}
        contas = {}
        for nivel in ("genero", "familia"):
            outros = [
                (d.get("atributos") or {}).get("bico_tipo")
                for d in self.db[SPECIES].find(
                    {f"taxonomia.{nivel}": tax.get(nivel), "species_id": {"$ne": sid}},
                    {"atributos.bico_tipo": 1},
                )
            ]
            contas[nivel] = Counter(o for o in outros if o)
        familia = f"família {tax.get('familia')}: {dict(contas['familia'])}"
        if contas["genero"]:
            tipo, n = contas["genero"].most_common(1)[0]
            total = sum(contas["genero"].values())
            return tipo, f"gênero {tax.get('genero')}: {dict(contas['genero'])} ({n} de {total})"
        return None, f"nenhuma outra espécie do gênero {tax.get('genero')} na base; {familia}"


# -- regras ---------------------------------------------------------------------------------


def _como_itens(campo: str, valor: Any) -> list[str]:
    if campo == "cores_por_parte":
        return [f"{p['parte']}:{p['cor']}" for p in valor or []]
    return list(valor or [])


def disse(item: dict[str, Any]) -> list[str]:
    m = re.search(r"a pessoa disse: ([^(]+)", item.get("detalhe", ""))
    return [v.strip() for v in m.group(1).split(",") if v.strip()] if m else []


def proposta_conflito(f: Fontes, item: dict[str, Any]) -> dict[str, Any]:
    sid, campo = item["species_id"], item["campo"].removeprefix("atributos.")
    caminho = f"atributos.{campo}"
    atual = (f.ficha(sid).get("atributos") or {}).get(campo)
    wa, wp = f.extracao(sid, "b01_aparencia"), f.extracao(sid, "b01_aparencia", "wikipedia_en")
    b02 = f.extracao(sid, "b02_comportamento")
    frase, v2 = f.b04(sid)
    evid, apoiados = [], []
    for v in disse(item):
        if campo == "cores_por_parte" and ":" in v:
            parte, cor = v.split(":", 1)
            for nome, fonte in (("WikiAves", f.pares(wa)), ("Wikipedia", f.pares(wp))):
                if fonte.get(parte, ("",))[0] == cor:
                    apoiados.append(v)
                    evid.append(f"{nome}: “{fonte[parte][1]}”")
            if v2.get(parte) == cor:
                apoiados.append(v)
                evid.append(f"ilustração (b04): “{frase}”")
        else:
            for nome, saida in (("WikiAves", wa), ("Wikipedia", wp), ("WikiAves b02", b02)):
                achados = f.valores(saida, campo)
                if v in achados:
                    apoiados.append(v)
                    evid.append(f"{nome}: {v} “{achados[v]}”")
    apoiados = list(dict.fromkeys(apoiados))
    ja = [v for v in apoiados if v in _como_itens(campo, atual)]
    if apoiados and len(ja) == len(apoiados):
        return {
            "caminho": caminho,
            "valor": atual,
            "proposta": atual,
            "por_que": f"já está na ficha (entrou nas correções de hoje): {', '.join(ja)}",
            "evidencias": [item.get("detalhe", ""), *evid],
        }
    if not apoiados:
        return {
            "caminho": caminho,
            "valor": atual,
            "proposta": atual,
            "por_que": f"nenhuma fonte diz {', '.join(disse(item))}: manter a ficha",
            "evidencias": [item.get("detalhe", "")],
        }
    if campo == "cores_por_parte":
        novo = {p["parte"]: p["cor"] for p in atual or []}
        for v in apoiados:
            parte, cor = v.split(":", 1)
            novo[parte] = cor
        proposta = [{"parte": p, "cor": c} for p, c in novo.items()]
    else:
        proposta = [*(atual or []), *(v for v in apoiados if v not in (atual or []))]
    return {
        "caminho": caminho,
        "valor": atual,
        "proposta": proposta,
        "por_que": f"a pessoa disse e as fontes confirmam: {', '.join(apoiados)}",
        "evidencias": [item.get("detalhe", ""), *evid],
    }


def proposta_cores_demais(f: Fontes, item: dict[str, Any]) -> dict[str, Any]:
    sid = item["species_id"]
    at = f.ficha(sid).get("atributos") or {}
    cores = at.get("cores") or []
    nas_partes = {p["cor"] for p in at.get("cores_por_parte") or []}
    na_femea = set((at.get("femea") or {}).get("cores") or [])
    wa = f.valores(f.extracao(sid, "b01_aparencia"), "cores")
    wp = f.valores(f.extracao(sid, "b01_aparencia", "wikipedia_en"), "cores")
    ficam = [c for c in cores if c in nas_partes or c in na_femea or c in wp]
    saem = [c for c in cores if c not in ficam]
    evid = [f"{c}: WikiAves “{wa.get(c, '—')}”" for c in saem]
    evid += [f"partes da ficha: {', '.join(sorted(nas_partes)) or '—'}"]
    evid += [f"Wikipedia: {', '.join(wp) or '—'}"]
    return {
        "caminho": "atributos.cores",
        "valor": cores,
        "proposta": ficam if saem and ficam else cores,
        "por_que": (
            f"tirar {', '.join(saem)}: não estão nas partes, na fêmea nem na Wikipedia"
            if saem and ficam
            else "todas as cores têm apoio nas partes, na fêmea ou na Wikipedia: manter"
        ),
        "evidencias": evid,
    }


def proposta_sem_partes(f: Fontes, item: dict[str, Any]) -> dict[str, Any]:
    sid = item["species_id"]
    at = f.ficha(sid).get("atributos") or {}
    cores = set(at.get("cores") or [])
    wp = f.pares(f.extracao(sid, "b01_aparencia", "wikipedia_en"))
    frase, v2 = f.b04(sid)
    pares, evid = {}, []
    for parte, (cor, ev) in wp.items():
        if cor in cores:
            pares[parte] = cor
            evid.append(f"Wikipedia {parte}:{cor} “{ev}”")
    for parte, cor in v2.items():
        if parte not in pares and cor in cores:
            pares[parte] = cor
            evid.append(f"ilustração (b04) {parte}:{cor}")
    if frase:
        evid.append(f"frase do b04: “{frase}”")
    proposta = [{"parte": p, "cor": c} for p, c in pares.items()] or None
    return {
        "caminho": "atributos.cores_por_parte",
        "valor": at.get("cores_por_parte"),
        "proposta": proposta,
        "por_que": (
            f"{len(pares)} partes da Wikipedia e da ilustração, só com cores que a ficha já tem"
            if pares
            else "nenhuma fonte dá a cor das partes: manter sem"
        ),
        "evidencias": evid,
    }


def proposta_bico(f: Fontes, item: dict[str, Any]) -> dict[str, Any]:
    sid = item["species_id"]
    atual = (f.ficha(sid).get("atributos") or {}).get("bico_tipo")
    tipo, conta = f.bico_do_genero(sid)
    evid = [conta, item.get("sugestao", "")]
    return {
        "caminho": "atributos.bico_tipo",
        "valor": atual,
        "proposta": tipo or atual,
        "por_que": (
            f"o tipo mais comum no {conta.split(':')[0]}"
            if tipo and tipo != atual
            else "o gênero tem o mesmo tipo: manter (ou escrever o tipo certo na observação)"
            if tipo
            else "sem outra espécie do gênero para comparar: manter, ou escrever o tipo certo"
        ),
        "evidencias": evid,
    }


def proposta_tamanho(f: Fontes, item: dict[str, Any]) -> dict[str, Any]:
    sid = item["species_id"]
    atual = (f.ficha(sid).get("atributos") or {}).get("tamanho")
    faixas = re.findall(r"\['(\w+)'\]", item.get("detalhe", ""))
    proposta = [t for t in ("pequeno", "medio", "grande") if t in {*(atual or []), *faixas}]
    return {
        "caminho": "atributos.tamanho",
        "valor": atual,
        "proposta": proposta,
        "por_que": "as duas faixas: a do comprimento (inclui a cauda) e a da massa (o corpo)",
        "evidencias": [item.get("detalhe", "")],
    }


def proposta_agua(f: Fontes, item: dict[str, Any]) -> dict[str, Any]:
    sid = item["species_id"]
    atual = (f.ficha(sid).get("atributos") or {}).get("ambiente")
    b02 = f.valores(f.extracao(sid, "b02_comportamento"), "ambiente")
    agua = [v for v in ("brejo", "beira_de_agua") if v in b02]
    return {
        "caminho": "atributos.ambiente",
        "valor": atual,
        "proposta": [*(atual or []), *agua] if agua else atual,
        "por_que": (
            f"o WikiAves cita {', '.join(agua)}"
            if agua
            else "nenhuma fonte cita água: manter (a família é aquática, mas a espécie pode não ser)"
        ),
        "evidencias": [f"WikiAves b02: {', '.join(f'{k} “{v}”' for k, v in b02.items()) or '—'}"],
    }


def proposta_troca(f: Fontes, item: dict[str, Any]) -> dict[str, Any]:
    sid = item["species_id"]
    atual = (f.ficha(sid).get("atributos") or {}).get("cores_por_parte") or []
    parte, resto = item["proposta"]["troca"].split(":", 1)
    cor = resto.split("→")[1].strip()
    proposta = [
        {"parte": p["parte"], "cor": cor if p["parte"] == parte else p["cor"]} for p in atual
    ]
    return {
        "caminho": "atributos.cores_por_parte",
        "valor": atual,
        "proposta": proposta,
        "por_que": f"trocar {item['proposta']['troca']} (a Wikipedia diz e pessoas citaram)",
        "evidencias": [item.get("detalhe", "")],
    }


def proposta_recusado(f: Fontes, item: dict[str, Any]) -> dict[str, Any]:
    """Uma parte com duas cores: fica a que a Wikipedia confirma, senão a primeira."""
    sid = item["species_id"]
    wp = f.pares(f.extracao(sid, "b01_aparencia", "wikipedia_en"))
    escolhidas: dict[str, str] = {}
    evid = []
    for p in item["proposta"]["valor"]:
        parte = p["parte"]
        if parte not in escolhidas or wp.get(parte, ("",))[0] == p["cor"]:
            escolhidas[parte] = p["cor"]
    for parte, (cor, ev) in wp.items():
        evid.append(f"Wikipedia {parte}:{cor} “{ev}”")
    atual = (f.ficha(sid).get("atributos") or {}).get("cores_por_parte")
    return {
        "caminho": "atributos.cores_por_parte",
        "valor": atual,
        "proposta": [{"parte": k, "cor": v} for k, v in escolhidas.items()],
        "por_que": "uma cor por parte (a curadoria não aceita duas), e sem a cauda verde (K2)",
        "evidencias": [item.get("motivo_proposta", ""), *evid],
    }


REGRAS = {
    "conflito_observado": proposta_conflito,
    "cores_demais": proposta_cores_demais,
    "sem_cor_por_parte": proposta_sem_partes,
    "bico": proposta_bico,
    "bico_suspeito": proposta_bico,
    "tamanho_discordante": proposta_tamanho,
    "aquatica_sem_agua": proposta_agua,
    "wikipedia_confirmada": proposta_troca,
    "valor_recusado": proposta_recusado,
}


def itens_k4() -> list[dict[str, Any]]:
    with FILA_NOVAS.open(encoding="utf-8") as fh:
        linhas = list(csv.DictReader(fh, delimiter="\t"))
    return [
        {
            "tipo": "bico_suspeito",
            "species_id": r["species_id"],
            "nome": r["nome"],
            "campo": "atributos.bico_tipo",
            "sugestao": r.get("sugestao", ""),
            "origem": "K4",
        }
        for r in linhas
        if r.get("revisado") == "corrigir" and "bico" in r.get("sinais", "")
    ]


def itens_d4(f: Fontes) -> list[dict[str, Any]]:
    """As linhas da D4 que voltaram sem decisão depois das correções de hoje: manter."""
    with D4.open(encoding="utf-8") as fh:
        linhas = [r for r in csv.DictReader(fh, delimiter="\t") if not r.get("revisado")]
    out = []
    for r in linhas:
        sid, caminho = r["species_id"], r["caminho"]
        atual = (f.ficha(sid).get("atributos") or {}).get(caminho.removeprefix("atributos."))
        partes = {
            p["cor"] for p in (f.ficha(sid).get("atributos") or {}).get("cores_por_parte") or []
        }
        out.append(
            {
                "tipo": "d4_nova",
                "species_id": sid,
                "campo": caminho,
                "valor": atual,
                "proposta": atual,
                "por_que": (
                    f"a extração pôs {r['so_da_femea_na_extracao']} só na fêmea, mas essas cores "
                    "estão nas partes que você manteve: manter (tirar quebraria a regra de que as "
                    "cores incluem as das partes)"
                    if set(re.split(r",\s*", r["so_da_femea_na_extracao"])) <= partes
                    else f"a extração pôs {r['so_da_femea_na_extracao']} só na fêmea"
                ),
                "evidencias": ["linha nova da D4, criada pelas correções de hoje"],
            }
        )
    return out


def main() -> None:
    db = get_db()
    f = Fontes(db)
    pendentes = json.loads(PENDENTES.read_text(encoding="utf-8")) + itens_k4()
    linhas = [(item, REGRAS[item["tipo"]](f, item)) for item in pendentes]
    for item in itens_d4(f):
        linhas.append((item, item))
    with SAIDA.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(COLUNAS)
        for n, (item, p) in enumerate(linhas, 1):
            sid = item["species_id"]
            nome = item.get("nome") or ((f.ficha(sid).get("nomes") or {}).get("pt") or [sid])[0]
            caminho = p["caminho"] if "caminho" in p else item["campo"]
            evid = " | ".join(e.replace("\t", " ").replace("\n", " ") for e in p["evidencias"] if e)
            w.writerow(
                [
                    f"p{n:03d}",
                    sid,
                    nome,
                    item.get("origem", "D2") + " " + item["tipo"],
                    caminho,
                    texto(caminho, p["valor"]),
                    texto(caminho, p["proposta"]),
                    p["por_que"],
                    evid,
                    "",
                    "",
                ]
            )
    iguais = sum(1 for _, p in linhas if p["valor"] == p["proposta"])
    print(f"{len(linhas)} propostas -> {SAIDA}")
    print(f"  {len(linhas) - iguais} mudam a ficha; {iguais} propõem manter")


if __name__ == "__main__":
    main()
