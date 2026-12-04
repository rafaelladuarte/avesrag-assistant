"""Protocolo de medição do ciclo 1: extrator, intervalo por espécie, comparação pareada e
leitura dos TSVs (planos/plano_ciclo1.md §3.3 e §3.4)."""

from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from avesrag_assistant.avaliacao.casos import Caso
from avesrag_assistant.avaliacao.protocolo import (
    acerto,
    atributos_do_extrator,
    coluna_padrao,
    decidir,
    diferenca_pareada,
    intervalo_por_especie,
    ler_acertos,
)
from avesrag_assistant.avaliacao.simulacao import (
    Simulado,
    linhas_tsv_sementes,
    tabela_sementes,
)
from avesrag_assistant.busca.modelos import AtributosObservados, validar_atributos
from avesrag_assistant.cli import app

runner = CliRunner()


def _caso(id_, esperada="sp_a", origem="foto", uso="teste"):
    return Caso.model_construct(
        id=id_,
        descricao=f"descrição {id_}",
        esperada=esperada,
        autoria="P01",
        origem=origem,
        uso=uso,
        atributos=AtributosObservados.model_construct(),
    )


# -- extrator -------------------------------------------------------------------


def test_atributos_vem_do_extrator_e_os_recusados_sao_marcados(vocab_regras):
    atributos = validar_atributos({"cores": ["amarelo"]}, *vocab_regras)

    class Extrator:
        def __init__(self):
            self.mensagens = []

        def extrair(self, mensagem, atributos_=None, descricao=None, pergunta=None):
            self.mensagens.append(mensagem)
            fora = mensagem.endswith("c2")
            return SimpleNamespace(fora_de_escopo=fora, atributos=atributos)

    ex = Extrator()
    casos, recusados = atributos_do_extrator([_caso("c1"), _caso("c2")], ex)
    assert ex.mensagens == ["descrição c1", "descrição c2"]
    assert recusados == frozenset({"c2"})
    assert casos[0].atributos.cores == ["amarelo"]
    assert casos[0].id == "c1" and casos[0].esperada == "sp_a"  # o resto do caso fica


# -- intervalo -----------------------------------------------------------------


def test_intervalo_por_especie():
    assert intervalo_por_especie([]) is None
    uma = intervalo_por_especie([("sp_a", 1.0), ("sp_a", 0.0)])
    assert (uma.valor, uma.baixo, uma.alto, uma.especies) == (0.5, 0.5, 0.5, 1)
    valores = [("sp_a", 1.0)] * 4 + [("sp_b", 0.0)] * 4 + [("sp_c", 1.0), ("sp_c", 0.0)]
    ic = intervalo_por_especie(valores)
    assert ic.valor == pytest.approx(0.5)
    assert 0.0 <= ic.baixo < ic.valor < ic.alto <= 1.0
    assert (ic.n, ic.especies) == (10, 3)
    assert intervalo_por_especie(valores) == ic  # semente fixa: o mesmo intervalo
    assert "IC 95%" in ic.formatar()


def test_agrupar_por_especie_alarga_o_intervalo():
    # 20 casos de 2 espécies: uma sempre acerta, a outra nunca. Sorteando casos soltos o
    # intervalo seria estreito; por espécie, ele cobre quase tudo.
    valores = [("sp_a", 1.0)] * 10 + [("sp_b", 0.0)] * 10
    ic = intervalo_por_especie(valores)
    assert ic.baixo == 0.0 and ic.alto == 1.0


def test_acerto():
    assert acerto(5) == 1.0 and acerto(6) == 0.0 and acerto(None) == 0.0  # a meta: top 5
    assert acerto(3, k=3) == 1.0 and acerto(4, k=3) == 0.0  # o histórico
    assert acerto(10, k=10) == 1.0


# -- comparação pareada --------------------------------------------------------


def _dados(acertos):
    return {f"c{i}": (f"sp_{i % 4}", v) for i, v in enumerate(acertos)}


def test_diferenca_pareada_e_a_regra_de_adocao():
    a = _dados([0, 0, 0, 0, 1, 1, 1, 1] * 2)
    melhor = _dados([1, 1, 1, 1, 1, 1, 1, 1] * 2)
    r = diferenca_pareada(a, melhor)
    assert (r.a, r.b) == (0.5, 1.0)
    assert r.diferenca.valor == pytest.approx(0.5)
    assert r.diferenca.baixo > 0
    assert (r.entraram, r.sairam) == (8, 0)
    assert decidir(r).startswith("adota")
    assert decidir(diferenca_pareada(melhor, a)).startswith("piora")
    misto = _dados([1, 0, 0, 1, 0, 1, 1, 0] * 2)
    assert decidir(diferenca_pareada(a, misto)).startswith("sem efeito")


