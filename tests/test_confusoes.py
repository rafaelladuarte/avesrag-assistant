"""'Pode ser confundido com' (A5.1): a nota dos pares, as vizinhas e a frase da diferença."""

import pytest
import yaml

from avesrag_assistant.busca import confusoes as cf
from avesrag_assistant.busca.pontuacao import carregar_ranking
from avesrag_assistant.comum.modelos import Atributos
from avesrag_assistant.settings import ROOT_DIR


@pytest.fixture(scope="module")
def ranking():
    return carregar_ranking(ROOT_DIR / "config" / "ranking.yaml")


@pytest.fixture(scope="module")
def config():
    return cf.carregar_config(ROOT_DIR / "config" / "confusoes.yaml")


@pytest.fixture
def regras(vocab_regras):
    return vocab_regras[1]


def _esp(sid, familia="Fam", ordem="Ord", genero=None, **atributos):
    return cf.Especie(sid, sid.removeprefix("sp_"), familia, ordem, Atributos(**atributos), genero)


def _sem_vetor(a, b):
    return None


def _com(config, **parametros):
    p = config.parametros.model_copy(update=parametros)
    return config.model_copy(update={"parametros": p})


# -- as tabelas cobrem o vocabulário ----------------------------------------------------------


def test_tabelas_cobrem_o_vocabulario(vocab_regras):
    voc, _ = vocab_regras
    assert set(cf.PARTES) == set(voc.partes())
    assert set(cf.CORES) == set(voc.valores("cores"))
    assert set(cf.MARCAS) == set(voc.valores("marcas"))
    assert set(cf.CAUDAS) == set(voc.valores("cauda"))


def test_config_de_producao_valida(config):
    assert config.parametros.maximo == 2


def test_config_recusa_manual_incoerente(tmp_path):
    base = yaml.safe_load((ROOT_DIR / "config" / "confusoes.yaml").read_text(encoding="utf-8"))
    for manual in ({"sp_a": ["sp_a"]}, {"sp_a": ["sp_b", "sp_b"]}, {"sp_a": ["b", "c", "d"]}):
        path = tmp_path / "c.yaml"
        path.write_text(yaml.safe_dump(base | {"manual": manual}), encoding="utf-8")
        with pytest.raises(cf.ConfusoesInvalidas):
            cf.carregar_config(path)


# -- a frase -----------------------------------------------------------------------------------


def test_frase_tamanho_e_bico_como_no_template(regras):
    a = Atributos(comprimento_cm=22, bico={"comprimento": "medio", "espessura": "grosso"})
    b = Atributos(comprimento_cm=17, bico={"comprimento": "curto", "espessura": "grosso"})
    assert cf.frase(a, b, regras) == "é menor e tem o bico mais curto"


def test_frase_bem_mais_e_bem_menor(regras):
    a = Atributos(comprimento_cm=30, bico={"comprimento": "medio", "espessura": "fino"})
    b = Atributos(comprimento_cm=18, bico={"comprimento": "medio", "espessura": "grosso"})
    assert cf.frase(a, b, regras) == "é bem menor e tem o bico bem mais grosso"


def test_bico_equivalente_nao_e_diferenca(regras):
    a = Atributos(bico={"comprimento": "longo"})
    b = Atributos(bico={"comprimento": "muito_longo"})
    assert cf.frase(a, b, regras) is None


def test_cor_concorda_com_a_parte(regras):
    a = Atributos(cores_por_parte=[{"parte": "asas", "cor": "marrom"}])
    b = Atributos(cores_por_parte=[{"parte": "asas", "cor": "preto"}])
    assert cf.frase(a, b, regras) == "tem as asas pretas"
    a = Atributos(cores_por_parte=[{"parte": "barriga", "cor": "amarelo"}])
    b = Atributos(cores_por_parte=[{"parte": "barriga", "cor": "branco"}])
    assert cf.frase(a, b, regras) == "tem a barriga branca"


def test_cor_em_comum_na_parte_nao_e_diferenca(regras):
    a = Atributos(cores_por_parte=[{"parte": "peito", "cor": "amarelo"}])
    b = Atributos(
        cores_por_parte=[{"parte": "peito", "cor": "amarelo"}, {"parte": "peito", "cor": "preto"}]
    )
    assert cf.frase(a, b, regras) is None


def test_sem_repetir_o_tem(regras):
    a = Atributos(bico={"espessura": "fino"}, marcas=["sobrancelha"], cauda=["curta"])
    b = Atributos(bico={"espessura": "intermediario"}, marcas=["topete"], cauda=["longa"])
    assert cf.frase(a, b, regras) == "tem topete e a cauda longa"


