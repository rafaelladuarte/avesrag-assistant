"""O vocabulário e as regras de bico carregam das cópias em `config/compartilhado/`."""

from avesrag_assistant import vocabulario
from avesrag_assistant.busca.pontuacao import carregar_ranking
from avesrag_assistant.settings import ROOT_DIR, get_settings


def test_carrega_vocabulario_regras_bico_e_silhueta_das_copias():
    voc, regras = vocabulario.carregar()
    assert voc.valores("cores") and regras is not None
    assert vocabulario.carregar_silhueta() is not None


def test_as_copias_ficam_no_config_do_assistant(monkeypatch, tmp_path):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    assert get_settings().compartilhado_dir == tmp_path / "compartilhado"


def test_ranking_do_assistant_e_valido():
    # O casos.yaml real é conferido em tests/test_casos.py.
    ranking = carregar_ranking(ROOT_DIR / "config" / "ranking.yaml")
    assert ranking.versao == "1.5"
    assert ranking.hibrido.atributos == 40
    assert (ranking.sugestoes.bonus, ranking.sugestoes.maximo) == (1.0, 10)
    assert [n.nome for n in ranking.hibrido.niveis] == ["completo", "aparencia", "cores"]
