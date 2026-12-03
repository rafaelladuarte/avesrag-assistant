import pytest

from avesrag_assistant.comum.colecoes import SPECIES, SPECIES_REGISTRY, SPECIES_RETRIEVAL_DOCS
from avesrag_assistant.settings import get_settings


@pytest.fixture(autouse=True)
def _settings_limpos():
    """Garante que cada teste leia os settings do zero."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def vocab_regras():
    """Vocabulário e regras de bico reais, lidos do `config/` do builder (sem rede nem Mongo)."""
    from avesrag_assistant import vocabulario

    return vocabulario.carregar()


@pytest.fixture
def obs(vocab_regras):
    """Monta AtributosObservados validados: `obs(cores=["amarelo"])`."""
    from avesrag_assistant.busca.modelos import validar_atributos

    def _obs(**dados):
        return validar_atributos(dados, *vocab_regras)

    return _obs


class ColecaoFalsa:
    def __init__(self, docs, responder=None):
        """`responder(pipeline) -> docs`: resposta por pipeline; sem ele, sempre `docs`."""
        self.docs = docs
        self.responder = responder
        self.pipelines = []

    def aggregate(self, pipeline):
        self.pipelines.append(pipeline)
        return iter(self.responder(pipeline) if self.responder else self.docs)

    def find(self, filtro, projecao=None):
        if "species_id" not in filtro:  # o catálogo: todas as fichas
            return iter(self.docs)
        ids = set(filtro["species_id"]["$in"])
        return iter(d for d in self.docs if d["species_id"] in ids)

    def find_one(self, filtro, projecao=None):
        return next(iter(d for d in self.docs if d["species_id"] == filtro["species_id"]), None)

    def replace_one(self, filtro, doc):
        """A curadoria regrava a ficha inteira (no lugar, para quem guardou a referência)."""
        novo = dict(doc)  # o `doc` pode ser o próprio dict guardado aqui
        atual = self.find_one(filtro)
        atual.clear()
        atual.update(novo)

    def update_many(self, filtro, update):
        for d in self.docs:
            if d["species_id"] == filtro["species_id"]:
                d.update(update.get("$set", {}))

    def distinct(self, campo, filtro):
        if not filtro:  # todos os documentos
            return sorted({d[campo] for d in self.docs})
        ids = set(filtro["species_id"]["$in"])
        return sorted({d[campo] for d in self.docs if d["species_id"] in ids})


class BancoFalso:
    def __init__(self, docs, fichas, registry=None):
        """`registry`: species_id do registry; por padrão, os das fichas e dos documentos."""
        if registry is None:
            registry = {d["species_id"] for d in [*docs, *fichas]}
        self.colecoes = {
            SPECIES_RETRIEVAL_DOCS: ColecaoFalsa(docs),
            SPECIES: ColecaoFalsa(fichas),
            SPECIES_REGISTRY: ColecaoFalsa([{"species_id": s} for s in sorted(registry)]),
        }

    def __getitem__(self, nome):
        return self.colecoes[nome]


# Base de busca e fichas de mentira para o BancoFalso.
DOCS = [
    {"species_id": "sp_verde", "dominio": "aparencia", "nota": 0.80},
    {"species_id": "sp_amarela", "dominio": "aparencia", "nota": 0.72},
    {"species_id": "sp_amarela", "dominio": "voz_habitos", "nota": 0.78},
    {"species_id": "sp_sem_ficha", "dominio": "aparencia", "nota": 0.79},
    {"species_id": "sp_cinza", "dominio": "comportamento_ambiente", "nota": 0.70},
]
FICHAS = [
    {
        "species_id": "sp_verde",
        "nome_cientifico": "Ave verde",
        "nomes": {"pt": ["ave-verde"]},
        "atributos": {"cores": ["verde"]},
    },
    {
        "species_id": "sp_amarela",
        "nome_cientifico": "Ave amarela",
        "nomes": {"pt": ["ave-amarela", "outra"]},
        "atributos": {"cores": ["amarelo"], "marcas": ["sobrancelha"]},
    },
    {"species_id": "sp_cinza", "nome_cientifico": "Ave cinza"},
]
