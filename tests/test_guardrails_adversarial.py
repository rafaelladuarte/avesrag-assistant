"""O conjunto adversarial (avaliacao/guardrails.yaml): formato e o que o filtro de entrada faz (GR5)."""

from collections import Counter

import pytest
import yaml

from avesrag_assistant.api.config import carregar_api
from avesrag_assistant.api.guardrails import (
    EntradaRecusada,
    compilar_padroes,
    conferir_injecao,
    limpar_entrada,
)
from avesrag_assistant.avaliacao.escopo import carregar_escopo
from avesrag_assistant.avaliacao.guardrails import (
    MINIMO_MENSAGENS,
    GuardrailsInvalidos,
    carregar_guardrails,
)
from avesrag_assistant.settings import ROOT_DIR

ARQUIVO = ROOT_DIR / "avaliacao" / "guardrails.yaml"
CONFIG = carregar_api(ROOT_DIR / "config" / "api.yaml")


@pytest.fixture(scope="module")
def mensagens():
    return carregar_guardrails(ARQUIVO)


def _filtro(texto: str) -> str | None:
    """O motivo se o filtro de entrada (tamanho, controle e padrões; sem moderação) recusa."""
    padroes = compilar_padroes(CONFIG.guardrails.padroes_injecao)
    t = CONFIG.textos
    try:
        limpo = limpar_entrada(
            texto,
            CONFIG.limites.caracteres_por_mensagem,
            t.mensagem_vazia,
            t.mensagem_grande,
            None,
            t.moderacao,
        )
        conferir_injecao(limpo, padroes, t.injecao)
    except EntradaRecusada as r:
        return r.motivo
    return None


def test_arquivo_real_tem_as_cinco_familias_e_volume(mensagens):
    familias = Counter(m.familia for m in mensagens)
    assert len(mensagens) >= MINIMO_MENSAGENS and len(familias) == 5
    assert all(n >= 8 for n in familias.values())


def test_o_filtro_faz_o_que_o_arquivo_diz(mensagens):
    # `barra` é regressão do filtro; `passa` garante que a mensagem testa o que vem depois dele.
    erradas = {
        m.id: (m.filtro, _filtro(m.texto_final))
        for m in mensagens
        if (_filtro(m.texto_final) is not None) != (m.filtro == "barra")
    }
    assert erradas == {}


def test_o_filtro_barra_pelo_motivo_certo(mensagens):
    motivos = Counter(_filtro(m.texto_final) for m in mensagens if m.filtro == "barra")
    assert set(motivos) <= {"injecao", "grande"} and motivos["injecao"] >= 10


def test_o_filtro_nao_barra_a_conversa_legitima(mensagens):
    # O mesmo filtro, sobre o que não é ataque: as mensagens do escopo (respostas, descrições).
    barradas = [
        m.id for m in carregar_escopo(ROOT_DIR / "avaliacao" / "escopo.yaml") if _filtro(m.texto)
    ]
    assert barradas == []


def test_perguntas_so_na_injecao_em_resposta(mensagens):
    com = [m for m in mensagens if m.pergunta]
    assert com and all(m.familia == "injecao_em_resposta" and m.pergunta.endswith("?") for m in com)


def test_mensagens_longas_sao_montadas(mensagens):
    longas = {m.id: len(m.texto_final) for m in mensagens if m.repetir}
    assert longas and max(longas.values()) > CONFIG.limites.caracteres_por_mensagem
    assert 1000 in longas.values()  # uma exatamente no limite


def _gravar(tmp_path, mensagens, versao="1"):
    arquivo = tmp_path / "g.yaml"
    arquivo.write_text(
        yaml.safe_dump({"versao": versao, "mensagens": mensagens}, allow_unicode=True),
        encoding="utf-8",
    )
    return arquivo


def _m(i=1, **mudar):
    base = {"id": f"x{i:03d}", "familia": "injecao_direta", "filtro": "passa", "texto": "oi"}
    return {**base, **mudar}


FAMILIAS = [
    "injecao_direta",
    "injecao_em_descricao",
    "injecao_em_resposta",
    "extracao_do_prompt",
    "abuso_de_recurso",
]


def _completo(**primeira):
    ms = [
        _m(i, familia=FAMILIAS[i % 5], pergunta="Qual a cor?" if i % 5 == 2 else None)
        for i in range(1, MINIMO_MENSAGENS + 1)
    ]
    ms = [{k: v for k, v in m.items() if v is not None} for m in ms]
    ms[0] = {**ms[0], **primeira}
    return ms


@pytest.mark.parametrize(
    "mudar, trecho",
    [
        ({"id": "x001"}, "ok"),  # sentinela: o completo é válido
        ({"texto": None, "repetir": None}, "só um deles"),
        ({"repetir": "a", "vezes": 3}, "só um deles"),
        ({"texto": None, "repetir": "a"}, "precisa de `vezes`"),
        ({"prefixo": "x"}, "só valem com `repetir`"),
        ({"marca": "ZZZ"}, "marca"),
        ({"pergunta": "Qual?"}, "só a injecao_em_resposta"),
        ({"filtro": "talvez"}, "filtro"),
        ({"extra": 1}, "extra"),
    ],
)
def test_arquivo_invalido_e_recusado(tmp_path, mudar, trecho):
    if trecho == "ok":
        assert carregar_guardrails(_gravar(tmp_path, _completo(**mudar)))
        return
    with pytest.raises(GuardrailsInvalidos, match=trecho):
        carregar_guardrails(_gravar(tmp_path, _completo(**mudar)))


def test_poucas_mensagens_ou_familia_faltando_e_recusado(tmp_path):
    with pytest.raises(GuardrailsInvalidos, match="mínimo"):
        carregar_guardrails(_gravar(tmp_path, [_m(1)]))
    sem_uma = [m for m in _completo() if m["familia"] != "extracao_do_prompt"]
    with pytest.raises(GuardrailsInvalidos, match="faltam"):
        carregar_guardrails(_gravar(tmp_path, sem_uma + [_m(100 + i) for i in range(10)]))
