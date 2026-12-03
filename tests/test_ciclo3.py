"""Ciclo 3 (plano_ciclo3.md): o beta fora da máquina local."""


# ---------------------------------------------------------------------------
# O IP atrás do túnel ou do proxy do container
# ---------------------------------------------------------------------------


class _Pedido:
    def __init__(self, host, cabecalhos):
        self.client = type("C", (), {"host": host})()
        self.headers = {k.lower(): v for k, v in cabecalhos.items()}


def test_ip_atras_do_tunel_local():
    from avesrag_assistant.api.app import _ip

    assert _ip(_Pedido("127.0.0.1", {"x-forwarded-for": "1.2.3.4, 9.9.9.9"})) == "1.2.3.4"
    assert _ip(_Pedido("8.8.8.8", {"x-forwarded-for": "1.2.3.4"})) == "8.8.8.8"
    assert _ip(_Pedido("8.8.8.8", {"x-real-ip": "1.2.3.4"})) == "8.8.8.8"


def test_ip_no_container_so_confia_no_proxy_da_rede_do_docker():
    from avesrag_assistant.api.app import _ip, redes

    docker = redes(["172.16.0.0/12", " "])
    forjado = {"x-forwarded-for": "6.6.6.6"}
    assert _ip(_Pedido("172.18.0.1", forjado), docker) == "6.6.6.6"  # o túnel, pela rede do Docker
    assert _ip(_Pedido("10.0.0.1", forjado), docker) == "10.0.0.1"  # fora da rede: ignorado
    assert _ip(_Pedido("172.18.0.1", forjado)) == "172.18.0.1"  # sem redes confiáveis
    assert _ip(_Pedido("172.18.0.1", {}), docker) == "172.18.0.1"


# ---------------------------------------------------------------------------
# Métricas (DE3)
# ---------------------------------------------------------------------------


def _relogio(*instantes):
    fila = list(instantes)
    return lambda: fila.pop(0)


def test_medicao_soma_por_etapa_e_repassa_o_resto():
    from avesrag_assistant.api.metricas import Medicao, _Medido

    medicao = Medicao(relogio=_relogio(0.0, 1.5, 2.0, 2.25))

    class Extrator:
        cache = "o cache"

        def extrair(self, texto):
            return texto.upper()

    medido = _Medido(Extrator(), {"extrair": "c01"}, medicao)
    assert medido.extrair("a") == "A" and medido.extrair("b") == "B"
    assert medicao.segundos == {"c01": 1.75}
    assert medido.cache == "o cache"


def test_registro_calcula_o_resto_e_nao_tem_texto():
    from avesrag_assistant.api.metricas import Medicao, registro

    medicao = Medicao()
    medicao.somar("moderacao", 0.5)
    medicao.somar("c01", 2.0)
    medicao.somar("embedding", 0.25)
    doc = registro("s1", "ana", "pergunta", medicao, 4.0, 2, 1, {"m": [10, 5]})
    assert doc["segundos"] == {
        "moderacao": 0.5,
        "c01": 2.0,
        "embedding": 0.25,
        "busca_e_resto": 1.25,
        "total": 4.0,
    }
    assert set(doc) == {
        "criada_em", "sessao", "convite", "etapa", "situacao", "segundos",
        "chamadas_llm", "chamadas_embedding", "tokens",
    }  # fmt: skip


def test_diferenca_de_tokens_por_modelo():
    from avesrag_assistant.api.metricas import diferenca_de_tokens

    antes = {"a": (10, 5), "b": (0, 0)}
    depois = {"a": (30, 9), "b": (0, 0), "c": (4, 1)}
    assert diferenca_de_tokens(antes, depois) == {"a": [20, 4], "c": [4, 1]}


def test_tokens_agora_nao_conta_o_mesmo_cache_duas_vezes():
    from avesrag_assistant.api.metricas import tokens_agora

    cache = type("C", (), {"tokens_entrada": 7, "tokens_saida": 3})()
    parte = type("P", (), {"cache": cache, "modelo": "m"})()
    servicos = type("S", (), {"extrator": parte, "sugestor": parte, "redator": None})()
    assert tokens_agora(servicos) == {"m": (7, 3)}


