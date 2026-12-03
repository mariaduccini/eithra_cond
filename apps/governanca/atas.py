"""Leitura das decisões registradas nas atas.

Módulo de funções puras, como o da assembleia: dado um item, ele diz quanto foi
aprovado, quanto já foi arrecadado e quanto já foi pago, cruzando com os
balanços confirmados. Nada é guardado aqui — tudo é calculado na hora, e por
isso os números nunca ficam velhos.

O cruzamento com o dinheiro é deliberadamente conservador. O arrecadado só soma
a receita cuja descrição casa com a chave que a gestão escreveu, dentro da
janela de competências do item. O pago só soma o que foi ligado à mão. O que não
foi reconhecido fica de fora, e a diferença aparece para alguém olhar.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from apps.balancos.constants import StatusBalanco
from apps.balancos.contratos import de_dicionario_validado
from apps.balancos.correcoes import despesas_efetivas
from apps.balancos.models import BalancoMensal
from apps.balancos.normalizadores import chave_de_comparacao, texto_para_decimal

from .constants import (
    SITUACOES_EM_ACOMPANHAMENTO,
    SituacaoAta,
    TipoItemAta,
)


def _zero() -> Decimal:
    """O zero dos valores de dinheiro, com a escala do domínio."""
    return Decimal("0.00")


# A taxa extra pode vir escrita no nome da conta ou marcada, na leitura, sob o
# grupo EXTRAORDINÁRIA — que é o que não é a cota ordinária nem o fundo de
# reserva. Os dois nomes valem, e o grupo vale sozinho.
TERMOS_TAXA_EXTRA = ("taxa extra", "cota extra")
GRUPO_TAXA_EXTRA = "extraordinaria"


def _primeiro_do_mes(competencia: date) -> date:
    """A competência como o balanço a guarda: sempre no primeiro dia."""
    return competencia.replace(day=1)


def _soma_meses(competencia: date, meses: int) -> date:
    """A competência ``meses`` à frente, sempre no primeiro dia do mês."""
    total = competencia.month - 1 + meses
    ano = competencia.year + total // 12
    mes = total % 12 + 1
    return date(ano, mes, 1)


def janela_do_item(item) -> list[date]:
    """As competências que o item cobre, na ordem.

    Sem primeira competência, a janela é vazia: não há como saber quando o
    dinheiro deveria entrar. Com parcelas, a janela vai da primeira à última;
    sem parcelas, é só o mês da primeira.
    """
    if item.primeira_competencia is None:
        return []
    inicio = _primeiro_do_mes(item.primeira_competencia)
    quantidade = item.parcelas or 1
    return [_soma_meses(inicio, indice) for indice in range(quantidade)]


def _balancos_em_vigor(condominio):
    """Os balanços que valem hoje: tudo menos o substituído por versão nova."""
    return (
        BalancoMensal.objects.filter(condominio=condominio)
        .exclude(status=StatusBalanco.SUBSTITUIDO)
        .order_by("-competencia", "-versao")
    )


def _leitura_do_balanco(balanco) -> dict:
    """A leitura que o balanço confirmado guardou, já como dicionário."""
    validado = de_dicionario_validado(balanco.dados_validados)
    return validado.leitura or {}


def _receitas_do_balanco(balanco) -> list[dict]:
    """As receitas que o balanço confirmado declarou."""
    return list(_leitura_do_balanco(balanco).get("receitas") or [])


def _item_e_taxa_extra(chave: str) -> bool:
    """Diz se a chave do item é da taxa extra, que tem prazo para acabar."""
    return any(termo in chave for termo in TERMOS_TAXA_EXTRA)


def _receita_e_taxa_extra(receita: dict) -> bool:
    """Diz se a linha de receita é da taxa extra.

    Vale o nome da conta ("taxa extra", "cota extra") e o grupo do resumo: a
    leitura marca sob EXTRAORDINÁRIA tudo o que não é a cota ordinária nem o
    fundo de reserva.
    """
    descricao = (
        receita.get("descricao_normalizada")
        or receita.get("descricao_original")
        or ""
    )
    alvo = chave_de_comparacao(descricao)
    if any(termo in alvo for termo in TERMOS_TAXA_EXTRA):
        return True
    return chave_de_comparacao(receita.get("categoria_original") or "") == GRUPO_TAXA_EXTRA


def _taxa_extra_do_saldo(balanco) -> Decimal:
    """A taxa extra estimada pela variação do saldo do grupo EXTRAORDINÁRIA.

    Sem demonstrativo de receitas, o resumo financeiro traz, por grupo, o saldo
    anterior e o atual. A diferença positiva do grupo EXTRAORDINÁRIA é o que
    entrou a mais — a melhor leitura da taxa extra quando não há linha de
    receita. Negativa não é taxa extra: é saída, e vale zero.
    """
    for saldo in _leitura_do_balanco(balanco).get("saldos") or []:
        if chave_de_comparacao(saldo.get("identificacao")) == GRUPO_TAXA_EXTRA:
            anterior = texto_para_decimal(saldo.get("saldo_anterior")) or _zero()
            final = texto_para_decimal(saldo.get("saldo_final")) or _zero()
            return max(_zero(), final - anterior)
    return _zero()


def arrecadado_do_item(item) -> dict:
    """Quanto já entrou da receita que este item aprovou.

    A soma só considera a receita cuja descrição contém a chave escrita pela
    gestão — sem acento e sem maiúsculas — e só nas competências da janela do
    item. Devolve o total, o último mês com balanço e as linhas somadas.
    """
    chave = chave_de_comparacao(item.chave_receita)
    janela = janela_do_item(item)
    total = _zero()
    linhas = []
    ultimo: date | None = None
    if not chave or not janela:
        return {"total": total, "ultimo_mes": None, "linhas": []}

    taxa_extra = _item_e_taxa_extra(chave)
    competencias = set(janela)
    for balanco in _balancos_em_vigor(item.ata.condominio):
        competencia = _primeiro_do_mes(balanco.competencia)
        if competencia not in competencias:
            continue
        ultimo = competencia if ultimo is None else max(ultimo, competencia)
        achou = False
        for receita in _receitas_do_balanco(balanco):
            descricao = (
                receita.get("descricao_normalizada")
                or receita.get("descricao_original")
                or ""
            )
            if taxa_extra:
                # A taxa extra não se reconhece pelo nome que a gestão escreveu:
                # vale o grupo EXTRAORDINÁRIA do resumo e o próprio nome da conta.
                if not _receita_e_taxa_extra(receita):
                    continue
            elif chave not in chave_de_comparacao(descricao):
                continue
            valor = texto_para_decimal(receita.get("valor"))
            if valor is None:
                continue
            total += valor
            achou = True
            linhas.append(
                {
                    "competencia": competencia,
                    "descricao": receita.get("descricao_original") or descricao,
                    "valor": valor,
                    "balanco_pk": balanco.pk,
                }
            )
        if taxa_extra and not achou:
            # Sem linha de receita, a taxa extra do mês é o que o saldo do grupo
            # EXTRAORDINÁRIA cresceu. A linha fica marcada como estimada.
            estimado = _taxa_extra_do_saldo(balanco)
            if estimado > 0:
                total += estimado
                linhas.append(
                    {
                        "competencia": competencia,
                        "descricao": "Taxa extra (estimado pelo saldo do grupo)",
                        "valor": estimado,
                        "estimado": True,
                        "balanco_pk": balanco.pk,
                    }
                )

    return {"total": total, "ultimo_mes": ultimo, "linhas": linhas}


def pago_do_item(item) -> Decimal:
    """Quanto já saiu para pagar este item, pelo que foi ligado à mão."""
    from apps.balancos.models import VinculoDePagamento

    total = _zero()
    for vinculo in VinculoDePagamento.objects.filter(item_ata=item):
        total += vinculo.definido
    return total


def dinheiro_do_item(item) -> dict:
    """O resumo de dinheiro de uma aprovação: aprovado, arrecadado e pago.

    Além dos três números, devolve as três diferenças que a gestão lê: o que
    ainda falta arrecadar, o que ainda não foi usado (ou o que foi pago além do
    aprovado) e o que entrou e não foi gasto.
    """
    aprovado = item.valor_aprovado or _zero()
    arrecadado = arrecadado_do_item(item)
    pago = pago_do_item(item)
    return {
        "aprovado": item.valor_aprovado,
        "arrecadado": arrecadado["total"],
        "arrecadado_ultimo_mes": arrecadado["ultimo_mes"],
        "linhas_arrecadadas": arrecadado["linhas"],
        "pago": pago,
        "falta_arrecadar": aprovado - arrecadado["total"],
        "pago_alem": pago - aprovado,
        "ainda_nao_usado": aprovado - pago,
        "arrecadado_nao_gasto": arrecadado["total"] - pago,
    }


def contadores(condominio) -> dict:
    """Os quatro números do topo da tela de atas."""
    from .models import Ata, ItemAta

    atas = Ata.objects.filter(condominio=condominio)
    itens = ItemAta.objects.filter(ata__condominio=condominio)
    hoje = date.today()
    em_acompanhamento = itens.filter(
        situacao__in=SITUACOES_EM_ACOMPANHAMENTO
    )
    return {
        "total": atas.count(),
        "conferidas": atas.filter(situacao=SituacaoAta.CONFERIDA).count(),
        "em_aberto": em_acompanhamento.count(),
        "vencidas": em_acompanhamento.filter(prazo__lt=hoje).count(),
        "citadas_nao_localizadas": itens.filter(
            tipo=TipoItemAta.REFERENCIA, ata_citada__isnull=True
        ).count(),
    }


def _casa_com_o_termo(despesa, termo: str, termo_decimal: Decimal | None) -> bool:
    """Diz se a linha de despesa responde ao que a gestão escreveu na busca.

    Vale o texto da descrição, o nome do fornecedor ou o valor exato — a mesma
    busca serve para os três, porque a gestão nem sempre lembra por qual deles
    reconhece a linha.
    """
    if not termo:
        return True
    alvo = chave_de_comparacao(termo)
    if alvo and (
        alvo in chave_de_comparacao(despesa.get("descricao") or "")
        or alvo in chave_de_comparacao(despesa.get("fornecedor") or "")
    ):
        return True
    if termo_decimal is not None:
        valor = texto_para_decimal(despesa.get("valor"))
        if valor is not None and valor == termo_decimal:
            return True
    return False


def despesas_para_ligar(condominio, *, termo: str = "") -> list[dict]:
    """As linhas de despesa dos balanços que podem pagar um item da ata.

    Cada linha traz o balanço e o seu identificador estável, para que a ligação
    seja registrada sem ambiguidade. A linha que já paga outro item continua na
    lista, marcada com o resumo do item — a tela a mostra desabilitada, e o
    domínio recusa a segunda ligação.
    """
    from apps.balancos.models import VinculoDePagamento

    termo_decimal = texto_para_decimal(termo) if termo else None
    ligadas = {
        (str(vinculo.balanco_id), vinculo.linha_id): vinculo
        for vinculo in VinculoDePagamento.objects.filter(
            item_ata__ata__condominio=condominio
        ).select_related("item_ata")
    }

    linhas = []
    for balanco in _balancos_em_vigor(condominio):
        validado = de_dicionario_validado(balanco.dados_validados)
        leitura = dict(validado.leitura or {})
        for despesa in despesas_efetivas(leitura):
            if despesa.get("interna"):
                continue
            if not _casa_com_o_termo(despesa, termo, termo_decimal):
                continue
            valor = texto_para_decimal(despesa.get("valor"))
            if valor is None:
                continue
            ligado = ligadas.get((str(balanco.pk), despesa["id"]))
            linhas.append(
                {
                    "balanco_id": str(balanco.pk),
                    "linha_id": despesa["id"],
                    "descricao": despesa.get("descricao") or "",
                    "fornecedor": despesa.get("fornecedor") or "",
                    "valor": valor,
                    "competencia": _primeiro_do_mes(balanco.competencia),
                    "ligada_a": ligado.item_ata.resumo if ligado else "",
                    "ligada_a_pk": str(ligado.item_ata_id) if ligado else "",
                }
            )
    return linhas
