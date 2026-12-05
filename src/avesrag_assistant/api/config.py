"""Configuração da API: `config/api.yaml`, validada ao carregar."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator


class ConfigInvalida(ValueError):
    """O api.yaml não existe ou não é válido."""


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Limites(_Base):
    caracteres_por_mensagem: int = Field(gt=0)
    mensagens_por_sessao: int = Field(gt=0)
    sessoes_por_convite_por_dia: int = Field(gt=0)
    mensagens_por_convite_por_dia: int = Field(gt=0)
    requisicoes_por_ip_por_minuto: int = Field(gt=0)
    chamadas_llm_por_dia: int = Field(gt=0)


class ConfigPausa(_Base):
    """A pausa do beta (`avesrag-assistant pausa ligar`)."""

    cache_segundos: float = Field(default=5.0, ge=0)


class ConfigSessoes(_Base):
    ttl_dias: int = Field(gt=0)


class Textos(_Base):
    sem_convite: str
    beta_pausado: str
    limite_ip: str
    limite_sessao: str
    limite_sessoes_dia: str
    limite_mensagens_dia: str
    limite_diario: str
    mensagem_vazia: str
    mensagem_grande: str
    moderacao: str
    moderacao_pergunta: str  # a moderação barrou a resposta a uma pergunta à espera (Q10)
    moderacao_indisponivel: str
    injecao: str
    demorou: str
    erro: str
    sessao_nao_encontrada: str
    especie_nao_encontrada: str
    sem_permissao: str
    correcao_falhou: str
    lugar_invalido: str = "Não deu para usar esse lugar. Confira a cidade e tente de novo."


class ConfigSaida(_Base):
    """Texto livre escrito pelo LLM e lido pela pessoa (hoje, a pergunta do `c02`; P3c)."""

    maximo_caracteres: int = Field(default=120, gt=0)
    terminar_com: str = "?"
    marcas_proibidas: list[str] = Field(
        default_factory=lambda: ["http", "www.", "`", "<", ">", "{", "}", "[", "]", "|"]
    )
    # Palavras seguidas do system prompt que, aparecendo na pergunta, indicam vazamento.
    palavras_do_prompt: int = Field(default=6, ge=3)
    # `aviso` só registra no log; `recusa` barra; `desligado` não olha. A regra é frágil.
    tema: Literal["aviso", "recusa", "desligado"] = "aviso"


class ConfigGuardrails(_Base):
    """Camada de entrada que não chama ninguém (P3a): padrões sobre o texto normalizado."""

    padroes_injecao: list[str] = Field(default_factory=list)
    saida: ConfigSaida = Field(default_factory=ConfigSaida)

    @field_validator("padroes_injecao")
    @classmethod
    def _padroes_compilam(cls, padroes: list[str]) -> list[str]:
        for padrao in padroes:
            try:
                re.compile(padrao)
            except re.error as e:
                raise ValueError(f"padrão de injeção inválido {padrao!r}: {e}") from e
        return padroes


class TextosChatEspecie(_Base):
    sensivel: str
    fora_do_tema: str
    sem_fontes: str
    falhou: str
    sem_resposta: str
    recusada: str  # injeção ou moderação: o texto da conversa ("me conte como era a ave") não serve
    limite_dia: str
    pergunta_grande: str


class ConfigChatEspecie(_Base):
    """O chat da página da espécie (A5.7, plano_chat_especie.md)."""

    ligado: bool = False  # vale igual no `servir` local e no container (decisão de 03/12)
    caracteres_por_pergunta: int = Field(default=300, gt=0)
    historico: int = Field(default=2, ge=0, le=5)
    perguntas_por_convite_por_dia: int = Field(default=60, gt=0)
    contexto_caracteres: int = Field(default=24000, gt=0)
    maximo_resposta: int = Field(default=700, gt=0)
    palavras_copia_wikiaves: int = Field(default=8, ge=4)
    palavras_copia_wikiaves_corrida: int = Field(default=12, ge=6)
    palavras_do_prompt: int = Field(default=6, ge=3)
    secoes_pt_ignoradas: list[str] = Field(default_factory=list)
    # As notas de wikiaves_notas no lugar do texto do WikiAves, quando a espécie tem (§10.6)
    notas_wikiaves: bool = False
    textos: TextosChatEspecie


class AcertoEntradas(_Base):
    """A taxa de acerto de cada entrada, mostrada na escolha do início (A5.9).

    Os dois números têm de vir do mesmo conjunto e da mesma medida (`medida`, `origem`); a página
    só os mostra, nunca os escreve.
    """

    retrato: int = Field(ge=0, le=100)
    texto: int = Field(ge=0, le=100)
    medida: str = Field(min_length=1)
    origem: str = Field(min_length=1)


class ConfigApi(_Base):
    versao: str
    historico: list[str] = Field(default_factory=list)
    limites: Limites
    guardrails: ConfigGuardrails = Field(default_factory=ConfigGuardrails)
    sessoes: ConfigSessoes
    pausa: ConfigPausa = Field(default_factory=ConfigPausa)
    exibir_textos_gerados: bool = True
    exibir_confusoes: bool = False
    regiao: str = Field(default="Triângulo Mineiro (MG)", min_length=1)  # P15, ciclo 3b
    # as regiões imediatas do escopo, para a ordem "Mais vistas" do catálogo (sem elas, ela some)
    regioes_imediatas: list[str] = Field(default_factory=list)
    tempo_limite_segundos: float = Field(gt=0)
    chat_especie: ConfigChatEspecie | None = None  # sem a seção, o chat da espécie não existe
    acerto_entradas: AcertoEntradas | None = None  # sem a seção, a escolha não mostra a taxa
    textos: Textos


def carregar_api(path: Path) -> ConfigApi:
    try:
        bruto = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return ConfigApi.model_validate(bruto)
    except FileNotFoundError as e:
        raise ConfigInvalida(f"{path} não encontrado") from e
    except (yaml.YAMLError, ValidationError) as e:
        raise ConfigInvalida(f"{path}: {e}") from e


def carregar_familias(path: Path, chave: str = "familias") -> dict[str, str]:
    """`config/familias.yaml`: família científica → nome popular, para o filtro do catálogo;
    com `chave="ordens"`, a ordem científica → nome popular (o primeiro nível da lateral)."""
    try:
        bruto = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        familias = bruto[chave]
        if not isinstance(familias, dict) or not all(
            isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in familias.items()
        ):
            raise ValueError(f"{chave} deve mapear texto para texto não vazio")
        return familias
    except FileNotFoundError as e:
        raise ConfigInvalida(f"{path} não encontrado") from e
    except (yaml.YAMLError, KeyError, TypeError, ValueError) as e:
        raise ConfigInvalida(f"{path}: {e}") from e
