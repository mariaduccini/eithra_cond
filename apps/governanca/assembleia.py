"""O plano da assembleia: quanto custa manter o prédio e fazer o que foi pedido.

A tela da assembleia responde três perguntas, nesta ordem: como estão as contas
hoje, o que precisa ser feito, e quanto a taxa precisa subir no mínimo para cada
nível de plano. Nenhuma delas é conta nova guardada em algum lugar — todas saem
dos balanços já confirmados, dos projetos em aberto e da convenção do prédio,
lidas na hora.

Três decisões governam este arquivo:

- **Obra não é custo do mês.** Uma despesa extraordinária (AVCB, imobilizado,
  serviço emergencial, reparo, laudo) entra como projeto, e por isso sai da
  despesa recorrente: somá-la ao custo do dia a dia assustaria sem motivo.
- **Taxa extra é receita que acaba.** Ela não pode sustentar o dia a dia; o que
  a assembleia mostra é o que fecha sem ela e sem as obras.
- **O caixa não paga tudo.** A reserva mínima de um mês de despesa fica
  intocada, e só o caixa utilizável abate o que precisa ser feito — primeiro as
  críticas, depois o resto.

Tudo é ``Decimal``: um centavo perdido em arredondamento binário apareceria
depois como divergência de total, e a assembleia perderia o sentido.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

from apps.balancos.categorias import eh_movimentacao_interna
from apps.balancos.contratos import de_dicionario_validado
from apps.balancos.correcoes import despesas_efetivas
from apps.balancos.models import BalancoMensal
from apps.balancos.normalizadores import chave_de_comparacao
from apps.comunidade.models import Unidade
from apps.demandas.constants import OrigemDemanda, StatusDemanda
from apps.demandas.models import Demanda

from .constants import ClasseProjeto, FonteDoValor, StatusProjeto
from .models import Projeto, ProjetoDemanda

ZERO = Decimal("0")
CENTAVO = Decimal("0.01")
REAL = Decimal("1")

# A base olha os últimos doze meses: é o suficiente para a média não depender de
# um mês atipico, e curto o bastante para refletir o custo de hoje.
MESES_DE_BASE = 12
# O resultado recente olha só os três últimos meses, porque o custo mudou em
# 2026: o que vale é o pior entre a média longa e a recente.
MESES_RECENTES = 3
PRAZOS = (12, 18, 24)
PRAZO_PADRAO = 12

# O que a assembleia trata como obra ou serviço extraordinário — o que não é
# custo do mês, e sim um projeto. A comparação ignora acento e caixa. O prefixo
# pega "SERVIÇOS EMERGENCIAIS - HIDRÁULICA"; o termo pega "OBRA - REPARO" e
# "LAUDOS" em qualquer posição. "MÃO-DE-OBRA TERCEIRIZADA" não casa: é pessoal,
# não obra.
PREFIXOS_EXTRAORDINARIOS = ("avcb", "imobilizado", "servicos emergenciais")
TERMOS_EXTRAORDINARIOS = (
    "obra reparo",
    "laudos",
    # Subgrupos que a leitura do condomínio trata como obra: consertar e comprar
    # equipamento não é custo do dia a dia.
    "reparos e consertos",
    "aquisicao de equipamento",
)

# A receita que acaba: sustentar o dia a dia com ela seria contar com um dinheiro
# que já tem data para sair. Vale o nome ("taxa extra", "cota extra") e o grupo
# do resumo — a leitura de receitas marca o grupo EXTRAORDINÁRIA.
TERMOS_TAXA_EXTRA = ("taxa extra", "cota extra")
GRUPO_TAXA_EXTRA = "extraordinaria"

# Situações que ainda pedem dinheiro. Concluído já foi pago; cancelado não vai
# acontecer. Em andamento entra só pelo que falta contratar.
STATUS_QUE_ENTRAM = (
    StatusProjeto.EM_ESTUDO,
    StatusProjeto.EM_ANDAMENTO,
    StatusProjeto.AGUARDANDO,
)

TITULOS_DAS_CLASSES = (
    (ClasseProjeto.CRITICA, "Críticas"),
    (ClasseProjeto.NECESSARIA, "Necessárias"),
    (ClasseProjeto.MELHORIA, "Melhorias gerais"),
    (ClasseProjeto.PEDIDO, "Pedidos dos moradores"),
)


# -- Leitura de valor -----------------------------------------------------------


def _decimal(valor) -> Decimal:
    """Lê um valor do contrato como ``Decimal``. Vazio é zero, nunca erro."""
    if valor is None or valor == "":
        return ZERO
    if isinstance(valor, Decimal):
        return valor
    try:
        return Decimal(str(valor))
    except (InvalidOperation, ValueError):
        return ZERO


def _media(valores) -> Decimal:
    """A média aritmética dos valores. Sem valor nenhum, zero."""
    lista = list(valores)
    if not lista:
        return ZERO
    return sum(lista, ZERO) / Decimal(len(lista))


def _arredonda_para_cima(valor: Decimal) -> Decimal:
    """O valor arredondado para cima ao real — o que cabe no boleto inteiro."""
    return valor.quantize(REAL, rounding=ROUND_CEILING)


def _arredonda_centavos(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


# -- Fração ideal ---------------------------------------------------------------


@dataclass(frozen=True)
class FracoesConferidas:
    """Como está o rateio do prédio: quantas unidades e se a soma fecha."""

    unidades_ativas: int = 0
    com_fracao: int = 0
    soma: Decimal = ZERO
    completa: bool = False


def fracoes_conferidas(condominio) -> FracoesConferidas:
    """Confere as frações ideais das unidades ativas.

    A fração só serve para ratear quando existe em todas as unidades e a soma
    fecha em um. Faltando uma, ratear por fração daria boleto errado — e é por
    isso que a tela avisa antes de mostrar qualquer número.
    """
    ativas = list(Unidade.objects.do_condominio(condominio).ativas())
    if not ativas:
        return FracoesConferidas()
    com_fracao = [u.fracao_ideal for u in ativas if u.fracao_ideal is not None]
    soma = sum(com_fracao, ZERO)
    completa = (
        len(com_fracao) == len(ativas)
        and Decimal("0.999") <= soma <= Decimal("1.001")
    )
    return FracoesConferidas(
        unidades_ativas=len(ativas),
        com_fracao=len(com_fracao),
        soma=soma,
        completa=completa,
    )


def _menor_taxa_ordinaria(condominio, arrecadacao: Decimal) -> Decimal | None:
    """A taxa da menor unidade — o que a isenção da síndica desconta.

    Com frações, a menor taxa é a menor fração aplicada à arrecadação; sem
    frações, é o rateio igual entre as unidades ativas.
    """
    ativas = list(Unidade.objects.do_condominio(condominio).ativas())
    fracoes = [u.fracao_ideal for u in ativas if u.fracao_ideal is not None]
    if fracoes:
        return _arredonda_centavos(min(fracoes) * arrecadacao)
    if ativas:
        return _arredonda_centavos(arrecadacao / Decimal(len(ativas)))
    return None


def arrecadacao_efetiva(condominio) -> Decimal | None:
    """O que a taxa arrecada de fato por mês, já sem a cota isenta.

    É o denominador do percentual de aumento. Sem arrecadação informada, não há
    percentual a mostrar — só o valor em reais.
    """
    arrecadacao = getattr(condominio, "arrecadacao_ordinaria_mensal", None)
    if arrecadacao is None:
        return None
    if not getattr(condominio, "isencao_sindica", False):
        return arrecadacao
    menor = _menor_taxa_ordinaria(condominio, arrecadacao)
    if menor is None:
        return arrecadacao
    return arrecadacao - menor


def percentual_de_aumento(valor_mensal: Decimal, arrecadacao: Decimal | None) -> Decimal | None:
    """O aumento em porcentagem da arrecadação efetiva. Sem arrecadação, nada."""
    if arrecadacao is None or arrecadacao <= ZERO:
        return None
    return _arredonda_centavos(valor_mensal / arrecadacao * Decimal("100"))


# -- Base financeira ------------------------------------------------------------


@dataclass(frozen=True)
class _Mes:
    """Os números de um mês de balanço, já sem movimentação interna."""

    competencia: object
    receita: Decimal
    despesa: Decimal
    taxa_extra: Decimal
    extraordinaria: Decimal
    # A taxa extra veio da variação do saldo do grupo, e não de linhas de
    # receita: a tela avisa que o número é estimado.
    taxa_extra_estimada: bool = False


@dataclass(frozen=True)
class BaseFinanceira:
    """Como as contas do condomínio estão hoje, lidas dos últimos meses."""

    meses_usados: int = 0
    receita_media: Decimal = ZERO
    despesa_media: Decimal = ZERO
    resultado_medio: Decimal = ZERO
    despesa_extraordinaria_media: Decimal = ZERO
    despesa_recorrente_media: Decimal = ZERO
    taxa_extra_media: Decimal = ZERO
    taxa_extra_recente: Decimal = ZERO
    taxa_extra_estimada: bool = False
    receita_recorrente: Decimal = ZERO
    resultado_recorrente: Decimal = ZERO
    resultado_recente: Decimal = ZERO
    caixa_atual: Decimal = ZERO
    reserva_minima: Decimal = ZERO
    caixa_utilizavel: Decimal = ZERO


def _descricao(item) -> str:
    """A descrição da linha, venha do contrato cru ou da linha efetiva."""
    return item.get("descricao_original") or item.get("descricao") or ""


def _grupo(item) -> str:
    """O agrupamento da linha, venha do contrato cru ou da linha efetiva."""
    return item.get("categoria_original") or item.get("grupo") or ""


def _valor(item) -> Decimal:
    return _decimal(item.get("valor"))


def _linha_interna(item) -> bool:
    """Diz se a linha é dinheiro que só mudou de conta dentro do prédio."""
    return bool(item.get("interna")) or eh_movimentacao_interna(
        _descricao(item),
        item.get("descricao_normalizada"),
        _grupo(item),
    )


def _eh_extraordinaria(item) -> bool:
    """Diz se a linha é obra ou serviço extraordinário — projeto, não custo.

    Vale a natureza efetiva ("extraordinária") e, quando ela não decidiu, o nome
    do agrupamento e da descrição: AVCB, imobilizado, laudo, reparos e consertos,
    aquisição de equipamento. "Mão-de-obra terceirizada" não casa.
    """
    if (item.get("natureza") or "") == "extraordinaria":
        return True
    for texto in (_grupo(item), _descricao(item), item.get("descricao_normalizada")):
        alvo = chave_de_comparacao(texto or "")
        if not alvo:
            continue
        if any(alvo.startswith(prefixo) for prefixo in PREFIXOS_EXTRAORDINARIOS):
            return True
        if any(termo in alvo for termo in TERMOS_EXTRAORDINARIOS):
            return True
    return False


def _eh_taxa_extra(item) -> bool:
    """Diz se a receita é da taxa extra, que tem prazo para acabar.

    Vale o nome ("taxa extra", "cota extra") e o grupo do resumo: a leitura de
    receitas marca sob EXTRAORDINÁRIA tudo o que não é a cota ordinária nem o
    fundo de reserva.
    """
    alvo = chave_de_comparacao(_descricao(item))
    if any(termo in alvo for termo in TERMOS_TAXA_EXTRA):
        return True
    return chave_de_comparacao(_grupo(item)) == GRUPO_TAXA_EXTRA


def _taxa_extra_do_saldo(leitura) -> Decimal:
    """A taxa extra estimada pela variação do saldo do grupo EXTRAORDINÁRIA.

    Sem demonstrativo de receitas, o resumo financeiro traz, por grupo, o saldo
    anterior e o atual. A diferença positiva do grupo EXTRAORDINÁRIA é o que
    entrou a mais — a melhor leitura da taxa extra quando não há linha de
    receita. Negativa não é taxa extra: é saída, e vale zero.
    """
    for saldo in leitura.get("saldos") or []:
        if chave_de_comparacao(saldo.get("identificacao")) == GRUPO_TAXA_EXTRA:
            anterior = _decimal(saldo.get("saldo_anterior"))
            final = _decimal(saldo.get("saldo_final"))
            return max(ZERO, final - anterior)
    return ZERO


def _tem_receita_e_despesa(validado) -> bool:
    leitura = validado.leitura or {}
    return (
        validado.receitas_total is not None
        or leitura.get("receitas_total") is not None
    ) and (
        validado.despesas_total is not None
        or leitura.get("despesas_total") is not None
    )


def _balancos_do_condominio(condominio):
    """Os últimos balanços confirmados, um por mês, do mais recente para o antigo.

    Quando há mais de uma versão do mesmo mês, vale a mais nova. Um mês sem
    receita ou sem despesa informada não entra: não dá para tirar média de um
    mês que não disse os dois lados.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []
    linhas = (
        BalancoMensal.objects.filter(condominio=condominio)
        .order_by("-competencia", "-versao")
    )
    vistos = set()
    escolhidos = []
    for balanco in linhas:
        if balanco.competencia in vistos:
            continue
        vistos.add(balanco.competencia)
        if not balanco.dados_validados:
            continue
        validado = de_dicionario_validado(balanco.dados_validados)
        if not _tem_receita_e_despesa(validado):
            continue
        escolhidos.append((balanco, validado))
        if len(escolhidos) >= MESES_DE_BASE:
            break
    return escolhidos


