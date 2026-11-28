"""A pausa do beta (`avesrag-assistant pausa`): o sinalizador, o cache e o que a API faz pausada."""

import logging
from datetime import UTC, datetime

import pytest
from typer.testing import CliRunner

from avesrag_assistant import cli
from avesrag_assistant.api.pausa import (
    EstadoDaPausa,
    PausaArquivo,
    PausaComCache,
    PausaMongo,
    descrever,
)
from test_api import _abrir, _entrar, _msg, montar  # noqa: F401 (a montagem da API com peças falsas)
from test_orquestrador import ExtratorFalso

runner = CliRunner()


# ---------------------------------------------------------------------------
# O sinalizador
# ---------------------------------------------------------------------------


def test_pausa_em_arquivo_liga_desliga_e_conta_o_que_fez(tmp_path):
    p = PausaArquivo(tmp_path / "sub" / "pausa.json")
    assert p.estado() is None and p.desligar() is False
    e = p.ligar("incidente de teste")
    assert e.motivo == "incidente de teste" and p.estado() == e
    assert p.desligar() is True and p.estado() is None


def test_arquivo_ilegivel_levanta_em_vez_de_fingir_que_esta_no_ar(tmp_path):
    caminho = tmp_path / "pausa.json"
    caminho.write_text("{não é json", encoding="utf-8")
    with pytest.raises(ValueError):
        PausaArquivo(caminho).estado()


class ColecaoFalsa:
    def __init__(self):
        self.docs = {}

    def find_one(self, filtro):
        return self.docs.get(filtro["_id"])

    def replace_one(self, filtro, doc, upsert=False):
        assert upsert and filtro["_id"] == doc["_id"]
        self.docs[doc["_id"]] = dict(doc)

    def delete_one(self, filtro):
        existia = self.docs.pop(filtro["_id"], None) is not None
        return type("R", (), {"deleted_count": int(existia)})()


def test_pausa_no_mongo_guarda_um_documento_so():
    colecao = ColecaoFalsa()
    p = PausaMongo({"beta_estado": colecao})
    assert p.estado() is None
    p.ligar("um")
    p.ligar("dois")  # ligar de novo troca, não duplica
    assert list(colecao.docs) == ["pausa"] and p.estado().motivo == "dois"
    assert p.desligar() is True and p.desligar() is False and p.estado() is None


def test_mongo_devolve_a_data_como_utc_mesmo_sem_fuso():
    colecao = ColecaoFalsa()
    colecao.docs["pausa"] = {"_id": "pausa", "motivo": "x", "desde": datetime(2026, 11, 28, 12, 0)}
    assert PausaMongo({"beta_estado": colecao}).estado().desde.tzinfo is UTC


def test_descrever():
    assert "sem pausa" in descrever(None)
    texto = descrever(
        EstadoDaPausa(motivo="chave vazou", desde=datetime(2026, 11, 28, 19, 30, tzinfo=UTC))
    )
    assert "PAUSADO" in texto and "28/11/2026 19:30 UTC" in texto and "chave vazou" in texto


# ---------------------------------------------------------------------------
# O cache da leitura
# ---------------------------------------------------------------------------


class Relogio:
    def __init__(self):
        self.agora = 0.0

    def __call__(self):
        return self.agora


class Contada:
    """Uma pausa que conta as leituras e pode falhar."""

    def __init__(self):
        self.valor, self.leituras, self.falhar = None, 0, False

    def estado(self):
        self.leituras += 1
        if self.falhar:
            raise OSError("banco fora do ar")
        return self.valor

    def ligar(self, motivo):
        self.valor = EstadoDaPausa(motivo=motivo, desde=datetime.now(UTC))
        return self.valor

    def desligar(self):
        existia, self.valor = self.valor is not None, None
        return existia


def test_cache_le_o_sinalizador_so_a_cada_intervalo():
    base, relogio = Contada(), Relogio()
    p = PausaComCache(base, 5, relogio)
    for _ in range(10):
        assert p.estado() is None
    assert base.leituras == 1  # dez requisições, uma leitura
    base.valor = EstadoDaPausa(motivo="ligada por fora", desde=datetime.now(UTC))
    relogio.agora = 4.9
    assert p.estado() is None  # ainda no cache
    relogio.agora = 5.1
    assert p.estado().motivo == "ligada por fora" and base.leituras == 2


def test_ligar_e_desligar_valem_na_hora_para_quem_chamou():
    p = PausaComCache(Contada(), 3600, Relogio())
    assert p.estado() is None
    p.ligar("agora")
    assert p.estado().motivo == "agora"
    assert p.desligar() is True and p.estado() is None


def test_leitura_que_falha_mantem_o_ultimo_valor_e_avisa(caplog):
    base, relogio = Contada(), Relogio()
    base.valor = EstadoDaPausa(motivo="pausada", desde=datetime.now(UTC))
    p = PausaComCache(base, 5, relogio)
    assert p.estado().motivo == "pausada"
    base.falhar, relogio.agora = True, 10.0
    with caplog.at_level(logging.WARNING):
        assert p.estado().motivo == "pausada"  # o banco caiu, mas a pausa continua valendo
    assert "sinalizador de pausa" in caplog.text


def test_sem_nenhum_valor_conhecido_a_leitura_que_falha_deixa_aberto():
    base = Contada()
    base.falhar = True
    assert PausaComCache(base, 5, Relogio()).estado() is None


# ---------------------------------------------------------------------------
# A API pausada
# ---------------------------------------------------------------------------


@pytest.fixture
def pausa(tmp_path):
    return PausaComCache(PausaArquivo(tmp_path / "pausa.json"), 0)  # 0: lê a cada requisição


