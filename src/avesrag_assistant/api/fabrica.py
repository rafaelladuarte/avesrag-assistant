"""Monta o app da API a partir do ambiente (`servir`, local ou no container).

O que muda com `settings.armazenamento`:
- `arquivo` (padrão): limites em memória, uso em `reports/uso.tsv`, caches em `reports/`;
- `mongo`: limites, uso e caches no MongoDB, que valem para vários processos.

Os convites vêm de `CONVITES_JSON` (variável de ambiente, só leitura) ou do arquivo.
A curadoria das fichas só entra se `settings.curadoria_habilitada`.
"""

from __future__ import annotations

import json
from typing import Literal

from fastapi import FastAPI

from avesrag_assistant import vocabulario
from avesrag_assistant.api.app import criar_app
from avesrag_assistant.api.config import carregar_api, carregar_familias
from avesrag_assistant.api.confusoes import carregar_confusoes
from avesrag_assistant.api.convites import Convites
from avesrag_assistant.api.guardrails import (
    ModeradorOpenAI,
    RegrasTextoLivre,
    conferidor_da_pergunta,
    nomes_das_aves,
    trechos_do_texto,
)
from avesrag_assistant.api.limites import Limitador
from avesrag_assistant.api.limites_mongo import LimitadorMongo, UsoDiarioMongo
from avesrag_assistant.api.metricas import GravadorMongo
from avesrag_assistant.api.ocorrencia import carregar_legenda
from avesrag_assistant.api.pausa import PausaArquivo, PausaComCache, PausaMongo
from avesrag_assistant.api.sessoes import RepositorioArquivo, RepositorioMongo
from avesrag_assistant.api.uso_diario import UsoDiario
from avesrag_assistant.retrato.sessao import RetratosArquivo, RetratosMongo
from avesrag_assistant.servicos import construir_servicos
from avesrag_assistant.settings import Settings, get_settings


class SemConvites(RuntimeError):
    """Nenhum convite configurado: o beta não teria como autorizar ninguém."""


def convites_do_ambiente(settings: Settings) -> Convites:
    if settings.CONVITES_JSON is not None:
        convites = Convites(
            settings.CONVITES_PATH, json.loads(settings.CONVITES_JSON.get_secret_value())
        )
    else:
        convites = Convites(settings.CONVITES_PATH)
    if not convites.listar():
        raise SemConvites("Não há convites. Crie um: avesrag-assistant convite criar <nome>")
    return convites


def _conferir_saida_do_redator(servicos, config) -> None:
    """Liga a conferência do texto livre (P3c) ao redator da pergunta, se ele a aceita."""
    redator = servicos.redator
    if not hasattr(redator, "conferidor") or not hasattr(redator, "system"):
        return
    saida = config.guardrails.saida
    redator.conferidor = conferidor_da_pergunta(
        RegrasTextoLivre(
            maximo_caracteres=saida.maximo_caracteres,
            terminar_com=saida.terminar_com,
            marcas_proibidas=tuple(saida.marcas_proibidas),
            nomes=nomes_das_aves(servicos.db),
            trechos=trechos_do_texto(redator.system, saida.palavras_do_prompt),
            palavras_do_prompt=saida.palavras_do_prompt,
            tema=saida.tema,
        )
    )


def criar_chat_especie(settings: Settings, config, db, voc, regras, armazem=None):
    """O respondedor do chat da espécie (A5.7), ou None se a seção está desligada."""
    cfg = config.chat_especie
    if cfg is None or not cfg.ligado:
        return None
    from avesrag_assistant.chat.contexto import carregar_contexto
    from avesrag_assistant.chat.respondedor import ParametrosChat, TextosChat, criar_respondedor

    def carregar(species_id: str):
        return carregar_contexto(
            db, species_id, cfg.secoes_pt_ignoradas, cfg.contexto_caracteres, cfg.notas_wikiaves
        )

    t = cfg.textos
    parametros = ParametrosChat(
        textos=TextosChat(t.sensivel, t.fora_do_tema, t.sem_fontes, t.falhou, t.sem_resposta),
        maximo_resposta=cfg.maximo_resposta,
        palavras_copia=cfg.palavras_copia_wikiaves,
        palavras_copia_corrida=cfg.palavras_copia_wikiaves_corrida,
        palavras_do_prompt=cfg.palavras_do_prompt,
    )
    extra = (armazem,) if armazem is not None else ()
    return criar_respondedor(settings, voc, regras, carregar, parametros, *extra)


