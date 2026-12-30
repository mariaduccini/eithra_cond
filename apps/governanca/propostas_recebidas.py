"""P2 — "Recebi uma proposta": a proposta que chega sem destino e espera decisão.

A proposta entra pelo arquivo, é lida como qualquer outra (serviços, condições,
total, conferências) e fica aqui até a gestão dizer para onde ela vai: uma
demanda aberta ou uma etapa de obra. O sistema sugere, por regras, os destinos
cujas palavras batem com os serviços lidos. Nada de IA aqui; nada é decidido
sozinho: a proposta só muda de lugar com o toque de quem mantém o condomínio.
"""
from __future__ import annotations

import re

from apps.demandas.models import Demanda

from .constants import SituacaoProposta, StatusProjeto, TipoItemProjeto
from .models import ProjetoItem, PropostaFornecedor
from .propostas import _normalizar

# Palavras que aparecem em quase toda proposta e não dizem para onde ela vai.
_VAZIAS = {
    "para", "como", "pelo", "pela", "entre", "sobre", "todo", "toda", "todos", "todas",
    "servico", "servicos", "execucao", "executar", "fazer", "realizar", "incluso",
    "inclusos", "material", "materiais", "mao", "obra", "unidade", "local", "geral",
    "condominio", "predio", "area", "areas", "item", "itens", "conforme",
}
LIMITE_DE_DEMANDAS = 5
LIMITE_DE_ETAPAS = 3
STATUS_DE_OBRA_ABERTA = (StatusProjeto.EM_ESTUDO, StatusProjeto.EM_ANDAMENTO, StatusProjeto.AGUARDANDO)


def sem_destino(condominio):
    """As propostas que chegaram sem destino e ainda esperam decisão."""
    return (
        PropostaFornecedor.objects.filter(
            condominio=condominio,
            projeto_item__isnull=True,
            demanda__isnull=True,
            manutencao__isnull=True,
            situacao=SituacaoProposta.RECEBIDA,
        )
        .select_related("fornecedor", "documento")
        .order_by("-criado_em")
    )


def _palavras(texto: str) -> set[str]:
    return {
        palavra
        for palavra in re.findall(r"[a-z0-9]{4,}", _normalizar(texto or ""))
        if palavra not in _VAZIAS
    }


def _palavras_da_proposta(proposta) -> set[str]:
    textos = [servico["descricao"] for servico in proposta.servicos()]
    return _palavras(" ".join(textos))


def demandas_abertas(condominio):
    return (
        Demanda.objects.filter(condominio=condominio, ativo=True)
        .abertas()
        .select_related("local")
        .order_by("titulo")
    )


def etapas_de_obras_abertas(condominio):
    return (
        ProjetoItem.objects.filter(
            projeto__condominio=condominio,
            projeto__status__in=STATUS_DE_OBRA_ABERTA,
            tipo=TipoItemProjeto.ETAPA,
        )
        .select_related("projeto")
        .prefetch_related("filhos")
        .order_by("projeto__nome", "ordem", "nome")
    )


def destinos_sugeridos(proposta, *, demandas=None, etapas=None) -> dict:
    """As demandas e as etapas cujas palavras mais batem com os serviços lidos.

    Conta as palavras em comum (sem acento, com 4 letras ou mais, sem as vazias).
    Entra quem tem pelo menos 2 em comum, ou 1 quando a proposta traz poucas
    palavras. É sugestão: a gestão escolhe.
    """
    alvo = _palavras_da_proposta(proposta)
    if not alvo:
        return {"demandas": [], "etapas": []}
    minimo = 1 if len(alvo) < 4 else 2

    pontuadas = []
    for demanda in demandas if demandas is not None else demandas_abertas(proposta.condominio):
        local = getattr(demanda.local, "nome", "") if demanda.local_id else ""
        comuns = alvo & _palavras(f"{demanda.titulo} {local}")
        if len(comuns) >= minimo:
            pontuadas.append((len(comuns), demanda))
    pontuadas.sort(key=lambda par: (-par[0], par[1].titulo))

    etapas_pontuadas = []
    for etapa in etapas if etapas is not None else etapas_de_obras_abertas(proposta.condominio):
        nomes = " ".join([etapa.projeto.nome, etapa.nome, *[filho.nome for filho in etapa.filhos.all()]])
        comuns = alvo & _palavras(nomes)
        if len(comuns) >= minimo:
            etapas_pontuadas.append((len(comuns), etapa))
    etapas_pontuadas.sort(key=lambda par: (-par[0], par[1].projeto.nome))

    return {
        "demandas": [demanda for _, demanda in pontuadas[:LIMITE_DE_DEMANDAS]],
        "etapas": [etapa for _, etapa in etapas_pontuadas[:LIMITE_DE_ETAPAS]],
    }
