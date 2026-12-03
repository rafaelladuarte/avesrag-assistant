"""O JSON Schema estrito da OpenAI a partir de um modelo Pydantic.

Réplica de `schema_estrito` de `extract/contratos.py` do builder (o assistant não depende dele
para rodar). O teste `tests/test_replica_builder.py` confere que as duas versões dão o mesmo
schema.
"""

from __future__ import annotations

import copy
from typing import Any

from pydantic import BaseModel

_CHAVES_FORA_DO_ESTRITO = {"default", "minLength", "maxLength", "minItems", "maxItems", "title"}


def _estrito(no: Any) -> Any:
    if isinstance(no, list):
        return [_estrito(x) for x in no]
    if not isinstance(no, dict):
        return no
    novo = {k: _estrito(v) for k, v in no.items() if k not in _CHAVES_FORA_DO_ESTRITO}
    if "properties" in no:
        # O modo estrito exige todos os campos em `required` e nada além deles.
        novo["properties"] = {k: _estrito(v) for k, v in no["properties"].items()}
        novo["required"] = list(no["properties"])
        novo["additionalProperties"] = False
    return novo


def schema_estrito(modelo: type[BaseModel]) -> dict[str, Any]:
    """`{"name", "strict", "schema"}` no formato `json_schema` da OpenAI."""
    schema = copy.deepcopy(modelo.model_json_schema())
    return {"name": modelo.__name__, "strict": True, "schema": _estrito(schema)}