def test_diferenca_pareada_so_com_os_casos_comuns():
    a = {"c1": ("sp_a", 0.0), "c2": ("sp_b", 1.0)}
    b = {"c1": ("sp_a", 1.0), "c3": ("sp_c", 1.0)}
    r = diferenca_pareada(a, b)
    assert (r.diferenca.n, r.so_em_a, r.so_em_b) == (1, 1, 1)
    with pytest.raises(ValueError, match="nenhum caso em comum"):
        diferenca_pareada({"c1": ("sp_a", 1.0)}, {"c2": ("sp_a", 1.0)})
    with pytest.raises(ValueError, match="espécie esperada diferente"):
        diferenca_pareada({"c1": ("sp_a", 1.0)}, {"c1": ("sp_b", 1.0)})


# -- TSVs -------------------------------------------------------------------------


def _avaliar_tsv(path, posicoes):
    linhas = ["caso\tesperada\tuso\torigem\talcancavel\tpos_hibrido\tprimeiras_hibrido"]
    for caso, (esperada, origem, alcancavel, pos) in posicoes.items():
        linhas.append(f"{caso}\t{esperada}\tteste\t{origem}\t{alcancavel}\t{pos}\tsp_x")
    path.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    return path


def test_ler_acertos_do_avaliar(tmp_path):
    path = _avaliar_tsv(
        tmp_path / "a.tsv",
        {
            "c1": ("sp_a", "foto", "sim", "2"),
            "c2": ("sp_b", "llm", "sim", ">40"),
            "c3": ("sp_c", "foto", "nao", ">40"),  # inalcançável: fora
        },
    )
    acertos, coluna = ler_acertos(path)
    assert coluna == "pos_hibrido"
    assert acertos == {"c1": ("sp_a", 1.0), "c2": ("sp_b", 0.0)}
    so_foto, _ = ler_acertos(path, filtro=lambda linha: linha["origem"] == "foto")
    assert so_foto == {"c1": ("sp_a", 1.0)}
    with pytest.raises(ValueError, match="pos_vetor"):
        ler_acertos(path, "pos_vetor")


def test_ler_acertos_do_simular_com_sementes(tmp_path):
    sims = {
        0: [Simulado(_caso("c1"), [5, 2]), Simulado(_caso("c2", "sp_b"), [None, None])],
        1: [Simulado(_caso("c1"), [5, 7]), Simulado(_caso("c2", "sp_b"), [1, 1])],
    }
    linhas = linhas_tsv_sementes(sims)
    assert linhas[0][:3] == ["semente", "caso", "esperada"]
    assert [linha[:2] for linha in linhas[1:]] == [
        ["0", "c1"],
        ["0", "c2"],
        ["1", "c1"],
        ["1", "c2"],
    ]
    path = tmp_path / "s.tsv"
    path.write_text("\n".join("\t".join(linha) for linha in linhas) + "\n", encoding="utf-8")
    acertos, coluna = ler_acertos(path)
    assert coluna == "pos_1"  # a última pergunta
    assert acertos == {"c1": ("sp_a", 0.5), "c2": ("sp_b", 0.5)}  # média das sementes
    assert coluna_padrao(["caso", "pos_0", "pos_3", "pos_1"]) == "pos_3"
    with pytest.raises(ValueError, match="--coluna"):
        coluna_padrao(["caso", "esperada"])


def test_tabela_sementes():
    sims = {
        0: [Simulado(_caso("c1"), [5, 2]), Simulado(_caso("c2", "sp_b"), [None, None])],
        1: [Simulado(_caso("c1"), [5, 7]), Simulado(_caso("c2", "sp_b"), [1, 1])],
    }
    linhas = tabela_sementes(sims)
    assert linhas[0].startswith("2 sementes (0, 1)")
    pessoas = [linha for linha in linhas if linha.startswith("pessoas")]
    assert pessoas[1].startswith("pessoas    2  1 perguntas: 50% (sementes 50% a 50%)")
    assert "IC 95%" in pessoas[1]
    assert tabela_sementes({}) == []


# -- CLI ----------------------------------------------------------------------------


def test_comparar_pela_cli(tmp_path):
    a = _avaliar_tsv(
        tmp_path / "a.tsv",
        {f"c{i}": (f"sp_{i % 4}", "foto", "sim", ">40") for i in range(12)},
    )
    b = _avaliar_tsv(
        tmp_path / "b.tsv",
        {f"c{i}": (f"sp_{i % 4}", "foto", "sim", "1") for i in range(12)},
    )
    resultado = runner.invoke(app, ["comparar", str(a), str(b)])
    assert resultado.exit_code == 0, resultado.output
    assert "A 0% · B 100%" in resultado.output
    assert "diferença B − A: +100%" in resultado.output
    assert resultado.output.strip().endswith(
        "adota: o intervalo da diferença fica todo acima de zero"
    )
    resultado = runner.invoke(app, ["comparar", str(a), str(tmp_path / "nao-existe.tsv")])
    assert resultado.exit_code == 2


@pytest.mark.parametrize("texto", ["0,x", "", "1,1"])
def test_sementes_invalidas(texto):
    resultado = runner.invoke(app, ["simular", "--sementes", texto])
    assert resultado.exit_code == 2
    assert "--sementes" in resultado.output


def test_origem_desconhecida():
    resultado = runner.invoke(app, ["avaliar", "--origem", "sonho", "--modo", "degradado"])
    assert resultado.exit_code == 2
    assert "origem desconhecida" in resultado.output
