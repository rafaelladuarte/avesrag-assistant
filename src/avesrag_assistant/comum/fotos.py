"""As fotos que a curadoria pode escolher para uma espécie (iNaturalist e Wikimedia Commons).

Réplica de `fotos_candidatas` (`fuse/regras.py`), da leitura das fontes de foto
(`fuse/species.py`) e de `nomes_por_especie` (`ingest/escopo.py`) do builder, sem o resto do
`fuse` (o assistant não depende dele para rodar). Só lê o banco. O teste
`tests/test_replica_builder.py` confere, contra o builder, as fotos de fontes de exemplo.
"""

from __future__ import annotations

from typing import Any

from pymongo.database import Database

from avesrag_assistant.comum.colecoes import (
    RAW_COMMONS,
    RAW_EBIRD,
    RAW_INATURALIST,
    SPECIES_REGISTRY,
)
from avesrag_assistant.comum.regras_midia import RegrasMidia

INAT_FOTO = "https://www.inaturalist.org/photos/{id}"


def _texto(valor: Any) -> str | None:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _https(url: Any) -> str | None:
    texto = _texto(url)
    return texto if texto and texto.startswith("https://") else None


def _uma_foto_inaturalist(f: dict[str, Any], regras: RegrasMidia) -> dict[str, Any] | None:
    """A foto, se tiver licença aceita, autor e URL https."""
    licenca = regras.licenca_inaturalist(f.get("licenca"))
    autor = _texto(f.get("autor")) or _texto(f.get("login"))
    url = _https(f.get("url"))
    if licenca is None or not regras.autor_valido(autor) or url is None:
        return None
    valor = {
        "url": regras.url_inaturalist(url),
        "autor": autor,
        "licenca": licenca.nome,
        "licenca_url": licenca.url,
        "fonte": "inaturalist",
        "link": INAT_FOTO.format(id=f["id"]),
        "credito": regras.credito(autor, licenca.nome, "inaturalist"),
    }
    if local := _texto(f.get("local")):
        valor["local"] = local
    return valor


def _foto_commons(c: dict[str, Any], regras: RegrasMidia) -> dict[str, Any] | None:
    """A P18, se for foto, com licença aceita, autor legível e URLs https."""
    licenca = regras.licenca_commons(c.get("licenca"))
    autor = regras.texto_autor_commons(c.get("artista"))
    url, pagina = _https(c.get("url")), _https(c.get("pagina"))
    if licenca is None or url is None or pagina is None or not regras.autor_valido(autor):
        return None
    if regras.nao_e_foto_commons(c.get("categorias") or [], c.get("artista")):
        return None
    return {
        "url": url,
        "autor": autor,
        "licenca": licenca.nome,
        # Licença portada para um país: vale a URL que o Commons informa.
        "licenca_url": _https(c.get("licenca_url")) or licenca.url,
        "fonte": "commons",
        "link": pagina,
        "credito": regras.credito(autor, licenca.nome, "commons"),
    }


def candidatas_das_fontes(
    inaturalist: dict[str, Any] | None, commons: dict[str, Any] | None, regras: RegrasMidia
) -> list[tuple[str, dict[str, Any]]]:
    """Todas as fotos válidas: (origem, foto), na ordem das regras. Origem: `brasil`, `mundo`
    (iNaturalist) ou `p18` (Commons). Sem repetir o link."""
    vistos: set[str] = set()
    saida: list[tuple[str, dict[str, Any]]] = []
    for fonte, metodo in regras.ordem:
        if fonte == "inaturalist" and inaturalist:
            lista = "fotos_brasil" if metodo == "brasil" else "fotos_mundo"
            achadas = [_uma_foto_inaturalist(f, regras) for f in inaturalist.get(lista) or []]
        elif fonte == "commons" and commons:
            achadas = [_foto_commons(commons, regras)]
        else:
            continue
        for foto in achadas:
            if foto and foto["link"] not in vistos:
                vistos.add(foto["link"])
                saida.append((metodo, foto))
    return saida


def _nomes(db: Database, registro: dict[str, Any]) -> tuple[str, ...]:
    """Os nomes que a ingestão usou nas fontes de foto: o do eBird, depois o do WikiAves."""
    codigo = (registro.get("chaves") or {}).get("ebird")
    nome_ebird = None
    if codigo:
        taxon = db[RAW_EBIRD].find_one({"_id": f"taxon:{codigo}"}, {"dados.sciName": 1})
        nome_ebird = ((taxon or {}).get("dados") or {}).get("sciName")
    candidatos = [nome_ebird, registro.get("nome_cientifico")]
    return tuple(dict.fromkeys(n.strip() for n in candidatos if n and n.strip()))


def _primeiro(db: Database, collection: str, nomes: tuple[str, ...]) -> dict[str, Any] | None:
    """Os `dados` do primeiro documento (menor `_id`) com o primeiro nome que casar."""
    por_nome: dict[str, dict[str, Any]] = {}
    for doc in db[collection].find({"dados.nomes": {"$in": list(nomes)}}).sort("_id", 1):
        for nome in doc["dados"].get("nomes", []):
            por_nome.setdefault(nome, doc["dados"])
    return next((por_nome[n] for n in nomes if n in por_nome), None)


def fotos_candidatas(
    db: Database, species_id: str, regras: RegrasMidia
) -> list[tuple[str, dict[str, Any]]]:
    """As fotos válidas das fontes da espécie; vazio se ela não está no registry."""
    registro = db[SPECIES_REGISTRY].find_one(
        {"species_id": species_id}, {"nome_cientifico": 1, "chaves.ebird": 1}
    )
    if registro is None:
        return []
    nomes = _nomes(db, registro)
    return candidatas_das_fontes(
        _primeiro(db, RAW_INATURALIST, nomes), _primeiro(db, RAW_COMMONS, nomes), regras
    )
