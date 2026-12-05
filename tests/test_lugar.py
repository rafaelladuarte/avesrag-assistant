"""O lugar onde a pessoa viu a ave (A3.1, plano_ciclo4.md etapa 1): a tabela dos municípios,
as rotas e a privacidade (nenhuma coordenada guardada, devolvida ou registrada)."""

from __future__ import annotations

import datetime as dt
import gzip
import json
import logging

import pytest

from avesrag_assistant.api.lugar import CorpoLugar, LugarInvalido, confirmar
from avesrag_assistant.regiao.modelos import hoje_no_brasil
from avesrag_assistant.regiao.municipios import (
    Municipios,
    carregar_municipios,
    normalizar,
    separar_uf,
)
from avesrag_assistant.settings import ROOT_DIR
from test_api import _entrar
from test_api import montar as montar  # noqa: F401 (fixture)


def _quadrado(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]


def dados_de_teste():
    """Três municípios num tabuleiro: Uberlândia (MG) com um buraco (a lagoa) que é de outro,
    Santa Rita na PB e no MA (homônimos), e nada fora dos quadrados (o "mar")."""
    arcos = [
        _quadrado(-49, -19, -48, -18),  # 0: Uberlândia
        _quadrado(-48.6, -18.6, -48.4, -18.4),  # 1: o buraco, que é Lagoinha
        _quadrado(-35, -8, -34, -7),  # 2: Santa Rita (PB)
        _quadrado(-45, -4, -44, -3),  # 3: Santa Rita (MA)
    ]
    geometrias = [
        {"type": "Polygon", "arcs": [[0], [1]], "properties": {"codarea": "3170206"}},
        {"type": "Polygon", "arcs": [[1]], "properties": {"codarea": "3100001"}},
        {"type": "MultiPolygon", "arcs": [[[2]]], "properties": {"codarea": "2513703"}},
        {"type": "Polygon", "arcs": [[3]], "properties": {"codarea": "2110203"}},
    ]
    return {
        "municipios": [
            ["3170206", "Uberlândia", "MG"],
            ["3100001", "Lagoinha", "MG"],
            ["2513703", "Santa Rita", "PB"],
            ["2110203", "Santa Rita", "MA"],
            ["3142809", "Monte Alegre de Minas", "MG"],
        ],
        "malha": {"type": "Topology", "arcs": arcos, "objects": {"m": {"geometries": geometrias}}},
    }


@pytest.fixture
def municipios():
    return Municipios.de_dados(dados_de_teste())


# -- a tabela ---------------------------------------------------------------------------------


def test_ponto_no_municipio_no_buraco_e_fora(municipios):
    assert municipios.por_ponto(-18.9, -48.9).nome == "Uberlândia"
    assert municipios.por_ponto(-18.5, -48.5).nome == "Lagoinha"  # o buraco não é Uberlândia
    assert municipios.por_ponto(-7.5, -34.5).uf == "PB"  # MultiPolygon
    assert municipios.por_ponto(-30.0, -10.0) is None  # o mar
    assert municipios.por_ponto(40.7, -74.0) is None  # fora do Brasil


def test_nome_sem_acento_com_uf_e_sem_ligacoes(municipios):
    assert municipios.por_nome("uberlandia").municipio.geocodigo == "3170206"
    assert municipios.por_nome("Uberlândia, MG").municipio.nome == "Uberlândia"
    assert municipios.por_nome("Uberlândia/MG").municipio.nome == "Uberlândia"
    assert municipios.por_nome("monte alegre minas").municipio.nome == "Monte Alegre de Minas"
    assert municipios.por_nome("Uberlândia", "SP").municipio is None


def test_homonimos_pedem_a_uf(municipios):
    r = municipios.por_nome("Santa Rita")
    assert r.municipio is None and [m.uf for m in r.opcoes] == ["MA", "PB"]
    assert municipios.por_nome("Santa Rita - PB").municipio.geocodigo == "2513703"