def test_marca_so_quando_a_ficha_de_a_diz_as_marcas(regras):
    assert cf.frase(Atributos(), Atributos(marcas=["topete"]), regras) is None
    a = Atributos(marcas=["sobrancelha"])
    assert cf.frase(a, Atributos(marcas=["topete"]), regras) == "tem topete"


def test_no_maximo_duas_diferencas(regras):
    a = Atributos(
        comprimento_cm=20, bico={"comprimento": "curto"}, marcas=["sobrancelha"], cauda=["curta"]
    )
    b = Atributos(
        comprimento_cm=30, bico={"comprimento": "longo"}, marcas=["topete"], cauda=["longa"]
    )
    assert len(cf.diferencas(a, b, regras)) == 4
    # a cor e as marcas vêm antes do tamanho e do bico (revisão de 29/11)
    assert cf.frase(a, b, regras) == "tem topete e a cauda longa"


# -- a nota e as vizinhas ----------------------------------------------------------------------


def test_tamanho_muito_diferente_fica_fora(config, ranking, regras):
    a = _esp("sp_a", comprimento_cm=20, cores=["preto"])
    grande = _esp("sp_b", comprimento_cm=40, cores=["preto"])
    sem_medida = _esp("sp_c", cores=["preto"])
    p = config.parametros
    assert cf.nota_do_par(a, grande, None, p, ranking, regras) is None
    assert cf.nota_do_par(a, sem_medida, None, p, ranking, regras) is not None


def test_outra_ordem_nunca_entra(config, ranking, regras):
    p = config.parametros
    a = _esp("sp_a", familia="F1", ordem="O1", cores=["preto"])
    outra_ordem = _esp("sp_c", familia="F2", ordem="O2", cores=["preto"])
    sem_ordem = _esp("sp_d", familia="F1", ordem=None, cores=["preto"])
    assert cf.nota_do_par(a, outra_ordem, 0.99, p, ranking, regras) is None
    assert cf.nota_do_par(a, sem_ordem, 0.99, p, ranking, regras) is None
    solto = p.model_copy(update={"mesma_ordem": False})
    assert cf.nota_do_par(a, outra_ordem, None, solto, ranking, regras) is not None


def test_genero_familia_cor_bico_e_vetor_sobem_a_nota(config, ranking, regras):
    p = config.parametros.model_copy(update={"peso_cor": 2.0, "bonus_bico": 0.5})
    a = _esp("sp_a", familia="F1", genero="G1", cores=["preto", "branco"], bico_tipo="generalista")
    mesmo_genero = _esp("sp_b", familia="F1", genero="G1", cores=["verde"])
    outra_familia = _esp("sp_c", familia="F2", genero="G2", cores=["verde"])
    n_genero = cf.nota_do_par(a, mesmo_genero, None, p, ranking, regras)
    n_outra = cf.nota_do_par(a, outra_familia, None, p, ranking, regras)
    assert n_genero == pytest.approx(n_outra + p.bonus_genero + p.bonus_familia)
    meia_cor = _esp("sp_d", familia="F2", genero="G2", cores=["preto", "verde"])
    n_cor = cf.nota_do_par(a, meia_cor, None, p, ranking, regras)
    pontos_cor = cf.nota_do_par(
        a, meia_cor, None, p.model_copy(update={"peso_cor": 0.0}), ranking, regras
    )
    assert n_cor == pytest.approx(pontos_cor + 2.0 / 3)  # 1 cor em comum de 3
    bico = _esp("sp_e", familia="F2", genero="G2", cores=["verde"], bico_tipo="generalista")
    assert cf.nota_do_par(a, bico, None, p, ranking, regras) == pytest.approx(n_outra + 0.5)
    n_vetor = cf.nota_do_par(a, outra_familia, p.centro_vetor + 0.1, p, ranking, regras)
    assert n_vetor == pytest.approx(n_outra + p.peso_vetor * 0.1)


