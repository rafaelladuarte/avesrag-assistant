"""Do retrato às candidatas (plano_retrato.md §3.4).

`ServicoRetrato.candidatas` monta a frase do retrato (o vetor, pelo cache de embeddings), busca
com o ranking do retrato, escolhe a próxima parte que mais separa as primeiras
(`perguntas.escolher`) e devolve, de cada candidata, só o que a tela mostra: nome, foto, os
motivos legíveis e, nas primeiras, o mini-retrato (as cores por parte da ficha e a silhueta).
O LLM não aparece aqui: as sugestões do `c04` chegam prontas (`sugeridas`), quando a pessoa
escreveu na caixa.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pymongo.database import Database

from avesrag_assistant.api.especies import fotos
from avesrag_assistant.busca.modelos import (
    DIMENSOES_BICO,
    AtributosObservados,
    Candidata,
    Consulta,
    DetalheAtributo,
)
from avesrag_assistant.busca.pontuacao import Ranking, pontuar
from avesrag_assistant.busca.retriever import buscar, carregar_fichas
from avesrag_assistant.comum.modelos import Atributos
from avesrag_assistant.comum.regras_silhueta import RegrasSilhueta
from avesrag_assistant.comum.vocabulario import RegrasBico, Vocabulario
from avesrag_assistant.conversa.perguntas import escolher
from avesrag_assistant.retrato.config import ConfigRetrato
from avesrag_assistant.retrato.modelos import Retrato, frase, validar_retrato


@dataclass
class Resultado:
    candidatas: list[dict[str, Any]]
    sugerida: str | None  # a chave da tela: "parte:peito", "tamanho", "bico:curvatura", ...
    top: list[str] = field(default_factory=list)  # species_id das candidatas, na ordem


def chave_da_tela(chave: str) -> str:
    """A chave de `perguntas` ("cores_por_parte:peito") no formato da tela ("parte:peito")."""
    atributo, _, detalhe = chave.partition(":")
    return f"parte:{detalhe}" if atributo == "cores_por_parte" else chave


@dataclass
class ServicoRetrato:
    db: Database
    config: ConfigRetrato
    ranking: Ranking
    vocabulario: Vocabulario
    regras_bico: RegrasBico
    silhueta: RegrasSilhueta
    vetor: Callable[[str], list[float]]

    # -- a configuração que a página lê ----------------------------------------

    def opcoes(self) -> dict[str, Any]:
        """Tudo o que a tela oferece, com os rótulos em português (`GET /api/retrato/config`)."""
        r = self.config.rotulos
        voc = self.vocabulario
        marcas = voc.arquivo.atributos["marcas"].valores
        return {
            "versao": self.config.versao,
            "minimo_visuais": self.config.minimo_visuais,
            "apresentadas": self.config.apresentadas,
            "maximo_cores": 2,
            "caracteres_texto": self.config.texto.caracteres,
            "tamanhos": [{"id": v, "rotulo": r.tamanho[v]} for v in voc.valores("tamanho")],
            "silhuetas": [
                {"id": v, "rotulo": self.silhueta.rotulo(v)} for v in self.silhueta.valores()
            ],
            "partes": [{"id": p, "rotulo": r.partes[p]} for p in voc.partes()],
            # a cor concordando com a parte, para os botões das partes ("Cabeça: preta")
            "concordancia": self.config.concordancia.model_dump(),
            "cores": list(voc.valores(voc.arquivo.cores_por_parte.cor)),
            "marcas": [
                {
                    "id": v,
                    "rotulo": r.marcas[v],
                    "grupo": marcas[v].grupo,
                    "descricao": marcas[v].descricao,
                }
                for v in voc.valores("marcas")
            ],  # fmt: skip
            "grupos_marcas": [{"id": g, "rotulo": t} for g, t in r.grupos_marcas.items()],
            "caudas": [{"id": v, "rotulo": t} for v, t in r.cauda.items()],
            "forma_cauda": [{"id": v, "rotulo": t} for v, t in r.forma_cauda.items()],
            "bico": [
                {
                    "dimensao": d,
                    "rotulo": r.dimensoes_bico[d],
                    "valores": [{"id": v, "rotulo": t} for v, t in r.bico[d].items()],
                }
                for d in DIMENSOES_BICO
            ],  # fmt: skip
        }

    # -- as candidatas -------------------------------------------------------------

    def frase(self, retrato: Retrato) -> str:
        return frase(retrato, self.silhueta.rotulo)

    def candidatas(
        self, retrato: Retrato, atributos: AtributosObservados, sugeridas: Sequence[str] = ()
    ) -> Resultado:
        texto = self.frase(retrato)
        consulta = Consulta.model_construct(descricao=texto, atributos=atributos, recusadas=[])
        cfg = self.config
        k = max(cfg.candidatas, cfg.sugestao.candidatas)
        achadas = buscar(
            self.db, consulta, self.vetor(texto), self.ranking, self.regras_bico, cfg.modo,
            k=k, sugeridas=list(sugeridas),
        )  # fmt: skip
        fichas = carregar_fichas(self.db, [c.species_id for c in achadas], self.ranking.fichas)
        sugerida = None
        if retrato.itens():
            escolha = escolher(
                [(c.nota_final, fichas[c.species_id].atributos) for c in achadas
                 if c.species_id in fichas],
                atributos, cfg.perguntas(), self.regras_bico,
            )  # fmt: skip
            sugerida = chave_da_tela(escolha.pergunta.chave) if escolha else None
        mostradas = achadas[: cfg.candidatas]
        if retrato.visuais() < cfg.minimo_visuais:
            return Resultado([], sugerida, [c.species_id for c in mostradas])
        imagens = fotos(self.db, [c.species_id for c in mostradas])
        saida = []
        for i, c in enumerate(mostradas):
            ficha = fichas.get(c.species_id)
            mini = (
                self.mini_retrato(ficha.atributos)
                if ficha is not None and i < cfg.mini_retratos
                else None
            )
            saida.append(self._candidata(c, imagens.get(c.species_id), mini))
        return Resultado(saida, sugerida, [c.species_id for c in mostradas])

    def conferir(self, retrato: dict[str, Any], species_id: str) -> tuple[list[str], list[str]]:
        """Os itens do retrato que bateram e os que conflitaram com a ficha da espécie, como
        "atributo:valor" (sem dado na ficha não conta). Sem a ficha, nada."""
        _, atributos = validar_retrato(retrato, self.vocabulario, self.regras_bico, self.silhueta)
        fichas = carregar_fichas(self.db, [species_id], self.ranking.fichas)
        if species_id not in fichas:
            return [], []
        bateram, conflitaram = [], []
        for d in pontuar(atributos, fichas[species_id].atributos, self.ranking, self.regras_bico):
            bateram += [f"{d.atributo}:{v}" for v in d.bateram]
            conflitaram += [f"{d.atributo}:{v}" for v in d.conflitaram]
        return bateram, conflitaram

    def mini_retrato(self, ficha: Atributos) -> dict[str, Any]:
        """A pintura da ficha: as cores por parte (até 2, na ordem da ficha) e a silhueta."""
        partes: dict[str, list[str]] = {}
        for item in ficha.cores_por_parte or []:
            cores = partes.setdefault(item.parte, [])
            if item.cor not in cores and len(cores) < 2:
                cores.append(item.cor)
        return {"silhueta": (ficha.silhueta or ["passarinho"])[0], "partes": partes}

    def _candidata(
        self, c: Candidata, foto: Mapping[str, str] | None, mini: dict[str, Any] | None
    ) -> dict[str, Any]:
        bate, conflita = [], []
        for d in c.detalhes:
            bate += [self.rotulo(d, v) for v in d.bateram]
            conflita += [self.rotulo(d, v) for v in d.conflitaram]
        return {
            "species_id": c.species_id,
            "nome": c.nome,
            "nome_cientifico": c.nome_cientifico,
            "foto": dict(foto) if foto else None,
            "bate": bate,
            "conflita": conflita,
            "mini": mini,
        }

    def rotulo(self, d: DetalheAtributo, valor: str) -> str:
        """O motivo legível de um item da pontuação ("peito amarelo", "bico curto", ...)."""
        r = self.config.rotulos
        detalhe, _, v = valor.partition(":")
        nome = d.atributo
        if nome == "cores_por_parte":
            cor = self.config.concordancia.cor(detalhe, v)
            return f"{r.partes.get(detalhe, detalhe).lower()} {cor}"
        if nome == "bico":
            return f"bico {r.bico.get(detalhe, {}).get(v, v)}"
        if nome == "forma":
            return f"cauda {r.forma_cauda.get(v, v)}"
        if nome == "tamanho":
            return " ou ".join(r.tamanho_curto.get(t, t) for t in valor.split("/"))
        if nome == "silhueta":
            return "parece " + " ou ".join(self.silhueta.rotulo(s) for s in valor.split("/"))
        if nome == "marcas":
            return r.marcas.get(valor, valor)
        if nome == "cauda":
            return f"cauda {r.cauda.get(valor) or r.forma_cauda.get(valor) or valor}"
        return valor