def test_nome_desconhecido_sugere_os_parecidos(municipios):
    r = municipios.por_nome("Uberlandiaa")
    assert r.municipio is None and r.sugestoes[0].nome == "Uberlândia"
    assert municipios.por_nome("xyzw").sugestoes == []


def test_normalizar_e_separar_uf():
    assert normalizar("Olho D'Água das Flores") == "olho agua flores"
    assert separar_uf("Patos de Minas (MG)") == ("Patos de Minas", "MG")
    assert separar_uf("Monte Alegre de Minas") == ("Monte Alegre de Minas", None)  # "as" não é UF


@pytest.mark.slow
def test_tabela_real_acha_o_triangulo():
    m = carregar_municipios(ROOT_DIR / "config" / "regiao" / "municipios.json.gz")
    assert len(m.por_geocodigo) > 5500
    assert m.por_ponto(-18.92, -48.28).nome == "Uberlândia"
    assert m.por_ponto(-19.75, -47.93).nome == "Uberaba"
    assert m.por_ponto(-24.0, -40.0) is None


def test_arquivo_real_e_gzip_com_os_campos():
    caminho = ROOT_DIR / "config" / "regiao" / "municipios.json.gz"
    dados = json.loads(gzip.decompress(caminho.read_bytes()))
    assert {"fonte", "municipios", "malha"} <= set(dados)


# -- a data e o geocódigo -----------------------------------------------------------------------


def test_confirmar_confere_geocodigo_origem_e_janela_de_30_dias(municipios):
    hoje = dt.date(2026, 12, 5)
    lugar = confirmar(municipios, CorpoLugar(geocodigo="3170206", origem="navegador"), hoje)
    assert (lugar.nome, lugar.uf, lugar.data) == ("Uberlândia", "MG", "2026-12-05")
    trinta = (hoje - dt.timedelta(days=30)).isoformat()
    corpo = CorpoLugar(geocodigo="3170206", origem="digitado", data=trinta)
    assert confirmar(municipios, corpo, hoje).data == trinta
    for ruim in (
        CorpoLugar(geocodigo="9999999", origem="digitado"),
        CorpoLugar(geocodigo="3170206", origem="ip"),
        CorpoLugar(geocodigo="3170206", origem="digitado", data="2026-12-06"),  # amanhã
        CorpoLugar(geocodigo="3170206", origem="digitado", data="2026-11-04"),  # 31 dias
        CorpoLugar(geocodigo="3170206", origem="digitado", data="ontem"),
    ):
        with pytest.raises(LugarInvalido):
            confirmar(municipios, ruim, hoje)


def test_hoje_e_o_dia_de_brasilia():
    # 01h de 06/12 em UTC ainda é 05/12 em Brasília
    assert hoje_no_brasil(dt.datetime(2026, 12, 6, 1, 0, tzinfo=dt.UTC)) == dt.date(2026, 12, 5)


# -- as rotas -----------------------------------------------------------------------------------


def test_sem_a_tabela_as_rotas_nao_existem(montar):
    m = montar()
    _entrar(m)
    assert m.cliente.post("/api/lugar", json={"cidade": "Uberlândia"}).status_code in (404, 405)


def test_buscar_pede_convite_e_acha_pelo_ponto_e_pelo_nome(montar, municipios):
    m = montar(municipios=municipios)
    assert m.cliente.post("/api/lugar", json={"cidade": "Uberlândia"}).status_code == 401
    _entrar(m)
    assert m.cliente.get("/api/escopo").json()["lugar"] is True
    r = m.cliente.post("/api/lugar", json={"lat": -18.9123456, "lon": -48.9123456}).json()
    assert r == {"municipio": {"geocodigo": "3170206", "nome": "Uberlândia", "uf": "MG"}}
    assert m.cliente.post("/api/lugar", json={"lat": 40.7, "lon": -74}).json() == {
        "fora_do_brasil": True
    }
    r = m.cliente.post("/api/lugar", json={"cidade": "santa rita"}).json()
    assert [o["uf"] for o in r["opcoes"]] == ["MA", "PB"]
    r = m.cliente.post("/api/lugar", json={"cidade": "Santa Rita", "uf": "pb"}).json()
    assert r["municipio"]["geocodigo"] == "2513703"
    assert "sugestoes" in m.cliente.post("/api/lugar", json={"cidade": "Ubrlandia"}).json()


