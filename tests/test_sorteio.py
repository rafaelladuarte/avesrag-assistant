"""Sorteio das aves e das fotos das sessões moderadas (funções puras)."""

import csv

import pytest

from avesrag_assistant.avaliacao.sorteio import (
    Especie,
    Foto,
    distribuir,
    fotos_elegiveis,
    gravar_csv,
    id_da_foto,
    ler_species_ids,
    sortear,
    tercis,
)
from avesrag_assistant.web.servidor import carregar_aves


def _foto(id_, licenca="cc-by", ext="jpeg"):
    return {
        "id": id_,
        "url": f"https://x/photos/{id_}/square.{ext}",
        "licenca": licenca,
        "autor": "Fulana",
        "local": "Uberlândia",
    }


def test_fotos_elegiveis_tiram_a_da_ficha_e_as_fechadas():
    fotos = [_foto(1), _foto(2, "cc-by-nc"), _foto(3, "cc0", "jpg"), _foto(4, "cc-by-sa")]
    saida = fotos_elegiveis(fotos, id_da_ficha=1)
    assert [f.id for f in saida] == [3, 4]
    assert saida[0].url.endswith("/photos/3/large.jpg")
    assert saida[1].credito == "Foto: Fulana · CC BY-SA 4.0 · iNaturalist"
    assert id_da_foto("https://x/photos/315086825/medium.jpg") == 315086825
    assert id_da_foto(None) is None


def _especie(sid, fotos_wa, familia="F", n_fotos=2):
    fotos = [Foto(i, "a", "CC BY 4.0", "") for i in range(n_fotos)]
    return Especie(sid, sid, sid, familia, fotos_wa, fotos)


def test_tercis():
    especies = [_especie(f"sp_{i}", 1000 * i) for i in range(1, 7)]
    tercis(especies)
    faixas = {e.species_id: e.faixa for e in especies}
    assert faixas["sp_6"] == faixas["sp_5"] == "comum"
    assert faixas["sp_4"] == faixas["sp_3"] == "intermediaria"
    assert faixas["sp_2"] == faixas["sp_1"] == "pouco_conhecida"


def test_sortear_respeita_faixa_familia_e_fotos():
    especies = [_especie(f"sp_{i}", 9000, familia="A") for i in range(5)]
    especies += [_especie("sp_b", 9000, familia="B"), _especie("sp_c", 9000, "C", n_fotos=1)]
    for e in especies:
        e.faixa = "comum"
    escolhidas = sortear(especies, {"comum": 4}, semente=1, max_por_familia=2)
    familias = [e.familia for e in escolhidas]
    assert familias.count("A") == 2 and "B" in familias
    assert "sp_c" not in [e.species_id for e in escolhidas]  # só uma foto elegível
    assert len(escolhidas) == 3  # não há 4 respeitando o limite
    # Mesma semente, mesmo sorteio.
    de_novo = sortear(especies, {"comum": 4}, semente=1, max_por_familia=2)
    assert [e.species_id for e in de_novo] == [e.species_id for e in escolhidas]


def test_gravar_csv_e_ler_na_pagina(tmp_path):
    e = _especie("sp_x", 5000)
    e.faixa = "intermediaria"
    path = gravar_csv([e], tmp_path / "aves.csv")
    linha = next(csv.DictReader(path.open(encoding="utf-8")))
    assert (linha["formulario"], linha["ordem"], linha["popularidade"]) == (
        "S",
        "1",
        "intermediaria",
    )
    aves = carregar_aves(path)
    assert list(aves) == ["S1"] and aves["S1"].species_id == "sp_x"


def test_distribuir_mistura_as_faixas_entre_os_formularios(tmp_path):
    escolhidas = []
    for i, faixa in enumerate(["comum"] * 6 + ["intermediaria"] * 5 + ["pouco_conhecida"] * 4):
        e = _especie(f"sp_{i:02}", 1000)
        e.faixa = faixa
        escolhidas.append(e)
    saida = distribuir(escolhidas, 3)
    por_formulario = {f: [e.faixa for g, _, e in saida if g == f] for f in (1, 2, 3)}
    assert [len(v) for v in por_formulario.values()] == [5, 5, 5]
    assert all(v.count("comum") == 2 for v in por_formulario.values())
    assert all("pouco_conhecida" in v for v in por_formulario.values())
    path = gravar_csv(escolhidas, tmp_path / "teste.csv", "T", 3)
    linhas = list(csv.DictReader(path.open(encoding="utf-8")))
    assert {linha["formulario"] for linha in linhas} == {"T1", "T2", "T3"}
    assert [linha["ordem"] for linha in linhas if linha["formulario"] == "T2"] == list("12345")


