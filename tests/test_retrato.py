"""Atributos do retrato (plano_retrato.md §3.1 e §3.1b): silhueta e forma medida.

Ficam fora do vocabulário e do `c01`: a validação usa o `regras_silhueta.yaml`, a pontuação só
conta com peso no ranking, e a pergunta e o usuário simulado tratam a forma como o bico.
"""

import random

import pytest
import yaml

from avesrag_assistant import vocabulario
from avesrag_assistant.avaliacao.simulacao import (
    Passo,
    _universo,
    frase_da_resposta,
    responder,
)
from avesrag_assistant.busca.modelos import validar_atributos
from avesrag_assistant.busca.pontuacao import (
    FORA_DO_HIBRIDO,
    NivelHibrido,
    carregar_ranking,
    pontuar,
)
from avesrag_assistant.comum.modelos import Atributos, Forma
from avesrag_assistant.conversa.config import carregar_conversa
from avesrag_assistant.conversa.perguntas import (
    Pergunta,
    aplicar_resposta,
    opcoes,
    valores_da_ficha,
)
from avesrag_assistant.settings import ROOT_DIR

PESOS = {
    "tamanho": 0.3,
    "cores": 0.4,
    "cores_por_parte": 0.6,
    "marcas": 0.4,
    "bico": 0.4,
    "cauda": 0.3,
    "ambiente": 0.2,
    "onde_estava": 0.2,
    "o_que_fazia": 0.2,
    "grupo": 0.1,
    "atividade": 0.3,
}
RANKING = {
    "versao": "teste",
    "vetor": {"peso": 1.0, "candidatos": 400, "documentos": 120, "especies": 40},
    "penalidade_conflito": 0.5,
    "pesos": PESOS,
}


@pytest.fixture(scope="module")
def silhueta():
    return vocabulario.carregar_silhueta()


@pytest.fixture
def valida(vocab_regras, silhueta):
    vocab, regras = vocab_regras

    def _valida(**dados):
        return validar_atributos(dados, vocab, regras, silhueta)

    return _valida


def _ranking(tmp_path, **pesos):
    path = tmp_path / "ranking.yaml"
    path.write_text(yaml.safe_dump({**RANKING, "pesos": {**PESOS, **pesos}}), encoding="utf-8")
    return carregar_ranking(path)


GARCA = Atributos(silhueta=["garca"], forma=Forma(cauda=["curta"]))
BACURAU = Atributos(silhueta=["coruja", "andorinha"], forma=Forma(cauda=["media", "longa"]))


# ---------------------------------------------------------------------------
# Validação
# ---------------------------------------------------------------------------


def test_valida_silhueta_e_forma(valida):
    a = valida(silhueta=["garca"], forma={"cauda": "curta"})
    assert a.silhueta == ["garca"]
    assert a.forma.cauda == "curta"
    assert a.informados() == ["silhueta", "forma"]


def test_forma_vazia_vira_none(valida):
    assert valida(forma={}).forma is None


@pytest.mark.parametrize(
    ("dados", "erro"),
    [
        ({"silhueta": ["garça"]}, "silhueta\\[0\\]"),
        ({"forma": {"cauda": "comprida"}}, "forma.cauda"),
    ],
)
def test_valores_fora_das_regras(valida, dados, erro):
    with pytest.raises(ValueError, match=erro):
        valida(**dados)


def test_sem_as_regras_no_contexto_recusa(vocab_regras):
    vocab, regras = vocab_regras
    with pytest.raises(ValueError, match="regras de silhueta"):
        validar_atributos({"silhueta": ["garca"]}, vocab, regras)
    # sem atributo do retrato, nada muda para quem não passa as regras
    assert validar_atributos({"cores": ["preto"]}, vocab, regras).cores == ["preto"]


# ---------------------------------------------------------------------------
# Pontuação
# ---------------------------------------------------------------------------


def test_ranking_sem_peso_do_retrato_ignora(tmp_path, valida, vocab_regras):
    ranking = _ranking(tmp_path)  # o ranking de produção não tem os pesos do retrato
    detalhes = pontuar(valida(silhueta=["pato"]), GARCA, ranking, vocab_regras[1])
    assert detalhes == []


@pytest.mark.parametrize(
    ("dados", "ficha", "resultado"),
    [
        ({"silhueta": ["garca"]}, GARCA, "bate"),
        ({"silhueta": ["pato"]}, GARCA, "conflita"),
        ({"silhueta": ["andorinha"]}, BACURAU, "bate"),  # duas silhuetas: basta uma
        ({"silhueta": ["garca"]}, Atributos(), "sem_dado"),
        ({"forma": {"cauda": "curta"}}, GARCA, "bate"),
        ({"forma": {"cauda": "longa"}}, GARCA, "conflita"),
        ({"forma": {"cauda": "longa"}}, BACURAU, "bate"),  # perto do corte: as duas classes
        ({"forma": {"cauda": "curta"}}, Atributos(), "sem_dado"),
    ],
)
def test_pontua_silhueta_e_forma(tmp_path, valida, vocab_regras, dados, ficha, resultado):
    ranking = _ranking(tmp_path, silhueta=0.5, forma=0.3)
    (detalhe,) = pontuar(valida(**dados), ficha, ranking, vocab_regras[1])
    assert detalhe.resultado == resultado


