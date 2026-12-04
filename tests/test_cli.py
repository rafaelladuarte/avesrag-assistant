import json

import pytest
from typer.testing import CliRunner

from avesrag_assistant import __version__, cli
from avesrag_assistant.busca.cache import CacheEmbeddings
from avesrag_assistant.cli import app
from avesrag_assistant.comum.colecoes import SPECIES_REGISTRY, SPECIES_RETRIEVAL_DOCS
from avesrag_assistant.llm.base import Embeddings
from conftest import DOCS, FICHAS, BancoFalso

runner = CliRunner()


def test_help_lista_os_comandos():
    resultado = runner.invoke(app, ["--help"])
    assert resultado.exit_code == 0
    assert "buscar" in resultado.output
    assert "avaliar" in resultado.output


def test_version():
    resultado = runner.invoke(app, ["--version"])
    assert resultado.exit_code == 0
    assert __version__ in resultado.output


# ---------------------------------------------------------------------------
# buscar
# ---------------------------------------------------------------------------


class Embedder:
    nome = "falso"

    def __init__(self):
        self.textos = []

    def embeddings(self, textos, modelo):
        self.textos += textos
        return Embeddings(vetores=[[0.1] for _ in textos], tokens=7)


@pytest.fixture
def ambiente(monkeypatch, tmp_path):
    """CLI com banco falso e embedder falso; devolve o banco e o embedder."""
    banco = BancoFalso(DOCS, FICHAS)
    embedder = Embedder()
    monkeypatch.setattr(cli, "get_db", lambda: banco)
    monkeypatch.setattr(
        cli,
        "criar_cache",
        lambda settings: CacheEmbeddings(tmp_path / "cache.json", embedder, "m"),
    )
    return banco, embedder


def test_buscar_reordenado_mostra_o_que_bateu(ambiente):
    _, embedder = ambiente
    atributos = json.dumps({"cores": ["amarelo"], "marcas": ["sobrancelha"]})
    resultado = runner.invoke(
        app, ["buscar", "barriga amarela", "--atributos", atributos, "--modo", "reordenado"]
    )
    assert resultado.exit_code == 0, resultado.output
    linhas = resultado.output.splitlines()
    assert linhas[0] == "modo reordenado · embedding novo (7 tokens) · atributos: cores, marcas"
    assert linhas[1].startswith(" 1. ave-amarela (Ave amarela)")
    assert "bate: cores amarelo; marcas sobrancelha" in resultado.output
    assert "conflita: cores amarelo" in resultado.output  # a ave verde
    assert embedder.textos == ["barriga amarela"]


def test_buscar_segunda_vez_usa_o_cache(ambiente):
    _, embedder = ambiente
    padrao = runner.invoke(app, ["buscar", "barriga amarela"])
    assert padrao.output.startswith("modo hibrido")  # o da conversa (AS2)
    resultado = runner.invoke(app, ["buscar", "barriga amarela", "--modo", "vetor", "--k", "1"])
    assert resultado.exit_code == 0, resultado.output
    assert "embedding do cache" in resultado.output
    assert len(embedder.textos) == 1
    assert " 2." not in resultado.output


def test_buscar_degradado_nao_gera_embedding(ambiente):
    banco, embedder = ambiente
    resultado = runner.invoke(app, ["buscar", "bem-te-vi", "--modo", "degradado"])
    assert resultado.exit_code == 0, resultado.output
    assert "sem embedding" in resultado.output
    assert embedder.textos == []
    assert "$search" in banco[SPECIES_RETRIEVAL_DOCS].pipelines[0][0]


def test_buscar_recusar(ambiente):
    banco, _ = ambiente
    runner.invoke(app, ["buscar", "ave", "--recusar", "sp_verde", "--recusar", "sp_cinza"])
    etapa = banco[SPECIES_RETRIEVAL_DOCS].pipelines[0][0]["$vectorSearch"]
    assert etapa["filter"] == {
        "$and": [{"ativo": {"$ne": False}}, {"species_id": {"$nin": ["sp_verde", "sp_cinza"]}}]
    }


@pytest.mark.parametrize(
    ("args", "mensagem"),
    [
        (["--atributos", "{nao json"], "não é um JSON válido"),
        (["--atributos", '{"cores": ["amarela"]}'], "atributos: Value error, cores[0]"),
        (["--modo", "outro"], "modo desconhecido"),
        (["--recusar", "Pitangus"], "recusadas.0"),
    ],
)
def test_buscar_entrada_invalida(ambiente, args, mensagem):
    resultado = runner.invoke(app, ["buscar", "ave", *args])
    assert resultado.exit_code == 2
    assert mensagem in resultado.output