def test_pausada_nada_que_passa_pelo_convite_funciona(montar, vocab_regras, pausa):
    m = montar(extrator=ExtratorFalso(vocab_regras), pausa=pausa)
    _entrar(m)
    sessao = _abrir(m)
    pausa.ligar("teste")
    texto = "O beta está pausado"
    for r in (
        m.cliente.post("/api/sessoes"),
        m.cliente.get(f"/api/sessoes/{sessao}"),
        _msg(m, sessao, "uma ave pequena"),
        m.cliente.get("/api/especies"),
        m.cliente.get("/api/eu"),
        m.cliente.post(f"/api/sessoes/{sessao}/voto", json={"voto": "ajudou"}),
    ):
        assert r.status_code == 503 and texto in r.json()["erro"]
        assert "no-store" in r.headers["cache-control"]
    assert m.moderador.vistos == []  # a mensagem pausada nem chegou à moderação


def test_pausada_as_paginas_mostram_o_aviso_e_a_entrada_nao_grava_cookie(
    montar, vocab_regras, pausa
):
    m = montar(extrator=ExtratorFalso(vocab_regras), pausa=pausa)
    token = _entrar(m)
    pausa.ligar("teste")
    r = m.cliente.get("/")
    assert r.status_code == 503 and "beta está pausado" in r.text and "noindex" in r.text
    novo = m.convites.criar("outra")
    r = m.cliente.get(f"/entrar?c={novo}", follow_redirects=False)
    assert r.status_code == 503 and "set-cookie" not in r.headers
    assert token != novo


def test_pausada_privacidade_creditos_e_saude_seguem_abertos(montar, vocab_regras, pausa):
    m = montar(extrator=ExtratorFalso(vocab_regras), pausa=pausa)
    assert m.cliente.get("/api/saude").json()["pausado"] is False
    pausa.ligar("teste")
    assert m.cliente.get("/privacidade").status_code == 200
    assert m.cliente.get("/creditos").status_code == 200
    saude = m.cliente.get("/api/saude").json()
    assert saude["ok"] is True and saude["pausado"] is True


def test_retomar_devolve_tudo_e_as_conversas_antigas_continuam(montar, vocab_regras, pausa):
    m = montar(extrator=ExtratorFalso(vocab_regras), pausa=pausa)
    _entrar(m)
    sessao = _abrir(m)
    pausa.ligar("teste")
    assert m.cliente.get(f"/api/sessoes/{sessao}").status_code == 503
    pausa.desligar()
    assert m.cliente.get(f"/api/sessoes/{sessao}").status_code == 200  # a sessão não se perdeu
    assert m.cliente.get("/").status_code == 200
    assert _msg(m, sessao, "uma ave pequena").status_code == 200


def test_sem_pausa_configurada_nada_muda(montar, vocab_regras):
    m = montar(extrator=ExtratorFalso(vocab_regras))  # pausa=None, como nos outros testes
    _entrar(m)
    assert m.cliente.get("/api/saude").json()["pausado"] is False
    assert _abrir(m)


def test_a_pausa_vem_antes_do_convite_e_nao_revela_se_ele_vale(montar, vocab_regras, pausa):
    m = montar(extrator=ExtratorFalso(vocab_regras), pausa=pausa)
    pausa.ligar("teste")
    # Sem convite nenhum: a resposta é a mesma 503, e não o 401 que revelaria o estado do convite.
    assert m.cliente.post("/api/sessoes").status_code == 503


# ---------------------------------------------------------------------------
# O comando
# ---------------------------------------------------------------------------


def test_comando_liga_consulta_e_desliga(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    o = runner.invoke(cli.app, ["pausa", "estado", "--onde", "arquivo"])
    assert o.exit_code == 0 and "sem pausa" in o.output
    o = runner.invoke(
        cli.app, ["pausa", "ligar", "--motivo", "  chave   vazou  ", "--onde", "arquivo"]
    )
    assert o.exit_code == 0 and "PAUSADO" in o.output and "chave vazou" in o.output
    assert (tmp_path / "reports" / "pausa.json").exists()
    assert "PAUSADO" in runner.invoke(cli.app, ["pausa", "estado", "--onde", "arquivo"]).output
    o = runner.invoke(cli.app, ["pausa", "desligar", "--onde", "arquivo"])
    assert o.exit_code == 0 and "beta retomado" in o.output
    assert (
        "já estava no ar"
        in runner.invoke(cli.app, ["pausa", "desligar", "--onde", "arquivo"]).output
    )
    assert not (tmp_path / "reports" / "pausa.json").exists()


def test_comando_recusa_onde_desconhecido(tmp_path, monkeypatch):
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    o = runner.invoke(cli.app, ["pausa", "estado", "--onde", "nuvem"])
    assert o.exit_code == 2 and "mongo ou arquivo" in o.output


def test_comando_e_a_api_leem_o_mesmo_arquivo(tmp_path, monkeypatch, montar, vocab_regras):
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    leitura = PausaComCache(PausaArquivo(tmp_path / "reports" / "pausa.json"), 0)
    m = montar(extrator=ExtratorFalso(vocab_regras), pausa=leitura)
    _entrar(m)
    assert m.cliente.get("/api/eu").status_code == 200
    runner.invoke(cli.app, ["pausa", "ligar", "--onde", "arquivo"])
    assert m.cliente.get("/api/eu").status_code == 503  # ligado por fora, pelo comando
    runner.invoke(cli.app, ["pausa", "desligar", "--onde", "arquivo"])
    assert m.cliente.get("/api/eu").status_code == 200
