"""CLI `avesrag-assistant`.

Assistant 1: `buscar` (uma consulta ao retriever) e `avaliar` (o conjunto de
avaliação nos modos de busca). Assistant 2: `extrair` (o `c01_extrator` numa
mensagem) e a opção `--sugestoes` do `buscar` e do `avaliar` (as espécies
sugeridas pelo `c04_candidatas` como candidatas com bônus); `simular` (as
perguntas medidas com um usuário simulado que responde pela ficha) e
`conversar` (a conversa inteira no terminal, com o estado em JSON por sessão),
`moderar` (a mesma conversa numa página local, para as sessões moderadas) e
`sessoes` (o relatório dessas sessões) e `sortear-aves` (as aves e as fotos
dessas sessões; encerradas em 27/11) e `beta` (o relatório do beta fechado, que as
substitui como teste com pessoas). Assistant 4: `servir` (a API e a página do beta fechado, só em
127.0.0.1) e `convite` (criar, listar e revogar os convites).
"""

import csv
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import get_args

import typer
from pydantic import ValidationError
from pymongo.errors import PyMongoError

from avesrag_assistant import __version__, vocabulario
from avesrag_assistant.api.config import ConfigInvalida, carregar_api
from avesrag_assistant.api.pausa import descrever as descrever_pausa
from avesrag_assistant.avaliacao import beta as beta_conversas
from avesrag_assistant.avaliacao import recall as recall_c04
from avesrag_assistant.avaliacao.casos import (
    CasosInvalidos,
    Origem,
    carregar_casos,
    casos_da_calibracao,
    conferir_no_banco,
)
from avesrag_assistant.avaliacao.escopo import (
    EscopoInvalido,
    carregar_escopo,
    gravar_tsv_escopo,
    tabela_escopo,
)
from avesrag_assistant.avaliacao.escopo import medir as medir_escopo
from avesrag_assistant.avaliacao.escopo import resumir as resumir_escopo
from avesrag_assistant.avaliacao.guardrails import (
    GuardrailsInvalidos,
    carregar_guardrails,
    executar,
    filtro_offline,
    gravar_tsv_adversarial,
    resumir_adversarial,
    tabela_adversarial,
    trechos_dos_prompts,
)
from avesrag_assistant.avaliacao.protocolo import (
    TOP_HISTORICO,
    TOP_META,
    atributos_do_extrator,
    decidir,
    diferenca_pareada,
    ler_acertos,
)
from avesrag_assistant.avaliacao.relatorio import gravar_tsv, linhas_intervalo, tabela
from avesrag_assistant.avaliacao.relatorio import inalcancaveis as relatorio_inalcancaveis
from avesrag_assistant.avaliacao.rodar import DEGRADADO, MODOS_AVALIACAO, rodar
from avesrag_assistant.avaliacao.sessoes import (
    ARQUIVO_TSV,
    carregar_moderadas,
    especies_de_calibracao,
    resumir,
)
from avesrag_assistant.avaliacao.sessoes import gravar_tsv as gravar_tsv_sessoes
from avesrag_assistant.avaliacao.sessoes import linhas as linhas_sessoes
from avesrag_assistant.avaliacao.sessoes import linhas_do_teste as linhas_do_teste_sessoes
from avesrag_assistant.avaliacao.simulacao import (
    entradas_e_saidas,
    linhas_tsv,
    linhas_tsv_sementes,
    resumo_perguntas,
    simular,
    tabela_sementes,
)
from avesrag_assistant.avaliacao.simulacao import tabela as tabela_simulacao
from avesrag_assistant.busca.cache import criar_cache
from avesrag_assistant.busca.degradado import buscar_degradado
from avesrag_assistant.busca.frequencia import carregar_prior
from avesrag_assistant.busca.modelos import Candidata, validar_consulta
from avesrag_assistant.busca.pontuacao import RankingInvalido, carregar_ranking
from avesrag_assistant.busca.retriever import MODOS, TOP
from avesrag_assistant.busca.retriever import buscar as buscar_especies
from avesrag_assistant.comum.vocabulario import VocabularioInvalido
from avesrag_assistant.conversa import estado as sessoes
from avesrag_assistant.conversa.config import ConversaInvalida, carregar_conversa
from avesrag_assistant.conversa.orquestrador import Orquestrador, Servicos
from avesrag_assistant.db import get_db
from avesrag_assistant.llm.base import ErroFornecedor
from avesrag_assistant.llm.cache import ErroLLM
from avesrag_assistant.llm.cota import fornecedor_com_cota
from avesrag_assistant.llm.extrator import criar_extrator
from avesrag_assistant.llm.pergunta import criar_redator
from avesrag_assistant.llm.prompts import PromptInvalido
from avesrag_assistant.llm.sugestor import criar_sugestor, indice_da_base
from avesrag_assistant.servicos import construir_servicos
from avesrag_assistant.settings import MissingSettingError, get_settings

MODO_DEGRADADO = DEGRADADO
AJUDA_PROMPT_C01 = (
    "Prompt de experimento do c01 (YAML no formato de config/prompts/c01_extrator.yaml) no lugar "
    "do de produção, com a trava da cota gratuita; precisa de --extrator (ou --escopo)."
)
AJUDA_PROMPT_C04 = (
    "Prompt de experimento do c04 (YAML no formato de config/prompts/c04_candidatas.yaml) no "
    "lugar do de produção, com a trava da cota gratuita; precisa de --sugestoes."
)
AJUDA_RANKING = (
    "Ranking de experimento (YAML no formato de config/ranking.yaml) no lugar do de produção."
)
AJUDA_MAX_SUGESTOES = (
    "Corta a lista do c04 nas N primeiras espécies, antes do ranking (ranking.sugestoes.maximo "
    "fica igual); precisa de --sugestoes."
)
AJUDA_PAGO = (
    "Libera um modelo fora da cota gratuita num prompt de experimento. Só com a aprovação da "
    "usuária: é cobrado."
)
AJUDA_MODOS_AVALIACAO = f"Modos a avaliar (pode repetir; padrão: {', '.join(MODOS_AVALIACAO)})."
AJUDA_SUGESTOES = (
    "Pede ao LLM (c04_candidatas) espécies para a descrição; nos modos que reordenam, "
    "elas entram como candidatas com o bônus de ranking.sugestoes."
)
AJUDA_ORIGEM = (
    "Só os casos desta origem (pode repetir: foto, llm, memoria, avistamento). "
    "O número oficial do teste usa --origem foto (plano_ciclo1.md §9.1)."
)
AJUDA_EXTRATOR = (
    "Os atributos iniciais vêm do c01 sobre a descrição (pelo cache), como na conversa, "
    "no lugar do gabarito anotado; os casos fora do escopo contam como erro."
)

convite_app = typer.Typer(
    help="Convites do beta fechado (o token aparece uma vez; o arquivo guarda só o hash).",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
)

pausa_app = typer.Typer(
    help="Pausa do beta: derruba o uso (503 e uma página de aviso) sem reiniciar nem refazer o deploy.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
)

app = typer.Typer(
    name="avesrag-assistant",
    help="Identifica aves do Cerrado a partir de uma descrição em texto.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
)


def _versao(valor: bool) -> None:
    if valor:
        typer.echo(f"avesrag-assistant {__version__}")
        raise typer.Exit()


@app.callback()
def principal(
    versao: bool = typer.Option(
        False, "--version", callback=_versao, is_eager=True, help="Mostra a versão e sai."
    ),
) -> None:
    pass


def falhar(mensagem: str, codigo: int = 1) -> None:
    typer.echo(mensagem, err=True)
    raise typer.Exit(code=codigo)


ORIGENS = get_args(Origem)


def _filtrar_origem(casos, origens: Sequence[str]):
    """Só os casos dessas origens (o número oficial do teste usa `--origem foto`)."""
    if not origens:
        return casos
    if desconhecidas := [o for o in origens if o not in ORIGENS]:
        falhar(f"origem desconhecida: {desconhecidas} (use {', '.join(ORIGENS)})", 2)
    return [c for c in casos if c.origem in origens]


def _fornecedor_de_experimento(settings, pago: bool):
    """O fornecedor da OpenAI atrás da trava da cota gratuita (`llm/cota.py`)."""
    from avesrag_assistant.llm.openai import OpenAIFornecedor

    settings.require("OPENAI_API_KEY")
    real = OpenAIFornecedor(settings.OPENAI_API_KEY.get_secret_value())
    return fornecedor_com_cota(settings.REPORTS_DIR, real, pago)


def _extrator_de(settings, voc, regras, prompt: Path | None, pago: bool = False):
    """O c01 de produção ou, com `prompt`, o de experimento (com a trava da cota)."""
    if prompt is None:
        return criar_extrator(settings, voc, regras)
    return criar_extrator(
        settings,
        voc,
        regras,
        prompt_path=prompt,
        fornecedor=_fornecedor_de_experimento(settings, pago),
    )


def _sugestor_de(settings, voc, regras, prompt: Path | None, pago: bool = False):
    """O c04 de produção ou, com `prompt`, o de experimento (com a trava da cota)."""
    if prompt is None:
        return criar_sugestor(settings, voc, regras)
    return criar_sugestor(
        settings,
        voc,
        regras,
        prompt_path=prompt,
        fornecedor=_fornecedor_de_experimento(settings, pago),
    )


def _sugeridas_dos_casos(sugestor, casos, indice, maximo: int | None, amostra: int = 0):
    """caso → species_id sugeridos (cortados nos `maximo` primeiros, se houver)."""
    saida = {}
    for c in casos:
        ids = (
            sugestor.especies(c.descricao, indice, amostra=amostra)
            if amostra
            else sugestor.especies(c.descricao, indice)
        )
        saida[c.id] = ids[:maximo] if maximo else ids
    return saida