@pytest.mark.parametrize(
    "corpo",
    [
        {"lat": 100, "lon": 0},
        {"lat": "-18.9", "lon": -48.9},
        {"lat": True, "lon": -48.9},
        {"cidade": ""},
        {"cidade": "x" * 81},
        {"cidade": 12},
        {"cidade": "Uberlândia", "uf": "Minas"},
        {},
    ],
)
def test_buscar_recusa_entradas_ruins(montar, municipios, corpo):
    m = montar(municipios=municipios)
    _entrar(m)
    assert m.cliente.post("/api/lugar", json=corpo).status_code == 400


def test_a_coordenada_nao_vai_para_o_log(montar, municipios, caplog):
    m = montar(municipios=municipios)
    _entrar(m)
    with caplog.at_level(logging.DEBUG):
        m.cliente.post("/api/lugar", json={"lat": -18.9123, "lon": -48.9123})
    assert "18.91" not in caplog.text and "48.91" not in caplog.text


def test_conversa_guarda_so_o_municipio_e_o_dia(montar, municipios):
    m = montar(municipios=municipios)
    _entrar(m)
    sessao = m.cliente.post("/api/sessoes").json()["id"]
    assert m.cliente.get(f"/api/sessoes/{sessao}").json()["lugar"] is None
    hoje = hoje_no_brasil().isoformat()
    r = m.cliente.post(
        f"/api/sessoes/{sessao}/lugar", json={"geocodigo": "3170206", "origem": "navegador"}
    )
    assert r.status_code == 200
    assert r.json()["lugar"] == {"nome": "Uberlândia", "uf": "MG", "data": hoje}
    gravado = json.loads((m.diretorio / f"{sessao}.json").read_text("utf-8"))
    assert gravado["lugar"] == {
        "geocodigo": "3170206", "nome": "Uberlândia", "uf": "MG", "origem": "navegador",
        "data": hoje,
    }  # fmt: skip
    assert "lat" not in json.dumps(gravado) and "lon" not in json.dumps(gravado["lugar"])
    assert m.cliente.delete(f"/api/sessoes/{sessao}/lugar").json()["lugar"] is None


def test_conversa_de_outro_convite_e_lugar_ruim(montar, municipios):
    m = montar(municipios=municipios)
    _entrar(m, "ana")
    sessao = m.cliente.post("/api/sessoes").json()["id"]
    corpo = {"geocodigo": "0000000", "origem": "digitado"}
    assert m.cliente.post(f"/api/sessoes/{sessao}/lugar", json=corpo).status_code == 400
    _entrar(m, "bia")
    corpo = {"geocodigo": "3170206", "origem": "digitado"}
    assert m.cliente.post(f"/api/sessoes/{sessao}/lugar", json=corpo).status_code == 404


def test_pagina_arredonda_a_posicao_e_nao_pede_alta_precisao():
    js = (ROOT_DIR / "src" / "avesrag_assistant" / "web" / "static" / "app.js").read_text()
    assert "enableHighAccuracy: false" in js and "/api/lugar" in js
    assert "Math.round(" in js and "* 100) / 100" in js


def test_lugar_grava_no_mongo_sem_tipo_que_o_bson_recusa(municipios):
    # 05/12: o dia era `datetime.date`, e o RepositorioMongo (model_dump) não conseguia gravar
    import bson

    from avesrag_assistant.conversa.estado import EstadoConversa
    from avesrag_assistant.retrato.sessao import SessaoRetrato

    lugar = confirmar(municipios, CorpoLugar(geocodigo="3170206", origem="navegador"))
    for sessao in (
        EstadoConversa(id="a1", lugar=lugar),
        SessaoRetrato(id="b2", convite="x", lugar=lugar),
    ):
        bson.encode(sessao.model_dump())  # levanta InvalidDocument se houver um tipo estranho


