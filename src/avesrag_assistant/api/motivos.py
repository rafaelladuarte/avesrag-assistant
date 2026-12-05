"""O que bateu e o que não bateu em cada candidata da conversa, em palavras (plano das telas).

A conversa guardava só o nome de cada atributo ("cores de cada parte, bico") e os cinco cartões
diziam quase o mesmo. Agora o orquestrador guarda cada valor como `atributo|valor`
(`CandidataApresentada.itens_bate`) e aqui ele vira o motivo legível: "barriga amarela",
"bico curto", "máscara". Os atributos que o retrato também tem usam o mesmo rótulo do retrato
(`ServicoRetrato.rotulo`, com a concordância de gênero do `config/retrato.yaml`); os outros, o
texto do vocabulário (`exibir`).
"""

from __future__ import annotations

from collections.abc import Callable

from avesrag_assistant.api.exibicao import exibir
from avesrag_assistant.conversa.orquestrador import ROTULOS

Rotular = Callable[[str, str], str]
SEPARADOR = "|"
DO_RETRATO = {"cores_por_parte", "bico", "tamanho", "marcas", "cauda", "forma", "silhueta"}
MAXIMO = 6  # um cartão com mais motivos que isso não se lê


def item(atributo: str, valor: str) -> str:
    return f"{atributo}{SEPARADOR}{valor}"


def rotulo_simples(atributo: str, valor: str) -> str:
    """Sem o retrato: o texto do vocabulário, com o nome da parte ou do atributo quando ajuda."""
    detalhe, _, v = valor.partition(":")
    if atributo == "cores_por_parte":  # sem a concordância do retrato: "barriga: amarelo"
        return f"{exibir(detalhe)}: {exibir(v)}"
    if atributo == "bico":
        return f"bico {exibir(v)}"
    if atributo == "tamanho":
        return "tamanho " + " ou ".join(exibir(t) for t in valor.split("/"))
    if atributo in ("cauda", "forma"):
        return f"cauda {exibir(valor)}"
    if atributo in ("cores", "marcas"):
        return exibir(valor)
    return f"{ROTULOS.get(atributo, atributo)}: {exibir(valor)}"


def rotulador(rotulo_retrato: Rotular | None) -> Rotular:
    if rotulo_retrato is None:
        return rotulo_simples

    def rotular(atributo: str, valor: str) -> str:
        if atributo in DO_RETRATO:
            return rotulo_retrato(atributo, valor)
        return rotulo_simples(atributo, valor)

    return rotular


def motivos(itens: list[str], rotular: Rotular) -> list[str]:
    """Os itens `atributo|valor` em texto, sem repetir e sem a cor solta que uma parte já diz
    ("amarelo" some quando "barriga amarela" está na lista)."""
    pares = [i.partition(SEPARADOR)[::2] for i in itens if SEPARADOR in i]
    cores_das_partes = {v.partition(":")[2] for a, v in pares if a == "cores_por_parte"}
    saida: list[str] = []
    for atributo, valor in pares:
        if atributo == "cores" and valor in cores_das_partes:
            continue
        texto = rotular(atributo, valor)
        if texto not in saida:
            saida.append(texto)
    return saida[:MAXIMO]