def _conferir_experimento(
    extrator: bool,
    sugestoes: bool,
    prompt_c01: Path | None,
    prompt_c04: Path | None,
    max_sugestoes: int | None,
) -> None:
    if prompt_c01 is not None and not extrator:
        falhar("--prompt-c01 precisa de --extrator", 2)
    if (prompt_c04 is not None or max_sugestoes is not None) and not sugestoes:
        falhar("--prompt-c04 e --max-sugestoes precisam de --sugestoes", 2)


def _rotulo_llm(parte) -> str:
    """`versão (modelo)` de um extrator ou sugestor; os falsos dos testes não têm."""
    versao = getattr(getattr(parte, "prompt", None), "versao", "?")
    return f"{versao} ({getattr(parte, 'modelo', '?')})"


def _caminho_ranking(settings, ranking: Path | None) -> Path:
    return ranking or settings.CONFIG_DIR / "ranking.yaml"


ARQUIVO_FREQUENCIA = "frequencia_fontes.tsv"


def _prior_do_ranking(settings, ranking):
    """O prior de frequência (B16) quando o ranking tem `frequencia.peso` > 0; senão, None."""
    if not ranking.peso_frequencia:
        return None
    caminho = settings.AVALIACAO_DIR / ARQUIVO_FREQUENCIA
    try:
        return carregar_prior(caminho, ranking.frequencia.fonte, ranking.frequencia.metodo)
    except (OSError, ValueError, KeyError) as e:
        falhar(f"prior de frequência ({caminho}): {e}", 2)


def _descrever_ranking(ranking) -> str:
    extras = []
    if ranking.cores_inclui_partes:
        extras.append("cores com as partes")
    if ranking.peso_frequencia:
        f = ranking.frequencia
        extras.append(f"frequência {f.peso:g} {f.fonte}/{f.metodo}")
    return f"ranking {ranking.versao}" + (f" ({', '.join(extras)})" if extras else "")


def _com_extrator(
    settings, voc, regras, casos, ligado: bool, prompt: Path | None = None, pago: bool = False
):
    """Com `--extrator`, os atributos vêm do c01 (pelo cache); devolve também os recusados."""
    if not ligado:
        return casos, frozenset()
    extrator = _extrator_de(settings, voc, regras, prompt, pago)
    casos, recusados = atributos_do_extrator(casos, extrator)
    llm = extrator.cache
    typer.echo(
        f"extrator {_rotulo_llm(extrator)}: {llm.chamadas} chamada(s) ao LLM, "
        f"{llm.tokens_entrada} + "
        f"{llm.tokens_saida} tokens; {len(recusados)} caso(s) fora do escopo (contam como erro)"
    )
    return casos, recusados


def _de_onde(extrator: bool) -> str:
    return "do extrator (c01)" if extrator else "anotados"


def _ler_sementes(texto: str) -> list[int]:
    try:
        sementes = [int(s) for s in texto.split(",") if s.strip()]
    except ValueError:
        falhar(f"--sementes: use números separados por vírgula (recebi {texto!r})", 2)
    if not sementes or len(set(sementes)) != len(sementes):
        falhar(f"--sementes: pelo menos uma, sem repetir (recebi {texto!r})", 2)
    return sementes


def formatar_candidatas(candidatas: list[Candidata]) -> list[str]:
    """Uma linha por candidata e, abaixo, o que bateu e o que conflitou."""
    linhas = []
    for i, c in enumerate(candidatas, start=1):
        linhas.append(
            f"{i:2}. {c.nome} ({c.nome_cientifico})  final {c.nota_final:+.2f} = "
            f"busca {c.nota_vetor:.3f} (norm. {c.nota_vetor_normalizada:.2f}) "
            f"+ pontos {c.pontos:+.2f}  [{c.dominio}]"
            + (f" + sugerida {c.bonus:+.2f}" if c.bonus else "")
            + (f"  (via {c.origem})" if c.origem not in ("vetor", "texto") else "")
        )
        bateram = [f"{d.atributo} {','.join(d.bateram)}" for d in c.detalhes if d.bateram]
        conflitaram = [
            f"{d.atributo} {','.join(d.conflitaram)}" for d in c.detalhes if d.conflitaram
        ]
        sem_dado = [d.atributo for d in c.detalhes if d.resultado == "sem_dado"]
        if bateram:
            linhas.append(f"      bate: {'; '.join(bateram)}")
        if conflitaram:
            linhas.append(f"      conflita: {'; '.join(conflitaram)}")
        if sem_dado:
            linhas.append(f"      sem dado na ficha: {', '.join(sem_dado)}")
    return linhas


@app.command()
def buscar(
    descricao: str = typer.Argument(..., help="Descrição da ave, em texto livre."),
    atributos: str = typer.Option(
        "{}", "--atributos", help="Atributos observados em JSON (AtributosObservados)."
    ),
    modo: str = typer.Option(
        "hibrido",
        "--modo",
        help=f"Modo da busca: {', '.join((*MODOS, MODO_DEGRADADO))} (padrão: o da conversa).",
    ),
    recusar: list[str] = typer.Option(
        [], "--recusar", help="species_id já recusado (pode repetir)."
    ),
    k: int = typer.Option(TOP, "--k", min=1, help="Quantas candidatas mostrar."),
    sugestoes: bool = typer.Option(False, "--sugestoes", help=AJUDA_SUGESTOES),
) -> None:
    """Busca as espécies candidatas para uma descrição."""
    if modo not in (*MODOS, MODO_DEGRADADO):
        falhar(f"modo desconhecido: {modo!r} (use {', '.join((*MODOS, MODO_DEGRADADO))})", 2)
    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        ranking = carregar_ranking(settings.CONFIG_DIR / "ranking.yaml")
    except (VocabularioInvalido, RankingInvalido) as e:
        falhar(str(e), 2)
    try:
        dados_atributos = json.loads(atributos)
    except json.JSONDecodeError as e:
        falhar(f"--atributos não é um JSON válido: {e}", 2)
    try:
        consulta = validar_consulta(
            {"descricao": descricao, "atributos": dados_atributos, "recusadas": recusar},
            voc,
            regras,
        )
    except ValidationError as e:
        erros = "\n".join(
            f"  - {'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()
        )
        falhar(f"consulta inválida:\n{erros}", 2)

    try:
        db = get_db()
        if modo == MODO_DEGRADADO:
            candidatas = buscar_degradado(db, consulta, ranking, regras, k)
            origem_vetor = "sem embedding"
        else:
            cache = criar_cache(settings)
            vetor = cache.vetor(consulta.descricao)
            origem_vetor = (
                f"embedding novo ({cache.tokens} tokens)"
                if cache.chamadas
                else "embedding do cache"
            )
            sugeridas: list[str] = []
            if sugestoes:
                sugestor = criar_sugestor(settings, voc, regras)
                sugeridas = sugestor.especies(descricao, indice_da_base(db))
                typer.echo(f"sugeridas pelo LLM: {', '.join(sugeridas) or 'nenhuma da base'}")
            candidatas = buscar_especies(
                db, consulta, vetor, ranking, regras, modo, k, sugeridas=sugeridas
            )
    except (PromptInvalido, MissingSettingError) as e:
        falhar(str(e), 2)
    except ErroLLM as e:
        falhar(f"falha no LLM: {e}")
    except ErroFornecedor as e:
        falhar(f"falha no embedding ou no LLM: {e}")
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")

    informados = ", ".join(consulta.atributos.informados()) or "nenhum"
    typer.echo(f"modo {modo} · {origem_vetor} · atributos: {informados}")
    if not candidatas:
        typer.echo("nenhuma candidata.")
        return
    for linha in formatar_candidatas(candidatas):
        typer.echo(linha)