def test_hibrido_nao_filtra_o_retrato():
    assert {"silhueta", "forma"} <= set(FORA_DO_HIBRIDO)
    nivel = NivelHibrido(nome="todos", atributos="todos")
    assert "silhueta" not in nivel.campos()
    with pytest.raises(ValueError, match="não filtra"):
        NivelHibrido(nome="x", atributos=["silhueta"])


# ---------------------------------------------------------------------------
# Perguntas
# ---------------------------------------------------------------------------


@pytest.fixture
def conversa_retrato(tmp_path, vocab_regras):
    real = ROOT_DIR / "config" / "conversa.yaml"
    dados = yaml.safe_load(real.read_text(encoding="utf-8"))
    dados["perguntas"]["perguntaveis"] += ["silhueta", "forma"]
    dados["perguntas"]["pedidos"] |= {"silhueta": "com que ave parecia", "forma:cauda": "a cauda"}
    path = tmp_path / "conversa.yaml"
    path.write_text(yaml.safe_dump(dados, allow_unicode=True), encoding="utf-8")
    return carregar_conversa(path, vocab_regras[0])


def test_conversa_exige_o_pedido_da_forma(tmp_path, vocab_regras):
    real = ROOT_DIR / "config" / "conversa.yaml"
    dados = yaml.safe_load(real.read_text(encoding="utf-8"))
    dados["perguntas"]["perguntaveis"] += ["forma"]
    path = tmp_path / "conversa.yaml"
    path.write_text(yaml.safe_dump(dados, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ValueError, match="forma:cauda"):
        carregar_conversa(path, vocab_regras[0])


def test_opcoes_do_retrato(conversa_retrato, valida):
    chaves = [p.chave for p in opcoes(conversa_retrato.perguntas, valida())]
    assert "silhueta" in chaves and "forma:cauda" in chaves
    feitas = [p.chave for p in opcoes(conversa_retrato.perguntas, valida(forma={"cauda": "curta"}))]
    assert "forma:cauda" not in feitas


def test_valores_da_ficha(vocab_regras):
    regras = vocab_regras[1]
    assert valores_da_ficha(Pergunta("silhueta"), BACURAU, regras) == ["coruja", "andorinha"]
    assert valores_da_ficha(Pergunta("forma", "cauda"), BACURAU, regras) == ["media", "longa"]
    assert valores_da_ficha(Pergunta("forma", "cauda"), Atributos(), regras) == []


def test_aplicar_resposta(vocab_regras, silhueta, valida):
    vocab, regras = vocab_regras
    a = aplicar_resposta(valida(), Pergunta("forma", "cauda"), ["longa"], vocab, regras, silhueta)
    a = aplicar_resposta(a, Pergunta("silhueta"), ["coruja"], vocab, regras, silhueta)
    assert a.forma.cauda == "longa"
    assert a.silhueta == ["coruja"]


# ---------------------------------------------------------------------------
# Usuário simulado
# ---------------------------------------------------------------------------


def test_universo(vocab_regras, silhueta):
    vocab, regras = vocab_regras
    assert "garca" in _universo(Pergunta("silhueta"), vocab, regras, silhueta)
    assert _universo(Pergunta("forma", "cauda"), vocab, regras, silhueta) == [
        "curta",
        "media",
        "longa",
    ]
    with pytest.raises(ValueError, match="regras de silhueta"):
        _universo(Pergunta("silhueta"), vocab, regras)


def test_conflito_da_forma_e_a_classe_vizinha(conversa_retrato, vocab_regras, silhueta):
    vocab, regras = vocab_regras
    config = conversa_retrato.simulacao.model_copy(update={"conflito": {"padrao": 1.0}})
    resposta, tipo = responder(
        Pergunta("forma", "cauda"),
        GARCA,
        regras,
        config,
        random.Random(0),
        calibrado=True,
        vocabulario=vocab,
        silhueta=silhueta,
    )
    assert (resposta, tipo) == (["media"], "conflito")


def test_frases():
    assert frase_da_resposta(Passo("forma:cauda", 0.1, ["longa"], "")) == "cauda: longa"
    assert frase_da_resposta(Passo("silhueta", 0.1, ["garca"], "")) == "parecia um(a): garca"