def _metricas_do_mes(validado) -> _Mes:
    """Separa, em um mês, o recorrente da taxa extra e das obras.

    As despesas valem como a leitura as mostra hoje — com as correções da gestão
    por cima e sem o que foi marcado como "não é despesa". Sem isso, uma obra
    recategorizada ou uma linha descartada voltaria a pesar na média. Sem linha
    de receita, a taxa extra sai da variação do saldo do grupo EXTRAORDINÁRIA.
    """
    leitura = validado.leitura or {}
    receitas = leitura.get("receitas") or []
    despesas = despesas_efetivas(leitura)

    receita_total = _decimal(validado.receitas_total)
    despesa_total = _decimal(validado.despesas_total)

    interna_receita = sum((_valor(r) for r in receitas if _linha_interna(r)), ZERO)
    interna_despesa = sum((_valor(d) for d in despesas if _linha_interna(d)), ZERO)
    estimada = False
    if receitas:
        taxa_extra = sum(
            (
                _valor(r)
                for r in receitas
                if not _linha_interna(r) and _eh_taxa_extra(r)
            ),
            ZERO,
        )
    else:
        taxa_extra = _taxa_extra_do_saldo(leitura)
        estimada = taxa_extra > ZERO
    extraordinaria = sum(
        (
            _valor(d)
            for d in despesas
            if not _linha_interna(d) and _eh_extraordinaria(d)
        ),
        ZERO,
    )
    return _Mes(
        competencia=validado.competencia,
        receita=receita_total - interna_receita,
        despesa=despesa_total - interna_despesa,
        taxa_extra=taxa_extra,
        extraordinaria=extraordinaria,
        taxa_extra_estimada=estimada,
    )