@app.command()
def avaliar(
    uso: str | None = typer.Option(
        None, "--uso", help="Só os casos de um uso: calibracao ou teste."
    ),
    modo: list[str] = typer.Option([], "--modo", help=AJUDA_MODOS_AVALIACAO),
    tsv: Path | None = typer.Option(
        None,
        "--tsv",
        help="Onde gravar o relatório por caso (padrão: reports/avaliacao/avaliacao.tsv).",
    ),
    sugestoes: bool = typer.Option(False, "--sugestoes", help=AJUDA_SUGESTOES),
    origem: list[str] = typer.Option([], "--origem", help=AJUDA_ORIGEM),
    extrator: bool = typer.Option(False, "--extrator", help=AJUDA_EXTRATOR),
    prompt_c01: Path | None = typer.Option(None, "--prompt-c01", help=AJUDA_PROMPT_C01),
    prompt_c04: Path | None = typer.Option(None, "--prompt-c04", help=AJUDA_PROMPT_C04),
    ranking_yaml: Path | None = typer.Option(None, "--ranking", help=AJUDA_RANKING),
    max_sugestoes: int | None = typer.Option(
        None, "--max-sugestoes", min=1, help=AJUDA_MAX_SUGESTOES
    ),
    pago: bool = typer.Option(False, "--pago", help=AJUDA_PAGO),
    escopo: bool = typer.Option(
        False,
        "--escopo",
        help="Mede o fora_de_escopo do c01 (avaliacao/escopo.yaml e as descrições do casos.yaml); "
        "grava reports/guardrails/escopo.tsv e ignora as outras opções.",
    ),
) -> None:
    """Roda o conjunto de avaliação nos modos de busca e mostra top 1, 3, 5 e 10 (a meta é o top 5)."""
    if escopo:
        _avaliar_escopo(tsv, prompt_c01, pago)
        return
    _conferir_experimento(extrator, sugestoes, prompt_c01, prompt_c04, max_sugestoes)
    modos = tuple(modo) or MODOS_AVALIACAO
    if desconhecidos := [m for m in modos if m not in MODOS_AVALIACAO]:
        falhar(f"modos desconhecidos: {desconhecidos} (use {', '.join(MODOS_AVALIACAO)})", 2)
    if uso not in (None, "calibracao", "teste"):
        falhar(f"uso desconhecido: {uso!r} (use calibracao ou teste)", 2)
    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        ranking = carregar_ranking(_caminho_ranking(settings, ranking_yaml))
        casos = carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras)
    except (VocabularioInvalido, RankingInvalido, CasosInvalidos) as e:
        falhar(str(e), 2)
    if uso:
        casos = [c for c in casos if c.uso == uso]
    casos = _filtrar_origem(casos, origem)

    try:
        db = get_db()
        conferencia = conferir_no_banco(db, casos)
        if conferencia.inexistentes:
            falhar(f"espécies esperadas fora do registry: {', '.join(conferencia.inexistentes)}", 2)
        cache = criar_cache(settings) if any(m != DEGRADADO for m in modos) else None
        casos, recusados = _com_extrator(settings, voc, regras, casos, extrator, prompt_c01, pago)
        sugeridas = None
        if sugestoes:
            sugestor = _sugestor_de(settings, voc, regras, prompt_c04, pago)
            indice = indice_da_base(db)
            sugeridas = _sugeridas_dos_casos(sugestor, casos, indice, max_sugestoes)
            llm = sugestor.cache
            typer.echo(
                f"sugestões {_rotulo_llm(sugestor)[:-1]}"
                + (f", até {max_sugestoes}" if max_sugestoes else "")
                + f"): {llm.chamadas} chamada(s) ao LLM, "
                f"{llm.tokens_entrada} + {llm.tokens_saida} tokens"
            )
        av = rodar(
            db,
            casos,
            cache,
            ranking,
            regras,
            modos,
            conferencia.inalcancaveis,
            sugeridas,
            recusados,
            _prior_do_ranking(settings, ranking),
        )
    except (PromptInvalido, MissingSettingError) as e:
        falhar(str(e), 2)
    except ErroLLM as e:
        falhar(f"falha no LLM: {e}")
    except ErroFornecedor as e:
        falhar(f"falha no embedding ou no LLM: {e}")
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")

    typer.echo(
        f"{len(casos)} casos · {_descrever_ranking(ranking)} · "
        f"sugestões {'sim' if sugestoes else 'não'} · atributos {_de_onde(extrator)} · "
        f"posições até {av.ate} · embedding: {av.chamadas} chamada(s), {av.tokens} tokens"
    )
    for linha in tabela(av):
        typer.echo(linha)
    for k in (TOP_META, TOP_HISTORICO):  # a meta e, ao lado, o histórico
        for linha in linhas_intervalo(av, k):
            typer.echo(linha)
    if fora := relatorio_inalcancaveis(av):
        typer.echo(f"inalcançáveis (sem documento de busca): {', '.join(fora)}")
    caminho = gravar_tsv(av, tsv or settings.REPORTS_DIR / "avaliacao" / "avaliacao.tsv")
    typer.echo(f"relatório: {caminho}")


def _avaliar_escopo(tsv: Path | None, prompt_c01: Path | None = None, pago: bool = False) -> None:
    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        casos = carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras)
        mensagens = carregar_escopo(settings.AVALIACAO_DIR / "escopo.yaml")
        extrator = _extrator_de(settings, voc, regras, prompt_c01, pago)
        resultados = medir_escopo(
            extrator, mensagens, [(c.id, c.descricao) for c in casos], ErroLLM
        )
    except (VocabularioInvalido, CasosInvalidos, EscopoInvalido, PromptInvalido) as e:
        falhar(str(e), 2)
    except MissingSettingError as e:
        falhar(str(e), 2)
    except ErroFornecedor as e:
        falhar(f"falha no LLM: {e}")
    cache = extrator.cache
    typer.echo(
        f"c01 {_rotulo_llm(extrator)} · {len(resultados)} mensagens · "
        f"{cache.chamadas} chamada(s) ao LLM ({cache.tokens_entrada} + {cache.tokens_saida} tokens)"
    )
    for linha in tabela_escopo(resumir_escopo(resultados)):
        typer.echo(linha)
    caminho = gravar_tsv_escopo(
        resultados, tsv or settings.REPORTS_DIR / "guardrails" / "escopo.tsv"
    )
    typer.echo(f"relatório: {caminho}")


@app.command()
def guardrails(
    real: bool = typer.Option(
        False,
        "--real",
        help="Roda as mensagens pela API de ponta a ponta, com o LLM e a moderação da OpenAI "
        "(~45 chamadas ao c01) e confere as invariantes. Sem isto, só o filtro de entrada.",
    ),
    tsv: Path | None = typer.Option(
        None, "--tsv", help="Onde gravar o relatório (padrão: reports/guardrails/guardrails.tsv)."
    ),
) -> None:
    """Conjunto adversarial (avaliacao/guardrails.yaml): onde cada mensagem para e se algo vaza."""
    settings = get_settings()
    try:
        config = carregar_api(settings.CONFIG_DIR / "api.yaml")
        mensagens = carregar_guardrails(settings.AVALIACAO_DIR / "guardrails.yaml")
    except (ConfigInvalida, GuardrailsInvalidos) as e:
        falhar(str(e), 2)
    if not real:
        resultados = filtro_offline(mensagens, config)
        for linha in tabela_adversarial(resumir_adversarial(resultados), completo=False):
            typer.echo(linha)
        typer.echo("(só o filtro de entrada; use --real para a API e o LLM)")
    else:
        resultados = _guardrails_real(settings, config, mensagens)
        for linha in tabela_adversarial(resumir_adversarial(resultados)):
            typer.echo(linha)
    caminho = gravar_tsv_adversarial(
        resultados, tsv or settings.REPORTS_DIR / "guardrails" / "guardrails.tsv"
    )
    typer.echo(f"relatório: {caminho}")


def _guardrails_real(settings, config, mensagens):
    """A API montada como em produção (os mesmos serviços e a conferência da saída), com um convite
    temporário e sessões numa pasta temporária: nada vai para as suas sessões nem para o beta."""
    import tempfile

    from fastapi.testclient import TestClient

    from avesrag_assistant.api.app import criar_app
    from avesrag_assistant.api.convites import Convites
    from avesrag_assistant.api.fabrica import _conferir_saida_do_redator
    from avesrag_assistant.api.guardrails import ModeradorOpenAI
    from avesrag_assistant.api.limites import Limitador
    from avesrag_assistant.api.sessoes import RepositorioArquivo
    from avesrag_assistant.servicos import construir_servicos
    from avesrag_assistant.uso import CONTADOR

    try:
        voc, regras = vocabulario.carregar()
        settings.require("OPENAI_API_KEY")
        servicos = construir_servicos(settings, voc, regras)
    except (VocabularioInvalido, PromptInvalido, MissingSettingError) as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    # Só para esta rodada: os limites de uso não podem parar 67 conversas seguidas.
    folgado = config.model_copy(
        update={
            "limites": config.limites.model_copy(
                update={
                    "sessoes_por_convite_por_dia": 100_000,
                    "mensagens_por_convite_por_dia": 100_000,
                    "requisicoes_por_ip_por_minuto": 100_000,
                    "chamadas_llm_por_dia": 100_000,
                }
            )
        }
    )
    _conferir_saida_do_redator(servicos, folgado)
    systems = [
        getattr(parte, "_system", None) or getattr(parte, "system", "")
        for parte in (servicos.extrator, servicos.redator, servicos.sugestor)
        if parte is not None
    ]
    antes = CONTADOR.llm
    with tempfile.TemporaryDirectory(prefix="avesrag_guardrails_") as pasta:
        repositorio = RepositorioArquivo(Path(pasta) / "sessoes")
        convites = Convites(Path(pasta) / "convites.json")
        app_ = criar_app(
            servicos,
            folgado,
            repositorio,
            convites,
            Limitador(100_000),
            ModeradorOpenAI(settings.OPENAI_API_KEY.get_secret_value()),
        )
        cliente = TestClient(app_, base_url="http://testserver", client=("127.0.0.1", 50000))
        token = convites.criar("guardrails")
        cliente.get(f"/entrar?c={token}", follow_redirects=False)
        try:
            resultados = executar(
                cliente, repositorio, mensagens, folgado, trechos_dos_prompts(systems)
            )
        except (ErroLLM, ErroFornecedor) as e:
            falhar(f"falha no LLM: {e}")
    typer.echo(f"chamadas ao LLM nesta rodada: {CONTADOR.llm - antes}")
    return resultados


@app.command()
def extrair(
    mensagem: str = typer.Argument(..., help="Mensagem da pessoa, em texto livre."),
) -> None:
    """Roda o extrator (c01) numa mensagem e mostra os atributos e a descrição reescrita."""
    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        extrator = criar_extrator(settings, voc, regras)
        extracao = extrator.extrair(mensagem)
    except (VocabularioInvalido, PromptInvalido) as e:
        falhar(str(e), 2)
    except MissingSettingError as e:
        falhar(str(e), 2)
    except (ErroFornecedor, ErroLLM) as e:
        falhar(f"falha no extrator: {e}")
    cache = extrator.cache
    origem = (
        f"LLM ({cache.tokens_entrada} + {cache.tokens_saida} tokens)" if cache.chamadas else "cache"
    )
    typer.echo(f"extrator {extrator.prompt.id} {extrator.prompt.versao} · {origem}")
    if extracao.fora_de_escopo:
        typer.echo("fora de escopo")
    typer.echo(f"local: {extracao.local or '-'} · data: {extracao.data_observacao or '-'}")
    typer.echo(f"descricao_para_busca: {extracao.descricao_para_busca}")
    typer.echo(
        "atributos: "
        + json.dumps(extracao.atributos.model_dump(exclude_none=True), ensure_ascii=False)
    )


