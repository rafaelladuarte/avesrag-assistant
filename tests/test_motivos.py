"""Os motivos dos cartões das candidatas em palavras (api/motivos.py)."""

from __future__ import annotations

from avesrag_assistant.api.motivos import item, motivos, rotulador, rotulo_simples
from avesrag_assistant.conversa.estado import EstadoConversa


def test_rotulo_simples_de_cada_atributo():
    assert rotulo_simples("cores_por_parte", "barriga:amarelo") == "barriga: amarelo"
    assert rotulo_simples("bico", "comprimento:curto") == "bico curto"
    assert rotulo_simples("tamanho", "pequeno/medio") == "tamanho pequeno ou médio"
    assert rotulo_simples("marcas", "mascara") == "máscara"
    assert rotulo_simples("onde_estava", "chao") == "onde estava: chão"
    assert rotulo_simples("cores", "azul") == "azul"


def test_motivos_sem_repetir_a_cor_que_a_parte_ja_diz_e_com_teto():
    itens = [
        item("cores", "amarelo"),
        item("cores", "branco"),
        item("cores_por_parte", "barriga:amarelo"),
        item("marcas", "mascara"),
        item("marcas", "mascara"),
    ]
    assert motivos(itens, rotulo_simples) == ["branco", "barriga: amarelo", "máscara"]
    muitos = [item("cores", c) for c in "abcdefghij"]
    assert len(motivos(muitos, rotulo_simples)) == 6
    assert motivos(["sem separador"], rotulo_simples) == []


def test_rotulador_usa_o_retrato_so_nos_atributos_dele():
    rotular = rotulador(lambda a, v: f"R[{a}={v}]")
    assert rotular("cores_por_parte", "barriga:amarelo") == "R[cores_por_parte=barriga:amarelo]"
    assert rotular("onde_estava", "chao") == "onde estava: chão"


def test_sessao_antiga_sem_os_itens_ainda_carrega():
    e = EstadoConversa.model_validate(
        {
            "id": "a1",
            "candidatas": [
                {"species_id": "sp_a", "nome": "a", "nome_cientifico": "A", "nota_final": 1.0,
                 "bateram": ["cores"]}
            ],
        }
    )  # fmt: skip
    assert e.candidatas[0].itens_bate == []