def test_buscar_sem_chave_de_api(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr(cli, "get_db", lambda: BancoFalso(DOCS, FICHAS))
    resultado = runner.invoke(app, ["buscar", "ave"])
    assert resultado.exit_code == 2
    assert "OPENAI_API_KEY" in resultado.output


# ---------------------------------------------------------------------------
# avaliar
# ---------------------------------------------------------------------------

CASOS_YAML = """
versao: "1.0"
casos:
  - { id: c001, descricao: "ave amarela", esperada: sp_amarela, autoria: t, origem: memoria,
      uso: calibracao, atributos: { cores: [amarelo] } }
  - { id: c002, descricao: "ave cinza", esperada: sp_cinza, autoria: t, origem: llm, uso: teste }
  - { id: c003, descricao: "ave rara", esperada: sp_incompleta, autoria: t, origem: memoria,
      uso: teste }
"""


@pytest.fixture
def avaliacao_falsa(ambiente, monkeypatch, tmp_path):
    banco, embedder = ambiente
    (tmp_path / "casos.yaml").write_text(CASOS_YAML, encoding="utf-8")
    monkeypatch.setenv("AVALIACAO_DIR", str(tmp_path))
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    banco.colecoes[SPECIES_REGISTRY].docs.append({"species_id": "sp_incompleta"})
    return tmp_path, embedder


def test_avaliar(avaliacao_falsa):
    tmp_path, embedder = avaliacao_falsa
    resultado = runner.invoke(app, ["avaliar"])
    assert resultado.exit_code == 0, resultado.output
    linhas = resultado.output.splitlines()
    assert linhas[0].startswith(
        "3 casos · ranking 1.5 · sugestões não · atributos anotados · posições até 40 · "
        "embedding: 1 chamada(s)"
    )
    assert linhas[1].split()[:3] == ["modo", "grupo", "n"]
    intervalos = [linha for linha in linhas if "IC 95%" in linha]
    assert intervalos and all("top5" in linha or "top3" in linha for linha in intervalos)
    assert any("top5" in linha for linha in intervalos) and any(
        "top3" in linha for linha in intervalos
    )
    assert len(linhas) - len(intervalos) == 2 + 5 * 4 + 2  # 5 modos × 4 grupos
    assert "inalcançáveis (sem documento de busca): c003 sp_incompleta" in resultado.output
    assert (tmp_path / "reports" / "avaliacao" / "avaliacao.tsv").exists()
    assert len(embedder.textos) == 3

    de_novo = runner.invoke(app, ["avaliar", "--uso", "teste", "--modo", "vetor"])
    assert de_novo.exit_code == 0, de_novo.output
    assert de_novo.output.startswith("2 casos")
    assert "embedding: 0 chamada(s), 0 tokens" in de_novo.output
    assert len(embedder.textos) == 3


def test_avaliar_so_degradado_nao_pede_a_chave(avaliacao_falsa, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    resultado = runner.invoke(app, ["avaliar", "--modo", "degradado"])
    assert resultado.exit_code == 0, resultado.output


@pytest.mark.parametrize(
    ("args", "mensagem"),
    [
        (["--modo", "outro"], "modos desconhecidos"),
        (["--uso", "treino"], "uso desconhecido"),
    ],
)
def test_avaliar_opcao_invalida(avaliacao_falsa, args, mensagem):
    resultado = runner.invoke(app, ["avaliar", *args])
    assert resultado.exit_code == 2
    assert mensagem in resultado.output


def test_avaliar_esperada_fora_do_registry(avaliacao_falsa):
    tmp_path, _ = avaliacao_falsa
    texto = CASOS_YAML.replace("sp_incompleta", "sp_inexistente")
    (tmp_path / "casos.yaml").write_text(texto, encoding="utf-8")
    resultado = runner.invoke(app, ["avaliar"])
    assert resultado.exit_code == 2
    assert "fora do registry: sp_inexistente" in resultado.output


def test_avaliar_casos_invalidos(avaliacao_falsa):
    tmp_path, _ = avaliacao_falsa
    (tmp_path / "casos.yaml").write_text(CASOS_YAML.replace("memoria", "sonho", 1), "utf-8")
    resultado = runner.invoke(app, ["avaliar"])
    assert resultado.exit_code == 2
    assert "casos.0.origem" in resultado.output


class SugestorFalso:
    """Sugere sempre a sp_cinza, a última no vetor."""

    def __init__(self):
        self.mensagens = []
        self.cache = type("C", (), {"chamadas": 1, "tokens_entrada": 10, "tokens_saida": 5})()

    def especies(self, mensagem, indice):
        self.mensagens.append(mensagem)
        return ["sp_cinza"]


@pytest.fixture
def sugestor(monkeypatch):
    falso = SugestorFalso()
    monkeypatch.setattr(cli, "criar_sugestor", lambda settings, voc, regras: falso)
    return falso


def test_buscar_com_sugestoes(ambiente, sugestor):
    resultado = runner.invoke(app, ["buscar", "ave cinza", "--sugestoes"])
    assert resultado.exit_code == 0, resultado.output
    linhas = resultado.output.splitlines()
    assert "sugeridas pelo LLM: sp_cinza" in linhas
    assert "Ave cinza" in linhas[2] and "+ sugerida +1.00" in linhas[2]  # sobe para o 1º
    assert sugestor.mensagens == ["ave cinza"]


def test_avaliar_com_sugestoes(avaliacao_falsa, sugestor):
    resultado = runner.invoke(app, ["avaliar", "--sugestoes", "--modo", "hibrido"])
    assert resultado.exit_code == 0, resultado.output
    assert "): 1 chamada(s) ao LLM, 10 + 5 tokens" in resultado.output
    assert "sugestões sim" in resultado.output
    assert len(sugestor.mensagens) == 3


def test_simular(avaliacao_falsa):
    tmp_path, _ = avaliacao_falsa
    resultado = runner.invoke(app, ["simular", "--ruido", "0.2"])
    assert resultado.exit_code == 0, resultado.output
    linhas = resultado.output.splitlines()
    assert linhas[0].startswith("2 casos alcançáveis · ranking 1.5 · conversa 1.0 · modo hibrido")
    assert linhas[1].split()[:3] == ["grupo", "n", "perguntas"]
    assert (tmp_path / "reports" / "simulacao" / "simulacao.tsv").exists()


def test_simular_uso_invalido(avaliacao_falsa):
    resultado = runner.invoke(app, ["simular", "--uso", "x"])
    assert resultado.exit_code == 2


def test_conversar_com_mensagens(ambiente, monkeypatch, tmp_path, vocab_regras):
    from test_orquestrador import ExtratorFalso, RedatorFalso, SugestorFalso

    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setattr(cli, "criar_extrator", lambda s, v, r: ExtratorFalso(vocab_regras))
    monkeypatch.setattr(cli, "criar_redator", lambda s, v, r: RedatorFalso())
    monkeypatch.setattr(cli, "criar_sugestor", lambda s, v, r: SugestorFalso())
    resultado = runner.invoke(app, ["conversar", "--mensagem", "uma ave pequena"])
    assert resultado.exit_code == 0, resultado.output
    linhas = resultado.output.splitlines()
    assert linhas[0].startswith("sessão ")
    sessao = linhas[0].split()[1]
    assert linhas[1] == "você: uma ave pequena"
    assert linhas[2].startswith("assistente: ")
    assert (tmp_path / "reports" / "sessoes" / f"{sessao}.json").exists()

    de_novo = runner.invoke(app, ["conversar", "--sessao", sessao, "--mensagem", "amarela"])
    assert de_novo.exit_code == 0, de_novo.output
    # Retomou a mesma sessão, já na confirmação (nenhuma pergunta separava as fichas).
    assert de_novo.output.startswith(f"sessão {sessao} (etapa confirmacao)")
    assert "você: amarela\nassistente: É alguma delas?" in de_novo.output


def test_conversar_sessao_inexistente(ambiente, monkeypatch, tmp_path):
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    resultado = runner.invoke(app, ["conversar", "--sessao", "naoexiste"])
    assert resultado.exit_code == 2
    assert "não encontrada" in resultado.output


# ---------------------------------------------------------------------------
# convite e servir (plano_assistant4.md)
# ---------------------------------------------------------------------------


def test_convite_criar_listar_e_revogar(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVITES_PATH", str(tmp_path / "convites.json"))
    criado = runner.invoke(app, ["convite", "criar", "ana"])
    assert criado.exit_code == 0 and "/entrar?c=" in criado.output
    token = criado.output.split("/entrar?c=")[1].split()[0]
    assert token not in (tmp_path / "convites.json").read_text()  # só o hash fica no arquivo
    assert runner.invoke(app, ["convite", "criar", "ana"]).exit_code == 2  # nome repetido

    assert runner.invoke(app, ["convite", "criar", "rafa", "--curadoria"]).exit_code == 0
    listado = runner.invoke(app, ["convite", "listar"])
    assert "ana\tconvidado" in listado.output and "ativo" in listado.output
    assert "rafa\tcuradoria" in listado.output
    assert runner.invoke(app, ["convite", "revogar", "ana"]).exit_code == 0
    assert "revogado" in runner.invoke(app, ["convite", "listar"]).output
    assert runner.invoke(app, ["convite", "revogar", "ninguem"]).exit_code == 2


def test_convite_listar_sem_convites(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVITES_PATH", str(tmp_path / "nenhum.json"))
    assert "nenhum convite" in runner.invoke(app, ["convite", "listar"]).output


def test_servir_recusa_sessoes_desconhecidas():
    resultado = runner.invoke(app, ["servir", "--sessoes", "redis"])
    assert resultado.exit_code == 2
