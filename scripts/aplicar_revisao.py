"""Aplica pela curadoria as decisões da revisão do ciclo 3b que já dizem o valor.

Lê as decisões que o `revisao_pendencias.py --aplicar` gravou nos arquivos das listas e calcula,
a partir da ficha de hoje, o valor final de cada campo:

- K2 (`diff_fichas.tsv` do builder), `ok = nao`: tira o que a Wikipedia acrescentou (a cauda, a
  fêmea que só ela descreveu, os pares parte-cor, a faixa de tamanho que mudou);
- D2 (`avaliacao/revisao_fichas.csv`), `revisado = corrigir`:
  - `wikipedia_confirmada`: acrescenta os valores que a Wikipedia traz e pessoas citaram; um par
    numa parte que já tem outra cor **não** é trocado aqui (vai para as propostas);
  - `lacuna` e `cor_composta`: o que a sugestão do item diz (`LACUNAS`), só se ainda faltar;
- D4 (`fuse_curadoria_rever.tsv` do builder), `revisado = tirar`: a correção da curadoria deixa
  de pôr na plumagem de referência as cores que a extração pôs só na fêmea.

Os itens em que "corrigir" não diz o valor ficam em `reports/revisao/propostas_pendentes.json`,
para a tela de propostas (`propostas_revisao.py` monta `propostas.tsv`). Com `--propostas`, lê as
decisões dessa tela em vez das listas: `aceitar` grava a proposta, `outro` grava o valor escrito
na observação (no mesmo formato), `manter` e `duvida` não mudam nada; o registro vai para
`aplicadas_propostas.tsv`. Sem `--gravar`, só mostra o plano. Com `--gravar`, cada campo passa pela
`Curadoria.definir` (a mesma da página: valida, grava em `species_overrides` com o histórico e o
valor automático para reverter, e atualiza a ficha e os filtros da busca). Rode o `fuse` do builder
depois, para a próxima reconstrução chegar ao mesmo resultado.

    poetry run python scripts/aplicar_revisao.py [--propostas] [--gravar]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from avesrag_assistant import vocabulario
from avesrag_assistant.api.curadoria import Curadoria
from avesrag_assistant.comum import overrides as ov
from avesrag_assistant.comum.colecoes import SPECIES
from avesrag_assistant.db import get_db
from avesrag_assistant.settings import get_settings

RAIZ = Path(__file__).resolve().parents[1]
BUILDER = RAIZ.parent / "avesrag-dataset-builder"
K2 = BUILDER / "reports" / "ciclo3b" / "diff_fichas.tsv"
D2 = RAIZ / "avaliacao" / "revisao_fichas.csv"
D4 = BUILDER / "reports" / "fuse_curadoria_rever.tsv"
SAIDA = RAIZ / "reports" / "revisao"
PROPOSTAS = SAIDA / "propostas.tsv"
REMOVER = "(remover)"
POR = "revisao_2026-12-05"

# D2, `lacuna` e `cor_composta`: o que a sugestão de cada item pede (só se ainda faltar).
# (species_id, caminho, acrescentar, tirar)
LACUNAS: list[tuple[str, str, list[str], list[str]]] = [
    ("sp_pyrocephalus_rubinus", "atributos.marcas", ["mascara"], []),
    ("sp_tyrannus_savana", "atributos.cauda", ["bifurcada"], []),
    ("sp_sicalis_flaveola", "atributos.cores", ["laranja"], []),
    ("sp_megascops_choliba", "atributos.marcas", ["topete"], []),
    ("sp_jacana_jacana", "atributos.ambiente", ["beira_de_agua"], []),
    ("sp_jacana_jacana", "atributos.onde_estava", ["na_agua"], []),
    ("sp_colaptes_campestris", "atributos.cores", ["bege"], []),
    ("sp_colaptes_campestris", "atributos.marcas", ["pintado"], []),
    ("sp_colaptes_melanochloros", "atributos.marcas", ["listrado"], []),
    ("sp_accipiter_striatus", "atributos.cores", [], ["azul"]),
]
# Itens de "corrigir" sem valor: vão para a tela de propostas.
TIPOS_SEM_VALOR = (
    "conflito_observado",
    "cores_demais",
    "sem_cor_por_parte",
    "bico",
    "bico_suspeito",
    "tamanho_discordante",
    "aquatica_sem_agua",
)


def ler(caminho: Path) -> list[dict[str, str]]:
    texto = caminho.read_text(encoding="utf-8-sig")
    cabeca = texto.split("\n", 1)[0]
    delim = "\t" if cabeca.count("\t") > cabeca.count(",") else ","
    return list(csv.DictReader(io.StringIO(texto), delimiter=delim))


def itens(texto: str) -> list[str]:
    return [t.strip() for t in texto.split(";") if t.strip()]


def par(texto: str) -> dict[str, str]:
    parte, cor = texto.split(":", 1)
    return {"parte": parte.strip(), "cor": cor.strip()}


def citados(detalhe: str) -> list[str]:
    """Os valores de "a Wikipedia traz e pessoas citaram: branco (2 descrição(ões)), …"."""
    resto = detalhe.split(":", 1)[1] if ":" in detalhe else ""
    return re.findall(r"([\w:]+) \(\d+ descri", resto)


def valor_do_texto(caminho: str, texto: str) -> Any:
    """O valor de um campo escrito como na tela de propostas."""
    texto = texto.strip()
    if texto == REMOVER:
        return None
    tipo = ov.EDITAVEIS.get(caminho)
    partes = [t.strip() for t in texto.split(",") if t.strip()]
    if tipo == "pares":
        if any(":" not in p for p in partes):
            raise ValueError(f"{caminho}: escreva as partes como cabeca:preto ({texto!r})")
        return [par(p) for p in partes]
    if tipo == "lista":
        return partes
    if tipo == "escolha":
        return texto
    raise ValueError(f"{caminho}: a tela de propostas não grava campos do tipo {tipo}")


@dataclass
class Campo:
    """O valor de um campo da ficha enquanto as decisões vão sendo aplicadas."""

    antes: Any
    depois: Any
    origens: list[str] = field(default_factory=list)


class Plano:
    def __init__(self, db) -> None:
        self.db = db
        self.campos: dict[tuple[str, str], Campo] = {}
        self.propostas: list[dict[str, Any]] = []
        self.avisos: list[str] = []

    def _ficha(self, species_id: str) -> dict[str, Any]:
        doc = self.db[SPECIES].find_one({"species_id": species_id}, {"atributos": 1})
        if doc is None:
            raise SystemExit(f"{species_id}: não está na species")
        return doc.get("atributos") or {}

    def campo(self, species_id: str, caminho: str) -> Campo:
        chave = (species_id, caminho)
        if chave not in self.campos:
            atual = self._ficha(species_id).get(caminho.removeprefix("atributos."))
            copia = json.loads(json.dumps(atual)) if atual is not None else None
            self.campos[chave] = Campo(atual, copia)
        return self.campos[chave]

    # -- operações -------------------------------------------------------------------------

    def acrescentar(self, sid: str, caminho: str, valores: list[str], origem: str) -> None:
        c = self.campo(sid, caminho)
        novos = [v for v in valores if v not in (c.depois or [])]
        if novos:
            c.depois = [*(c.depois or []), *novos]
            c.origens.append(origem)

    def tirar(self, sid: str, caminho: str, valores: list[str], origem: str) -> None:
        c = self.campo(sid, caminho)
        if c.depois and any(v in c.depois for v in valores):
            c.depois = [v for v in c.depois if v not in valores] or None
            c.origens.append(origem)

    def acrescentar_par(self, sid: str, p: dict[str, str], origem: str, item: dict) -> None:
        c = self.campo(sid, "atributos.cores_por_parte")
        atuais = c.depois or []
        mesma = next((x for x in atuais if x["parte"] == p["parte"]), None)
        if mesma == p:
            return
        if mesma is not None:  # trocar a cor de uma parte não é o que o item diz: proposta
            self.propostas.append(
                {
                    **item,
                    "proposta": {"troca": f"{p['parte']}: {mesma['cor']} → {p['cor']}"},
                    "motivo_proposta": "a parte já tem outra cor na ficha",
                }
            )
            return
        c.depois = [*atuais, p]
        c.origens.append(origem)
        self.acrescentar(sid, "atributos.cores", [p["cor"]], origem)  # cores contém as partes

    def tirar_par(self, sid: str, p: dict[str, str], origem: str) -> None:
        c = self.campo(sid, "atributos.cores_por_parte")
        if c.depois and p in c.depois:
            c.depois = [x for x in c.depois if x != p] or None
            c.origens.append(origem)

    def remover(self, sid: str, caminho: str, origem: str) -> None:
        c = self.campo(sid, caminho)
        if c.depois is not None:
            c.depois = None
            c.origens.append(origem)

    # -- listas ----------------------------------------------------------------------------

    def k2(self) -> None:
        for r in ler(K2):
            if r["ok"] != "nao":
                continue
            sid, campo, origem = r["species_id"], r["campo"], f"K2 {r['nome']}"
            caminho = f"atributos.{campo}"
            if campo == "femea":
                if r["origem_antes"]:
                    self.avisos.append(f"{origem}: a fêmea já tinha outra fonte; não mexi")
                else:
                    self.remover(sid, caminho, origem)
            elif campo == "cores_por_parte":
                for t in itens(r["entrou"]):
                    self.tirar_par(sid, par(t), origem)
            elif campo == "tamanho":
                self.tirar(sid, caminho, itens(r["entrou"]), origem)
                self.acrescentar(sid, caminho, itens(r["saiu"]), origem)
            elif campo in ("cauda", "cores", "marcas"):
                self.tirar(sid, caminho, itens(r["entrou"]), origem)
            else:
                self.avisos.append(f"{origem}: campo {campo} sem regra; não mexi")

    def d2(self) -> None:
        for r in ler(D2):
            if r["revisado"] != "corrigir":
                continue
            item = {k: r[k] for k in ("tipo", "species_id", "nome", "campo", "detalhe", "sugestao")}
            if r["tipo"] == "wikipedia_confirmada":
                campo = r["campo"].removeprefix("atributos.")
                origem = f"D2 {r['nome']} (Wikipedia + pessoas)"
                for v in citados(r["detalhe"]):
                    if campo == "cores_por_parte":
                        self.acrescentar_par(r["species_id"], par(v), origem, item)
                    else:
                        self.acrescentar(r["species_id"], f"atributos.{campo}", [v], origem)
            elif r["tipo"] in TIPOS_SEM_VALOR:
                self.propostas.append(item)
            elif r["tipo"] not in ("lacuna", "cor_composta"):
                self.avisos.append(f"D2 {r['nome']}: tipo {r['tipo']} sem regra; não mexi")
        for sid, caminho, mais, menos in LACUNAS:
            nome = f"D2 lacuna {sid}"
            if mais:
                self.acrescentar(sid, caminho, mais, nome)
            if menos:
                self.tirar(sid, caminho, menos, nome)
                partes = self.campo(sid, "atributos.cores_por_parte").depois or []
                for p in partes:
                    if p["cor"] in menos:
                        self.avisos.append(f"{nome}: o par {p} ainda tem {p['cor']}")

    def d4(self) -> None:
        for r in ler(D4):
            if r["revisado"] != "tirar":
                continue
            sid, caminho, origem = r["species_id"], r["caminho"], f"D4 {r['species_id']}"
            valores = [v.strip() for v in r["so_da_femea_na_extracao"].split(",") if v.strip()]
            if caminho == "atributos.cores_por_parte":
                for t in valores:
                    self.tirar_par(sid, par(t), origem)
            else:
                self.tirar(sid, caminho, valores, origem)

    # -- saída -----------------------------------------------------------------------------

    def cores_das_partes(self) -> None:
        """Toda cor de `cores_por_parte` fica em `cores` (a regra do `fuse`), depois das retiradas."""
        especies = {
            s for (s, c) in self.campos if c in ("atributos.cores", "atributos.cores_por_parte")
        }
        for sid in sorted(especies):
            partes = self.campo(sid, "atributos.cores_por_parte").depois or []
            faltam = [
                p["cor"]
                for p in partes
                if p["cor"] not in (self.campo(sid, "atributos.cores").depois or [])
            ]
            if faltam:
                self.acrescentar(
                    sid, "atributos.cores", list(dict.fromkeys(faltam)), "cores das partes"
                )

    def validar(self, voc, regras) -> None:
        """O que a curadoria recusaria (uma parte com duas cores, por exemplo) vai para as propostas."""
        for (sid, caminho), c in list(self.campos.items()):
            if c.antes == c.depois:
                continue
            try:
                ov.validar_valor(caminho, c.depois, voc, None, regras)
            except ov.OverrideInvalido as e:
                self.propostas.append(
                    {
                        "tipo": "valor_recusado",
                        "species_id": sid,
                        "campo": caminho,
                        "proposta": {"valor": c.depois},
                        "motivo_proposta": f"a curadoria recusa o valor calculado: {e}",
                        "origens": c.origens,
                    }
                )
                c.depois = c.antes

    def propostas_decididas(self) -> None:
        """As decisões da tela de propostas (`propostas.tsv`)."""
        for r in ler(PROPOSTAS):
            decisao = (r.get("decisao") or "").strip()
            if decisao == "aceitar":
                bruto = r["proposta"]
            elif decisao == "outro":
                bruto = (r.get("observacao") or "").strip()
                if not bruto:
                    self.avisos.append(f'{r["id"]}: "outro" sem valor na observação')
                    continue
            else:
                continue
            try:
                valor = valor_do_texto(r["campo"], bruto)
            except ValueError as e:
                self.avisos.append(f"{r['id']}: {e}")
                continue
            c = self.campo(r["species_id"], r["campo"])
            c.depois = valor
            c.origens.append(f"propostas {r['id']} {decisao}")

    def mudancas(self) -> list[tuple[str, str, Campo]]:
        return [(s, c, v) for (s, c), v in sorted(self.campos.items()) if v.antes != v.depois]


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    args.add_argument("--gravar", action="store_true", help="aplica pela curadoria")
    args.add_argument("--propostas", action="store_true", help="lê só a tela de propostas")
    opcoes = args.parse_args()
    gravar = opcoes.gravar
    db = get_db()
    plano = Plano(db)
    if opcoes.propostas:
        plano.propostas_decididas()
    else:
        plano.k2()
        plano.d2()
        plano.d4()
    plano.cores_das_partes()
    voc, regras = vocabulario.carregar()
    plano.validar(voc, regras)
    mudancas = plano.mudancas()
    por_lista: dict[str, int] = defaultdict(int)
    for sid, caminho, c in mudancas:
        for o in dict.fromkeys(o.split()[0] for o in c.origens):
            por_lista[o] += 1
        print(f"{sid:34} {caminho:26} {c.antes} -> {c.depois}  [{'; '.join(c.origens)}]")
    print(f"\n{len(mudancas)} campos em {len({s for s, _, _ in mudancas})} espécies", end="")
    print(f" ({', '.join(f'{k}: {n}' for k, n in sorted(por_lista.items()))})")
    for a in plano.avisos:
        print("aviso:", a)
    SAIDA.mkdir(parents=True, exist_ok=True)
    if opcoes.propostas:
        for p in plano.propostas:
            print("recusado:", p["species_id"], p["campo"], p.get("motivo_proposta", ""))
    else:
        (SAIDA / "propostas_pendentes.json").write_text(
            json.dumps(plano.propostas, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        print(f"{len(plano.propostas)} itens para a tela de propostas -> propostas_pendentes.json")
    if not gravar:
        print("\nnada gravado (use --gravar)")
        return
    curadoria = Curadoria(db, voc, regras, config_dir=get_settings().compartilhado_dir)
    curadoria.preparar()
    linhas = []
    for sid, caminho, c in mudancas:
        motivo = "Revisão do ciclo 3b: " + "; ".join(dict.fromkeys(c.origens))
        curadoria.definir(sid, caminho, c.depois, por=POR, motivo=motivo)
        linhas.append([sid, caminho, json.dumps(c.antes), json.dumps(c.depois), motivo])
    registro = "aplicadas_propostas.tsv" if opcoes.propostas else "aplicadas_2026-12-05.tsv"
    with (SAIDA / registro).open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["species_id", "caminho", "antes", "depois", "motivo"])
        w.writerows(linhas)
    print(f"\n{len(linhas)} correções gravadas -> reports/revisao/{registro}")


if __name__ == "__main__":
    main()
