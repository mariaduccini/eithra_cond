"""Ligação das linhas de despesa do balanço ao que elas pagaram.

O balancete traz o pagamento; antes, nada no sistema dizia a que serviço ele
correspondia. Este módulo é a ponte: cria e desfaz o vínculo entre a linha do
balanço e o seu alvo — manutenção, demanda, entrega de projeto ou item de ata —,
soma o que foi pago por alvo e, sem IA, sugere destinos prováveis para a linha
que ainda não tem um.

A sugestão nunca liga sozinha. Ela propõe, com pontuação e motivo em texto, até
três alvos em aberto ou concluídos nos últimos 90 dias; quem decide é a gestão.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone

from apps.balancos.normalizadores import chave_de_comparacao, texto_para_decimal

from .models import (
    OrigemVinculo,
    PagamentoSemDestino,
    VinculoDePagamento,
)

ZERO = Decimal("0.00")

# Até quando um alvo concluído ainda pode receber uma sugestão.
DIAS_DE_ALVO = 90
# A competência da linha pode cair até 60 dias depois da execução ou conclusão.
DIAS_APOS_A_EXECUCAO = 60
# Quanto o valor da linha pode variar em torno do previsto e ainda valer.
TOLERANCIA_DE_VALOR = Decimal("0.05")
MAX_SUGESTOES = 3

# Palavras que não distinguem um fornecedor e por isso não entram na comparação.
RUIDO_NO_NOME = frozenset(
    {
        "ltda",
        "me",
        "eireli",
        "sa",
        "s/a",
        "comercio",
        "servicos",
        "servico",
        "e",
        "da",
        "de",
        "do",
        "das",
        "dos",
    }
)

# Linhas que não se ligam a nada: imposto, tarifa, consumo e o que é recorrente.
TERMOS_SEM_DESTINO = (
    # tributos e retenções
    "inss",
    "irrf",
    "iss",
    "pis",
    "cofins",
    "csll",
    "fgts",
    "tributo",
    "imposto",
    "retencao",
    "darf",
    "gps",
    # tarifas bancárias
    "tarifa",
    "taxa bancaria",
    "cesta de servicos",
    "manutencao de conta",
    "ted",
    "doc",
    "boleto",
    # contas de consumo
    "consumo",
    "energia",
    "eletrica",
    "agua",
    "esgoto",
    "gas",
    "luz",
    "telefone",
    "internet",
    "condominio",
    # mão de obra e administração
    "mao de obra",
    "locacao de mao de obra",
    "salario",
    "folha",
    "administradora",
    "administracao",
    "honorario",
)


def _acentuado_vazio(valor) -> str:
    return chave_de_comparacao(valor or "")


def tokens_do_nome(texto) -> set[str]:
    """As palavras que distinguem um nome de fornecedor.

    Tira acento, caixa, sufixo societário e as palavras curtas. É o que sobra
    disso que faz dois nomes escritos de jeitos diferentes se reconhecerem.
    """
    return {
        token
        for token in _acentuado_vazio(texto).split()
        if len(token) >= 4 and token not in RUIDO_NO_NOME
    }


def mesmo_fornecedor(nome_do_alvo, texto_da_linha) -> bool:
    """Diz se o fornecedor do alvo aparece no texto da linha do balanço."""
    do_alvo = tokens_do_nome(nome_do_alvo)
    da_linha = set(_acentuado_vazio(texto_da_linha).split())
    return bool(do_alvo & da_linha)


# -- A linha não deve entrar na lista -------------------------------------------


def linha_e_sem_destino(descricao: str, natureza: str = "") -> bool:
    """Diz se a linha é do tipo que nunca se liga a um serviço.

    Tributos, tarifas bancárias, contas de consumo e o que é recorrente fixo não
    pagam manutenção, demanda, entrega ou item de ata: é despesa do mês, não o
    preço de um serviço. Elas ficam fora da lista e das sugestões.
    """
    if natureza == "recorrente_fixa":
        return True
    alvo = _acentuado_vazio(descricao)
    return any(
        termo in alvo for termo in (_acentuado_vazio(t) for t in TERMOS_SEM_DESTINO)
    )


# -- Somatórios -----------------------------------------------------------------


def pago_da_manutencao(manutencao) -> Decimal:
    """Quanto os balanços já pagaram por esta manutenção."""
    return _soma(VinculoDePagamento.objects.filter(manutencao=manutencao))


def pago_da_demanda(demanda) -> Decimal:
    """Quanto os balanços já pagaram por esta demanda.

    Só os vínculos cujo alvo é a própria demanda. Quando a demanda gerou uma
    manutenção, o pagamento liga a um ou a outro — nunca aos dois —, e o total
    da demanda não conta o que já está na manutenção.
    """
    return _soma(VinculoDePagamento.objects.filter(demanda=demanda))


def pago_do_item_ata(item) -> Decimal:
    """Quanto os balanços já pagaram por este item de ata."""
    return _soma(VinculoDePagamento.objects.filter(item_ata=item))


def pago_do_projeto_item(item) -> Decimal:
    """Quanto já foi pago por uma entrega ou etapa, somando as entregas dela."""
    ids = [item.pk]
    ids.extend(item.filhos.values_list("pk", flat=True))
    return _soma(VinculoDePagamento.objects.filter(projeto_item_id__in=ids))


def pago_do_projeto(projeto) -> Decimal:
    """Quanto já foi pago pelo projeto inteiro, somando etapas e entregas."""
    return _soma(
        VinculoDePagamento.objects.filter(projeto_item__projeto=projeto)
    )


def _soma(consulta) -> Decimal:
    total = ZERO
    for vinculo in consulta:
        total += vinculo.definido
    return total


def vinculos_de(objeto) -> list[VinculoDePagamento]:
    """Os vínculos de um alvo, na ordem do mês."""
    return list(objeto.vinculos_de_pagamento.all())


def linhas_ligadas(alvo, tipo: str) -> list[VinculoDePagamento]:
    """Os vínculos de um alvo, do mês mais antigo ao mais novo."""
    return list(
        VinculoDePagamento.objects.filter(**{tipo: alvo})
        .select_related("balanco")
        .order_by("competencia", "descricao")
    )


def pagamentos_para_tela(alvo, tipo: str) -> list[dict]:
    """As linhas ligadas a um alvo, prontas para a seção "Pagamentos"."""
    return [
        {
            "pk": vinculo.pk,
            "mes": f"{vinculo.competencia:%m/%Y}",
            "descricao": vinculo.descricao,
            "valor": vinculo.definido,
        }
        for vinculo in linhas_ligadas(alvo, tipo)
    ]


# -- Criar e desfazer -----------------------------------------------------------


def criar_vinculo(
    *,
    balanco,
    linha_id,
    descricao,
    valor,
    competencia,
    manutencao=None,
    demanda=None,
    projeto_item=None,
    item_ata=None,
    compra=None,
    valor_atribuido=None,
    usuario=None,
    origem=OrigemVinculo.MANUAL,
) -> VinculoDePagamento:
    """Liga uma linha do balanço ao seu alvo, validando a ligação.
    """
    vinculo = VinculoDePagamento(
        balanco=balanco,
        linha_id=linha_id,
        descricao=descricao[:255],
        descricao_normalizada=_acentuado_vazio(descricao),
        valor=valor,
        valor_atribuido=valor_atribuido,
        competencia=competencia,
        manutencao=manutencao,
        demanda=demanda,
        projeto_item=projeto_item,
        item_ata=item_ata,
        compra=compra,
        criado_por=usuario,
        origem=origem,
    )
    vinculo.full_clean()
    vinculo.save()
    return vinculo


def desligar(vinculo) -> None:
    """Desfaz a ligação. O balanço não muda: só a ponte sai."""
    vinculo.delete()


def marcar_sem_destino(*, balanco, linha_id, usuario=None) -> PagamentoSemDestino:
    """Marca a linha como "não é de nada" — ela some da lista de sem destino."""
    registro, _ = PagamentoSemDestino.objects.get_or_create(
        balanco=balanco, linha_id=linha_id, defaults={"criado_por": usuario}
    )
    return registro


def reverter_sem_destino(*, balanco, linha_id) -> None:
    """Devolve a linha à lista, apagando a marca de "não é de nada"."""
    PagamentoSemDestino.objects.filter(balanco=balanco, linha_id=linha_id).delete()


# -- As linhas de despesa e os alvos --------------------------------------------


def linha_ja_ligada(balanco, linha_id) -> VinculoDePagamento | None:
    return (
        VinculoDePagamento.objects.filter(balanco=balanco, linha_id=linha_id)
        .select_related("manutencao", "demanda", "projeto_item", "item_ata", "compra")
        .first()
    )


def _descricao_do_alvo(vinculo) -> str:
    alvo = vinculo.alvo
    if alvo is None:
        return ""
    if vinculo.manutencao_id:
        return getattr(alvo, "titulo", "") or ""
    if vinculo.demanda_id:
        return getattr(alvo, "titulo", "") or ""
    if vinculo.projeto_item_id:
        return getattr(alvo, "nome", "") or ""
    if vinculo.item_ata_id:
        return getattr(alvo, "resumo", "") or ""
    return ""


def _alvos_abertos_ou_recentes(condominio) -> list[dict]:
    """Os alvos que podem receber uma sugestão: abertos ou concluídos há pouco.

    Cobre manutenções, demandas, entregas de projeto e itens de ata do
    condomínio. Cada alvo já vem com o que a sugestão precisa comparar.
    """
    from apps.demandas.constants import StatusDemanda
    from apps.demandas.models import Demanda
    from apps.governanca.constants import (
        SITUACOES_EM_ACOMPANHAMENTO,
        StatusProjeto,
        TipoItemAta,
    )
    from apps.governanca.models import ItemAta, ProjetoItem
    from apps.manutencoes.casa import casa_do_servico
    from apps.manutencoes.constants import StatusManutencao
    from apps.manutencoes.models import Manutencao

    agora = timezone.now()
    limite = agora - timedelta(days=DIAS_DE_ALVO)
    alvos: list[dict] = []

    manutencoes = Manutencao.objects.filter(condominio=condominio).select_related(
        "fornecedor", "local", "equipamento", "demanda_origem", "plano_preventivo"
    )
    for manutencao in manutencoes:
        recente = (
            manutencao.status == StatusManutencao.CONCLUIDA
            and (manutencao.data_conclusao or agora) >= limite
        )
        aberta = manutencao.status not in (
            StatusManutencao.CONCLUIDA,
            StatusManutencao.CANCELADA,
        )
        if not (aberta or recente):
            continue
        alvos.append(
            {
                "tipo": "manutencao",
                "pk": manutencao.pk,
                "titulo": manutencao.titulo,
                "fornecedor": _nome_do_fornecedor(manutencao.fornecedor),
                "valor_previsto": manutencao.custo_previsto,
                "data": manutencao.data_execucao or manutencao.data_conclusao,
                "criado_em": manutencao.criado_em,
                "local": _texto_do_local(manutencao),
                "url": casa_do_servico(manutencao)["url"],
            }
        )

    demandas = Demanda.objects.filter(condominio=condominio).select_related(
        "local", "equipamento"
    )
    for demanda in demandas:
        recente = (
            demanda.status == StatusDemanda.CONCLUIDA
            and (demanda.concluido_em or agora) >= limite
        )
        aberta = demanda.status not in (
            StatusDemanda.CONCLUIDA,
            StatusDemanda.CANCELADA,
        )
        if not (aberta or recente):
            continue
        alvos.append(
            {
                "tipo": "demanda",
                "pk": demanda.pk,
                "titulo": demanda.titulo,
                "fornecedor": "",
                "valor_previsto": None,
                "data": demanda.concluido_em,
                "criado_em": demanda.criado_em,
                "local": _texto_do_local(demanda),
                "url": reverse("demandas:detalhe", args=[demanda.pk]),
            }
        )

    itens_projeto = ProjetoItem.objects.filter(
        projeto__condominio=condominio
    ).select_related("fornecedor", "projeto")
    for item in itens_projeto:
        recente = (
            item.status == StatusProjeto.CONCLUIDO
            and item.atualizado_em >= limite
        )
        aberto = item.status not in (
            StatusProjeto.CONCLUIDO,
            StatusProjeto.CANCELADO,
        )
        if not (aberto or recente):
            continue
        alvos.append(
            {
                "tipo": "projeto_item",
                "pk": item.pk,
                "titulo": item.nome,
                "fornecedor": _nome_do_fornecedor(item.fornecedor),
                "valor_previsto": item.valor_previsto,
                "data": None,
                "criado_em": item.criado_em,
                "local": item.nome,
                "url": reverse("governanca:item_projeto", args=[item.projeto_id, item.pk])
                if _tem_rota("governanca:item_projeto")
                else "",
            }
        )

    itens_ata = ItemAta.objects.filter(
        ata__condominio=condominio, tipo=TipoItemAta.FINANCEIRA
    ).select_related("ata")
    for item in itens_ata:
        recente = item.situacao == "concluido"
        aberto = item.situacao in SITUACOES_EM_ACOMPANHAMENTO
        if not (aberto or recente):
            continue
        alvos.append(
            {
                "tipo": "item_ata",
                "pk": item.pk,
                "titulo": item.resumo,
                "fornecedor": "",
                "valor_previsto": item.valor_aprovado,
                "data": None,
                "criado_em": item.ata.data if item.ata_id else agora,
                "local": "",
                "url": reverse("governanca:decisoes") + f"&item={item.pk}",
            }
        )

    return alvos


def _tem_rota(nome: str) -> bool:
    """Diz se o endereço existe, sem quebrar quando o nome ainda não foi criado."""
    from django.urls import NoReverseMatch

    try:
        reverse(nome, args=[1, 1])
        return True
    except NoReverseMatch:
        return False


def _nome_do_fornecedor(fornecedor) -> str:
    if fornecedor is None:
        return ""
    partes = [
        getattr(fornecedor, "nome_razao_social", "") or "",
        getattr(fornecedor, "nome_fantasia", "") or "",
        getattr(fornecedor, "nome", "") or "",
    ]
    return " ".join(parte for parte in partes if parte)


def _texto_do_local(objeto) -> str:
    partes = [
        str(getattr(getattr(objeto, "local", None), "nome", "") or ""),
        str(getattr(getattr(objeto, "equipamento", None), "nome", "") or ""),
    ]
    return " ".join(parte for parte in partes if parte)


# -- Sugestão -------------------------------------------------------------------


def sugerir_alvos(
    condominio, *, descricao: str, valor, competencia: date | None
) -> list[dict]:
    """Sugere até três alvos prováveis para a linha, com pontuação e motivo.

    Só regras, sem IA: mesmo fornecedor no texto da linha, valor igual ao
    previsto (±5%), competência perto da execução e palavra de local ou
    equipamento na descrição. A sugestão nunca liga sozinha — só ordena o que a
    gestão tem de decidir.
    """
    if isinstance(valor, str):
        valor = texto_para_decimal(valor)
    candidatos = []
    for alvo in _alvos_abertos_ou_recentes(condominio):
        pontos = 0
        motivos = []

        if alvo["fornecedor"] and mesmo_fornecedor(alvo["fornecedor"], descricao):
            pontos += 50
            motivos.append(f"mesmo fornecedor ({alvo['fornecedor']})")

        previsto = alvo["valor_previsto"]
        if previsto and valor:
            margem = previsto * TOLERANCIA_DE_VALOR
            if abs(previsto - valor) <= margem:
                pontos += 30
                motivos.append("valor bate com o previsto")

        if competencia and alvo["data"]:
            base = alvo["data"].date()
            if base <= competencia <= base + timedelta(days=DIAS_APOS_A_EXECUCAO):
                pontos += 15
                motivos.append("data perto da execução")

        if alvo["local"] and mesmo_fornecedor(alvo["local"], descricao):
            pontos += 10
            motivos.append("local ou equipamento na descrição")

        if pontos <= 0:
            continue
        candidatos.append({**alvo, "pontuacao": pontos, "motivo": "; ".join(motivos)})

    candidatos.sort(key=lambda item: (-item["pontuacao"], item["titulo"]))
    return candidatos[:MAX_SUGESTOES]


# -- A lista de pagamentos sem destino ------------------------------------------


def _balancos_em_vigor(condominio):
    from apps.balancos.constants import StatusBalanco
    from apps.balancos.models import BalancoMensal

    return (
        BalancoMensal.objects.filter(condominio=condominio)
        .exclude(status=StatusBalanco.SUBSTITUIDO)
        .order_by("-competencia", "-versao")
    )


def _despesas_do_balanco(balanco) -> list[dict]:
    from apps.balancos.contratos import de_dicionario_validado
    from apps.balancos.correcoes import despesas_efetivas

    leitura = de_dicionario_validado(balanco.dados_validados).leitura or {}
    return despesas_efetivas(leitura)


def linha_do_balanco(balanco, linha_id) -> dict | None:
    """A linha de despesa do balanço pelo seu número estável, se ela existir."""
    for despesa in _despesas_do_balanco(balanco):
        if despesa["id"] == linha_id:
            return despesa
    return None


def pagamentos_sem_destino(condominio) -> list[dict]:
    """As linhas de despesa que ainda não pagam nada e podem pagar algo.

    Fica de fora o que já tem vínculo, o que a gestão marcou como "não é de
    nada" e o que nunca se liga — tributo, tarifa, consumo e recorrente fixo.
    Para cada linha que sobra, traz até três sugestões com o motivo.
    """
    dispensadas = {
        (str(balanco_id), linha_id)
        for balanco_id, linha_id in PagamentoSemDestino.objects.filter(
            balanco__condominio=condominio
        ).values_list("balanco_id", "linha_id")
    }
    ligadas = {
        (str(balanco_id), linha_id)
        for balanco_id, linha_id in VinculoDePagamento.objects.filter(
            balanco__condominio=condominio
        ).values_list("balanco_id", "linha_id")
    }

    linhas = []
    for balanco in _balancos_em_vigor(condominio):
        competencia = balanco.competencia.replace(day=1)
        for despesa in _despesas_do_balanco(balanco):
            if despesa.get("interna"):
                continue
            chave = (str(balanco.pk), despesa["id"])
            if chave in dispensadas or chave in ligadas:
                continue
            descricao = despesa.get("descricao") or ""
            if linha_e_sem_destino(descricao, despesa.get("natureza") or ""):
                continue
            valor = texto_para_decimal(despesa.get("valor"))
            if valor is None:
                continue
            linhas.append(
                {
                    "balanco_id": str(balanco.pk),
                    "balanco": str(balanco),
                    "linha_id": despesa["id"],
                    "competencia": competencia,
                    "mes": f"{competencia:%m/%Y}",
                    "descricao": descricao,
                    "fornecedor": despesa.get("fornecedor") or "",
                    "valor": valor,
                    "sugestoes": sugerir_alvos(
                        condominio,
                        descricao=descricao,
                        valor=valor,
                        competencia=competencia,
                    ),
                }
            )
    return linhas


def buscar_alvos(condominio, *, termo: str = "") -> list[dict]:
    """Os destinos que podem receber o pagamento, para a busca por título.

    É o caminho contrário ao de ``buscar_linhas``: aqui a gestão já tem a linha
    do balanço em mãos e procura a que serviço ela corresponde, pelo título.
    """
    alvo_busca = _acentuado_vazio(termo)
    alvos = _alvos_abertos_ou_recentes(condominio)
    if alvo_busca:
        alvos = [
            alvo for alvo in alvos if alvo_busca in _acentuado_vazio(alvo["titulo"])
        ]
    alvos.sort(key=lambda item: (item["tipo"], item["titulo"]))
    return alvos


def buscar_linhas(condominio, *, termo: str = "") -> list[dict]:
    """As linhas de despesa dos balanços, para ligar a um alvo à mão.

    A busca vale para fornecedor, descrição e valor — a mesma procura serve para
    os três, porque nem sempre a gestão lembra por qual deles reconhece a linha.
    A linha que já paga algo continua na lista, marcada com o seu destino.
    """
    alvo_busca = _acentuado_vazio(termo)
    valor_busca = texto_para_decimal(termo) if termo else None

    linhas = []
    for balanco in _balancos_em_vigor(condominio):
        competencia = balanco.competencia.replace(day=1)
        for despesa in _despesas_do_balanco(balanco):
            if despesa.get("interna"):
                continue
            descricao = despesa.get("descricao") or ""
            fornecedor = despesa.get("fornecedor") or ""
            valor = texto_para_decimal(despesa.get("valor"))
            if valor is None:
                continue
            if alvo_busca:
                casa = alvo_busca in _acentuado_vazio(descricao) or alvo_busca in _acentuado_vazio(
                    fornecedor
                )
                casa = casa or (valor_busca is not None and valor == valor_busca)
                if not casa:
                    continue
            vinculo = linha_ja_ligada(balanco, despesa["id"])
            linhas.append(
                {
                    "balanco_id": str(balanco.pk),
                    "linha_id": despesa["id"],
                    "competencia": competencia,
                    "mes": f"{competencia:%m/%Y}",
                    "descricao": descricao,
                    "fornecedor": fornecedor,
                    "valor": valor,
                    "ligada_a": _descricao_do_alvo(vinculo) if vinculo else "",
                    "vinculo_id": str(vinculo.pk) if vinculo else "",
                }
            )
    return linhas