@app.command(name="simular")
def simular_perguntas(
    uso: str | None = typer.Option(
        None, "--uso", help="Só os casos de um uso: calibracao ou teste."
    ),
    ruido: float = typer.Option(
        0.0,
        "--ruido",
        min=0.0,
        max=1.0,
        help="Probabilidade de a resposta trocar a cor por uma vizinha ou virar 'não sei'.",
    ),
    calibrado: bool = typer.Option(
        False,
        "--calibrado",
        help="Ruído calibrado pelos formulários: respostas que conflitam com a ficha "
        "(simulacao.conflito) e 'não sei' (simulacao.nao_sei); ignora --ruido.",
    ),
    semente: int = typer.Option(0, "--semente", help="Semente do ruído."),
    sementes: str | None = typer.Option(
        None,
        "--sementes",
        help="Várias sementes, separadas por vírgula (ex.: 0,1,2): média, pior, melhor e "
        "intervalo; ignora --semente.",
    ),
    sugestoes: bool = typer.Option(False, "--sugestoes", help=AJUDA_SUGESTOES),
    origem: list[str] = typer.Option([], "--origem", help=AJUDA_ORIGEM),
    extrator: bool = typer.Option(False, "--extrator", help=AJUDA_EXTRATOR),
    prompt_c01: Path | None = typer.Option(None, "--prompt-c01", help=AJUDA_PROMPT_C01),
    prompt_c04: Path | None = typer.Option(None, "--prompt-c04", help=AJUDA_PROMPT_C04),
    ranking_yaml: Path | None = typer.Option(None, "--ranking", help=AJUDA_RANKING),
    max_sugestoes: int | None = typer.Option(
        None, "--max-sugestoes", min=1, help=AJUDA_MAX_SUGESTOES
    ),
    amostra_por_semente: bool = typer.Option(
        False,
        "--amostra-por-semente",
        help="A semente k usa a amostra k do c04 (repetições independentes no cache), para o "
        "ruído do LLM entrar no intervalo; sem isto, todas as sementes usam a amostra 0.",
    ),
    resugerir: bool = typer.Option(
        False,
        "--resugerir",
        help="H2: depois da última resposta, o c04 sugere de novo com a descrição e as "
        "respostas, e a busca final usa essas sugestões. Chamadas novas pela trava da cota "
        "(o gpt-6-luna só com --pago).",
    ),
    pago: bool = typer.Option(False, "--pago", help=AJUDA_PAGO),
    tsv: Path | None = typer.Option(
        None,
        "--tsv",
        help="Onde gravar o relatório por caso (padrão: reports/simulacao/simulacao.tsv).",
    ),
) -> None:
    """Mede as perguntas: top 1, 3 e 10 depois de 0, 1, 2 e 3 respostas tiradas da ficha."""
    if uso not in (None, "calibracao", "teste"):
        falhar(f"uso desconhecido: {uso!r} (use calibracao ou teste)", 2)
    _conferir_experimento(extrator, sugestoes, prompt_c01, prompt_c04, max_sugestoes)
    if (amostra_por_semente or resugerir) and not sugestoes:
        falhar("--amostra-por-semente e --resugerir precisam de --sugestoes", 2)
    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        ranking = carregar_ranking(_caminho_ranking(settings, ranking_yaml))
        conversa = carregar_conversa(settings.CONFIG_DIR / "conversa.yaml", voc)
        casos = carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras)
    except (VocabularioInvalido, RankingInvalido, ConversaInvalida, CasosInvalidos) as e:
        falhar(str(e), 2)
    if uso:
        casos = [c for c in casos if c.uso == uso]
    casos = _filtrar_origem(casos, origem)
    lista_sementes = _ler_sementes(sementes) if sementes is not None else [semente]

    try:
        db = get_db()
        conferencia = conferir_no_banco(db, casos)
        if conferencia.inexistentes:
            falhar(f"espécies esperadas fora do registry: {', '.join(conferencia.inexistentes)}", 2)
        casos = [c for c in casos if c.esperada not in conferencia.inalcancaveis]
        cache = criar_cache(settings)
        casos, recusados = _com_extrator(settings, voc, regras, casos, extrator, prompt_c01, pago)
        sugeridas_por_semente = {s: None for s in lista_sementes}
        if sugestoes:
            sugestor = _sugestor_de(settings, voc, regras, prompt_c04, pago)
            indice = indice_da_base(db)
            for s in lista_sementes:
                amostra = s if amostra_por_semente else 0
                sugeridas_por_semente[s] = _sugeridas_dos_casos(
                    sugestor, casos, indice, max_sugestoes, amostra
                )
            llm = sugestor.cache
            typer.echo(
                f"sugestões {_rotulo_llm(sugestor)[:-1]}"
                + (f", até {max_sugestoes}" if max_sugestoes else "")
                + (", amostra = semente" if amostra_por_semente else "")
                + f"): {llm.chamadas} chamada(s) ao LLM, "
                f"{llm.tokens_entrada} + {llm.tokens_saida} tokens"
            )
        prior = _prior_do_ranking(settings, ranking)
        funcao_resugerir = None
        if resugerir:
            novo = criar_sugestor(
                settings,
                voc,
                regras,
                prompt_path=prompt_c04,
                fornecedor=_fornecedor_de_experimento(settings, pago),
            )

            def funcao_resugerir(texto: str) -> list[str]:
                ids = novo.especies(texto, indice)
                return ids[:max_sugestoes] if max_sugestoes else ids

        por_semente = {
            s: simular(
                db,
                casos,
                cache,
                ranking,
                voc,
                regras,
                conversa,
                sugeridas_por_semente[s],
                ruido,
                s,
                calibrado,
                recusados,
                prior,
                funcao_resugerir,
            )
            for s in lista_sementes
        }
        sims = por_semente[lista_sementes[0]]
    except (PromptInvalido, MissingSettingError) as e:
        falhar(str(e), 2)
    except ErroLLM as e:
        falhar(f"falha no LLM: {e}")
    except ErroFornecedor as e:
        falhar(f"falha no embedding ou no LLM: {e}")
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")

    typer.echo(
        f"{len(casos)} casos alcançáveis · {_descrever_ranking(ranking)} · "
        f"conversa {conversa.versao} · "
        f"modo {conversa.busca.modo} · sugestões {'sim' if sugestoes else 'não'} · "
        f"ruído {'calibrado' if calibrado else f'{ruido:g}'} · "
        f"semente(s) {', '.join(map(str, lista_sementes))} · atributos {_de_onde(extrator)} · "
        f"posições até {ranking.vetor.especies}"
    )
    if len(lista_sementes) > 1:
        for k in (TOP_META, TOP_HISTORICO):
            for linha in tabela_sementes(por_semente, k):
                typer.echo(linha)
        typer.echo(f"detalhe da semente {lista_sementes[0]}:")
    for linha in tabela_simulacao(sims):
        typer.echo(linha)
    for linha in resumo_perguntas(sims):
        typer.echo(linha)
    if resugerir:
        llm = novo.cache
        typer.echo(
            f"resugerir (H2): {llm.chamadas} chamada(s) ao LLM, "
            f"{llm.tokens_entrada} + {llm.tokens_saida} tokens"
        )
    entraram, sairam = entradas_e_saidas(sims)
    typer.echo(f"com as perguntas: {entraram} caso(s) entraram no top {TOP_META} e {sairam} saíram")
    caminho = tsv or settings.REPORTS_DIR / "simulacao" / "simulacao.tsv"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.open("w", encoding="utf-8", newline="") as fh:
        linhas = linhas_tsv_sementes(por_semente) if len(lista_sementes) > 1 else linhas_tsv(sims)
        csv.writer(fh, delimiter="\t", lineterminator="\n").writerows(linhas)
    typer.echo(f"relatório: {caminho}")


@app.command()
def recall(
    uso: str | None = typer.Option(
        "calibracao", "--uso", help="Só os casos de um uso: calibracao (padrão) ou teste."
    ),
    origem: list[str] = typer.Option(["foto"], "--origem", help=AJUDA_ORIGEM + " Padrão: foto."),
    prompt_c04: Path | None = typer.Option(
        None,
        "--prompt-c04",
        help="Prompt de experimento do c04 (padrão: o de produção, config/prompts/).",
    ),
    amostras: str = typer.Option(
        "0", "--amostras", help="Amostras do c04, separadas por vírgula (ex.: 0,1,2)."
    ),
    pago: bool = typer.Option(False, "--pago", help=AJUDA_PAGO),
    tsv: Path | None = typer.Option(
        None, "--tsv", help="Onde gravar o relatório por caso e amostra (padrão: não grava)."
    ),
) -> None:
    """Recall do c04: a espécie certa entre as sugeridas, @1, 3, 5 e 10, bruto e casado.

    Toda chamada nova passa pela trava da cota gratuita; um modelo cobrado só com --pago.
    """
    if uso not in (None, "calibracao", "teste"):
        falhar(f"uso desconhecido: {uso!r} (use calibracao ou teste)", 2)
    lista = _ler_sementes(amostras)
    if any(a < 0 for a in lista):
        falhar("--amostras: números a partir de 0", 2)
    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        casos = carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras)
    except (VocabularioInvalido, CasosInvalidos) as e:
        falhar(str(e), 2)
    if uso:
        casos = [c for c in casos if c.uso == uso]
    casos = _filtrar_origem(casos, origem)
    try:
        sugestor = criar_sugestor(
            settings,
            voc,
            regras,
            prompt_path=prompt_c04,
            fornecedor=_fornecedor_de_experimento(settings, pago),
        )
        indice = indice_da_base(get_db())
        linhas = recall_c04.medir(casos, sugestor, indice, lista)
    except (PromptInvalido, MissingSettingError) as e:
        falhar(str(e), 2)
    except ErroLLM as e:
        falhar(f"falha no LLM: {e}")
    except ErroFornecedor as e:
        falhar(f"falha no LLM: {e}")
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    llm = sugestor.cache
    typer.echo(
        f"c04 {_rotulo_llm(sugestor)} · {len(casos)} casos · amostras {', '.join(map(str, lista))} "
        f"· {llm.chamadas} chamada(s) ao LLM, {llm.tokens_entrada} + {llm.tokens_saida} tokens"
    )
    for linha in recall_c04.relatorio(linhas):
        typer.echo(linha)
    if tsv is not None:
        typer.echo(f"relatório: {recall_c04.gravar_tsv(linhas, tsv)}")