def _resultado_recorrente_de(meses) -> Decimal:
    """O que sobra por mês num conjunto de meses, sem taxa extra nem obras."""
    if not meses:
        return ZERO
    receita = _media(m.receita - m.taxa_extra for m in meses)
    despesa = _media(m.despesa - m.extraordinaria for m in meses)
    return receita - despesa


def _taxa_extra_recente(meses, taxa_extra_media: Decimal) -> Decimal:
    """O ritmo recente da taxa extra, para o boleto comparado ao de hoje.

    A média de doze meses dilui a taxa extra pelos meses anteriores a ela
    começar. Quando já há pelo menos três meses com taxa extra, vale a média
    dos três mais recentes que a tiveram; antes disso, a média de sempre.
    ``meses`` vem do mais recente para o mais antigo.
    """
    com_extra = [m.taxa_extra for m in meses if m.taxa_extra > ZERO]
    if len(com_extra) >= MESES_RECENTES:
        return _media(com_extra[:MESES_RECENTES])
    return taxa_extra_media


def base_financeira(condominio) -> BaseFinanceira:
    """Como o condomínio fecha o mês, e com quanto caixa pode contar.

    A folga recomendada é um mês de despesa do dia a dia (sem obras e
    extraordinárias): é o que se guarda para não depender de sorte. Só o que
    passa dela pode abater o que precisa ser feito.
    """
    escolhidos = _balancos_do_condominio(condominio)
    if not escolhidos:
        return BaseFinanceira()
    meses = [_metricas_do_mes(validado) for _, validado in escolhidos]

    receita_media = _media(m.receita for m in meses)
    despesa_media = _media(m.despesa for m in meses)
    taxa_extra_media = _media(m.taxa_extra for m in meses)
    extraordinaria_media = _media(m.extraordinaria for m in meses)

    receita_recorrente = receita_media - taxa_extra_media
    despesa_recorrente = despesa_media - extraordinaria_media

    _, ultimo = escolhidos[0]
    caixa_atual = (
        _decimal(ultimo.saldo_anterior)
        + _decimal(ultimo.receitas_total)
        - _decimal(ultimo.despesas_total)
    )
    reserva_minima = max(ZERO, despesa_recorrente)  # folga recomendada: um mês do dia a dia, sem obras

    return BaseFinanceira(
        meses_usados=len(meses),
        receita_media=receita_media,
        despesa_media=despesa_media,
        resultado_medio=receita_media - despesa_media,
        despesa_extraordinaria_media=extraordinaria_media,
        despesa_recorrente_media=despesa_recorrente,
        taxa_extra_media=taxa_extra_media,
        taxa_extra_recente=_taxa_extra_recente(meses, taxa_extra_media),
        taxa_extra_estimada=any(m.taxa_extra_estimada for m in meses),
        receita_recorrente=receita_recorrente,
        resultado_recorrente=receita_recorrente - despesa_recorrente,
        resultado_recente=_resultado_recorrente_de(meses[:MESES_RECENTES]),
        caixa_atual=caixa_atual,
        reserva_minima=reserva_minima,
        caixa_utilizavel=max(ZERO, caixa_atual - reserva_minima),
    )