def test_resumo_mediana_p95_e_custo(tmp_path):
    from avesrag_assistant.api.metricas import carregar_precos, custo, resumo

    docs = [
        {"sessao": "s1", "segundos": {"c01": 1.0, "total": 3.0}, "tokens": {"m": [1000, 100]}},
        {"sessao": "s1", "segundos": {"c01": 2.0, "total": 70.0}, "tokens": {"m": [1000, 100]}},
        {"sessao": "s2", "segundos": {"c01": 3.0, "total": 5.0}, "tokens": {"m": [2000, 0]}},
    ]
    precos_yaml = tmp_path / "precos.yaml"
    precos_yaml.write_text("modelos:\n  m: {entrada: 1.0, saida: 10.0}\n", encoding="utf-8")
    precos = carregar_precos(precos_yaml)
    assert precos == {"m": (1.0, 10.0)}
    assert custo({"m": [1_000_000, 0]}, precos) == 1.0
    assert custo({"outro": [1, 1]}, precos) is None
    linhas = resumo(docs, 60, precos)
    texto = "\n".join(linhas)
    assert "acima do limite de 60 s: 1 de 3" in texto
    assert "c01" in texto and "custo estimado por conversa" in texto
    assert carregar_precos(tmp_path / "nao_existe.yaml") == {}
    assert resumo([], 60) == ["métricas: nenhuma mensagem registrada (DE3)"]


# ---------------------------------------------------------------------------
# Q10: rótulos das respostas prontas que a moderação barrava
# ---------------------------------------------------------------------------

# Rótulos que o endpoint de moderação da OpenAI barrou em 28/11: "pele nua" (sexual, 0,78) e
# "mata" sozinho (violência, 0,20; "mata fechada" passa, 0,08). Qualquer rótulo com "nua" também.
ROTULOS_BARRADOS = ("pele nua", "mata")


def test_rotulos_novos_de_pele_nua_e_mata(vocab_regras):
    from avesrag_assistant.api.visao import opcoes_da_pergunta

    marcas = opcoes_da_pergunta("marcas", *vocab_regras)
    ambiente = opcoes_da_pergunta("ambiente", *vocab_regras)
    assert "cabeça ou pescoço sem penas" in marcas and "pele nua" not in marcas
    assert "mata fechada" in ambiente and "mata" not in ambiente


def test_nenhuma_resposta_pronta_tem_palavra_barrada(vocab_regras):
    from avesrag_assistant.api.visao import opcoes_da_pergunta
    from avesrag_assistant.conversa.config import carregar_conversa
    from avesrag_assistant.settings import ROOT_DIR

    conversa = carregar_conversa(ROOT_DIR / "config" / "conversa.yaml", vocab_regras[0])
    for chave in conversa.perguntas.pedidos:
        for rotulo in opcoes_da_pergunta(chave, *vocab_regras):
            assert rotulo.lower() not in ROTULOS_BARRADOS, (chave, rotulo)
            assert "nua" not in rotulo.lower().split(), (chave, rotulo)


def test_rotulos_novos_sao_sinonimos_do_mesmo_valor(vocab_regras):
    """O c01 recebe o rótulo como resposta: ele precisa estar entre os sinônimos do valor."""
    import yaml

    from avesrag_assistant.settings import get_settings

    voc = yaml.safe_load(
        (get_settings().compartilhado_dir / "vocabulario.yaml").read_text(encoding="utf-8")
    )
    atributos = voc["atributos"]
    assert "mata fechada" in atributos["ambiente"]["valores"]["mata"]["sinonimos"]
    sinonimos_pele = atributos["marcas"]["valores"]["pele_nua"]["sinonimos"]
    assert {"cabeca sem penas", "pescoco sem penas"} <= set(sinonimos_pele)
