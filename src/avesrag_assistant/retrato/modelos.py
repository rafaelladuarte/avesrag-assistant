"""O retrato que a página manda: uma estrutura fechada, só com valores do vocabulário.

O único texto livre é a caixa opcional (`texto`), que passa pelos guardrails na API. Todo o
resto é validado aqui: campo desconhecido, parte ou cor fora do vocabulário, mais de 2 cores
numa parte ou texto num campo de valor viram `RetratoRecusado` (e 400 na API).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError

from avesrag_assistant.avaliacao.simulacao import Passo, frase_da_resposta
from avesrag_assistant.busca.modelos import DIMENSOES_BICO, AtributosObservados, validar_atributos
from avesrag_assistant.comum.regras_silhueta import RegrasSilhueta
from avesrag_assistant.comum.vocabulario import RegrasBico, Vocabulario

MAXIMO_CORES = 2
# O comprimento da cauda vai para a forma medida (sem peso no ranking de hoje) e, quando o
# vocabulário tem o mesmo valor, para a `cauda` (pontuada), como a pessoa simulada da fase A.
COMPRIMENTO_NA_CAUDA = ("curta", "longa")


class RetratoRecusado(ValueError):
    """O retrato tem um campo ou um valor que não pode ter."""


class Retrato(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tamanho: StrictStr | None = None
    silhueta: StrictStr | None = None
    partes: dict[StrictStr, list[StrictStr]] = Field(default_factory=dict)
    marcas: list[StrictStr] = Field(default_factory=list)
    cauda: list[StrictStr] = Field(default_factory=list)  # o formato: bifurcada, em leque
    forma_cauda: StrictStr | None = None  # o comprimento: curta, média, longa
    bico: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    texto: StrictStr | None = None

    def itens(self) -> list[str]:
        """As chaves dos itens preenchidos, uma por pergunta do retrato ("parte:peito", ...)."""
        chaves = []
        if self.tamanho:
            chaves.append("tamanho")
        if self.silhueta:
            chaves.append("silhueta")
        # em ordem fixa: a frase do embedding não pode depender da ordem dos toques
        chaves += [f"parte:{p}" for p, cores in sorted(self.partes.items()) if cores]
        if self.marcas:
            chaves.append("marcas")
        if self.cauda:
            chaves.append("cauda")
        if self.forma_cauda:
            chaves.append("forma:cauda")
        chaves += [f"bico:{d}" for d in DIMENSOES_BICO if self.bico.get(d)]
        return chaves

    def valores(self) -> dict[str, list[str]]:
        """Item → valores, para comparar dois retratos (o que mudou entre dois toques)."""
        saida: dict[str, list[str]] = {}
        for chave in self.itens():
            atributo, _, detalhe = chave.partition(":")
            if atributo == "parte":
                saida[chave] = sorted(self.partes[detalhe])
            elif atributo == "bico":
                saida[chave] = [self.bico[detalhe]]
            elif atributo == "forma":
                saida[chave] = [self.forma_cauda or ""]
            elif atributo in ("marcas", "cauda"):
                saida[chave] = sorted(getattr(self, atributo))
            else:
                saida[chave] = [getattr(self, atributo)]
        return saida

    def visuais(self) -> int:
        """Itens preenchidos sem a silhueta, que sozinha não basta para mostrar candidatas."""
        return len([c for c in self.itens() if c != "silhueta"])


def mudou(antes: Retrato | None, depois: Retrato) -> list[str]:
    """As chaves dos itens que entraram, saíram ou mudaram de valor."""
    a = antes.valores() if antes else {}
    d = depois.valores()
    return sorted(k for k in set(a) | set(d) if a.get(k) != d.get(k))


def validar_retrato(
    dados: Any, voc: Vocabulario, regras: RegrasBico, silhueta: RegrasSilhueta
) -> tuple[Retrato, AtributosObservados]:
    """O retrato e os atributos que ele vira; `RetratoRecusado` com o motivo, se inválido."""
    try:
        retrato = Retrato.model_validate(dados)
    except ValidationError as e:
        campos = sorted({".".join(str(x) for x in err["loc"]) for err in e.errors()})
        raise RetratoRecusado(f"retrato inválido: {', '.join(campos)}") from None
    erros = []
    partes = set(voc.partes())
    for parte, cores in retrato.partes.items():
        if parte not in partes:
            erros.append(f"partes.{parte}: parte desconhecida")
        if len(cores) > MAXIMO_CORES:
            erros.append(f"partes.{parte}: mais de {MAXIMO_CORES} cores")
        if len(set(cores)) != len(cores):
            erros.append(f"partes.{parte}: cor repetida")
    erros += [f"bico.{d}: dimensão desconhecida" for d in retrato.bico if d not in DIMENSOES_BICO]
    medidas = silhueta.arquivo.medidas.cauda.valores
    if retrato.forma_cauda is not None and retrato.forma_cauda not in medidas:
        erros.append(f"forma_cauda: {retrato.forma_cauda!r} não é um comprimento")
    if erros:
        raise RetratoRecusado("; ".join(erros))
    try:
        atributos = validar_atributos(para_atributos(retrato, voc), voc, regras, silhueta)
    except ValidationError as e:
        raise RetratoRecusado(str(e.errors()[0].get("msg", "valor fora do vocabulário"))) from None
    return retrato, atributos


def para_atributos(retrato: Retrato, voc: Vocabulario) -> dict[str, Any]:
    """Os atributos observados que o retrato diz, no formato do `AtributosObservados`."""
    dados: dict[str, Any] = {}
    if retrato.tamanho:
        dados["tamanho"] = [retrato.tamanho]
    if retrato.silhueta:
        dados["silhueta"] = [retrato.silhueta]
    pares = [{"parte": p, "cor": c} for p, cores in retrato.partes.items() for c in cores]
    if pares:
        dados["cores_por_parte"] = pares
    if retrato.marcas:
        dados["marcas"] = list(retrato.marcas)
    cauda = list(retrato.cauda)
    if retrato.forma_cauda:
        dados["forma"] = {"cauda": retrato.forma_cauda}
        if retrato.forma_cauda in COMPRIMENTO_NA_CAUDA and voc.contem("cauda", retrato.forma_cauda):
            cauda.append(retrato.forma_cauda)
    if cauda:
        dados["cauda"] = list(dict.fromkeys(cauda))
    bico = {d: v for d, v in retrato.bico.items() if v}
    if bico:
        dados["bico"] = bico
    return dados


def frase(retrato: Retrato, rotulo_silhueta) -> str:
    """A frase que vira o embedding, no formato das respostas da fase A (`teto_retrato.py`).

    Mesma ordem para o mesmo retrato, para o cache de embeddings servir aos toques repetidos.
    O texto da caixa entra no fim, como a descrição que a pessoa escreveu."""
    frases = []
    for chave, valores in retrato.valores().items():
        if chave == "silhueta":
            frases.append("parecia um(a): " + ", ".join(rotulo_silhueta(v) for v in valores))
            continue
        atributo, _, detalhe = chave.partition(":")
        if atributo == "parte":
            chave = f"cores_por_parte:{detalhe}"
        f = frase_da_resposta(Passo(chave, 0.0, valores))
        if f:
            frases.append(f)
    base = "Ave. " + "; ".join(frases) + "." if frases else "Ave."
    texto = (retrato.texto or "").strip()
    return f"{base} {texto}" if texto else base