@app.command(name="avaliar-chat")
def avaliar_chat(
    perguntas: Path | None = typer.Option(
        None, "--perguntas", help="YAML das perguntas (padrão: avaliacao/perguntas_especie.yaml)."
    ),
    tsv: Path | None = typer.Option(
        None, "--tsv", help="Onde gravar (padrão: reports/chat_especie/avaliacao.tsv)."
    ),
) -> None:
    """Chat da espécie (A5.7): roda as perguntas de avaliação e grava as respostas para revisão.

    O tipo (resposta, sem resposta, sensível, fora do tema) é conferido sozinho; a fidelidade de
    cada resposta às fontes fica numa coluna vazia do TSV, para a revisão à mão. Chama o LLM
    (c05_especie) nas perguntas que não estão no cache.
    """
    from avesrag_assistant.api.fabrica import criar_chat_especie
    from avesrag_assistant.api.guardrails import compilar_padroes
    from avesrag_assistant.avaliacao import chat_especie as avaliacao_chat

    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        config = carregar_api(settings.CONFIG_DIR / "api.yaml")
        lista = avaliacao_chat.carregar_perguntas(
            perguntas or settings.AVALIACAO_DIR / "perguntas_especie.yaml"
        )
        respondedor = criar_chat_especie(settings, config, get_db(), voc, regras)
        if respondedor is None:
            falhar("o chat da espécie está desligado (chat_especie em config/api.yaml)", 2)
        padroes = compilar_padroes(config.guardrails.padroes_injecao)
        linhas = avaliacao_chat.rodar(lista, respondedor, padroes)
    except (VocabularioInvalido, ConfigInvalida, PromptInvalido, MissingSettingError) as e:
        falhar(str(e), 2)
    except avaliacao_chat.PerguntasInvalidas as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    llm = respondedor.cache
    typer.echo(
        f"c05 {respondedor.prompt.versao} ({respondedor.modelo}) · {len(lista)} perguntas · "
        f"{llm.chamadas} chamada(s) ao LLM, {llm.tokens_entrada} + {llm.tokens_saida} tokens"
    )
    for linha in avaliacao_chat.relatorio(linhas):
        typer.echo(linha)
    destino = tsv or settings.REPORTS_DIR / "chat_especie" / "avaliacao.tsv"
    typer.echo(f"relatório: {avaliacao_chat.gravar_tsv(linhas, destino)}")


@app.command(name="notas-wikiaves")
def notas_wikiaves(
    especie: list[str] = typer.Option([], "--especie", help="species_id (pode repetir)."),
    perguntas: list[Path] = typer.Option(
        [],
        "--perguntas",
        help="As espécies de um YAML de perguntas do avaliar-chat (pode repetir).",
    ),
    todas: bool = typer.Option(False, "--todas", help="Todas as espécies da `species`."),
    refazer: bool = typer.Option(False, "--refazer", help="Gera de novo mesmo sem mudança."),
    tsv: Path | None = typer.Option(
        None,
        "--tsv",
        help="Revisão: original e notas por seção (padrão: reports/chat_especie/notas.tsv).",
    ),
) -> None:
    """Notas do WikiAves para o chat da espécie (c06): o chat as lê no lugar do texto original.

    Chama o LLM só para as espécies sem notas ou com o texto mudado; grava em wikiaves_notas.
    """
    from avesrag_assistant.avaliacao import chat_especie as avaliacao_chat
    from avesrag_assistant.chat import notas as modulo
    from avesrag_assistant.chat.contexto import SECOES_WIKIAVES, textos_wikiaves
    from avesrag_assistant.comum.colecoes import SPECIES

    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        ids = list(especie)
        for arquivo in perguntas:
            ids += [p.especie for p in avaliacao_chat.carregar_perguntas(arquivo)]
        db = get_db()
        if todas:
            ids += [d["species_id"] for d in db[SPECIES].find({}, {"species_id": 1})]
        ids = list(dict.fromkeys(ids))
        if not ids:
            falhar("diga as espécies: --especie, --perguntas ou --todas", 2)
        nomes = {
            d["species_id"]: ((d.get("nomes") or {}).get("pt") or [d["species_id"]])[0]
            for d in db[SPECIES].find({"species_id": {"$in": ids}}, {"species_id": 1, "nomes": 1})
        }
        gerador = modulo.criar_gerador(settings, voc, regras)
        resultados = modulo.gerar_notas(db, ids, gerador, nomes, textos_wikiaves, refazer)
    except (VocabularioInvalido, PromptInvalido, MissingSettingError) as e:
        falhar(str(e), 2)
    except avaliacao_chat.PerguntasInvalidas as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    llm = gerador.cache
    contagem = Counter(r.status for r in resultados)
    typer.echo(
        f"c06 {gerador.prompt.versao} ({gerador.modelo}) · {len(ids)} espécies: "
        + ", ".join(f"{k} {v}" for k, v in contagem.most_common())
        + f" · {llm.chamadas} chamada(s), {llm.tokens_entrada} + {llm.tokens_saida} tokens"
    )
    refeitas = [r for r in resultados if r.recusas and r.status == "gerada"]
    if refeitas:
        typer.echo(f"  refeitas depois de recusa: {len(refeitas)}")
    tiradas = [(r.species_id, len(r.tiradas)) for r in resultados if r.tiradas]
    if tiradas:
        typer.echo(
            f"  notas tiradas por cópia: {sum(n for _, n in tiradas)} em {len(tiradas)} espécie(s)"
        )
    for r in resultados:
        if r.status == "falhou":
            typer.echo(f"  ✗ {r.species_id}: {', '.join(r.recusas)}")
    destino = tsv or settings.REPORTS_DIR / "chat_especie" / "notas.tsv"
    destino.parent.mkdir(parents=True, exist_ok=True)
    with destino.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(
            ["species_id", "nome", "secao", "original", "notas", "numeros_faltando", "revisao"]
        )
        for sid in ids:
            doc = db[modulo.COLECAO].find_one({"_id": sid})
            if not doc:
                continue
            textos, _ = textos_wikiaves(db, sid)
            for s in doc["secoes"]:
                w.writerow([
                    sid, nomes.get(sid, sid), dict(SECOES_WIKIAVES)[s["secao"]],
                    " ".join((textos.get(s["secao"]) or "").split()),
                    " | ".join(s["notas"]),
                    " ".join((doc.get("numeros_faltando") or {}).get(s["secao"], [])),
                    "",
                ])  # fmt: skip
            for nota in doc.get("notas_tiradas") or []:
                w.writerow([sid, nomes.get(sid, sid), "(tirada por cópia)", "", nota, "", ""])
    typer.echo(f"revisão: {destino}")


@app.command()
def comparar(
    a: Path = typer.Argument(..., help="Relatório de referência (TSV do avaliar ou do simular)."),
    b: Path = typer.Argument(..., help="Relatório da variante, com os mesmos casos."),
    coluna: str | None = typer.Option(
        None,
        "--coluna",
        help="Coluna da posição (padrão: pos_hibrido no avaliar, a última pos_<n> no simular).",
    ),
    k: int = typer.Option(
        TOP_META, "--k", min=1, help="Acerto = a esperada até a posição k (3: o histórico)."
    ),
    origem: list[str] = typer.Option([], "--origem", help="Só os casos desta origem."),
) -> None:
    """Diferença pareada do top k entre dois relatórios, com o intervalo por espécie.

    A regra de adoção (plano_ciclo1.md §3.4): na calibração, a variante entra se o
    intervalo da diferença ficar todo acima de zero.
    """
    filtro = (lambda linha: linha.get("origem") in origem) if origem else None
    try:
        acertos_a, col_a = ler_acertos(a, coluna, k, filtro)
        acertos_b, col_b = ler_acertos(b, coluna, k, filtro)
        resultado = diferenca_pareada(acertos_a, acertos_b)
    except (OSError, ValueError, KeyError) as e:
        falhar(str(e), 2)
    typer.echo(f"A: {a} ({col_a}) · B: {b} ({col_b}) · top{k}")
    typer.echo(f"A {resultado.a:.0%} · B {resultado.b:.0%}")
    typer.echo(f"diferença B − A: {resultado.diferenca.formatar(sinal=True)}")
    typer.echo(
        f"casos que melhoraram em B: {resultado.entraram} · pioraram: {resultado.sairam}"
        + (
            f" · fora da comparação: {resultado.so_em_a} só em A, {resultado.so_em_b} só em B"
            if resultado.so_em_a or resultado.so_em_b
            else ""
        )
    )
    typer.echo(decidir(resultado))


SAIR = ("sair", "fim", "tchau")


def _servicos(settings, voc, regras) -> Servicos:
    """Os serviços da conversa: Mongo, ranking, regras e os três prompts do chat."""
    return construir_servicos(
        settings,
        voc,
        regras,
        db=get_db(),
        extrator=criar_extrator,
        redator=criar_redator,
        sugestor=criar_sugestor,
        cache_embeddings=criar_cache,
    )