def balancos_usados(condominio) -> tuple[dict, ...]:
    """Os balanços que a base usou, para a assembleia abrir no toque.

    É a mesma lista que alimenta a média: competência, receita, despesa e a
    chave do balanço, para a tela ligar ao mês que sustentou o número.
    """
    linhas = []
    for balanco, validado in _balancos_do_condominio(condominio):
        linhas.append(
            {
                "competencia": balanco.competencia,
                "receita": _decimal(validado.receitas_total),
                "despesa": _decimal(validado.despesas_total),
                "balanco_pk": balanco.pk,
            }
        )
    return tuple(linhas)


@dataclass(frozen=True)
class BarraDaFalta:
    """Uma barra do gráfico "de onde vem a falta"."""

    rotulo: str
    valor: Decimal
    sinal: str


def onde_vem_a_falta(base: BaseFinanceira) -> tuple[BarraDaFalta, ...]:
    """As barras que mostram de onde vem o resultado do mês.

    O dia a dia é o que fecha sem a taxa extra e sem as obras; a taxa extra
    entra como alívio; as obras e extraordinários saem; e o resultado é a soma
    das três — o mesmo número que a média já mostra, aberto em partes.
    """
    if not base.meses_usados:
        return ()
    return (
        BarraDaFalta("Dia a dia", base.resultado_recorrente, ""),
        BarraDaFalta("Taxa extra", base.taxa_extra_media, "+"),
        BarraDaFalta(
            "Obras e extraordinários", -base.despesa_extraordinaria_media, "−"
        ),
        BarraDaFalta("Resultado", base.resultado_medio, ""),
    )


