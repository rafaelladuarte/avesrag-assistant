"""Os modelos da ficha que o assistant lê e corrige: os atributos e a foto.

Réplica de parte de `core/models.py` do builder (o assistant não depende dele para rodar): só os
tipos e modelos que a busca, a conversa, o retrato e a curadoria usam. O teste
`tests/test_replica_builder.py` confere, com o builder ao lado, que o JSON Schema de cada modelo
daqui é o mesmo do de lá.
"""

from __future__ import annotations

from typing import Annotated, Any, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

# Os três do b03 e a descrição da ilustração (b04, B22), que entra inativa até ser medida.
Dominio = Literal["aparencia", "comportamento_ambiente", "voz_habitos", "descricao_imagem"]

SpeciesId = Annotated[str, StringConstraints(pattern=r"^sp_[a-z0-9]+(_[a-z0-9]+)*$")]
TextoNaoVazio = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
UrlHttps = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^https://\S+$")]
FonteFoto = Literal["inaturalist", "commons", "manual"]  # manual: foto indicada na curadoria


class MongoModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    # Species omite campos sem valor; as demais collections guardam null explícito.
    EXCLUDE_NONE: ClassVar[bool] = False

    def to_mongo(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, exclude_none=self.EXCLUDE_NONE)

    @classmethod
    def from_mongo(cls, doc: dict[str, Any]) -> Self:
        """Valida um doc lido do Mongo; descarta o `_id` (ObjectId) se o modelo não o declara."""
        if "_id" in doc and not any(f.alias == "_id" for f in cls.model_fields.values()):
            doc = {k: v for k, v in doc.items() if k != "_id"}
        return cls.model_validate(doc)


class CorPorParte(MongoModel):
    parte: TextoNaoVazio
    cor: TextoNaoVazio


class Bico(MongoModel):
    """Forma do bico medida (AVONET): valores de `dimensoes` do `regras_bico.yaml`."""

    comprimento: str | None = None
    espessura: str | None = None


class Forma(MongoModel):
    """Proporções medidas (AVONET): valores de `medidas` do `regras_silhueta.yaml`."""

    cauda: list[str] | None = None


class Plumagem(MongoModel):
    """A plumagem da fêmea quando o texto diz que ela difere do macho (B19, plano_ciclo3b.md §3.1).

    Os campos de cor de `Atributos` são a plumagem de referência: o macho adulto, ou a única
    quando os sexos são iguais. Toda cor de `cores_por_parte` também está em `cores`."""

    cores: list[str] | None = None
    cores_por_parte: list[CorPorParte] | None = None
    marcas: list[str] | None = None


# Os atributos que mudam entre as plumagens (os de `Plumagem`).
ATRIBUTOS_DE_PLUMAGEM = ("cores", "cores_por_parte", "marcas")


class Atributos(MongoModel):
    tamanho: list[str] | None = None
    comprimento_cm: float | None = Field(default=None, gt=0)
    cores: list[str] | None = None  # plumagem de referência (macho adulto ou única)
    cores_por_parte: list[CorPorParte] | None = None
    marcas: list[str] | None = None
    femea: Plumagem | None = None  # só quando o texto diz que a fêmea difere
    bico_tipo: str | None = None
    bico: Bico | None = None
    forma: Forma | None = None
    silhueta: list[str] | None = None  # valores de `regras_silhueta.yaml`, pela taxonomia
    cauda: list[str] | None = None
    ambiente: list[str] | None = None
    onde_estava: list[str] | None = None
    o_que_fazia: list[str] | None = None
    grupo: list[str] | None = None
    atividade: list[str] | None = None


class Foto(MongoModel):
    """Mídia principal: foto real com licença aberta (iNaturalist ou Wikimedia Commons).

    A lista de licenças aceitas fica em `config/regras_midia.yaml` e é aplicada no
    `fuse`; aqui o modelo garante que o crédito exigido pela licença está completo.
    """  # o texto igual ao do builder: ele entra no JSON Schema

    url: UrlHttps  # a imagem (miniatura ou tamanho médio)
    autor: TextoNaoVazio
    licenca: TextoNaoVazio  # nome curto, ex.: "CC BY 4.0"
    licenca_url: UrlHttps
    fonte: FonteFoto
    link: UrlHttps  # página da foto na origem
    credito: TextoNaoVazio  # pronto para exibir: "Foto: <autor> · <licença> · <fonte>"
    local: str | None = None  # onde a foto foi feita, quando a fonte informa

    @model_validator(mode="after")
    def _credito_completo(self) -> Foto:
        faltam = [c for c in (self.autor, self.licenca) if c not in self.credito]
        if faltam:
            raise ValueError(f"o crédito não cita {faltam}: {self.credito!r}")
        return self


class Prov(MongoModel):
    fonte: TextoNaoVazio
    metodo: str | None = None
    ref: str | None = None
