"""As rotas do retrato da ave (plano_retrato.md §3.4), com o convite, os limites e os guardrails
da API de hoje.

- `GET /api/retrato/config`: o que a tela oferece, com os rótulos em português.
- `POST /api/retratos`: abre um retrato (conta no limite diário do convite).
- `POST /api/retratos/{id}/candidatas`: o retrato inteiro de agora → as candidatas e a próxima
  parte. Só valores do vocabulário; o único texto é a caixa opcional, que passa pela mesma
  entrada da conversa (limpeza, padrões de injeção, teto diário e moderação, que falha fechada)
  e só então vai ao `c04`. Sem a caixa, nenhuma chamada ao LLM.
- `POST /api/retratos/{id}/confirmar` e `/voto`: o "É esta" e o voto, como no chat.

`rotas_retrato` recebe as dependências do `criar_app` (o convite, o teto diário, a trava por
sessão), para as regras de acesso serem as mesmas da conversa.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable, Mapping
from concurrent.futures import Executor
from concurrent.futures import TimeoutError as TempoEsgotado
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from avesrag_assistant.api import lugar as lugares
from avesrag_assistant.api.guardrails import (
    EntradaRecusada,
    ModeracaoIndisponivel,
    Moderador,
    conferir_injecao,
    conferir_retrato,
    limpar_entrada,
)
from avesrag_assistant.api.limites import Limitador
from avesrag_assistant.api.uso_diario import UsoDiario
from avesrag_assistant.conversa.orquestrador import Sugestor
from avesrag_assistant.llm.cache import ErroLLM
from avesrag_assistant.regiao.municipios import Municipios
from avesrag_assistant.retrato.modelos import Retrato, RetratoRecusado, mudou, validar_retrato
from avesrag_assistant.retrato.servico import ServicoRetrato
from avesrag_assistant.retrato.sessao import RepositorioRetratos, SessaoRetrato, Toque
from avesrag_assistant.uso import Contador

log = logging.getLogger(__name__)


class CorpoCandidatas(BaseModel):
    retrato: Any = None


class CorpoConfirmar(BaseModel):
    species_id: Any = None


class CorpoVotoRetrato(BaseModel):
    voto: Any = None


def rotas_retrato(
    *,
    servico: ServicoRetrato,
    repositorio: RepositorioRetratos,
    erro: type[Exception],  # a ErroApi do app: erro(status, texto)
    convite_atual: Callable[..., str],
    convite_da_busca: Callable[..., str],  # o convite, com a janela por IP do retrato
    teto_diario: Callable[[], None],
    trava_da: Callable[[str], Any],
    limitador: Limitador,
    textos_api: Any,
    limite_mensagens_dia: int,
    padroes_injecao: list,
    executor: Executor,
    tempo_limite: float,
    contador: Contador,
    moderador: Moderador | None = None,
    sugestor: Sugestor | None = None,
    indice: Mapping[str, str] | None = None,
    uso_diario: UsoDiario | None = None,
    municipios: Municipios | None = None,
) -> APIRouter:
    rotas = APIRouter()
    cfg = servico.config
    t = cfg.textos
    voc = servico.vocabulario
    partes = set(voc.partes())
    cores = set(voc.valores(voc.arquivo.cores_por_parte.cor))
    silhuetas = set(servico.silhueta.valores())
    opcoes = servico.opcoes()

    def _sessao(sessao: str, convite: str) -> SessaoRetrato:
        try:
            s = repositorio.carregar(sessao)
        except (FileNotFoundError, ValueError):
            raise erro(404, t.nao_encontrado) from None
        if s.convite != convite:  # retrato de outra pessoa: igual a não existir
            raise erro(404, t.nao_encontrado)
        return s

    @rotas.get("/api/retrato/config")
    def config_do_retrato(_: str = Depends(convite_atual)) -> dict[str, Any]:
        return opcoes

    @rotas.post("/api/retratos", status_code=201)
    def abrir(convite: str = Depends(convite_atual)) -> dict[str, Any]:
        chave = f"retratos:{convite}"
        if not limitador.consumir_dia(chave, cfg.limites.retratos_por_convite_por_dia):
            raise erro(429, t.limite_retratos)
        s = SessaoRetrato(id=secrets.token_hex(12), convite=convite, versao=cfg.versao)
        repositorio.salvar(s)
        if uso_diario:
            uso_diario.registrar(sessoes=1)
        return {"id": s.id}

    def _texto(retrato: Retrato, s: SessaoRetrato, convite: str) -> tuple[str | None, bool]:
        """O texto da caixa, limpo e conferido; e se é novo (pede o c04)."""
        bruto = retrato.texto
        if bruto is None or not bruto.strip():
            return None, False
        try:
            texto = limpar_entrada(
                bruto, cfg.texto.caracteres, t.texto_recusado, t.texto_grande, None,
                t.texto_recusado,
            )  # fmt: skip
            conferir_injecao(texto, padroes_injecao, t.texto_recusado)
        except EntradaRecusada as r:
            if r.motivo == "injecao":  # só o convite e o padrão: o texto pode ter dado pessoal
                log.warning("injeção barrada no retrato (convite %s, padrão %s)", convite,
                            r.detalhe)  # fmt: skip
            raise erro(400, r.texto) from None
        if texto == s.texto:
            return texto, False
        if s.textos >= cfg.limites.textos_por_retrato:
            raise erro(429, t.limite_textos)
        teto_diario()
        if not limitador.consumir_dia(f"mensagens:{convite}", limite_mensagens_dia):
            raise erro(429, textos_api.limite_mensagens_dia)
        try:
            if moderador is not None and moderador.sinaliza(texto):
                raise erro(400, t.texto_recusado)
        except ModeracaoIndisponivel:  # falha fechada (P3d), como na conversa
            raise erro(503, textos_api.moderacao_indisponivel) from None
        return texto, True

    @rotas.post("/api/retratos/{sessao}/candidatas")
    def candidatas(
        sessao: str, corpo: CorpoCandidatas, convite: str = Depends(convite_da_busca)
    ) -> dict[str, Any]:
        s = _sessao(sessao, convite)
        if len(s.toques) >= cfg.limites.buscas_por_retrato:
            raise erro(429, t.limite_buscas)
        try:
            retrato, atributos = validar_retrato(corpo.retrato, voc, servico.regras_bico,
                                                 servico.silhueta)  # fmt: skip
        except RetratoRecusado as e:
            log.info("retrato recusado (convite %s): %s", convite, e)
            raise erro(422, t.invalido) from None
        texto, novo = _texto(retrato, s, convite)
        retrato.texto = texto

        def rodar() -> dict[str, Any]:
            with trava_da(f"retrato:{sessao}"):
                atual = _sessao(sessao, convite)  # relê: a trava garante a ordem
                antes = (contador.llm, contador.embeddings)
                sugeridas = list(atual.sugeridas) if texto else []
                if novo and sugestor is not None and indice is not None:
                    try:
                        sugeridas = sugestor.especies(texto, indice)
                    except ErroLLM:
                        log.warning("c04 falhou no retrato %s: segue sem sugestões", sessao)
                        sugeridas = []
                    atual.textos += 1
                resultado = servico.candidatas(retrato, atributos, sugeridas)
                anterior = (
                    Retrato.model_validate(atual.retrato) if atual.retrato is not None else None
                )
                mudancas = mudou(anterior, retrato)
                if novo:
                    mudancas.append("texto")
                if mudancas or not atual.toques:
                    atual.toques.append(
                        Toque(
                            mudou=mudancas,
                            sugerida_antes=atual.toques[-1].sugerida if atual.toques else None,
                            itens=len(retrato.itens()),
                            sugerida=resultado.sugerida,
                            top=resultado.top,
                        )
                    )
                atual.retrato = retrato.model_dump(exclude={"texto"})
                atual.texto = texto
                atual.sugeridas = sugeridas
                llm = max(contador.llm - antes[0], 0)
                emb = max(contador.embeddings - antes[1], 0)
                atual.chamadas_llm += llm
                atual.chamadas_embedding += emb
                repositorio.salvar(atual)
                if uso_diario and (llm or emb):
                    uso_diario.registrar(chamadas_llm=llm, chamadas_embedding=emb)
                resposta = {
                    "candidatas": resultado.candidatas,
                    "sugerida": resultado.sugerida,
                    "itens": len(retrato.itens()),
                    "visuais": retrato.visuais(),
                    "minimo_visuais": cfg.minimo_visuais,
                }
                return conferir_retrato(resposta, partes, cores, silhuetas)

        futuro = executor.submit(rodar)
        try:
            return futuro.result(timeout=tempo_limite)
        except TempoEsgotado:
            raise erro(504, textos_api.demorou) from None
        except erro:
            raise
        except Exception:
            log.exception("falha no retrato %s", sessao)
            raise erro(500, textos_api.erro) from None

    @rotas.post("/api/retratos/{sessao}/confirmar")
    def confirmar(
        sessao: str, corpo: CorpoConfirmar, convite: str = Depends(convite_atual)
    ) -> dict[str, Any]:
        with trava_da(f"retrato:{sessao}"):
            s = _sessao(sessao, convite)
            top = s.ultimo_top()
            if not isinstance(corpo.species_id, str) or corpo.species_id not in top:
                raise erro(400, t.fora_da_lista)
            s.confirmada = corpo.species_id
            s.posicao_confirmada = top.index(corpo.species_id) + 1
            s.itens_na_confirmacao = s.toques[-1].itens if s.toques else 0
            if s.retrato is not None:
                try:
                    s.bateram, s.conflitaram = servico.conferir(s.retrato, corpo.species_id)
                except Exception:  # a medida não pode impedir a confirmação
                    log.exception("falha ao conferir o retrato %s com a ficha", sessao)
            repositorio.salvar(s)
            return {"confirmada": s.confirmada, "posicao": s.posicao_confirmada}

    @rotas.post("/api/retratos/{sessao}/voto")
    def votar(
        sessao: str, corpo: CorpoVotoRetrato, convite: str = Depends(convite_atual)
    ) -> dict[str, Any]:
        if corpo.voto not in ("ajudou", "nao_ajudou"):
            raise erro(400, textos_api.erro)
        with trava_da(f"retrato:{sessao}"):
            s = _sessao(sessao, convite)
            if s.confirmada is None:
                raise erro(400, textos_api.erro)
            s.voto = corpo.voto
            repositorio.salvar(s)
            return {"voto": s.voto}

    if municipios is not None:  # A3.1: o lugar e o dia confirmados na página

        @rotas.post("/api/retratos/{sessao}/lugar")
        def guardar_lugar(
            sessao: str, corpo: lugares.CorpoLugar, convite: str = Depends(convite_atual)
        ) -> dict[str, Any]:
            try:
                lugar = lugares.confirmar(municipios, corpo)
            except lugares.LugarInvalido:
                raise erro(400, textos_api.lugar_invalido) from None
            with trava_da(f"retrato:{sessao}"):
                s = _sessao(sessao, convite)
                s.lugar = lugar
                repositorio.salvar(s)
                return {"lugar": lugares.para_tela(s.lugar)}

        @rotas.delete("/api/retratos/{sessao}/lugar")
        def tirar_lugar(sessao: str, convite: str = Depends(convite_atual)) -> dict[str, Any]:
            with trava_da(f"retrato:{sessao}"):
                s = _sessao(sessao, convite)
                s.lugar = None
                repositorio.salvar(s)
                return {"lugar": None}

    return rotas
