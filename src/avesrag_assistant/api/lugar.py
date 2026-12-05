"""Onde a pessoa viu a ave (A3.1, plano_ciclo4.md §3.1 e §3.2): a regra das rotas do lugar.

- `POST /api/lugar` acha o município pela posição (arredondada a 2 casas, ~1 km, na página e de
  novo aqui) ou pela cidade digitada. Não grava nada: a resposta só traz o município, as opções
  (homônimos) ou as sugestões, e a coordenada morre com a requisição. Nenhum log a inclui.
- `POST /api/sessoes/{id}/lugar` e `POST /api/retratos/{id}/lugar` guardam o que a pessoa
  confirmou: o geocódigo (conferido contra a tabela, que dá o nome e a UF), a origem e o dia
  (de hoje até 30 dias atrás, no fuso de Brasília). `DELETE` tira.

Nesta etapa o lugar não muda o ranking: o eBird entra depois, em modo sombra (L5).
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel

from avesrag_assistant.regiao.modelos import DIAS_PARA_TRAS, Lugar, hoje_no_brasil
from avesrag_assistant.regiao.municipios import Municipios

MAXIMO_CIDADE = 80


class CorpoBuscarLugar(BaseModel):
    lat: Any = None
    lon: Any = None
    cidade: Any = None
    uf: Any = None


class CorpoLugar(BaseModel):
    geocodigo: Any = None
    origem: Any = None
    data: Any = None


class LugarInvalido(ValueError):
    pass


def _numero(v: Any, minimo: float, maximo: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not minimo <= v <= maximo:
        raise LugarInvalido("coordenada inválida")
    return round(float(v), 2)  # a página já arredonda; aqui de novo, para não depender dela


def buscar(municipios: Municipios, corpo: CorpoBuscarLugar) -> dict[str, Any]:
    """{municipio} | {opcoes} | {sugestoes} | {fora_do_brasil: true}."""
    if corpo.lat is not None or corpo.lon is not None:
        lat, lon = _numero(corpo.lat, -90, 90), _numero(corpo.lon, -180, 180)
        m = municipios.por_ponto(lat, lon)
        return {"municipio": m.como_dict()} if m else {"fora_do_brasil": True}
    cidade, uf = corpo.cidade, corpo.uf
    if not isinstance(cidade, str) or not cidade.strip() or len(cidade) > MAXIMO_CIDADE:
        raise LugarInvalido("cidade inválida")
    if uf is not None and (not isinstance(uf, str) or len(uf) != 2):
        raise LugarInvalido("UF inválida")
    r = municipios.por_nome(cidade, uf.upper() if uf else None)
    if r.municipio:
        return {"municipio": r.municipio.como_dict()}
    if r.opcoes:
        return {"opcoes": [m.como_dict() for m in r.opcoes]}
    return {"sugestoes": [m.como_dict() for m in r.sugestoes]}


def confirmar(municipios: Municipios, corpo: CorpoLugar, hoje: dt.date | None = None) -> Lugar:
    m = municipios.por_geocodigo.get(corpo.geocodigo) if isinstance(corpo.geocodigo, str) else None
    if m is None:
        raise LugarInvalido("município desconhecido")
    if corpo.origem not in ("navegador", "digitado"):
        raise LugarInvalido("origem inválida")
    hoje = hoje or hoje_no_brasil()
    try:
        dia = dt.date.fromisoformat(corpo.data) if corpo.data is not None else hoje
    except (TypeError, ValueError):
        raise LugarInvalido("data inválida") from None
    if not hoje - dt.timedelta(days=DIAS_PARA_TRAS) <= dia <= hoje:
        raise LugarInvalido("data fora da janela")
    return Lugar(
        geocodigo=m.geocodigo, nome=m.nome, uf=m.uf, origem=corpo.origem, data=dia.isoformat()
    )


def para_tela(lugar: Lugar | None) -> dict[str, str] | None:
    if lugar is None:
        return None
    return {"nome": lugar.nome, "uf": lugar.uf, "data": lugar.data}