def criar_retrato(settings: Settings, servicos, voc, regras):
    """O serviço do retrato da ave (plano_retrato.md §3.4), ou None sem `config/retrato.yaml`."""
    caminho = settings.CONFIG_DIR / "retrato.yaml"
    if not caminho.exists():
        return None
    from avesrag_assistant.busca.pontuacao import carregar_ranking
    from avesrag_assistant.retrato.config import carregar_retrato
    from avesrag_assistant.retrato.servico import ServicoRetrato

    silhueta = vocabulario.carregar_silhueta()
    cfg = carregar_retrato(caminho, voc, regras, silhueta)
    return ServicoRetrato(
        db=servicos.db,
        config=cfg,
        ranking=carregar_ranking(settings.CONFIG_DIR / cfg.ranking),
        vocabulario=voc,
        regras_bico=regras,
        silhueta=silhueta,
        vetor=servicos.vetor,
    )


def criar_municipios(settings: Settings):
    """A tabela do IBGE para o lugar (A3.1), ou None sem `config/regiao/municipios.json.gz`."""
    caminho = settings.CONFIG_DIR / "regiao" / "municipios.json.gz"
    if not caminho.exists():
        return None
    from avesrag_assistant.regiao.municipios import carregar_municipios

    return carregar_municipios(caminho)


def criar_app_do_ambiente(
    settings: Settings | None = None,
    sessoes_em: Literal["mongo", "arquivo"] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    voc, regras = vocabulario.carregar()
    config = carregar_api(settings.CONFIG_DIR / "api.yaml")
    familias = carregar_familias(settings.CONFIG_DIR / "familias.yaml")
    ordens = carregar_familias(settings.CONFIG_DIR / "familias.yaml", "ordens")
    confusoes = carregar_confusoes(settings.CONFIG_DIR / "confusoes_geradas.yaml")
    legenda_ocorrencia = carregar_legenda(settings.compartilhado_dir / "ocorrencia.yaml")
    servicos = construir_servicos(settings, voc, regras)
    _conferir_saida_do_redator(servicos, config)
    compartilhado = settings.armazenamento == "mongo"
    sessoes_em = sessoes_em or ("mongo" if compartilhado else "arquivo")
    if sessoes_em == "mongo":
        repositorio = RepositorioMongo(servicos.db, config.sessoes.ttl_dias)
        repositorio.garantir_indices()
        retratos = RetratosMongo(servicos.db, config.sessoes.ttl_dias)  # o mesmo índice TTL
    else:
        repositorio = RepositorioArquivo(settings.REPORTS_DIR / "sessoes")
        retratos = RetratosArquivo(settings.REPORTS_DIR / "sessoes" / "retratos")
    if compartilhado:
        limitador = LimitadorMongo(servicos.db, config.limites.requisicoes_por_ip_por_minuto)
        limitador.garantir_indices()
        uso_diario = UsoDiarioMongo(servicos.db)
    else:
        limitador = Limitador(config.limites.requisicoes_por_ip_por_minuto)
        uso_diario = UsoDiario(settings.REPORTS_DIR / "uso.tsv")
    pausa = PausaComCache(
        PausaMongo(servicos.db)
        if compartilhado
        else PausaArquivo(settings.REPORTS_DIR / "pausa.json"),
        config.pausa.cache_segundos,
    )
    curadoria = None
    if settings.curadoria_habilitada:
        from avesrag_assistant.api.curadoria import Curadoria

        curadoria = Curadoria(servicos.db, voc, regras, config_dir=settings.compartilhado_dir)
        curadoria.preparar()
    metricas = GravadorMongo(servicos.db)  # DE3: a base já está no MongoDB, local ou no Atlas
    metricas.garantir_indices()
    settings.require("OPENAI_API_KEY")
    return criar_app(
        servicos,
        config,
        repositorio,
        convites_do_ambiente(settings),
        limitador,
        ModeradorOpenAI(settings.OPENAI_API_KEY.get_secret_value()),
        uso_diario=uso_diario,
        familias=familias,
        ordens=ordens,
        curadoria=curadoria,
        pausa=pausa,
        metricas=metricas,
        confusoes=confusoes,
        legenda_ocorrencia=legenda_ocorrencia,
        chat_especie=criar_chat_especie(settings, config, servicos.db, voc, regras),
        retrato=criar_retrato(settings, servicos, voc, regras),
        retratos=retratos,
        proxies_confiaveis=settings.PROXIES_CONFIAVEIS.split(","),
        municipios=criar_municipios(settings),
    )
