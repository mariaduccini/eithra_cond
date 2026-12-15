"""85 — A ficha do projeto que abre por cima da assembleia, sem sair da tela.

Mostra o que o morador pode ver: situação, período, valores (previsto,
contratado, pago), andamento, etapas com as entregas e quantas demandas o
projeto resolve. Nunca a observação interna, o responsável, o histórico do
banco nem número de apartamento. Só leitura; nada é gravado.
"""
from __future__ import annotations

import re

from decimal import Decimal

from apps.governanca.assembleia_tela import sem_unidade
from apps.governanca.constants import StatusProjeto, TipoItemProjeto
from apps.governanca.models import Projeto

LIMITE_DE_DEMANDAS = 8
ZERO = Decimal("0")


def _moeda(valor) -> str:
    if valor is None or valor == ZERO:
        return "—"
    texto = f"{abs(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"−R$ {texto}" if valor < 0 else f"R$ {texto}"


def _data(valor) -> str:
    return f"{valor:%d/%m/%Y}" if valor else ""


def _pago_do_item(item) -> Decimal:
    try:
        from apps.balancos import vinculos

        return vinculos.pago_do_projeto_item(item) or ZERO
    except Exception:
        return ZERO


def _pago_do_projeto(projeto) -> Decimal:
    try:
        from apps.balancos import vinculos

        return vinculos.pago_do_projeto(projeto) or ZERO
    except Exception:
        return ZERO


def ficha(projeto) -> dict:
    """O projeto no recorte do telão."""
    itens = list(projeto.itens.order_by("ordem", "nome"))
    etapas, entregas_por_etapa, soltas = [], {}, []
    for item in itens:
        if item.tipo == TipoItemProjeto.ETAPA:
            etapas.append(item)
        elif item.parent_id:
            entregas_por_etapa.setdefault(item.parent_id, []).append(item)
        else:
            soltas.append(item)

    def _valor(item) -> Decimal:
        """O valor da linha: o contratado; sem contratado, o previsto."""
        if item.valor_contratado is not None:
            return item.valor_contratado
        return item.valor_previsto or ZERO

    def _entrega(item) -> dict:
        return {
            "nome": sem_unidade(item.nome),
            "situacao": item.get_status_display(),
            "feita": item.status == StatusProjeto.CONCLUIDO,
            "cancelada": item.status == StatusProjeto.CANCELADO,
            "valor": _moeda(_valor(item)),
            "pago": _moeda(_pago_do_item(item)),
        }

    linhas_de_etapa = []
    for etapa in etapas:
        entregas = [e for e in entregas_por_etapa.get(etapa.pk, []) if e.status != StatusProjeto.CANCELADO]
        subtotal = _valor(etapa) if etapa.valor_contratado is not None or etapa.valor_previsto is not None else ZERO
        subtotal += sum((_valor(e) for e in entregas), ZERO)
        linhas_de_etapa.append({
            "nome": sem_unidade(etapa.nome),
            "situacao": etapa.get_status_display(),
            "feita": etapa.status == StatusProjeto.CONCLUIDO,
            "valor": _moeda(subtotal),
            "pago": _moeda(_pago_do_item(etapa)),
            "entregas": [_entrega(e) for e in entregas],
        })
    if soltas:
        linhas_de_etapa.append({
            "nome": "Outros itens",
            "situacao": "",
            "feita": False,
            "valor": _moeda(sum((_valor(e) for e in soltas if e.status != StatusProjeto.CANCELADO), ZERO)),
            "pago": "—",
            "entregas": [_entrega(e) for e in soltas if e.status != StatusProjeto.CANCELADO],
        })

    demandas = [
        sem_unidade(vinculo.demanda.titulo)
        for vinculo in projeto.demandas_vinculadas.select_related("demanda")
    ]
    periodo = ""
    if projeto.data_inicio or projeto.data_prevista_fim:
        periodo = " → ".join(p for p in (_data(projeto.data_inicio), _data(projeto.data_prevista_fim)) if p)

    return {
        "id": str(projeto.pk),
        "nome": sem_unidade(projeto.nome),
        "codigo": projeto.identificacao,
        "situacao": projeto.get_status_display(),
        "periodo": periodo,
        "descricao": sem_unidade(projeto.descricao or ""),
        "previsto": _moeda(projeto.previsto_total),
        "contratado": _moeda(projeto.contratado_total),
        "pago": _moeda(_pago_do_projeto(projeto)),
        "progresso": projeto.progresso,
        "entregas_feitas": projeto.entregas_concluidas,
        "entregas_total": projeto.total_de_entregas,
        "etapas": linhas_de_etapa,
        "demandas": demandas[:LIMITE_DE_DEMANDAS],
        "demandas_total": len(demandas),
        "demandas_resto": max(0, len(demandas) - LIMITE_DE_DEMANDAS),
    }


MARCA_DO_PREDIO = re.compile(r"^\s*\[pr[ée]dio\]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)


def locais_marcados(projeto) -> list[str]:
    """Os locais em que a síndica pôs o projeto: linhas "[prédio] <local>" na observação."""
    return [achado.strip() for achado in MARCA_DO_PREDIO.findall(projeto.observacao or "") if achado.strip()]


def obras_no_predio(condominio) -> list[dict]:
    """Só os projetos que a síndica escolheu mostrar no desenho, com a ficha de cada um.

    A escolha é uma linha "[prédio] Piscina" na observação do projeto (que nunca
    aparece no telão). Sem a linha, o projeto não aparece no desenho.
    """
    obras = []
    consulta = Projeto.objects.filter(
        condominio=condominio, observacao__iregex=r"\[pr[ée]dio\]"
    ).exclude(status=StatusProjeto.CANCELADO)
    for projeto in consulta.order_by("nome"):
        locais = locais_marcados(projeto)
        if locais:
            obras.append({**ficha(projeto), "locais": locais})
    return obras