# Meses de antecedência com que a assembleia avisa que a taxa extra vai acabar.
MESES_DE_ANTECEDENCIA = 6

MESES_ABREVIADOS = (
    "",
    "jan",
    "fev",
    "mar",
    "abr",
    "mai",
    "jun",
    "jul",
    "ago",
    "set",
    "out",
    "nov",
    "dez",
)


@dataclass(frozen=True)
class AvisoDaTaxaExtra:
    """O aviso âmbar: a taxa extra acaba e a falta do dia a dia fica descoberta."""

    mes_ano: str
    falta: Decimal


def _soma_meses(referencia: date, meses: int) -> date:
    """A data ``meses`` à frente, no primeiro dia do mês."""
    total = referencia.month - 1 + meses
    ano = referencia.year + total // 12
    mes = total % 12 + 1
    return date(ano, mes, 1)


def aviso_da_taxa_extra(condominio, base: BaseFinanceira) -> AvisoDaTaxaExtra | None:
    """O aviso quando a taxa extra acaba em até seis meses.

    A taxa extra não pode sustentar o dia a dia. Quando ela tem data para
    terminar, e essa data está próxima, a assembleia diz o que fica descoberto:
    a falta do dia a dia, sem o reajuste. Sem data, sem falta ou fora do prazo,
    não há aviso.
    """
    termina = getattr(condominio, "taxa_extra_termina_em", None)
    if termina is None or not base.meses_usados:
        return None
    hoje = date.today()
    if not (hoje <= termina <= _soma_meses(hoje, MESES_DE_ANTECEDENCIA)):
        return None
    falta = max(ZERO, -base.resultado_recorrente)
    if falta <= ZERO:
        return None
    return AvisoDaTaxaExtra(
        mes_ano=f"{MESES_ABREVIADOS[termina.month]}/{termina.year}",
        falta=falta,
    )