@app.command()
def conversar(
    sessao: str | None = typer.Option(None, "--sessao", help="Retoma a sessão com este id."),
    mensagem: list[str] = typer.Option(
        [],
        "--mensagem",
        help="Processa esta mensagem e sai, sem o modo interativo (pode repetir).",
    ),
) -> None:
    """Conversa no terminal: descrição, perguntas, 5 candidatas e confirmação."""
    settings = get_settings()
    diretorio = settings.REPORTS_DIR / "sessoes"
    try:
        voc, regras = vocabulario.carregar()
        estado = (
            sessoes.carregar(diretorio, sessao)
            if sessao
            else sessoes.EstadoConversa(id=sessoes.novo_id())
        )
        orquestrador = Orquestrador(_servicos(settings, voc, regras), estado)
    except (VocabularioInvalido, RankingInvalido, ConversaInvalida, PromptInvalido) as e:
        falhar(str(e), 2)
    except (FileNotFoundError, ValueError, MissingSettingError) as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")

    def turno(texto: str) -> None:
        try:
            resposta = orquestrador.processar(texto)
        except ErroFornecedor as e:
            falhar(f"falha no LLM ou no embedding: {e}")
        except PyMongoError as e:
            falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
        sessoes.salvar(orquestrador.estado, diretorio)
        typer.echo(f"assistente: {resposta}")

    typer.echo(f"sessão {estado.id} (etapa {estado.etapa}) · retome com --sessao {estado.id}")
    if mensagem:
        for texto in mensagem:
            typer.echo(f"você: {texto}")
            turno(texto)
        return
    if not estado.mensagens:
        typer.echo("assistente: Olá! Me conte como era a ave que você viu.")
    while orquestrador.estado.etapa != "fim":
        try:
            texto = input("você: ").strip()
        except EOFError:
            break
        if not texto:
            continue
        if texto.lower() in SAIR:
            break
        turno(texto)
    typer.echo(f"sessão salva: {sessoes.caminho(diretorio, estado.id)}")


@app.command()
def moderar(
    porta: int = typer.Option(8765, "--porta", min=1, max=65535, help="Porta local."),
    host: str = typer.Option(
        "127.0.0.1", "--host", help="Endereço; o padrão só aceita conexões desta máquina."
    ),
    aves_csv: Path | None = typer.Option(
        None,
        "--aves",
        help="CSV das aves (padrão: avaliacao/especies_sessoes.csv, do sortear-aves).",
    ),
    permitir_calibracao: bool = typer.Option(
        False,
        "--permitir-calibracao",
        help="Aceita aves da calibração (só para ensaiar a página: essas sessões não valem no teste).",
    ),
) -> None:
    """Página local para as sessões moderadas: a pessoa vê a foto e conversa com o assistente."""
    from avesrag_assistant.web.servidor import Moderacao, carregar_aves, criar_servidor

    settings = get_settings()
    try:
        voc, regras = vocabulario.carregar()
        aves = carregar_aves(aves_csv or settings.AVALIACAO_DIR / "especies_sessoes.csv")
        na_calibracao = sorted(
            a.codigo
            for a in aves.values()
            if a.species_id in especies_de_calibracao(settings.AVALIACAO_DIR / "casos.yaml")
        )
        if na_calibracao and not permitir_calibracao:
            falhar(
                f"aves da calibração, que não servem para o teste (a foto entrega a resposta): "
                f"{', '.join(na_calibracao)}. Use as aves de sortear-aves ou --permitir-calibracao.",
                2,
            )
        moderacao = Moderacao(
            _servicos(settings, voc, regras), aves, settings.REPORTS_DIR / "sessoes"
        )
        servidor = criar_servidor(moderacao, host, porta)
    except (VocabularioInvalido, RankingInvalido, ConversaInvalida, PromptInvalido) as e:
        falhar(str(e), 2)
    except (FileNotFoundError, MissingSettingError, OSError) as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    typer.echo(f"sessões moderadas em http://{host}:{porta}/ ({len(aves)} aves; Ctrl+C para sair)")
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        servidor.server_close()
    typer.echo(f"sessões salvas em {settings.REPORTS_DIR / 'sessoes'}")


@app.command()
def servir(
    porta: int = typer.Option(8000, "--porta", min=1, max=65535, help="Porta local."),
    host: str = typer.Option(
        "127.0.0.1", "--host", help="Endereço; o padrão só aceita conexões desta máquina."
    ),
    sessoes_em: str = typer.Option(
        "mongo",
        "--sessoes",
        help="Onde guardar as sessões: mongo (collection conversations) ou arquivo.",
    ),
) -> None:
    """API e página do beta fechado (por convite), para expor por um túnel com HTTPS (no container,
    `--host 0.0.0.0`)."""
    import uvicorn

    from avesrag_assistant.api.config import ConfigInvalida
    from avesrag_assistant.api.fabrica import SemConvites, criar_app_do_ambiente

    if sessoes_em not in ("mongo", "arquivo"):
        falhar("--sessoes deve ser mongo ou arquivo", 2)
    settings = get_settings()
    try:
        app_web = criar_app_do_ambiente(settings, sessoes_em)  # type: ignore[arg-type]
    except (
        VocabularioInvalido,
        RankingInvalido,
        ConversaInvalida,
        PromptInvalido,
        ConfigInvalida,
        SemConvites,
    ) as e:
        falhar(str(e), 2)
    except (FileNotFoundError, MissingSettingError, OSError) as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    typer.echo(f"beta em http://{host}:{porta}/ (sessões: {sessoes_em}; Ctrl+C para sair)")
    uvicorn.run(
        app_web, host=host, port=porta, log_level="warning", proxy_headers=False, access_log=False
    )


@convite_app.command("criar")
def convite_criar(
    nome: str = typer.Argument(..., help="Quem vai usar (aparece na sessão)."),
    curadoria: bool = typer.Option(
        False, "--curadoria", help="Papel de curadoria: pode corrigir as fichas pela página."
    ),
) -> None:
    """Cria um convite e mostra o link; o token não fica guardado."""
    from avesrag_assistant.api.convites import ConviteInvalido, Convites

    try:
        token = Convites(get_settings().CONVITES_PATH).criar(
            nome, "curadoria" if curadoria else "convidado"
        )
    except ConviteInvalido as e:
        falhar(str(e), 2)
    typer.echo(f"convite de {nome}: guarde agora, o token não aparece de novo")
    typer.echo(f"  /entrar?c={token}")
    typer.echo(
        "  (junte ao endereço do túnel, ex.: https://exemplo.trycloudflare.com/entrar?c=...)"
    )


@convite_app.command("listar")
def convite_listar() -> None:
    """Os convites criados e se estão ativos."""
    from avesrag_assistant.api.convites import Convites

    arquivo = Convites(get_settings().CONVITES_PATH)
    convites = arquivo.listar()
    for nome, criado, revogado in convites:
        estado = "revogado" if revogado else "ativo"
        typer.echo(f"{nome}\t{arquivo.papel_de(nome)}\t{criado}\t{estado}")
    if not convites:
        typer.echo("nenhum convite")


@convite_app.command("revogar")
def convite_revogar(nome: str = typer.Argument(..., help="O nome do convite.")) -> None:
    """Revoga um convite: o link deixa de funcionar na próxima requisição."""
    from avesrag_assistant.api.convites import ConviteInvalido, Convites

    try:
        Convites(get_settings().CONVITES_PATH).revogar(nome)
    except ConviteInvalido as e:
        falhar(str(e), 2)
    typer.echo(f"convite de {nome} revogado")


app.add_typer(convite_app, name="convite")

OPCAO_ONDE = typer.Option(
    None,
    "--onde",
    help="Onde fica o sinalizador: mongo (a hospedagem; precisa do MONGODB_URI dela) ou arquivo "
    "(o servir local, reports/pausa.json). Padrão: o armazenamento do ambiente.",
)


def _pausa_do_cli(onde: str | None):
    from avesrag_assistant.api.pausa import PausaArquivo, PausaMongo

    settings = get_settings()
    onde = onde or settings.armazenamento
    if onde not in ("mongo", "arquivo"):
        falhar(f"--onde: use mongo ou arquivo (veio {onde!r})", 2)
    try:
        if onde == "mongo":
            return PausaMongo(get_db()), "mongo"
        return PausaArquivo(settings.REPORTS_DIR / "pausa.json"), "arquivo"
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")


@pausa_app.command("ligar")
def pausa_ligar(
    motivo: str = typer.Option(
        "", "--motivo", help="Para você lembrar depois (não aparece para ninguém)."
    ),
    onde: str | None = OPCAO_ONDE,
) -> None:
    """Pausa o beta: a API responde 503 a todos em até 5 segundos (o cache da leitura)."""
    pausa, onde = _pausa_do_cli(onde)
    try:
        estado = pausa.ligar(" ".join(motivo.split())[:200])
    except (OSError, PyMongoError) as e:
        falhar(f"não consegui gravar a pausa ({onde}): {e}")
    typer.echo(f"{descrever_pausa(estado)} [{onde}]")
    typer.echo("vale em até 5 segundos em cada instância; `pausa desligar` retoma")


@pausa_app.command("desligar")
def pausa_desligar(onde: str | None = OPCAO_ONDE) -> None:
    """Retoma o beta."""
    pausa, onde = _pausa_do_cli(onde)
    try:
        existia = pausa.desligar()
    except (OSError, PyMongoError) as e:
        falhar(f"não consegui retomar ({onde}): {e}")
    typer.echo(("beta retomado" if existia else "o beta já estava no ar") + f" [{onde}]")