def test_vizinhas_sem_diferenca_ficam_fora_e_a_seguinte_entra(config, ranking, regras):
    a = _esp("sp_a", comprimento_cm=20, cores=["preto"], marcas=["sobrancelha"])
    gemea = _esp("sp_b", comprimento_cm=20, cores=["preto"], marcas=["sobrancelha"])
    menor = _esp("sp_c", comprimento_cm=16, cores=["preto"], marcas=["sobrancelha"])
    topete = _esp("sp_d", comprimento_cm=20, cores=["preto"], marcas=["topete"])
    outra = _esp("sp_e", familia="X", ordem="Y", comprimento_cm=20, cores=["verde"])
    especies = [a, gemea, menor, topete, outra]
    lista = cf.vizinhas_de(a, especies, _sem_vetor, config.parametros, ranking, regras)
    assert [v.species_id for v in lista] == ["sp_c", "sp_d"]
    assert lista[0].diferenca == "é menor"
    assert all(v.origem == "gerada" for v in lista)


def test_nota_minima_corta(config, ranking, regras):
    a = _esp("sp_a", comprimento_cm=20, cores=["preto"])
    b = _esp("sp_b", comprimento_cm=16, cores=["preto"])
    alta = _com(config, nota_minima=100.0)
    lista = cf.vizinhas_de(a, [a, b], _sem_vetor, alta.parametros, ranking, regras)
    assert lista == []


def test_manual_substitui_esconde_e_avisa(config, ranking, regras):
    a = _esp("sp_a", comprimento_cm=20, cores=["preto"])
    b = _esp("sp_b", comprimento_cm=16, cores=["preto"])
    c = _esp("sp_c", comprimento_cm=26, cores=["verde"])
    manual = {"sp_a": ["sp_c", "sp_sumiu"], "sp_b": [], "sp_fora": ["sp_a"]}
    cfg = config.model_copy(update={"manual": manual})
    r = cf.vizinhas_de_todas([a, b, c], _sem_vetor, cfg, ranking, regras)
    assert [(v.species_id, v.origem, v.nota) for v in r.vizinhas["sp_a"]] == [
        ("sp_c", "manual", None)
    ]
    assert r.vizinhas["sp_a"][0].diferenca == "é maior"
    assert r.vizinhas["sp_b"] == []
    assert r.manual_sem_ficha == {"sp_a": ["sp_sumiu"], "sp_fora": ["sp_fora"]}
    gerado = cf.para_yaml(r, cfg, "agora")
    assert "sp_b" not in gerado["especies"]  # sem vizinhas, a seção some
    assert "nota" not in gerado["especies"]["sp_a"][0]


def test_amostra_sem_as_aves_do_teste_e_repetivel(config):
    especies = [_esp(f"sp_{i:02d}") for i in range(30)]
    vistas = {"sp_00": 5, "sp_01": 9, "sp_02": 1}
    amostra = config.parametros.amostra.model_copy(update={"vistas": 2, "sorteadas": 5})
    escolha = cf.escolher_amostra(especies, vistas, {"sp_01"}, amostra)
    assert escolha[:2] == [("sp_00", "vista"), ("sp_02", "vista")]
    assert len(escolha) == 7 and "sp_01" not in {s for s, _ in escolha}
    assert escolha == cf.escolher_amostra(especies, vistas, {"sp_01"}, amostra)


def test_cor_parte_a_parte_conta_a_maioria():
    # o príncipe (barriga vermelha) e a maria-ferrugem (barriga marrom): a parte discorda
    principe = Atributos(cores_por_parte=[{"parte": "barriga", "cor": "vermelho"}])
    ferrugem = Atributos(
        cores_por_parte=[
            {"parte": "barriga", "cor": "marrom"},
            {"parte": "bico", "cor": "preto"},  # o bico fica de fora
        ]
    )
    assert cf.partes_que_batem(principe, ferrugem) == 0.0
    a = Atributos(
        cores_por_parte=[
            {"parte": "barriga", "cor": "branco"},
            {"parte": "dorso", "cor": "cinza"},
            {"parte": "asas", "cor": "preto"},
        ]
    )
    b = Atributos(
        cores_por_parte=[
            {"parte": "barriga", "cor": "branco"},
            {"parte": "dorso", "cor": "branco"},
            {"parte": "asas", "cor": "preto"},
        ]
    )
    assert cf.partes_que_batem(a, b) == pytest.approx(2 / 3)
    assert cf.partes_que_batem(Atributos(cores=["preto"]), b) is None


def test_cor_do_bico_nao_repete_o_bico(regras):
    a = Atributos(
        cores_por_parte=[{"parte": "bico", "cor": "preto"}], bico={"comprimento": "medio"}
    )
    b = Atributos(
        cores_por_parte=[{"parte": "bico", "cor": "cinza"}], bico={"comprimento": "curto"}
    )
    assert cf.frase(a, b, regras) == "tem o bico cinza"