# -- A escada -------------------------------------------------------------------


@dataclass(frozen=True)
class Degrau:
    """Um nível de plano: o que se faz e quanto isso custa por mês."""

    numero: int
    titulo: str
    total_do_plano: Decimal
    valor_mensal: Decimal
    percentual: Decimal | None


def escada(
    *,
    base: BaseFinanceira,
    criticas: Decimal,
    necessarias: Decimal,
    melhorias_e_pedidos: Decimal,
    arrecadacao: Decimal | None = None,
    prazo: int = PRAZO_PADRAO,
) -> tuple[Degrau, ...]:
    """Os quatro degraus, cumulativos, para um prazo em meses.

    O primeiro degrau só equilibra as contas. Do segundo em diante, cada degrau
    soma o que falta do seu grupo, dividido pelo prazo — e o caixa utilizável
    abate primeiro as críticas, depois as necessárias, depois o resto.
    """
    divisor = Decimal(prazo) if prazo else Decimal(PRAZO_PADRAO)
    base_mensal = max(ZERO, -min(base.resultado_recorrente, base.resultado_recente))
    caixa = base.caixa_utilizavel

    sobre_criticas = max(ZERO, criticas - caixa)
    sobra_criticas = max(ZERO, caixa - criticas)
    sobre_necessarias = max(ZERO, necessarias - sobra_criticas)
    sobra_necessarias = max(ZERO, sobra_criticas - necessarias)
    sobre_melhorias = max(ZERO, melhorias_e_pedidos - sobra_necessarias)

    mensal_1 = base_mensal
    mensal_2 = mensal_1 + sobre_criticas / divisor
    mensal_3 = mensal_2 + sobre_necessarias / divisor
    mensal_4 = mensal_3 + sobre_melhorias / divisor

    return (
        Degrau(
            1,
            "Só equilibrar as contas",
            ZERO,
            mensal_1,
            percentual_de_aumento(mensal_1, arrecadacao),
        ),
        Degrau(
            2,
            "+ Críticas",
            criticas,
            mensal_2,
            percentual_de_aumento(mensal_2, arrecadacao),
        ),
        Degrau(
            3,
            "+ Necessárias",
            criticas + necessarias,
            mensal_3,
            percentual_de_aumento(mensal_3, arrecadacao),
        ),
        Degrau(
            4,
            "+ Melhorias e pedidos",
            criticas + necessarias + melhorias_e_pedidos,
            mensal_4,
            percentual_de_aumento(mensal_4, arrecadacao),
        ),
    )


# -- Quanto cada apartamento paga a mais ----------------------------------------


@dataclass(frozen=True)
class TipoDeApartamento:
    """Um grupo de unidades de mesma fração: o que elas pagariam a mais."""

    rotulo: str
    unidades: int
    fracao: Decimal | None
    aumento_mensal: Decimal
    boleto_hoje: Decimal | None = None


