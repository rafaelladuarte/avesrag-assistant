"""As cópias do builder no assistant (`avesrag_assistant.comum`, `llm/base.py`, `llm/openai.py` e
`config/compartilhado/`) continuam iguais às originais.

O assistant roda sem o builder (no container), então leva uma cópia do que usa dele. Este teste
só roda com o builder ao lado e instalado (`poetry install --with builder`); sem ele, é pulado.
Quando falhar: copie a mudança do builder para a cópia (os YAML pelo
`scripts/sincronizar_builder.py`) e rode de novo.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import sys
from pathlib import Path

import pytest

builder = pytest.importorskip("avesrag_builder", reason="o builder não está instalado ao lado")

from avesrag_assistant.settings import ROOT_DIR  # noqa: E402

sys.path.insert(0, str(ROOT_DIR / "scripts"))
import sincronizar_builder  # noqa: E402

# Nomes que a cópia trocou: os do builder passam a públicos ou mudam de módulo.
RENOMEADOS = {"_ler_yaml": "ler_yaml", "_erros_pydantic": "erros_pydantic"}


def _normalizado(modulo) -> str:
    """O código do módulo sem a docstring, os imports, as funções `*_padrao` (que leem o
    `Settings` do builder) e com os nomes trocados pela cópia: o que precisa ser igual."""
    arvore = ast.parse(inspect.getsource(modulo))
    corpo = arvore.body
    if corpo and isinstance(corpo[0], ast.Expr) and isinstance(corpo[0].value, ast.Constant):
        corpo = corpo[1:]
    corpo = [
        no
        for no in corpo
        if not isinstance(no, ast.Import | ast.ImportFrom)
        and not (isinstance(no, ast.FunctionDef) and no.name.endswith("_padrao"))
    ]
    arvore.body = corpo
    for no in ast.walk(arvore):
        if isinstance(no, ast.Name) and no.id in RENOMEADOS:
            no.id = RENOMEADOS[no.id]
        if isinstance(no, ast.FunctionDef) and no.name in RENOMEADOS:
            no.name = RENOMEADOS[no.name]
    return ast.dump(arvore)


@pytest.mark.parametrize(
    ("original", "copia"),
    [
        ("avesrag_builder.core.texto", "avesrag_assistant.comum.texto"),
        ("avesrag_builder.core.vocabulario", "avesrag_assistant.comum.vocabulario"),
        ("avesrag_builder.core.regras_silhueta", "avesrag_assistant.comum.regras_silhueta"),
        ("avesrag_builder.core.regras_midia", "avesrag_assistant.comum.regras_midia"),
        ("avesrag_builder.llm.base", "avesrag_assistant.llm.base"),
        ("avesrag_builder.llm.openai", "avesrag_assistant.llm.openai"),
    ],
)
def test_modulos_copiados_tem_o_mesmo_codigo(original, copia):
    assert _normalizado(importlib.import_module(copia)) == _normalizado(
        importlib.import_module(original)
    ), f"{copia} se afastou de {original}: copie a mudança do builder"


def test_arquivos_de_config_iguais_aos_do_builder():
    pasta = Path(builder.__file__).resolve().parents[2]
    assert sincronizar_builder.diferentes(pasta) == [], (
        "rode: poetry run python scripts/sincronizar_builder.py"
    )


def test_modelos_da_ficha_tem_o_mesmo_schema():
    from avesrag_builder.core import models as b

    from avesrag_assistant.comum import modelos as a

    for nome in ("CorPorParte", "Bico", "Forma", "Atributos", "Foto", "Prov"):
        assert getattr(a, nome).model_json_schema() == getattr(b, nome).model_json_schema(), nome
    for tipo in ("Dominio", "SpeciesId", "TextoNaoVazio", "UrlHttps", "FonteFoto"):
        assert repr(getattr(a, tipo)) == repr(getattr(b, tipo)), tipo


def test_nomes_das_collections_dos_indices_e_dos_filtros():
    from avesrag_builder.db import collections as bc
    from avesrag_builder.docs import indices, montar
    from avesrag_builder.extract.pipeline import CAMPOS_WIKIAVES

    from avesrag_assistant.comum import colecoes as a

    for nome in dir(a):
        if nome.isupper() and hasattr(bc, nome):
            assert getattr(a, nome) == getattr(bc, nome), nome
    assert (a.INDICE_VETOR, a.INDICE_TEXTO) == (indices.INDICE_VETOR, indices.INDICE_TEXTO)
    assert a.CHAVES_FILTRO == montar.CHAVES_FILTRO
    assert a.CAMPOS_WIKIAVES == CAMPOS_WIKIAVES
    ficha = {
        "atributos": {"cores": ["azul"], "bico": {"comprimento": "curto"}, "tamanho": []},
        "taxonomia": {"familia": "Thraupidae"},
        "ocorrencia": {"biomas": ["cerrado"]},
    }
    assert a.filtros(ficha) == montar.filtros(ficha)


def test_schema_estrito_igual():
    from avesrag_builder.extract.contratos import schema_estrito as do_builder

    from avesrag_assistant.comum.contratos import schema_estrito
    from avesrag_assistant.comum.modelos import Atributos

    assert schema_estrito(Atributos) == do_builder(Atributos)


def test_correcoes_validam_e_aplicam_como_no_builder(vocab_regras):
    from avesrag_builder.fuse import overrides as b

    from avesrag_assistant import vocabulario
    from avesrag_assistant.comum import overrides as a
    from avesrag_assistant.comum.regras_midia import carregar_regras_midia
    from avesrag_assistant.settings import get_settings

    voc, bico = vocab_regras
    midia = carregar_regras_midia(get_settings().compartilhado_dir / "regras_midia.yaml")
    assert a.EDITAVEIS == b.EDITAVEIS and a.CAMPOS_FOTO == b.CAMPOS_FOTO
    foto = {
        "url": "https://x.org/a.jpg",
        "autor": "Ana",
        "licenca": "CC BY 4.0",
        "fonte": "manual",
        "link": "https://x.org/a",
        "credito": "Foto: Ana · CC BY 4.0",
    }
    casos = [
        ("atributos.cores", ["preto", "azul", "azul"]),
        ("atributos.cores", ["roxo-neon"]),
        ("atributos.cores_por_parte", [{"parte": "barriga", "cor": "amarelo"}]),
        ("atributos.femea", {"cores": ["marrom", "preto"], "marcas": ["mascara"]}),
        ("atributos.femea", {"cauda": ["longa"]}),
        ("atributos.femea", None),
        ("atributos.bico", {"comprimento": "curto"}),
        ("atributos.bico_tipo", "cone"),
        ("perfil.massa_g", 12.345),
        ("perfil.dieta", "  Insetos   e frutos "),
        ("descricao", "x" * 1501),
        ("midia.fotos", [foto]),
        ("midia.fotos", None),
        ("nao.editavel", 1),
    ]
    for caminho, valor in casos:
        resultados = []
        for modulo in (a, b):
            try:
                resultados.append(modulo.validar_valor(caminho, valor, voc, midia, bico))
            except modulo.OverrideInvalido as e:
                resultados.append(("erro", str(e)))
        assert resultados[0] == resultados[1], caminho
    doc = {"atributos": {"cores": ["amarelo"], "bico": {"espessura": "fino"}}, "perfil": {}}
    correcoes = {
        "atributos.cores": {"valor": ["azul"]},
        "atributos.bico": {"valor": {"comprimento": "curto"}},
        "perfil.dieta": {"valor": None},
        "midia.fotos": {"valor": [foto]},
    }
    docs, provs = [dict(doc), dict(doc)], [{}, {}]
    a.aplicar(docs[0], provs[0], correcoes, voc, midia, bico)
    b.aplicar(docs[1], provs[1], correcoes, voc, midia, bico)
    assert docs[0] == docs[1]
    assert {k: v.to_mongo() for k, v in provs[0].items()} == {
        k: v.to_mongo() for k, v in provs[1].items()
    }
    assert vocabulario is not None


def test_fotos_candidatas_como_no_builder():
    from avesrag_builder.core.regras_midia import carregar_regras_midia as do_builder
    from avesrag_builder.fuse import regras as r

    from avesrag_assistant.comum.fotos import candidatas_das_fontes
    from avesrag_assistant.comum.regras_midia import carregar_regras_midia
    from avesrag_assistant.settings import get_settings

    caminho = get_settings().compartilhado_dir / "regras_midia.yaml"
    inat = {
        "fotos_brasil": [
            {"id": 1, "licenca": "cc-by", "autor": "Ana", "url": "https://s3/photos/1/medium.jpg"},
            {"id": 2, "licenca": "cc-by-nc", "autor": "Bia", "url": "https://s3/photos/2/m.jpg"},
            {"id": 3, "licenca": "cc0", "login": "caio", "url": "http://s3/photos/3/m.jpg"},
        ],
        "fotos_mundo": [
            {
                "id": 4,
                "licenca": "cc-by-sa",
                "autor": "Duda",
                "url": "https://s3/photos/4/large.jpg",
            }
        ],
    }
    commons = {
        "licenca": "CC BY-SA 4.0",
        "artista": "Edu",
        "url": "https://upload.wikimedia.org/a.jpg",
        "pagina": "https://commons.wikimedia.org/wiki/File:a.jpg",
        "categorias": [],
    }
    dados = r.DadosEspecie(
        species_id="sp_x", nome_cientifico="X", inaturalist=inat, commons=commons
    )
    esperado = r.fotos_candidatas(dados, do_builder(caminho))
    assert candidatas_das_fontes(inat, commons, carregar_regras_midia(caminho)) == esperado
    assert esperado  # o exemplo precisa ter fotos válidas para valer como teste
