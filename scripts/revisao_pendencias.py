"""Tela de revisão das pendências: um HTML só, sem servidor e sem CDN.

    poetry run python scripts/revisao_pendencias.py
        # gera reports/revisao/pendencias.html (abra no navegador)
    poetry run python scripts/revisao_pendencias.py --aplicar ~/Downloads/decisoes_revisao.json
        # escreve as decisões nas colunas de revisão dos arquivos de origem

A página junta as listas que esperam a revisão da usuária (K2, D2, D4 e K4 do ciclo 3b; as notas
do chat; a fidelidade do chat; a amostra do "Pode ser confundido com"). Cada item aparece sob a
ave, com a foto, os links do WikiAves e, quando ajuda, os atributos da ficha de agora. As
decisões ficam no navegador (`localStorage`); "Exportar" baixa um JSON com elas, e o `--aplicar`
grava cada decisão na coluna de revisão do arquivo de origem e guarda uma cópia do JSON em
`reports/revisao/`. Gerar só lê o banco; o texto do WikiAves das notas fica só nesta máquina.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[1]
BUILDER = RAIZ.parent / "avesrag-dataset-builder"
SAIDA = RAIZ / "reports" / "revisao" / "pendencias.html"
WIKIAVES = "https://www.wikiaves.com.br"


@dataclass(frozen=True)
class Lista:
    id: str
    titulo: str
    descricao: str
    arquivo: Path
    chave: tuple[str, ...]
    especie: str  # coluna com o species_id que agrupa os itens
    col_decisao: str
    col_obs: str | None  # None: a decisão e o texto vão juntos na col_decisao ("codigo: texto")
    opcoes: tuple[tuple[str, str], ...]
    campos: tuple[tuple[str, ...], ...] = ()  # (coluna, rótulo[, coluna da origem])
    longos: tuple[tuple[str, str], ...] = ()
    lado_a_lado: tuple[str, str] | None = None
    quebrar: tuple[str, ...] = ()  # colunas com itens separados por " | "
    filtro: str | None = None
    filtro_padrao: str | None = None
    especies_extras: tuple[str, ...] = ()  # colunas com outro species_id (miniatura)
    ficha: bool = False  # mostra os atributos da ficha de agora no topo da ave
    origem: str = field(default="")


ATRIBUTOS_NOVAS = (
    "tamanho",
    "comprimento_cm",
    "cores",
    "cores_por_parte",
    "femea",
    "marcas",
    "cauda",
    "bico_tipo",
    "silhueta",
    "ambiente",
    "onde_estava",
    "grupo",
)
NOTAS = dict(
    chave=("species_id", "secao"),
    especie="species_id",
    col_decisao="revisao",
    col_obs=None,
    opcoes=(("ok", "Notas ok"), ("problema", "Problema"), ("duvida", "Dúvida")),
    campos=(("secao", "Seção"), ("numeros_faltando", "Números do original que faltam")),
    lado_a_lado=("original", "notas"),
    quebrar=("notas",),
)

LISTAS = (
    Lista(
        id="k2",
        titulo="K2 · O que a Wikipedia mudou",
        descricao=(
            "Etapa 3: cada mudança que a extração da Wikipedia fez numa ficha (só entrou valor, "
            "fora o tamanho da tesourinha). Aceitar = a mudança está certa para a ave."
        ),
        origem="plano_ciclo3b.md §10.6",
        arquivo=BUILDER / "reports" / "ciclo3b" / "diff_fichas.tsv",
        chave=("species_id", "campo"),
        especie="species_id",
        col_decisao="ok",
        col_obs="nota",
        opcoes=(("sim", "Aceitar"), ("nao", "Rejeitar"), ("duvida", "Dúvida")),
        campos=(
            ("campo", "Campo"),
            ("entrou", "Entrou"),
            ("saiu", "Saiu"),
            ("origem_antes", "Origem antes"),
            ("origem_depois", "Origem depois"),
        ),
        filtro="campo",
        ficha=True,
    ),
    Lista(
        id="d2",
        titulo="D2 · Fichas para revisão",
        descricao=(
            "O `revisar-fichas`: as 21 linhas `wikipedia_confirmada` (o que pessoas citaram, a "
            "Wikipedia tem e a ficha não) são a D2 do ciclo 3b; as outras são os conflitos das "
            "avaliações, a coerência e o backlog. Só aves da calibração."
        ),
        origem="plano_ciclo3b.md §10.6",
        arquivo=RAIZ / "avaliacao" / "revisao_fichas.csv",
        chave=("species_id", "tipo", "campo"),
        especie="species_id",
        col_decisao="revisado",
        col_obs="observacao",
        opcoes=(
            ("ficha_ok", "Ficha está certa"),
            ("corrigir", "Corrigir a ficha"),
            ("duvida", "Dúvida"),
        ),
        campos=(
            ("prioridade", "Prioridade"),
            ("tipo", "Tipo"),
            ("campo", "Campo"),
            ("valor_na_ficha", "Na ficha"),
            ("sugestao", "Sugestão"),
            ("no_backlog", "No backlog"),
        ),
        longos=(("detalhe", "Detalhe"), ("evidencia", "Evidência")),
        filtro="tipo",
        filtro_padrao="wikipedia_confirmada",
        ficha=True,
    ),
    Lista(
        id="d4",
        titulo="D4 · Correções de cor da curadoria",
        descricao=(
            "Aves que ficaram com a fêmea separada e têm correção manual de cor: estas cores da "
            "correção a extração nova pôs só na fêmea. A correção vale inteira para a referência "
            "(decisão de 04/12); aqui se decide se fica."
        ),
        origem="plano_ciclo3b.md §10.3",
        arquivo=BUILDER / "reports" / "fuse_curadoria_rever.tsv",
        chave=("species_id", "caminho"),
        especie="species_id",
        col_decisao="revisado",
        col_obs="observacao",
        opcoes=(
            ("manter", "Manter na correção"),
            ("tirar", "Tirar da correção"),
            ("duvida", "Dúvida"),
        ),
        campos=(("caminho", "Campo"), ("so_da_femea_na_extracao", "Só da fêmea na extração")),
        ficha=True,
    ),
    Lista(
        id="k4",
        titulo="K4 · Fichas novas do Triângulo",
        descricao=(
            "As 78 aves que entraram na etapa 4, com os atributos que a busca usa e a origem de "
            "cada um. As de prioridade média têm um sinal de coerência."
        ),
        origem="plano_ciclo3b.md §10.7",
        arquivo=RAIZ / "reports" / "ciclo3b" / "etapa4" / "fila_novas.tsv",
        chave=("species_id",),
        especie="species_id",
        col_decisao="revisado",
        col_obs="observacao",
        opcoes=(("ok", "Ficha ok"), ("corrigir", "Corrigir"), ("duvida", "Dúvida")),
        campos=(
            ("prioridade", "Prioridade"),
            ("sinais", "Sinais"),
            *((c, c.replace("_", " "), f"{c}_origem") for c in ATRIBUTOS_NOVAS),
        ),
        longos=(("motivo", "Motivo"), ("sugestao", "Sugestão")),
        filtro="prioridade",
    ),
    Lista(
        id="notas_novas",
        titulo="Notas do chat · aves novas",
        descricao=(
            "As notas do WikiAves (c06) das 77 aves novas, seção por seção, ao lado do original. "
            "Conferir se dizem o mesmo que o original, sem inventar."
        ),
        origem="plano_ciclo3b.md §10.7",
        arquivo=RAIZ / "reports" / "ciclo3b" / "etapa4" / "notas_novas.tsv",
        **NOTAS,
    ),
    Lista(
        id="notas_0312",
        titulo="Notas do chat · 10 aves de 03/12",
        descricao="A revisão das notas pedida em 03/12, antes de gerar para todas as aves.",
        origem="plano_chat_especie.md §10.6",
        arquivo=RAIZ / "reports" / "chat_especie" / "notas_revisao.tsv",
        **NOTAS,
    ),
    Lista(
        id="chat",
        titulo="Chat da espécie · fidelidade",
        descricao=(
            "As 40 perguntas do `avaliar-chat`: a resposta diz só o que as fontes dizem? Os ids "
            "são os trechos usados (W/P Wikipedia, A WikiAves, F ficha)."
        ),
        origem="plano_chat_especie.md, A5.7",
        arquivo=RAIZ / "reports" / "chat_especie" / "avaliacao.tsv",
        chave=("id",),
        especie="especie",
        col_decisao="fidelidade",
        col_obs="observacao",
        opcoes=(("fiel", "Fiel"), ("parcial", "Em parte"), ("infiel", "Acrescentou ou errou")),
        campos=(
            ("id", "Caso"),
            ("esperado", "Esperado"),
            ("obtido", "Obtido"),
            ("tipo_certo", "Tipo certo"),
            ("ids", "Trechos"),
            ("fontes", "Fontes"),
            ("so_wikiaves", "Só WikiAves"),
            ("recusas", "Recusas"),
        ),
        longos=(("pergunta", "Pergunta"), ("resposta", "Resposta")),
        filtro="obtido",
    ),
    Lista(
        id="confusoes",
        titulo="Pode ser confundido com",
        descricao=(
            "A amostra de 40 aves das `confusoes` (A5.1, etapa 5): a vizinha faz sentido como "
            "ave parecida, e a diferença ajuda a separar?"
        ),
        origem="BACKLOGS.md A5.1",
        arquivo=RAIZ / "reports" / "confusoes" / "amostra.tsv",
        chave=("species_id", "vizinha_id"),
        especie="species_id",
        col_decisao="avaliacao",
        col_obs="observacao",
        opcoes=(("boa", "Faz sentido"), ("ruim", "Não faz sentido"), ("duvida", "Dúvida")),
        campos=(
            ("posicao", "Posição"),
            ("vizinha_id", "Vizinha"),
            ("origem", "Origem"),
            ("nota", "Nota"),
            ("diferenca", "Diferença mostrada"),
        ),
        filtro="grupo",
        especies_extras=("vizinha_id",),
    ),
    Lista(
        id="propostas",
        titulo='Propostas · os "corrigir" sem valor',
        descricao=(
            "Os itens que você marcou para corrigir sem dizer o valor (D2 e K4), as trocas de cor "
            "de uma parte e as linhas novas da D4, cada um com uma proposta tirada das fontes "
            "(o b01 no WikiAves e na Wikipedia, o b02, a ilustração e as outras espécies do gênero). "
            'A proposta é o valor final do campo. "Outro valor": escreva o valor na observação, '
            "no mesmo formato (cores separadas por vírgula; partes como cabeca:preto; (remover) "
            "para tirar o campo)."
        ),
        origem="scripts/propostas_revisao.py",
        arquivo=RAIZ / "reports" / "revisao" / "propostas.tsv",
        chave=("id",),
        especie="species_id",
        col_decisao="decisao",
        col_obs="observacao",
        opcoes=(
            ("aceitar", "Aceitar a proposta"),
            ("manter", "Manter a ficha"),
            ("outro", "Outro valor (na observação)"),
            ("duvida", "Dúvida"),
        ),
        campos=(
            ("tipo", "Item"),
            ("campo", "Campo"),
            ("valor_atual", "Na ficha hoje"),
            ("proposta", "Proposta"),
        ),
        longos=(("por_que", "Por quê"), ("evidencias", "Evidências")),
        quebrar=("evidencias",),
        filtro="tipo",
        ficha=True,
    ),
)


# -- arquivos ----------------------------------------------------------------------------


def _formato(caminho: Path) -> tuple[str, str, str]:
    """(delimitador, fim de linha, codificação) do arquivo como está."""
    bruto = caminho.read_bytes()
    codificacao = "utf-8-sig" if bruto.startswith(b"\xef\xbb\xbf") else "utf-8"
    fim = "\r\n" if b"\r\n" in bruto[:5000] else "\n"
    return ("," if caminho.suffix == ".csv" else "\t"), fim, codificacao


def ler(caminho: Path) -> tuple[list[str], list[dict[str, str]]]:
    delim, _, cod = _formato(caminho)
    with caminho.open(encoding=cod, newline="") as arq:
        leitor = csv.DictReader(arq, delimiter=delim)
        return list(leitor.fieldnames or []), list(leitor)


def chaves(lista: Lista, linhas: list[dict[str, str]]) -> list[str]:
    """A chave de cada linha; a que se repete (as notas tiradas por cópia) ganha "#2", "#3"..."""
    vistas: dict[str, int] = {}
    saida = []
    for linha in linhas:
        k = " · ".join(linha.get(c, "") for c in lista.chave)
        vistas[k] = vistas.get(k, 0) + 1
        saida.append(k if vistas[k] == 1 else f"{k} #{vistas[k]}")
    return saida


def decisao_atual(lista: Lista, linha: dict[str, str]) -> dict[str, str] | None:
    bruto = (linha.get(lista.col_decisao) or "").strip()
    texto = (linha.get(lista.col_obs) or "").strip() if lista.col_obs else ""
    codigos = {c for c, _ in lista.opcoes}
    if lista.col_obs is None and ":" in bruto:
        bruto, texto = (x.strip() for x in bruto.split(":", 1))
    if not bruto and not texto:
        return None
    if bruto in codigos:
        return {"d": bruto, "t": texto}
    return {"d": "", "t": " ".join(x for x in (bruto, texto) if x)}


# -- dados das aves ----------------------------------------------------------------------


def _texto(v: Any) -> str:
    if v is None or v == [] or v == {}:
        return ""
    if isinstance(v, list) and v and isinstance(v[0], dict) and "parte" in v[0]:
        return ", ".join(f"{x['parte']}:{x['cor']}" for x in v)
    if isinstance(v, dict):
        return "; ".join(f"{k}: {_texto(x)}" for k, x in v.items() if _texto(x))
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    return str(v)


def aves(db: Any, ids: set[str]) -> dict[str, dict[str, Any]]:
    from avesrag_assistant.comum.colecoes import SPECIES

    registro = {
        r["species_id"]: (r.get("chaves") or {}).get("wikiaves")
        for r in db.species_registry.find({"species_id": {"$in": list(ids)}})
    }
    paginas = {
        w["_id"]: (w.get("dados") or {}).get("lista") or {}
        for w in db.raw_wikiaves.find(
            {"_id": {"$in": [x for x in registro.values() if x]}}, {"dados.lista": 1}
        )
    }
    saida = {}
    for d in db[SPECIES].find({"species_id": {"$in": list(ids)}}):
        sid = d["species_id"]
        foto = (d.get("midia") or {}).get("foto") or {}
        lista = paginas.get(registro.get(sid) or "", {})
        a = d.get("atributos") or {}
        prov = d.get("_prov") or {}
        saida[sid] = {
            "nome": ((d.get("nomes") or {}).get("pt") or [d["nome_cientifico"]])[0],
            "cientifico": d["nome_cientifico"],
            "familia": (d.get("taxonomia") or {}).get("familia", ""),
            "foto": foto.get("url", "") if str(foto.get("url", "")).startswith("https://") else "",
            "foto_link": foto.get("link", ""),
            "foto_credito": foto.get("credito", ""),
            "wikiaves": f"{WIKIAVES}{lista['url']}" if lista.get("url") else "",
            "wikiaves_fotos": f"{WIKIAVES}/{lista['url_fotos']}" if lista.get("url_fotos") else "",
            "ficha": [
                [c, _texto(a.get(c)), (prov.get(f"atributos.{c}") or {}).get("fonte", "")]
                for c in ("tamanho", "cores", "cores_por_parte", "femea", "marcas", "cauda")
                if _texto(a.get(c))
            ],
        }
    return saida


# -- gerar -------------------------------------------------------------------------------


def montar_dados(db: Any) -> dict[str, Any]:
    listas, ids = [], set()
    for lista in LISTAS:
        if not lista.arquivo.exists():
            print(f"  (sem o arquivo {lista.arquivo}; a aba {lista.id} fica de fora)")
            continue
        _, linhas = ler(lista.arquivo)
        itens = []
        for k, linha in zip(chaves(lista, linhas), linhas, strict=True):
            ids.add(linha[lista.especie])
            ids.update(linha[c] for c in lista.especies_extras if linha.get(c))
            itens.append({"k": k, "linha": linha, "inicial": decisao_atual(lista, linha)})
        listas.append(
            {
                "id": lista.id,
                "titulo": lista.titulo,
                "descricao": lista.descricao,
                "origem": lista.origem,
                "arquivo": str(lista.arquivo.relative_to(RAIZ.parent)),
                "especie": lista.especie,
                "opcoes": lista.opcoes,
                "campos": lista.campos,
                "longos": lista.longos,
                "lado_a_lado": lista.lado_a_lado,
                "quebrar": lista.quebrar,
                "filtro": lista.filtro,
                "filtro_padrao": lista.filtro_padrao,
                "extras": lista.especies_extras,
                "ficha": lista.ficha,
                "itens": itens,
            }
        )
    return {
        "gerado_em": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "listas": listas,
        "aves": aves(db, ids),
    }


def gerar(destino: Path) -> None:
    from avesrag_assistant.db import get_db

    dados = montar_dados(get_db())
    modelo = (Path(__file__).with_name("revisao_pendencias.html")).read_text(encoding="utf-8")
    js = json.dumps(dados, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(modelo.replace("/*DADOS*/null", js), encoding="utf-8")
    total = sum(len(x["itens"]) for x in dados["listas"])
    print(f"{total} itens em {len(dados['listas'])} listas, {len(dados['aves'])} aves -> {destino}")
    for x in dados["listas"]:
        print(f"  {x['titulo']}: {len(x['itens'])}")


# -- aplicar -----------------------------------------------------------------------------


def aplicar(arquivo_json: Path) -> None:
    decisoes = json.loads(arquivo_json.read_text(encoding="utf-8")).get("decisoes") or {}
    for lista in LISTAS:
        dessa = decisoes.get(lista.id) or {}
        if not dessa or not lista.arquivo.exists():
            continue
        colunas, linhas = ler(lista.arquivo)
        for col in (lista.col_decisao, lista.col_obs):
            if col and col not in colunas:
                colunas.append(col)
        n = 0
        for k, linha in zip(chaves(lista, linhas), linhas, strict=True):
            dec = dessa.get(k)
            if dec is None:
                continue
            codigo, texto = dec.get("d", ""), dec.get("t", "").strip()
            if lista.col_obs:
                linha[lista.col_decisao], linha[lista.col_obs] = codigo, texto
            else:
                linha[lista.col_decisao] = ": ".join(x for x in (codigo, texto) if x)
            n += 1
        delim, fim, cod = _formato(lista.arquivo)
        with lista.arquivo.open("w", encoding=cod, newline="") as arq:
            w = csv.DictWriter(arq, fieldnames=colunas, delimiter=delim, lineterminator=fim)
            w.writeheader()
            w.writerows(linhas)
        print(f"  {lista.titulo}: {n} decisões -> {lista.arquivo}")
    copia = SAIDA.parent / f"decisoes_{datetime.now():%Y%m%d_%H%M}.json"
    copia.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(arquivo_json, copia)
    print(f"cópia do JSON: {copia}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--saida", type=Path, default=SAIDA)
    ap.add_argument("--aplicar", type=Path, help="JSON exportado pela página")
    args = ap.parse_args()
    if args.aplicar:
        aplicar(args.aplicar)
    else:
        gerar(args.saida)


if __name__ == "__main__":
    main()