def aumento_por_tipo(
    condominio,
    valor_mensal: Decimal,
    *,
    taxa_extra_media: Decimal = ZERO,
    arrecadacao_efetiva: Decimal | None = None,
    arrecadacao: Decimal | None = None,
) -> tuple[TipoDeApartamento, ...]:
    """O aumento mensal por tipo de apartamento.

    Com fração completa, cada grupo é um tipo. O aumento é o percentual aplicado
    sobre a taxa que o tipo paga hoje: ``valor_mensal ÷ arrecadação efetiva ×
    (fração × arrecadação cheia)``. Assim o R$ que cada apartamento paga a mais
    bate com o percentual mostrado — inclusive quando a isenção da síndica
    diminui a arrecadação efetiva mas não a taxa cobrada. Sem arrecadação
    informada, resta o rateio direto ``valor_mensal × fração``.

    Sem fração completa, o rateio é igual — e a tela avisa que esse número não
    vale para a assembleia. Quando há taxa extra, mostra-se também o boleto
    comparado ao de hoje: o aumento menos a taxa extra proporcional à fração,
    porque ela sai do boleto quando termina.
    """
    ativas = list(Unidade.objects.do_condominio(condominio).ativas())
    if not ativas:
        return ()
    if not fracoes_conferidas(condominio).completa:
        quantidade = len(ativas)
        return (
            TipoDeApartamento(
                rotulo="Todas as unidades",
                unidades=quantidade,
                fracao=None,
                aumento_mensal=_arredonda_para_cima(valor_mensal / Decimal(quantidade)),
            ),
        )

    grupos: dict[Decimal, int] = {}
    for unidade in ativas:
        grupos[unidade.fracao_ideal] = grupos.get(unidade.fracao_ideal, 0) + 1

    # O percentual é o aumento sobre a arrecadação efetiva; a taxa do tipo é o
    # que ele paga hoje, com a arrecadação cheia. Sem uma das duas, o aumento
    # volta ao rateio direto sobre a arrecadação.
    cobrar_por_percentual = (
        arrecadacao_efetiva is not None
        and arrecadacao_efetiva > ZERO
        and arrecadacao is not None
    )

    tipos = []
    for indice, fracao in enumerate(sorted(grupos), start=1):
        if cobrar_por_percentual:
            percentual = valor_mensal / arrecadacao_efetiva
            aumento = _arredonda_para_cima(percentual * (fracao * arrecadacao))
        else:
            aumento = _arredonda_para_cima(valor_mensal * fracao)
        boleto = None
        if taxa_extra_media > ZERO:
            boleto = aumento - _arredonda_centavos(taxa_extra_media * fracao)
        tipos.append(
            TipoDeApartamento(
                rotulo=f"Apartamento tipo {indice}",
                unidades=grupos[fracao],
                fracao=fracao,
                aumento_mensal=aumento,
                boleto_hoje=boleto,
            )
        )
    return tuple(tipos)


# -- O que precisa ser feito ----------------------------------------------------


# A classe ainda não escolhida. Não é uma quarta classe: é a falta dela, e a
# tela a mostra como um pedido de decisão — nunca como melhoria por omissão.
CLASSE_SEM_ATRIBUICAO = ""
TITULO_SEM_CLASSE = "Sem classe"


@dataclass(frozen=True)
class ItemDoPlano:
    """Um projeto como a assembleia o lê: nome, classe, valor e o que o move."""

    id: str
    nome: str
    classe: str
    valor: Decimal
    fonte_do_valor: str
    fonte_rotulo: str
    situacao: str
    sem_valor: bool
    sem_classe: bool
    pedidos_de_moradores: int


@dataclass(frozen=True)
class BlocoDoPlano:
    """Um grupo de projetos da mesma classe, com o total à direita do título."""

    classe: str
    titulo: str
    itens: tuple[ItemDoPlano, ...] = field(default_factory=tuple)
    total: Decimal = ZERO
    sem_valor: int = 0


def valor_do_projeto(projeto) -> Decimal:
    """Quanto o projeto ainda pede da taxa.

    Em estudo e aguardando pedem o valor previsto inteiro; em andamento pede só
    o que falta contratar. Nunca abaixo de zero.
    """
    if projeto.status == StatusProjeto.EM_ANDAMENTO:
        return max(ZERO, projeto.previsto_total - projeto.contratado_total)
    return max(ZERO, projeto.previsto_total)


def _rotulo_fonte(fonte: str) -> str:
    try:
        return FonteDoValor(fonte).label
    except ValueError:
        return FonteDoValor.ESTIMATIVA.label


def _pedidos_de_moradores(projeto) -> int:
    """Quantos pedidos de morador estão ligados a este projeto."""
    total = 0
    for vinculo in projeto.demandas_vinculadas.all():
        demanda = vinculo.demanda
        if demanda.origem == OrigemDemanda.MORADOR or demanda.solicitante_id:
            total += 1
    return total


