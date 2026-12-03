"""O conjunto de avaliação contra o registry e a base de busca do builder (só leitura)."""

import pytest
from pymongo.errors import PyMongoError

from avesrag_assistant import db as conexao
from avesrag_assistant.avaliacao.casos import carregar_casos, conferir_no_banco
from avesrag_assistant.comum.colecoes import SPECIES_REGISTRY
from avesrag_assistant.settings import ROOT_DIR

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def banco():
    conexao.close()
    try:
        db = conexao.get_db()
        db[SPECIES_REGISTRY].find_one({}, {"_id": 1})
    except PyMongoError as e:
        pytest.skip(f"MongoDB do builder indisponível em MONGODB_URI: {e}")
    yield db
    conexao.close()


def test_casos_reais_contra_o_banco(banco, vocab_regras):
    casos = carregar_casos(ROOT_DIR / "avaliacao" / "casos.yaml", *vocab_regras)
    conf = conferir_no_banco(banco, casos)
    assert conf.inexistentes == []
    # Em 28/11 as 433 espécies ficaram aptas (antes, o anu-preto e o neinei não tinham documento).
    assert conf.inalcancaveis == frozenset()
