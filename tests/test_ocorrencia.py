"""O mapa "Onde ocorre no Brasil" (A5.4, plano_mapa.md): a legenda, a seção da ficha, o
desenho em `web/static/mapa_regioes.json` e o script que o prepara."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from avesrag_assistant.api.config import ConfigInvalida
from avesrag_assistant.api.ocorrencia import carregar_legenda, ocorrencia_publica
from avesrag_assistant.settings import get_settings

ROOT = Path(__file__).resolve().parents[1]
MAPA = ROOT / "src" / "avesrag_assistant" / "web" / "static" / "mapa_regioes.json"


def _script():
    spec = importlib.util.spec_from_file_location(
        "preparar_mapa", ROOT / "scripts" / "preparar_mapa.py"
    )
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _yaml(tmp_path, faixas, regiao=50) -> Path:
    caminho = tmp_path / "ocorrencia.yaml"
    dados = {"faixas": faixas, "minimo_listas": {"regiao": regiao, "municipio": 20}}
    caminho.write_text(yaml.safe_dump(dados), encoding="utf-8")
    return caminho


class TestLegenda:
    def test_descricoes_saem_dos_cortes(self, tmp_path):
        faixas = [
            {"nome": "comum", "minimo": 0.3},
            {"nome": "ocasional", "minimo": 0.02},
            {"nome": "rara", "minimo": 0.0},
        ]
        legenda = carregar_legenda(_yaml(tmp_path, faixas, regiao=40))
        assert [(f["chave"], f["rotulo"], f["descricao"]) for f in legenda] == [
            ("comum", "Comum", "em 30% das listas ou mais"),
            ("ocasional", "Ocasional", "em 2% a 30% das listas"),
            ("rara", "Rara", "em menos de 2% das listas"),
            ("sem_registro", "Sem registro", "nenhuma lista com a ave"),
            ("sem_dados", "Dados insuficientes", "menos de 40 listas na região"),
        ]

    def test_arquivo_ausente_ou_invalido(self, tmp_path):
        with pytest.raises(ConfigInvalida, match="não encontrado"):
            carregar_legenda(tmp_path / "nao_existe.yaml")
        (tmp_path / "ruim.yaml").write_text("faixas: 3\n", encoding="utf-8")
        with pytest.raises(ConfigInvalida):
            carregar_legenda(tmp_path / "ruim.yaml")

    def test_o_arquivo_do_builder_carrega(self):
        caminho = get_settings().builder_config_dir / "ocorrencia.yaml"
        if not caminho.exists():
            pytest.skip("builder sem config/ocorrencia.yaml (commit anterior ao A5.4)")
        legenda = carregar_legenda(caminho)
        assert [f["chave"] for f in legenda][-2:] == ["sem_registro", "sem_dados"]


def test_ocorrencia_publica_sem_dado_some():
    legenda = [{"chave": "comum", "rotulo": "Comum", "descricao": "x"}]
    assert ocorrencia_publica(None, legenda) is None
    assert ocorrencia_publica({"regioes": {}, "fonte": {"doi": "d"}}, legenda) is None
    occ = {"regioes": {"1": {"faixa": "comum"}}, "fonte": {"doi": "d", "licenca": "CC BY 4.0"}}
    assert ocorrencia_publica(occ, []) is None
    assert ocorrencia_publica(occ, legenda)["regioes"] == {"1": "comum"}


class TestDesenho:
    def test_mapa_versionado(self):
        """M4: as 510 regiões imediatas, leve o bastante para baixar quando a ficha abre."""
        texto = MAPA.read_text(encoding="utf-8")
        mapa = json.loads(texto)
        assert len(mapa["regioes"]) == 510
        assert all(len(c) == 6 and c.isdigit() for c in mapa["regioes"])
        assert all(d.startswith("M") and d.endswith("z") for d in mapa["regioes"].values())
        assert mapa["ufs"].startswith("M")
        assert len(texto.encode()) < 300 * 1024
        assert mapa["largura"] == 1000 and 800 < mapa["altura"] < 1000

    def test_douglas_peucker_mantem_as_pontas_e_tira_o_que_e_reto(self):
        s = _script()
        linha = [(0, 0), (1, 0.01), (2, 0), (3, 5), (4, 0)]
        assert s.douglas_peucker(linha, 0.5) == [(0, 0), (2, 0), (3, 5), (4, 0)]
        assert s.douglas_peucker([(0, 0), (1, 1)], 10) == [(0, 0), (1, 1)]

    def test_ilha_de_um_arco_nao_vira_segmento(self):
        s = _script()
        quadrado = [(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)]
        assert len(s.simplificar_arco(quadrado, 20)) >= 3

    def test_caminho_relativo_em_inteiros(self):
        s = _script()
        assert s.caminho([[(0.2, 0.4), (10.6, 0), (10, 10.2), (0, 0)]], fechar=True) == (
            "M0 0l11 0-1 10z"
        )
        assert s.caminho([[(0, 0), (0.2, 0.1)]], fechar=False) == ""  # some ao arredondar

    def test_montar_duas_regioes_com_a_divisa(self):
        """Duas regiões de UFs diferentes (31 e 52) dividem um arco: ele vira divisa."""
        s = _script()
        topo = {
            "transform": {"scale": [1, 1], "translate": [-50, -20]},
            "arcs": [
                [[0, 0], [0, 10]],  # a fronteira comum
                [[0, 10], [-10, 0], [0, -10], [10, 0]],  # o resto da região A
                [[0, 0], [10, 0], [0, 10], [-10, 0]],  # o resto da região B
            ],
            "objects": {
                "BRIM": {
                    "geometries": [
                        {"type": "Polygon", "arcs": [[0, 1]], "properties": {"codarea": "310001"}},
                        {"type": "Polygon", "arcs": [[2, -1]], "properties": {"codarea": "520001"}},
                    ]
                }
            },
        }
        mapa = s.montar(topo, tolerancia=0.1)
        assert set(mapa["regioes"]) == {"310001", "520001"}
        assert mapa["ufs"].count("M") == 1  # só a fronteira comum
        assert mapa["largura"] == 1000