def projetos_do_plano(condominio) -> tuple[BlocoDoPlano, ...]:
    """Os projetos em aberto, separados em críticas, necessárias, melhorias e pedidos.

    Só entra quem ainda pede dinheiro. Concluído já foi pago; cancelado não vai
    acontecer; e um projeto sem valor não soma — a tela avisa quantos ficaram
    sem valor em vez de fingir que o plano está completo.
    """
    projetos = (
        Projeto.objects.do_condominio(condominio)
        .ativos()
        .filter(status__in=STATUS_QUE_ENTRAM)
        .prefetch_related("demandas_vinculadas__demanda")
    )
    classes_conhecidas = [classe for classe, _ in TITULOS_DAS_CLASSES]
    por_classe = {classe: [] for classe in classes_conhecidas}
    por_classe[CLASSE_SEM_ATRIBUICAO] = []
    for projeto in projetos:
        classe = (
            projeto.classe
            if projeto.classe in classes_conhecidas
            else CLASSE_SEM_ATRIBUICAO
        )
        por_classe[classe].append(
            ItemDoPlano(
                id=str(projeto.pk),
                nome=projeto.nome,
                classe=classe,
                valor=valor_do_projeto(projeto),
                fonte_do_valor=projeto.fonte_do_valor,
                fonte_rotulo=_rotulo_fonte(projeto.fonte_do_valor),
                situacao=projeto.get_status_display(),
                sem_valor=projeto.previsto_total <= ZERO,
                sem_classe=classe == CLASSE_SEM_ATRIBUICAO,
                pedidos_de_moradores=_pedidos_de_moradores(projeto),
            )
        )

    blocos = []
    for classe, titulo in TITULOS_DAS_CLASSES:
        blocos.append(_bloco_de(classe, titulo, por_classe[classe]))
    # A falta de classe não vira melhoria: vira um bloco próprio, no fim, para a
    # assembleia cobrar a escolha em vez de esconder o projeto.
    if por_classe[CLASSE_SEM_ATRIBUICAO]:
        blocos.append(
            _bloco_de(
                CLASSE_SEM_ATRIBUICAO,
                TITULO_SEM_CLASSE,
                por_classe[CLASSE_SEM_ATRIBUICAO],
            )
        )
    return tuple(blocos)


def _bloco_de(classe: str, titulo: str, itens) -> BlocoDoPlano:
    """O bloco de uma classe, com os itens do maior valor para o menor."""
    ordenados = tuple(sorted(itens, key=lambda item: item.valor, reverse=True))
    return BlocoDoPlano(
        classe=classe,
        titulo=titulo,
        itens=ordenados,
        total=sum((item.valor for item in ordenados), ZERO),
        sem_valor=sum(1 for item in ordenados if item.sem_valor),
    )


@dataclass(frozen=True)
class PedidoSemPlano:
    """Um assunto sugerido por moradores que ainda não virou projeto.

    A assembleia lê o assunto — nunca o título, a descrição ou a unidade. Os
    ids ficam guardados para o momento de levar o grupo inteiro ao plano.
    """

    assunto: str
    quantidade: int
    ids: tuple[str, ...]


def pedidos_sem_plano(condominio) -> tuple[PedidoSemPlano, ...]:
    """Os assuntos sugeridos para o plano que ainda não viraram projeto.

    Só entra o que a gestão marcou como sugestão: a demanda de rotina não
    aparece. As demandas são agrupadas pelo assunto curto — o que a gestão
    escreveu, ou o nome da categoria quando ficou vazio —, e a tela mostra o
    grupo com a contagem, nunca o texto da demanda.
    """
    vinculadas = ProjetoDemanda.objects.filter(
        demanda__condominio=condominio
    ).values_list("demanda_id", flat=True)
    demandas = (
        Demanda.objects.filter(condominio=condominio, sugestao_para_plano=True)
        .exclude(status__in=(StatusDemanda.CONCLUIDA, StatusDemanda.CANCELADA))
        .exclude(pk__in=list(vinculadas))
        .order_by("criado_em", "pk")
    )
    grupos: dict[str, list[str]] = {}
    for demanda in demandas:
        assunto = demanda.assunto_curto_do_plano or "Sem assunto"
        grupos.setdefault(assunto, []).append(str(demanda.pk))
    return tuple(
        PedidoSemPlano(assunto=assunto, quantidade=len(ids), ids=tuple(ids))
        for assunto, ids in grupos.items()
    )