# -- o filtro "Onde" do Explorar (05/12) --------------------------------------------------------


def _dados_com_regiao():
    d = dados_de_teste()
    d["municipios"] = [m + (["317001", "Uberlândia"] if m[2] == "MG" else ["250001", "João Pessoa"])
                       for m in d["municipios"]]  # fmt: skip
    return d


class _Fichas:
    def __init__(self, docs):
        self.docs = docs

    def find(self, filtro, projecao):
        return [dict(d) for d in self.docs]


def test_onde_cidade_conta_pela_regiao_e_uf_soma_as_regioes():
    from avesrag_assistant.api.onde import LugarDesconhecido, Onde

    fichas = [
        {"species_id": "sp_a", "ocorrencia": {"regioes": {"317001": {"listas": 50, "total": 100}}}},
        {"species_id": "sp_b", "ocorrencia": {"regioes": {"317001": {"listas": 0, "total": 100}}}},
        {"species_id": "sp_c", "ocorrencia": {"regioes": {"250001": {"listas": 5, "total": 10}}}},
    ]

    class Projetadas(_Fichas):  # a projeção do Mongo: só as regiões pedidas
        def find(self, filtro, projecao):
            pedidas = {k.rsplit(".", 1)[1] for k in projecao if k.startswith("ocorrencia.")}
            return [
                {"species_id": d["species_id"], "ocorrencia": {"regioes": {
                    c: r for c, r in d["ocorrencia"]["regioes"].items() if c in pedidas}}}
                for d in self.docs
            ]  # fmt: skip

    banco = {"species": Projetadas(fichas)}
    onde = Onde(banco, Municipios.de_dados(_dados_com_regiao()), ["317001"])
    r = onde.buscar(geocodigo="3170206")
    assert r["lugar"]["regiao"] == "Uberlândia" and r["no_escopo"] is True
    assert r["frequencias"] == {"sp_a": 0.5}  # sp_b sem lista fica de fora
    r = onde.buscar(uf="pb")
    assert r["frequencias"] == {"sp_c": 0.5} and r["no_escopo"] is False
    for ruim in ({"geocodigo": "9999999"}, {"uf": "XX"}, {}):
        with pytest.raises(LugarDesconhecido):
            onde.buscar(**ruim)


def test_tabela_real_tem_a_regiao_imediata():
    m = carregar_municipios(ROOT_DIR / "config" / "regiao" / "municipios.json.gz")
    araguari = m.por_geocodigo["3103504"]
    assert (araguari.regiao, araguari.regiao_nome) == ("310059", "Uberlândia")


def test_completar_cidade_comeco_palavra_e_meio(municipios):
    assert [m.nome for m in municipios.completar("uber")] == ["Uberlândia"]
    assert [m.nome for m in municipios.completar("alegre")] == ["Monte Alegre de Minas"]  # palavra
    assert [m.uf for m in municipios.completar("santa rita")] == ["MA", "PB"]
    assert [m.uf for m in municipios.completar("santa rita", "pb")] == ["PB"]
    assert municipios.completar("u") == []  # uma letra não basta


def test_rota_de_completar_pede_convite_e_recusa_entrada_ruim(montar, municipios):
    m = montar(municipios=municipios)
    assert m.cliente.get("/api/municipios?q=uber").status_code == 401
    _entrar(m)
    r = m.cliente.get("/api/municipios?q=uberl")
    assert r.json() == [{"geocodigo": "3170206", "nome": "Uberlândia", "uf": "MG"}]
    assert m.cliente.get("/api/municipios?q=" + "x" * 81).status_code == 400
    assert m.cliente.get("/api/municipios?q=uber&uf=Minas").status_code == 400