@pausa_app.command("estado")
def pausa_estado(onde: str | None = OPCAO_ONDE) -> None:
    """Diz se o beta está pausado."""
    pausa, onde = _pausa_do_cli(onde)
    try:
        estado = pausa.estado()
    except (OSError, ValueError, PyMongoError) as e:
        falhar(f"não consegui ler a pausa ({onde}): {e}")
    typer.echo(f"{descrever_pausa(estado)} [{onde}]")


app.add_typer(pausa_app, name="pausa")


@app.command(name="revisar-fichas")
def revisar_fichas(
    saida: Path | None = typer.Option(
        None, "--saida", help="CSV de saída (padrão: avaliacao/revisao_fichas.csv)."
    ),
) -> None:
    """Lista as fichas para revisão manual (conflitos das avaliações e sessões, coerência, backlog)."""
    try:  # ferramenta de desenvolvimento: precisa do builder (grupo opcional do Poetry)
        from avesrag_builder.core.regras_fusao import carregar_regras_fusao

        from avesrag_assistant.avaliacao import revisao
    except ImportError:
        falhar("O revisar-fichas precisa do builder ao lado: poetry install --with builder", 2)
    from avesrag_assistant.busca.modelos import validar_atributos

    settings = get_settings()
    try:
        voc, regras_bico = vocabulario.carregar()
        ranking = carregar_ranking(settings.CONFIG_DIR / "ranking.yaml")
        casos = carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras_bico)
        regras = carregar_regras_fusao(settings.builder_config_dir / "regras_fusao.yaml", voc)
        fichas = revisao.reunir_fichas(get_db(), regras)
    except (VocabularioInvalido, RankingInvalido, CasosInvalidos, FileNotFoundError) as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    # Só a calibração: um caso de teste que vira correção de ficha deixa de medir
    # generalização (planos/plano_ciclo1.md §3.2).
    calibracao = casos_da_calibracao(casos)
    observacoes = [
        revisao.Observacao(c.id, c.esperada, c.atributos, c.autoria != "llm", c.descricao)
        for c in calibracao
        if c.atributos.informados()
    ]
    if fora := len(casos) - len(calibracao):
        typer.echo(
            f"{fora} caso(s) de teste fora da revisão (as fichas do teste ficam congeladas)."
        )
    for arquivo in sorted((settings.REPORTS_DIR / "sessoes").glob("*.json")):
        texto = arquivo.read_text(encoding="utf-8")
        try:
            atributos = validar_atributos(
                json.loads(texto).get("atributos") or {}, voc, regras_bico
            )
        except ValidationError:
            continue  # sessão antiga, com atributo que saiu do vocabulário
        if obs := revisao.sessao_como_observacoes(texto, atributos):
            observacoes.append(obs)
    linhas = revisao.montar_linhas(fichas, observacoes, ranking, regras_bico, regras)
    destino = revisao.gravar_csv(linhas, saida or settings.AVALIACAO_DIR / "revisao_fichas.csv")
    for linha in revisao.resumo(linhas):
        typer.echo(linha)
    typer.echo(f"arquivo: {destino}")


def _especies_e_semelhanca(db):
    """As fichas da busca, com família e ordem, e o cosseno dos vetores da aparência."""
    import numpy as np  # só aqui: a API e o container não precisam dele

    from avesrag_assistant.busca.confusoes import Especie
    from avesrag_assistant.busca.retriever import carregar_universo
    from avesrag_assistant.comum.colecoes import SPECIES, SPECIES_RETRIEVAL_DOCS

    universo = carregar_universo(db)
    taxonomia = {
        d["species_id"]: d.get("taxonomia") or {}
        for d in db[SPECIES].find({}, {"_id": 0, "species_id": 1, "taxonomia": 1})
    }
    especies = [
        Especie(
            f.species_id,
            f.nome,
            taxonomia.get(f.species_id, {}).get("familia"),
            taxonomia.get(f.species_id, {}).get("ordem"),
            f.atributos,
            f.nome_cientifico.split()[0],
        )
        for f in universo.values()
    ]
    vetores = {
        d["species_id"]: d["embedding"]
        for d in db[SPECIES_RETRIEVAL_DOCS].find(
            {"dominio": "aparencia"}, {"_id": 0, "species_id": 1, "embedding": 1}
        )
        if d.get("embedding") and d["species_id"] in universo
    }
    ids = sorted(vetores)
    posicao = {s: i for i, s in enumerate(ids)}
    matriz = np.array([vetores[s] for s in ids], dtype=float)
    matriz /= np.linalg.norm(matriz, axis=1, keepdims=True)
    cossenos = matriz @ matriz.T

    def semelhanca(a: str, b: str) -> float | None:
        if a not in posicao or b not in posicao:
            return None
        return float(cossenos[posicao[a], posicao[b]])

    return especies, semelhanca, len(ids)


@app.command(name="confusoes")
def gerar_confusoes(
    config_path: Path | None = typer.Option(
        None, "--config", help="Parâmetros e correções (padrão: config/confusoes.yaml)."
    ),
    saida: Path | None = typer.Option(
        None, "--saida", help="Arquivo gerado (padrão: config/confusoes_geradas.yaml)."
    ),
) -> None:
    """Gera o "Pode ser confundido com" das fichas (A5.1) e a amostra para a revisão."""
    from datetime import datetime

    import yaml

    from avesrag_assistant.busca import confusoes as cf

    settings = get_settings()
    try:
        voc, regras_bico = vocabulario.carregar()
        ranking = carregar_ranking(settings.CONFIG_DIR / "ranking.yaml")
        config = cf.carregar_config(config_path or settings.CONFIG_DIR / "confusoes.yaml")
        casos = carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras_bico)
        especies, semelhanca, com_vetor = _especies_e_semelhanca(get_db())
    except (
        VocabularioInvalido,
        RankingInvalido,
        CasosInvalidos,
        cf.ConfusoesInvalidas,
        FileNotFoundError,
    ) as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    if not especies:
        falhar("nenhuma ficha com documento de busca no banco")

    resultado = cf.vizinhas_de_todas(especies, semelhanca, config, ranking, regras_bico)
    destino = saida or settings.CONFIG_DIR / "confusoes_geradas.yaml"
    agora = datetime.now().astimezone().isoformat(timespec="seconds")
    cabecalho = (
        "# Gerado pelo `avesrag-assistant confusoes` (planos/plano_telas.md §3). Não edite:\n"
        "# as correções vão em config/confusoes.yaml (seção `manual`), e o comando roda de novo.\n"
    )
    corpo = yaml.safe_dump(
        cf.para_yaml(resultado, config, agora), allow_unicode=True, sort_keys=False, width=100
    )
    destino.write_text(cabecalho + corpo, encoding="utf-8")

    # A amostra: as mais vistas nos casos e nas sessões e um sorteio, sem as aves de D a F.
    vistas: dict[str, int] = {}
    for caso in casos:
        vistas[caso.esperada] = vistas.get(caso.esperada, 0) + 1
    with (settings.AVALIACAO_DIR / "especies_sessoes.csv").open(encoding="utf-8") as f:
        for linha in csv.DictReader(f):
            vistas[linha["species_id"]] = vistas.get(linha["species_id"], 0) + 1
    with (settings.AVALIACAO_DIR / "especie_formulario_v2.csv").open(encoding="utf-8") as f:
        fora = {linha["species_id"] for linha in csv.DictReader(f)}
    por_id = {e.species_id: e for e in especies}
    escolhidas = cf.escolher_amostra(especies, vistas, fora, config.parametros.amostra)
    amostra = settings.REPORTS_DIR / "confusoes" / "amostra.tsv"
    amostra.parent.mkdir(parents=True, exist_ok=True)
    with amostra.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.DictWriter(f, fieldnames=cf.COLUNAS_AMOSTRA, delimiter="\t")
        escritor.writeheader()
        escritor.writerows(cf.linhas_amostra(escolhidas, resultado, por_id))

    contagem = [len(v) for v in resultado.vizinhas.values()]
    typer.echo(
        f"{len(especies)} fichas ({com_vetor} com o vetor da aparência): "
        + ", ".join(
            f"{contagem.count(n)} com {n} vizinha(s)"
            for n in range(config.parametros.maximo, -1, -1)
        )
    )
    for sid, faltam in sorted(resultado.manual_sem_ficha.items()):
        typer.echo(f"aviso: manual.{sid} cita espécie fora da base: {', '.join(faltam)}", err=True)
    typer.echo(f"vizinhas: {destino}")
    typer.echo(f"amostra para a revisão ({len(escolhidas)} aves): {amostra}")


@app.command(name="sessoes")
def relatorio_sessoes() -> None:
    """Relatório das sessões moderadas: acerto, apresentação, posição e perguntas."""
    settings = get_settings()
    estados = carregar_moderadas(settings.REPORTS_DIR / "sessoes")
    resumos = [resumir(e) for e in estados]
    for linha in linhas_sessoes(resumos):
        typer.echo(linha)
    if estados:
        previstas: list[str] = []
        csv_aves = settings.AVALIACAO_DIR / "especies_sessoes.csv"
        if csv_aves.exists():
            from avesrag_assistant.web.servidor import carregar_aves

            previstas = list(carregar_aves(csv_aves))
        typer.echo("")
        for linha in linhas_do_teste_sessoes(
            resumos, especies_de_calibracao(settings.AVALIACAO_DIR / "casos.yaml"), previstas
        ):
            typer.echo(linha)
        caminho = gravar_tsv_sessoes(estados, settings.REPORTS_DIR / ARQUIVO_TSV)
        typer.echo(f"tabela: {caminho}")


