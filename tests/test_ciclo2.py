"""Ferramentas do ciclo 2 (plano_ciclo2.md §8): amostra no cache, trava da cota, D9, prior de
frequência, recall do `c04`, a equivalência de cores do extrator e as opções da CLI."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from typer.testing import CliRunner

from avesrag_assistant.avaliacao import recall as rc
from avesrag_assistant.avaliacao.casos import Caso
from avesrag_assistant.avaliacao.extrator import comparar
from avesrag_assistant.busca.frequencia import Prior, carregar_prior, misturar, popularidade
from avesrag_assistant.busca.pontuacao import (
    Entrada,
    RankingInvalido,
    carregar_ranking,
    pontuar,
    reordenar,
)
from avesrag_assistant.cli import app
from avesrag_assistant.comum.modelos import Atributos, CorPorParte
from avesrag_assistant.llm.base import Pedido, Resposta
from avesrag_assistant.llm.cache import CacheLLM
from avesrag_assistant.llm.contratos import C04Candidatas
from avesrag_assistant.llm.cota import (
    LIMITE_24H,
    CotaPerto,
    FornecedorComCota,
    ModeloPago,
    RegistroDeUso,
    fornecedor_com_cota,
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


def _ranking(tmp_path, **extra):
    path = tmp_path / "ranking.yaml"
    path.write_text(yaml.safe_dump({**RANKING, **extra}), encoding="utf-8")
    return carregar_ranking(path)


def _pedido(modelo="gpt-5.4", entrada="x"):
    return Pedido(id="t", modelo=modelo, system="s", entrada=entrada, schema={"name": "n"})


# ---------------------------------------------------------------------------
# Amostra na chave do cache
# ---------------------------------------------------------------------------


def test_amostra_zero_e_a_chave_de_sempre():
    p = _pedido()
    assert CacheLLM.chave("c04", "1.0", p, 0) == CacheLLM.chave("c04", "1.0", p)
    assert not CacheLLM.chave("c04", "1.0", p).endswith(":a0")


def test_amostras_dao_chaves_diferentes_e_estaveis():
    p = _pedido()
    chaves = [CacheLLM.chave("c04", "1.0", p, a) for a in (0, 1, 2)]
    assert len(set(chaves)) == 3
    assert chaves[1] == CacheLLM.chave("c04", "1.0", p, 1)
    assert chaves[2].endswith(":a2")
    with pytest.raises(ValueError):
        CacheLLM.chave("c04", "1.0", p, -1)


class _Contando:
    nome = "contando"

    def __init__(self, tokens=100):
        self.pedidos = []
        self.tokens = tokens

    def gerar(self, pedido):
        self.pedidos.append(pedido)
        conteudo = json.dumps({"especies": [{"nome_popular": "x", "nome_cientifico": "y"}]})
        return Resposta(pedido.id, conteudo, None, self.tokens, 0)


def test_cache_guarda_cada_amostra_a_parte(tmp_path):
    falso = _Contando()
    cache = CacheLLM(tmp_path / "c.json", falso)
    for amostra in (0, 1, 1, 0, 2):
        cache.gerar("c04", "1.0", _pedido(), C04Candidatas.model_validate_json, amostra)
    assert len(falso.pedidos) == 3


# ---------------------------------------------------------------------------
# Trava da cota
# ---------------------------------------------------------------------------


def _cota(tmp_path, tokens=100, pago=False, agora=None):
    registro = RegistroDeUso(tmp_path / "uso.json")
    relogio = (lambda: agora) if agora else (lambda: datetime.now(UTC))
    return FornecedorComCota(_Contando(tokens), registro, pago, relogio), registro


def test_cota_registra_os_tokens(tmp_path):
    forn, registro = _cota(tmp_path, tokens=1234)
    forn.gerar(_pedido("gpt-5.4"))
    agora = datetime.now(UTC)
    assert registro.ultimas_24h("grande", agora) == 1234
    assert RegistroDeUso(tmp_path / "uso.json").ultimas_24h("grande", agora) == 1234


def test_cota_para_antes_de_estourar(tmp_path):
    forn, registro = _cota(tmp_path)
    agora = datetime.now(UTC)
    registro.registrar("grande", LIMITE_24H["grande"] - 100, agora)
    with pytest.raises(CotaPerto):
        forn.gerar(_pedido("gpt-5.4"))
    assert forn.fornecedor.pedidos == []
    forn.gerar(_pedido("gpt-5.4-mini"))  # outro grupo de cota segue


def test_cota_esquece_o_que_passou_de_24_horas(tmp_path):
    agora = datetime.now(UTC)
    forn, registro = _cota(tmp_path, agora=agora)
    registro.registrar("grande", LIMITE_24H["grande"], agora - timedelta(hours=25))
    forn.gerar(_pedido("gpt-5.4"))


def test_modelo_pago_so_com_permissao(tmp_path):
    forn, _ = _cota(tmp_path)
    with pytest.raises(ModeloPago):
        forn.gerar(_pedido("gpt-6-luna"))
    pago, registro = _cota(tmp_path / "b", pago=True)
    pago.gerar(_pedido("gpt-6-luna"))
    assert registro.eventos[-1][1] == "pago:gpt-6-luna"


def test_registro_comeca_com_o_arquivo_antigo(tmp_path):
    antigo = tmp_path / "analise_falhas" / "modelos" / "uso_tokens.json"
    antigo.parent.mkdir(parents=True)
    antigo.write_text(json.dumps([[datetime.now(UTC).isoformat(), "grande", 500]]))
    forn = fornecedor_com_cota(tmp_path, _Contando(), pago=False)
    assert forn.registro.ultimas_24h("grande", datetime.now(UTC)) == 500


# ---------------------------------------------------------------------------
# D9: cores com as partes da ficha
# ---------------------------------------------------------------------------

NYSTALUS = Atributos(
    cores=["preto", "cinza"],
    cores_por_parte=[CorPorParte(parte="bico", cor="vermelho")],
)


def test_sem_a_secao_cores_compara_so_com_cores(tmp_path, obs, vocab_regras):
    r = _ranking(tmp_path)
    assert not r.cores_inclui_partes
    (d,) = pontuar(obs(cores=["vermelho"]), NYSTALUS, r, vocab_regras[1])
    assert d.resultado == "conflita"


def test_com_inclui_partes_a_cor_do_bico_bate_em_cores(tmp_path, obs, vocab_regras):
    r = _ranking(tmp_path, cores={"inclui_partes": True})
    (d,) = pontuar(obs(cores=["vermelho", "preto"]), NYSTALUS, r, vocab_regras[1])
    assert (d.resultado, d.pontos) == ("bate", pytest.approx(0.4))
    (d,) = pontuar(obs(cores=["azul"]), NYSTALUS, r, vocab_regras[1])
    assert d.resultado == "conflita"


def test_com_inclui_partes_e_falso_igual_a_sem_a_secao(tmp_path, obs, vocab_regras):
    a = _ranking(tmp_path, cores={"inclui_partes": False})
    (d,) = pontuar(obs(cores=["vermelho"]), NYSTALUS, a, vocab_regras[1])
    assert d.resultado == "conflita"


def test_ranking_de_experimento_da_d9_carrega():
    r = carregar_ranking(ROOT_DIR / "config" / "experimentos" / "ranking_1.6_d9.yaml")
    producao = carregar_ranking(ROOT_DIR / "config" / "ranking.yaml")
    assert r.cores_inclui_partes and not producao.cores_inclui_partes
    assert r.model_dump(exclude={"versao", "cores"}) == producao.model_dump(
        exclude={"versao", "cores"}
    )


def test_ranking_de_experimento_da_species_v2_so_muda_as_fichas():
    r = carregar_ranking(ROOT_DIR / "config" / "experimentos" / "ranking_1.5_v2.yaml")
    producao = carregar_ranking(ROOT_DIR / "config" / "ranking.yaml")
    assert (r.fichas, producao.fichas) == ("species_v2", "species")
    assert r.model_dump(exclude={"versao", "fichas"}) == producao.model_dump(
        exclude={"versao", "fichas"}
    )


def test_ranking_recusa_collection_de_fichas_desconhecida(tmp_path):
    with pytest.raises(ValueError):
        _ranking(tmp_path, fichas="raw_wikiaves")


# ---------------------------------------------------------------------------
# Prior de frequência (B16)
# ---------------------------------------------------------------------------


def test_popularidade_log():
    p = popularidade({"a": 0, "b": 9, "c": 99, "d": None}, "log")
    assert p("a") == 0.0 and p("c") == pytest.approx(1.0)
    assert p("b") == pytest.approx(0.5)  # ln(10)/ln(100)
    assert p("d") == p.neutro == pytest.approx(0.5)  # a mediana; sem_dado nunca é zero
    assert p("fora_da_tabela") == p.neutro


def test_popularidade_posto_com_empates():
    p = popularidade({"a": 1, "b": 5, "c": 5, "d": 10}, "posto")
    assert (p("a"), p("b"), p("c"), p("d")) == pytest.approx((0.0, 0.5, 0.5, 1.0))


def test_popularidade_recusa_negativo_e_metodo_desconhecido():
    with pytest.raises(ValueError):
        popularidade({"a": -1}, "log")
    with pytest.raises(ValueError):
        popularidade({"a": 1}, "linear")


def test_mistura_e_a_media():
    a, b = Prior({"x": 1.0, "y": 0.0}, 0.5), Prior({"x": 0.0}, 0.2)
    m = misturar(a, b, ["x", "y"])
    assert (m("x"), m("y")) == pytest.approx((0.5, 0.1))


def test_carregar_prior_da_tabela(tmp_path):
    tsv = tmp_path / "f.tsv"
    tsv.write_text(
        "species_id\tebird_udi\twikiaves_fotos\nsp_a\t\t10\nsp_b\t100\t1000\nsp_c\t1\t100\n",
        encoding="utf-8",
    )
    ebird = carregar_prior(tsv, "ebird_udi", "posto")
    assert ebird("sp_b") == 1.0 and ebird("sp_a") == ebird.neutro
    mistura = carregar_prior(tsv, "mistura", "posto")
    assert mistura("sp_b") == pytest.approx(1.0)


def test_peso_zero_ou_sem_secao_nao_muda_a_ordem(tmp_path, obs, vocab_regras):
    entradas = [
        Entrada("sp_a", 0.80, Atributos(cores=["amarelo"])),
        Entrada("sp_b", 0.70, Atributos(cores=["amarelo"])),
    ]
    prior = Prior({"sp_a": 0.0, "sp_b": 1.0})
    base = reordenar(entradas, obs(cores=["amarelo"]), _ranking(tmp_path), vocab_regras[1])
    for r in (_ranking(tmp_path), _ranking(tmp_path, frequencia={"peso": 0})):
        saida = reordenar(entradas, obs(cores=["amarelo"]), r, vocab_regras[1], prior=prior)
        assert saida == base


def test_bonus_de_frequencia_soma_a_nota_final_a_parte(tmp_path, obs, vocab_regras):
    r = _ranking(tmp_path, frequencia={"peso": 0.5, "fonte": "ebird_udi", "metodo": "log"})
    entradas = [
        Entrada("sp_a", 0.80, Atributos(cores=["amarelo"])),
        Entrada("sp_b", 0.70, Atributos(cores=["amarelo"])),
    ]
    prior = Prior({"sp_a": 0.0, "sp_b": 1.0})
    saida = reordenar(entradas, obs(cores=["amarelo"]), r, vocab_regras[1], {"sp_a": 0.1}, prior)
    por_id = {p.species_id: p for p in saida}
    # vetor 1.0 × normalizada + 0,4 de cores + sugerida + 0,5 × popularidade
    assert (por_id["sp_a"].bonus, por_id["sp_a"].bonus_frequencia) == (0.1, 0.0)
    assert por_id["sp_a"].nota_final == pytest.approx(1.0 + 0.4 + 0.1)
    assert (por_id["sp_b"].bonus, por_id["sp_b"].bonus_frequencia) == (0.0, 0.5)
    assert por_id["sp_b"].nota_final == pytest.approx(0.0 + 0.4 + 0.5)


@pytest.mark.parametrize(
    "frequencia",
    [{"peso": -0.1}, {"peso": 0.1, "fonte": "gbif"}, {"peso": 0.1, "metodo": "linear"}],
)
def test_frequencia_invalida(tmp_path, frequencia):
    with pytest.raises(RankingInvalido, match="frequencia"):
        _ranking(tmp_path, frequencia=frequencia)


# ---------------------------------------------------------------------------
# Recall do c04
# ---------------------------------------------------------------------------


def _caso(id_, esperada, descricao="ave"):
    return Caso.model_construct(
        id=id_, descricao=descricao, esperada=esperada, autoria="x", origem="foto", uso="calibracao"
    )


def _sugestao(*nomes):
    return C04Candidatas.model_validate(
        {"especies": [{"nome_popular": n, "nome_cientifico": n} for n in nomes]}
    )


INDICE = {"a": "sp_a", "b": "sp_b", "c": "sp_c"}


def test_recall_bruto_conta_os_nomes_sem_casamento():
    linha = rc.medir_caso(_caso("p1", "sp_b"), _sugestao("fora", "a", "a", "b"), INDICE, 0)
    assert (linha.sugestoes, linha.sem_casamento) == (4, 1)
    assert (linha.pos_bruta, linha.pos_casada) == (4, 2)
    assert linha.casadas == ("sp_a", "sp_b")


def test_recall_sem_a_certa_e_lista_vazia():
    assert rc.medir_caso(_caso("p1", "sp_c"), _sugestao("a"), INDICE, 0).pos_casada is None
    vazia = rc.medir_caso(_caso("p2", "sp_c"), _sugestao(), INDICE, 0)
    assert (vazia.sugestoes, vazia.pos_bruta) == (0, None)


class _SugestorPorAmostra:
    def __init__(self, respostas):
        self.respostas = respostas

    def sugerir(self, mensagem, amostra=0):
        return self.respostas[(mensagem, amostra)]


def test_recall_taxas_uniao_e_por_especie():
    casos = [_caso("p1", "sp_a", "um"), _caso("p2", "sp_b", "dois")]
    sug = _SugestorPorAmostra(
        {
            ("um", 0): _sugestao("a"),
            ("dois", 0): _sugestao("c"),
            ("um", 1): _sugestao("c"),
            ("dois", 1): _sugestao("c", "b"),
        }
    )
    linhas = rc.medir(casos, sug, INDICE, (0, 1))
    da0 = [x for x in linhas if x.amostra == 0]
    assert rc.taxa(da0, 1) == 0.5
    assert {c: v for c, (_, v) in rc.uniao(linhas, 3).items()} == {"p1": 1.0, "p2": 1.0}
    assert rc.uniao(linhas, 1)["p2"] == ("sp_b", 0.0)
    assert rc.por_especie(linhas) == {"sp_a": (1, 2), "sp_b": (1, 2)}
    assert any("união das 2 amostras" in x for x in rc.relatorio(linhas))
    assert rc.relatorio([]) == ["nenhum caso."]


def test_recall_grava_o_tsv(tmp_path):
    linha = rc.medir_caso(_caso("p1", "sp_b"), _sugestao("a", "b"), INDICE, 1)
    caminho = rc.gravar_tsv([linha], tmp_path / "r.tsv")
    cab, dados = caminho.read_text(encoding="utf-8").splitlines()
    assert cab.split("\t") == list(rc.CABECALHO)
    assert dados.split("\t") == ["1", "p1", "sp_b", "2", "0", "2", "2", "sp_a sp_b"]


# ---------------------------------------------------------------------------
# Equivalência de cores na precisão do extrator (C2)
# ---------------------------------------------------------------------------


def test_cores_equivalentes(obs):
    gab = obs(cores=["branco"], cores_por_parte=[{"parte": "bico", "cor": "vermelho"}])
    caso = Caso.model_construct(
        id="p1",
        descricao="x",
        esperada="sp_x",
        autoria="x",
        origem="foto",
        uso="calibracao",
        atributos=gab,
    )
    ext = obs(cores=["branco", "vermelho"], cores_por_parte=[{"parte": "bico", "cor": "vermelho"}])
    sem = comparar([caso], {"p1": ext})["cores"]
    com = comparar([caso], {"p1": ext}, cores_equivalentes=True)["cores"]
    assert (sem.precisao, sem.cobertura) == (0.5, 1.0)
    assert (com.precisao, com.cobertura) == (1.0, 1.0)
    total = comparar([caso], {"p1": ext}, cores_equivalentes=True)["total"]
    assert (total.certos, total.extraidos) == (3, 3)


def test_cobertura_equivalente_aceita_a_cor_na_parte(obs):
    gab = obs(cores=["vermelho"])
    caso = Caso.model_construct(
        id="p1", descricao="x", esperada="s", autoria="x", origem="foto", uso="calibracao",
        atributos=gab,
    )  # fmt: skip
    ext = obs(cores_por_parte=[{"parte": "bico", "cor": "vermelho"}])
    com = comparar([caso], {"p1": ext}, cores_equivalentes=True)["cores"]
    assert com.cobertura == 1.0 and comparar([caso], {"p1": ext})["cores"].cobertura == 0.0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

runner = CliRunner()


@pytest.mark.parametrize(
    "args",
    [
        ["avaliar", "--prompt-c01", "x.yaml"],
        ["avaliar", "--prompt-c04", "x.yaml"],
        ["avaliar", "--max-sugestoes", "5"],
        ["simular", "--prompt-c01", "x.yaml"],
        ["simular", "--amostra-por-semente"],
    ],
)
def test_opcoes_de_experimento_exigem_a_parte_ligada(args):
    resultado = runner.invoke(app, args)
    assert resultado.exit_code == 2
    assert "precisa" in resultado.output


def test_prompt_de_experimento_do_c04_carrega(vocab_regras):
    from avesrag_assistant.llm.prompts import carregar_prompt

    exp = (
        ROOT_DIR / "config" / "prompts" / "experimentos" / "c04_base_gpt54" / "c04_candidatas.yaml"
    )
    prod = ROOT_DIR / "config" / "prompts" / "c04_candidatas.yaml"
    a, b = carregar_prompt(exp, vocab_regras[0]), carregar_prompt(prod, vocab_regras[0])
    assert (a.modelo, b.modelo) == ("gpt-5.4", "gpt-6-luna")
    assert (a.id, a.versao, a.system, a.entrada) == (b.id, b.versao, b.system, b.entrada)


def test_sugeridas_cortadas_no_maximo():
    from avesrag_assistant.cli import _sugeridas_dos_casos

    class Sug:
        def especies(self, mensagem, indice, amostra=0):
            return [f"sp_{amostra}_{i}" for i in range(8)]

    casos = [_caso("p1", "sp_x")]
    assert _sugeridas_dos_casos(Sug(), casos, {}, 5)["p1"] == [f"sp_0_{i}" for i in range(5)]
    assert len(_sugeridas_dos_casos(Sug(), casos, {}, None)["p1"]) == 8
    assert _sugeridas_dos_casos(Sug(), casos, {}, 2, amostra=2)["p1"] == ["sp_2_0", "sp_2_1"]


# ---------------------------------------------------------------------------
# H2: sugerir de novo depois das respostas
# ---------------------------------------------------------------------------


def test_texto_com_respostas():
    from avesrag_assistant.avaliacao.simulacao import Passo, texto_com_respostas

    passos = [
        Passo("cores_por_parte:dorso", 0.5, ["marrom", "cinza"]),
        Passo("bico:comprimento", 0.3, ["muito_longo"]),
        Passo("onde_estava", 0.2, []),  # "não sei" não entra
        Passo("onde_estava", 0.2, ["meio_da_arvore"]),
    ]
    assert texto_com_respostas(" Ave escura ", passos) == (
        "Ave escura\nRespostas a perguntas sobre a ave: costas: marrom, cinza; "
        "bico: muito longo; onde estava: meio da arvore."
    )
    assert texto_com_respostas("Ave", [Passo("cauda", 0.1, [])]) is None


def test_resugerir_precisa_das_sugestoes():
    resultado = runner.invoke(app, ["simular", "--resugerir"])
    assert resultado.exit_code == 2
    assert "precisam de --sugestoes" in resultado.output