def test_ler_species_ids_para_excluir(tmp_path):
    bom = tmp_path / "a.csv"
    bom.write_text("formulario,species_id\nD,sp_a\nD, sp_b \nD,\n", encoding="utf-8")
    assert ler_species_ids(bom) == {"sp_a", "sp_b"}
    ruim = tmp_path / "b.csv"
    ruim.write_text("formulario,nome\nD,ave\n", encoding="utf-8")
    with pytest.raises(ValueError, match="species_id"):
        ler_species_ids(ruim)


def test_csv_real_das_sessoes():
    from avesrag_assistant.settings import ROOT_DIR

    aves = carregar_aves(ROOT_DIR / "avaliacao" / "especies_sessoes.csv")
    assert len(aves) == 20
    assert all(a.foto_url.startswith("https://inaturalist-open-data") for a in aves.values())


def test_teste_e_as_aves_dos_formularios_d_a_f_e_t1_a_t3(vocab_regras):
    """O teste são as 15 aves de D, E e F (`especie_formulario_v2.csv`, plano_ciclo1.md §3.1,
    opção 1) e as 15 da rodada limpa T1 a T3 (§9.3), e nenhuma delas fica na calibração."""
    from avesrag_assistant.avaliacao.casos import carregar_casos
    from avesrag_assistant.avaliacao.sorteio import ler_species_ids
    from avesrag_assistant.settings import ROOT_DIR

    pasta = ROOT_DIR / "avaliacao"
    def_ = ler_species_ids(pasta / "especie_formulario_v2.csv")
    assert len(def_) == 15
    casos = carregar_casos(pasta / "casos.yaml", *vocab_regras)
    futura = ler_species_ids(pasta / "especies_rodada_futura.csv")
    assert not (def_ | futura) & {c.esperada for c in casos if c.uso == "calibracao"}
    assert {c.esperada for c in casos if c.uso == "teste"} <= def_ | futura
    assert not def_ & ler_species_ids(pasta / "especies_formulario.csv")  # A, B e C


def test_aves_da_rodada_limpa_fora_de_tudo(vocab_regras):
    """As 15 aves da rodada limpa (T1 a T3) só nos casos de teste, e nunca nas sessões ou nos
    formulários A a F."""
    from avesrag_assistant.avaliacao.casos import carregar_casos
    from avesrag_assistant.avaliacao.sorteio import ler_species_ids
    from avesrag_assistant.settings import ROOT_DIR

    pasta = ROOT_DIR / "avaliacao"
    futura = ler_species_ids(pasta / "especies_rodada_futura.csv")
    assert len(futura) == 15
    casos = carregar_casos(pasta / "casos.yaml", *vocab_regras)
    assert not futura & {c.esperada for c in casos if c.uso != "teste"}
    assert {c.esperada for c in casos if c.id.startswith("t")} == futura
    assert not futura & ler_species_ids(pasta / "especies_sessoes.csv")
    assert not futura & ler_species_ids(pasta / "especies_formulario.csv")
    assert not futura & ler_species_ids(pasta / "especie_formulario_v2.csv")


def test_aves_das_sessoes_fora_da_calibracao(vocab_regras):
    from avesrag_assistant.avaliacao.casos import carregar_casos
    from avesrag_assistant.settings import ROOT_DIR

    casos = carregar_casos(ROOT_DIR / "avaliacao" / "casos.yaml", *vocab_regras)
    calibracao = {c.esperada for c in casos if c.uso == "calibracao"}
    aves = carregar_aves(ROOT_DIR / "avaliacao" / "especies_sessoes.csv")
    assert not {a.species_id for a in aves.values()} & calibracao