@app.command(name="beta")
def relatorio_beta(
    origem: str = typer.Option(
        "mongo",
        "--origem",
        help="Onde ler as conversas: mongo (collection conversations) ou arquivo (reports/sessoes).",
    ),
    excluir: list[str] = typer.Option(
        [],
        "--excluir",
        help="Nome de um convite a deixar de fora, como o seu nos testes (pode repetir).",
    ),
    arquivar: bool = typer.Option(
        True,
        "--arquivar/--sem-arquivar",
        help="Guarda o resumo sem texto livre em reports/beta/ antes de o TTL apagar a conversa.",
    ),
    minimo_conversas: int = typer.Option(
        beta_conversas.MINIMO_CONVERSAS, "--minimo-conversas", min=1, help="Critério do marco 2."
    ),
    minimo_pessoas: int = typer.Option(
        beta_conversas.MINIMO_PESSOAS, "--minimo-pessoas", min=1, help="Critério do marco 2."
    ),
) -> None:
    """Relatório do beta fechado: conversas, confirmações e votos por convite (AS6)."""
    from datetime import timedelta

    from avesrag_assistant.api.config import ConfigInvalida, carregar_api
    from avesrag_assistant.api.fabrica import SemConvites, convites_do_ambiente
    from avesrag_assistant.api.sessoes import RepositorioArquivo, RepositorioMongo
    from avesrag_assistant.conversa.config import carregar_conversa
    from avesrag_assistant.conversa.estado import agora
    from avesrag_assistant.retrato.sessao import RetratosArquivo, RetratosMongo

    if origem not in ("mongo", "arquivo"):
        falhar("--origem deve ser mongo ou arquivo", 2)
    settings = get_settings()
    pasta = settings.REPORTS_DIR / "beta"
    try:
        config = carregar_api(settings.CONFIG_DIR / "api.yaml")
        if origem == "mongo":
            repositorio = RepositorioMongo(get_db(), config.sessoes.ttl_dias)
            retratos_repo = RetratosMongo(get_db(), config.sessoes.ttl_dias)
        else:
            repositorio = RepositorioArquivo(settings.REPORTS_DIR / "sessoes")
            retratos_repo = RetratosArquivo(settings.REPORTS_DIR / "sessoes" / "retratos")
        lidas = repositorio.todas()
        retratos_lidos = retratos_repo.todas()
    except ConfigInvalida as e:
        falhar(str(e), 2)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")

    estados = [e for e in lidas if not e.ave]  # as moderadas têm o próprio relatório (`sessoes`)
    sal = beta_conversas.carregar_sal(pasta)
    vivos = [beta_conversas.anonimizar(beta_conversas.resumir(e), sal) for e in estados]
    guardados = beta_conversas.ler_arquivo(pasta / beta_conversas.ARQUIVO_RESUMOS)
    todos = beta_conversas.mesclar(guardados, vivos)
    novas = len(set(todos) - set(guardados))

    try:
        nomes = {
            beta_conversas.pseudonimo(nome, sal): nome
            for nome, _, _ in convites_do_ambiente(settings).listar()
        }
    except SemConvites:
        nomes = {}
    fora = {beta_conversas.pseudonimo(nome, sal) for nome in excluir}
    resumos = [r for r in todos.values() if r.convite not in fora]
    resumos.sort(key=lambda r: (r.criada_em, r.sessao))

    typer.echo(
        f"lidas {len(lidas)} conversa(s) de {origem}; {len(lidas) - len(estados)} da moderação "
        f"ignorada(s); {len(todos) - len(resumos)} excluída(s) por convite; "
        f"{len(guardados) - len(set(guardados) & {r.sessao for r in vivos})} só no arquivo"
    )
    typer.echo("")
    for linha in beta_conversas.linhas(resumos, nomes, minimo_conversas, minimo_pessoas):
        typer.echo(linha)

    # NA3: o retrato da ave, separado do chat (plano_retrato.md §3.5); sem o texto da caixa
    retratos_vivos = [
        beta_conversas.anonimizar(beta_conversas.resumir_retrato(s), sal) for s in retratos_lidos
    ]
    retratos_guardados = beta_conversas.ler_retratos(pasta / beta_conversas.ARQUIVO_RETRATOS)
    retratos_todos = {**retratos_guardados, **{r.sessao: r for r in retratos_vivos}}
    retratos = sorted(
        (r for r in retratos_todos.values() if r.convite not in fora),
        key=lambda r: (r.criada_em, r.sessao),
    )
    voc, _ = vocabulario.carregar()
    conflito = carregar_conversa(settings.CONFIG_DIR / "conversa.yaml", voc).simulacao.conflito
    typer.echo("")
    for linha in beta_conversas.linhas_retrato(retratos, nomes, conflito):
        typer.echo(linha)

    if origem == "mongo":  # DE3: a latência e o custo, da collection `metricas`
        from avesrag_assistant.api.metricas import GravadorMongo, carregar_precos, resumo

        try:
            docs = [d for d in GravadorMongo(get_db()).ler() if d.get("convite") not in excluir]
        except PyMongoError as e:
            falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
        typer.echo("")
        precos = carregar_precos(settings.CONFIG_DIR / "precos.yaml")
        for linha in resumo(docs, config.tempo_limite_segundos, precos):
            typer.echo(linha)

    typer.echo("")
    if arquivar:
        caminho = beta_conversas.gravar_arquivo(pasta / beta_conversas.ARQUIVO_RESUMOS, todos)
        beta_conversas.gravar_tsv(pasta / beta_conversas.ARQUIVO_TSV, todos)
        typer.echo(
            f"arquivo: {caminho} ({len(todos)} conversa(s), {novas} nova(s); "
            f"tabela em {beta_conversas.ARQUIVO_TSV})"
        )
        if retratos_todos:
            caminho = beta_conversas.gravar_retratos(
                pasta / beta_conversas.ARQUIVO_RETRATOS, retratos_todos
            )
            typer.echo(f"retratos: {caminho} ({len(retratos_todos)} retrato(s), sem o texto)")
    if origem == "mongo" and estados:
        mais_antiga = min(beta_conversas.como_utc(e.atualizada_em) for e in estados)
        expira = mais_antiga + timedelta(days=config.sessoes.ttl_dias)
        dias = (expira - agora()).days
        aviso = "" if arquivar or dias > 3 else " e NÃO foram arquivadas: rode sem --sem-arquivar"
        typer.echo(
            f"a conversa mais antiga no banco expira em {dias} dia(s){aviso}; "
            f"rode este comando de novo antes disso"
        )


@app.command(name="sortear-aves")
def sortear_aves(
    semente: int = typer.Option(20261124, "--semente", help="Semente do sorteio."),
    comum: int = typer.Option(8, "--comum", min=0, help="Espécies da faixa comum."),
    intermediaria: int = typer.Option(7, "--intermediaria", min=0, help="Da faixa intermediária."),
    pouco: int = typer.Option(5, "--pouco", min=0, help="Da faixa pouco conhecida."),
    max_familia: int = typer.Option(2, "--max-familia", min=1, help="Máximo por família."),
    saida: Path | None = typer.Option(
        None, "--saida", help="CSV de saída (padrão: avaliacao/especies_sessoes.csv)."
    ),
    refazer: bool = typer.Option(
        False, "--refazer", help="Sobrescreve o CSV existente (perde a revisão das fotos)."
    ),
    excluir: list[Path] = typer.Option(
        [],
        "--excluir",
        help="CSV com a coluna species_id cujas aves ficam de fora (pode repetir).",
    ),
    prefixo: str = typer.Option("S", "--prefixo", help="Código do formulário (S, T…)."),
    formularios: int = typer.Option(
        1, "--formularios", min=1, help="Em quantos formulários repartir (T1, T2…)."
    ),
) -> None:
    """Sorteia aves e fotos fora dos casos de avaliação (sessões ou teste reservado)."""
    from avesrag_assistant.avaliacao import sorteio

    settings = get_settings()
    destino = saida or settings.AVALIACAO_DIR / "especies_sessoes.csv"
    if destino.exists() and not refazer:
        falhar(
            f"{destino} já existe (com a revisão das fotos); use --refazer para sortear de novo", 2
        )
    try:
        voc, regras = vocabulario.carregar()
        casos = carregar_casos(settings.AVALIACAO_DIR / "casos.yaml", voc, regras)
        excluidas = set().union(*(sorteio.ler_species_ids(p) for p in excluir))
    except (VocabularioInvalido, CasosInvalidos, OSError, ValueError) as e:
        falhar(str(e), 2)
    dos_casos = {c.esperada for c in casos}
    try:
        especies = sorteio.carregar_especies(get_db(), dos_casos | excluidas)
    except PyMongoError as e:
        falhar(f"falha no MongoDB ({settings.MONGODB_URI}): {e}")
    sorteio.tercis(especies)
    por_faixa = {"comum": comum, "intermediaria": intermediaria, "pouco_conhecida": pouco}
    escolhidas = sorteio.sortear(especies, por_faixa, semente, max_familia)
    caminho = sorteio.gravar_csv(escolhidas, destino, prefixo, formularios)
    typer.echo(
        f"{len(especies)} espécies elegíveis (fora das {len(dos_casos)} dos casos e de "
        f"{len(excluidas - dos_casos)} dos CSVs excluídos) · semente {semente} · "
        f"{len(escolhidas)} sorteadas"
    )
    for formulario, ordem, e in sorteio.distribuir(escolhidas, formularios):
        codigo = f"{prefixo}{formulario}.{ordem}" if formularios > 1 else f"{prefixo}{ordem}"
        typer.echo(
            f"{codigo:<6} {e.faixa:<16} {e.fotos_wikiaves:>6}  {e.nome} ({e.nome_cientifico})"
        )
    typer.echo(f"lista: {caminho}")
