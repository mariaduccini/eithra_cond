"""A prestação de contas do mês, pronta para imprimir.

A síndica já tem o mês conferido; o que faltava era a virada de página para
prestar contas. Este módulo reúne, em uma leitura só, o que o conselho precisa
ver: os quatro números do mês e do anterior, para onde foi o dinheiro por
categoria (contra a média de doze meses), o que foi feito com o custo ligado
pelo balanço, a taxa extra das atas, o que vem nos próximos dias e a
procedência de tudo.

Nada é recalculado aqui além do que é desta leitura: os números vêm do balanço
confirmado, o custo ligado vem dos vínculos, os vencimentos vêm de governança.
O que este módulo escreve sozinho é o texto de abertura — três frases montadas
por regra a partir dos números. A IA local pode reescrevê-lo em tom mais
simples, mas nunca muda um número: resposta com número que não esteja na regra
é descartada inteira, e a regra continua valendo.

Há duas versões, e a diferença é de recorte, nunca de número. A do conselho
traz fornecedor e a descrição de cada gasto; a dos moradores esconde o que
identifica pessoa ou unidade. A versão dos moradores só será exposta quando o
acesso do morador existir (M1); aqui ela já fica pronta e coberta por teste.
"""
from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q

from apps.balancos.constants import StatusBalanco, VersaoDaPrestacao
from apps.balancos.contratos import de_dicionario_validado
from apps.balancos.categorias import rotulo as rotulo_da_categoria
from apps.balancos.correcoes import despesas_efetivas
from apps.balancos.models import BalancoMensal, PrestacaoDeContas
from apps.balancos.normalizadores import chave_de_comparacao, texto_para_decimal
from apps.balancos.privacidade import linha_para_o_morador
from apps.balancos.services import saldo_final_conferido, saldo_final_gravado
from apps.core import llm

# Os nomes dos meses, para o texto de abertura e o rótulo do período.
MESES = (
    "",
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)

# Quantos meses entram na média por categoria.
MESES_DA_MEDIA = 12
# As maiores realizações do mês que cabem no relatório.
LIMITE_DO_QUE_FOI_FEITO = 10
# Até quantos dias conta como "o que vem".
DIAS_DO_QUE_VEM = 30
# A tolerância da conferência de valores, a mesma do resto do domínio.
TOLERANCIA = Decimal("0.01")

SISTEMA_DA_IA = (
    "Você reescreve, em linguagem simples, o resumo financeiro de um condomínio "
    "para os moradores e o conselho. Use SOMENTE os números que o texto traz — "
    "não invente, não arredonde e não acrescente número nenhum. Mantenha as três "
    "ideias (o que entrou e saiu, como o mês fechou e o que mais pesou). "
    'Responda apenas com um JSON no formato {"texto": "..."}.'
)

# Um número em qualquer formato: "12272.00", "R$ 12.272,00", "0,65".
_NUMERO = re.compile(r"\d[\d.,]*\d|\d")


def _zero() -> Decimal:
    return Decimal("0.00")


def _dec(valor) -> Decimal | None:
    """Converte um valor do JSON em Decimal, devolvendo None quando ausente."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, Decimal):
        return valor
    return texto_para_decimal(str(valor))


def _moeda(valor: Decimal | None) -> str | None:
    """Escreve o valor em reais como a gestão lê: ``R$ 1.234,56``."""
    if valor is None:
        return None
    formatado = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatado}"


def _com_textos(numeros: dict) -> dict:
    """Acrescenta a versão escrita de cada número, para a página imprimir direto."""
    return {
        **numeros,
        "entrou_texto": _moeda(numeros.get("entrou")),
        "saiu_texto": _moeda(numeros.get("saiu")),
        "resultado_texto": _moeda(numeros.get("resultado")),
        "saldo_texto": _moeda(numeros.get("saldo")),
    }


def _competencia_por_extenso(competencia: date) -> str:
    return f"{MESES[competencia.month].capitalize()}/{competencia.year}"


def _mes_anterior(competencia: date) -> date:
    primeiro = competencia.replace(day=1)
    return (primeiro - timedelta(days=1)).replace(day=1)


def _mes_seguinte(competencia: date) -> date:
    primeiro = competencia.replace(day=1)
    return (primeiro + timedelta(days=32)).replace(day=1)


def _balancos_em_vigor(condominio):
    """Os balanços que valem hoje: tudo menos o substituído por versão nova."""
    return BalancoMensal.objects.filter(condominio=condominio).exclude(
        status=StatusBalanco.SUBSTITUIDO
    )


def _leitura(balanco) -> dict:
    """O estado oficial do mês — o lido com as decisões da gestão por cima."""
    return de_dicionario_validado(balanco.dados_validados).leitura or {}


# -- Números do mês -------------------------------------------------------------


def _numeros(balanco) -> dict:
    """Os quatro números do mês: entrou, saiu, resultado e saldo conferido."""
    dados = balanco.dados_validados if isinstance(balanco.dados_validados, dict) else {}
    entrou = _dec(dados.get("receitas_total"))
    saiu = _dec(dados.get("despesas_total"))
    resultado = entrou - saiu if entrou is not None and saiu is not None else None
    return _com_textos(
        {
            "entrou": entrou,
            "saiu": saiu,
            "resultado": resultado,
            "saldo": saldo_final_conferido(balanco),
        }
    )


def _numeros_do_mes_anterior(balanco) -> dict | None:
    """Os mesmos números do mês anterior, quando ele existir em vigor."""
    anterior = balanco.competencia and _mes_anterior(balanco.competencia)
    if anterior is None:
        return None
    irmao = (
        _balancos_em_vigor(balanco.condominio)
        .filter(competencia=anterior)
        .order_by("-versao")
        .first()
    )
    if irmao is None:
        return None
    return {"competencia": anterior, **_numeros(irmao)}


# -- Para onde foi o dinheiro ---------------------------------------------------


def _totais_por_categoria(leitura: dict) -> dict[str, Decimal]:
    """O total de cada categoria do mês, já no estado oficial."""
    totais: dict[str, Decimal] = {}
    for item in leitura.get("categorias") or []:
        total = _dec(item.get("total"))
        if total is None:
            continue
        totais[item.get("categoria") or ""] = totais.get(item.get("categoria") or "", _zero()) + total
    return totais


def _medias_por_categoria(condominio, *, ate: date, meses: int = MESES_DA_MEDIA) -> dict[str, Decimal]:
    """A média de cada categoria nos últimos meses em vigor antes deste.

    Considera até ``meses`` balanços; o mês sem a categoria entra como zero, e
    por isso uma despesa nova aparece naturalmente acima da média.
    """
    balancos = list(
        _balancos_em_vigor(condominio)
        .filter(competencia__lt=ate)
        .order_by("-competencia")[:meses]
    )
    if not balancos:
        return {}
    somas: dict[str, Decimal] = {}
    for balanco in balancos:
        for codigo, total in _totais_por_categoria(_leitura(balanco)).items():
            somas[codigo] = somas.get(codigo, _zero()) + total
    quantidade = Decimal(len(balancos))
    return {codigo: (soma / quantidade) for codigo, soma in somas.items()}


def _lancamentos_por_categoria(leitura: dict) -> dict[str, list[dict]]:
    """Os lançamentos válidos de cada categoria, do maior ao menor."""
    por_categoria: dict[str, list[dict]] = {}
    for item in despesas_efetivas(leitura):
        por_categoria.setdefault(item["categoria_eithra"], []).append(item)
    for lista in por_categoria.values():
        lista.sort(key=lambda linha: _dec(linha["valor"]) or _zero(), reverse=True)
    return por_categoria


def _porcento(valor: Decimal | None, escala: Decimal) -> int:
    """A largura da barra de um valor, de 0 a 100, contra a maior do quadro."""
    if not escala or escala <= _zero() or valor is None:
        return 0
    return int((valor / escala) * 100)


def _categorias(balanco, leitura: dict, *, versao: str) -> list[dict]:
    """As categorias do mês, contra a média de doze meses.

    No conselho, cada categoria traz os seus maiores lançamentos com descrição e
    fornecedor. Para os moradores, o lançamento mostra só o rótulo do grupo do
    balanço — nunca o histórico do banco, que traz nome de pessoa, de fornecedor
    e número de nota.
    """
    esperado = _medias_por_categoria(balanco.condominio, ate=balanco.competencia)
    lancamentos = _lancamentos_por_categoria(leitura)
    moradores = versao == VersaoDaPrestacao.MORADORES

    categorias = []
    for codigo, total in _totais_por_categoria(leitura).items():
        if total <= _zero():
            continue
        media = esperado.get(codigo)
        categorias.append(
            {
                "codigo": codigo,
                "nome": rotulo_da_categoria(codigo),
                "total": total,
                "total_texto": _moeda(total),
                "media": media,
                "media_texto": _moeda(media),
                "acima_da_media": media is not None and total > media,
                "lancamentos": [
                    _lancamento_para_o_relatorio(item, moradores=moradores)
                    for item in lancamentos.get(codigo, [])
                ],
            }
        )
    categorias.sort(key=lambda item: item["total"], reverse=True)
    # A escala das barras é a maior entre os totais do mês e as médias: assim o
    # mês e a média de cada categoria ficam comparáveis no mesmo quadro.
    escala = max(
        [item["total"] for item in categorias]
        + [item["media"] for item in categorias if item["media"] is not None]
        or [_zero()]
    )
    for item in categorias:
        item["largura_mes"] = _porcento(item["total"], escala)
        item["largura_media"] = _porcento(item["media"], escala)
    return categorias


def _lancamento_para_o_relatorio(item: dict, *, moradores: bool) -> dict:
    """Um lançamento do mês, no recorte de quem vai ler.

    No conselho, vem o histórico do banco e o fornecedor. Para os moradores, o
    histórico não sai daqui: ele identifica pessoa (prestador pessoa física,
    funcionária, matrícula) e fornecedor. Mostra-se só o rótulo do grupo do
    balanço — "Manutenção de jardim", "Material de limpeza" —, que não
    identifica ninguém.
    """
    if moradores:
        descricao = (item.get("grupo") or "").strip() or rotulo_da_categoria(
            item.get("categoria_eithra")
        )
        fornecedor = ""
    else:
        descricao = item["descricao"] or ""
        fornecedor = item.get("fornecedor") or ""
    valor = _dec(item["valor"])
    return {
        "descricao": descricao,
        "fornecedor": fornecedor,
        "valor": valor,
        "valor_texto": _moeda(valor),
    }


# -- O que foi feito ------------------------------------------------------------


def _foi_feito(balanco, *, versao: str) -> list[dict]:
    """As maiores realizações do mês que têm custo ligado pelo balanço.

    Só entram manutenções e demandas concluídas dentro do mês e com pagamento
    ligado — sem vínculo não há valor, e sem valor não há o que prestar contas.
    """
    from apps.demandas.constants import StatusDemanda
    from apps.demandas.models import Demanda
    from apps.manutencoes.constants import StatusManutencao
    from apps.manutencoes.models import Manutencao

    from apps.balancos.vinculos import pago_da_demanda, pago_da_manutencao

    inicio = balanco.competencia.replace(day=1)
    fim = _mes_seguinte(inicio)
    moradores = versao == VersaoDaPrestacao.MORADORES
    itens: list[dict] = []

    for manutencao in Manutencao.objects.filter(
        condominio=balanco.condominio,
        status=StatusManutencao.CONCLUIDA,
        data_conclusao__date__gte=inicio,
        data_conclusao__date__lt=fim,
    ).select_related("local", "equipamento", "fornecedor"):
        valor = pago_da_manutencao(manutencao)
        if valor <= _zero():
            continue
        itens.append(
            {
                "titulo": (
                    linha_para_o_morador(manutencao.titulo)
                    if moradores
                    else manutencao.titulo
                ),
                "local": _local_do_servico(manutencao),
                "fornecedor": "" if moradores else _nome_do_fornecedor(manutencao.fornecedor),
                "valor": valor,
                "valor_texto": _moeda(valor),
            }
        )

    for demanda in Demanda.objects.filter(
        condominio=balanco.condominio,
        status=StatusDemanda.CONCLUIDA,
        concluido_em__date__gte=inicio,
        concluido_em__date__lt=fim,
    ).select_related("local", "equipamento"):
        valor = pago_da_demanda(demanda)
        if valor <= _zero():
            continue
        itens.append(
            {
                "titulo": (
                    linha_para_o_morador(demanda.titulo)
                    if moradores
                    else demanda.titulo
                ),
                "local": _local_do_servico(demanda),
                "fornecedor": "",
                "valor": valor,
                "valor_texto": _moeda(valor),
            }
        )

    itens.sort(key=lambda item: item["valor"], reverse=True)
    return itens[:LIMITE_DO_QUE_FOI_FEITO]


def _local_do_servico(objeto) -> str:
    """Onde o serviço aconteceu: o local cadastrado, ou o equipamento."""
    if getattr(objeto, "local_id", None):
        return objeto.local.nome
    if getattr(objeto, "equipamento_id", None):
        return objeto.equipamento.nome
    return getattr(objeto, "local_contexto", "") or ""


def _nome_do_fornecedor(fornecedor) -> str:
    if fornecedor is None:
        return ""
    return getattr(fornecedor, "nome_razao_social", "") or getattr(fornecedor, "nome", "") or ""


# -- Taxa extra -----------------------------------------------------------------


def _taxa_extra(condominio) -> dict | None:
    """A taxa extra aprovada em ata, com o que já entrou e o que já foi pago."""
    from apps.governanca.atas import TERMOS_TAXA_EXTRA, dinheiro_do_item
    from apps.governanca.constants import FonteDaAprovacao, TipoItemAta
    from apps.governanca.models import ItemAta

    itens = ItemAta.objects.filter(ata__condominio=condominio).select_related("ata")
    soma = {"aprovado": _zero(), "arrecadado": _zero(), "pago": _zero()}
    houve = False
    for item in itens:
        if not _e_taxa_extra(item, TipoItemAta, FonteDaAprovacao, TERMOS_TAXA_EXTRA):
            continue
        dinheiro = dinheiro_do_item(item)
        if not any(dinheiro[campo] for campo in ("aprovado", "arrecadado", "pago")):
            continue
        houve = True
        for campo in soma:
            soma[campo] += dinheiro[campo] or _zero()
    if not houve:
        return None
    return {
        **soma,
        "aprovado_texto": _moeda(soma["aprovado"]),
        "arrecadado_texto": _moeda(soma["arrecadado"]),
        "pago_texto": _moeda(soma["pago"]),
    }


def _e_taxa_extra(item, tipo, fonte, termos) -> bool:
    if item.tipo == tipo.TAXA_EXTRA or item.fonte == fonte.TAXA_EXTRA:
        return True
    chave = chave_de_comparacao(item.chave_receita or "")
    return any(termo in chave for termo in termos)


# -- O que vem ------------------------------------------------------------------


def _o_que_vem(balanco, hoje: date) -> list[dict]:
    """Manutenções previstas e vencimentos dos próximos dias."""
    from apps.governanca.vencimentos import vencimentos_proximos
    from apps.manutencoes.constants import StatusManutencao
    from apps.manutencoes.models import Manutencao

    itens: list[dict] = []
    for vencimento in vencimentos_proximos(balanco.condominio, hoje=hoje):
        itens.append(
            {
                "data": vencimento["data"],
                "tipo": vencimento["tipo"],
                "titulo": vencimento["titulo"],
                "origem": vencimento.get("origem") or "",
                "faixa": vencimento.get("faixa") or "",
            }
        )

    limite = hoje + timedelta(days=DIAS_DO_QUE_VEM)
    manutencoes = (
        Manutencao.objects.filter(
            condominio=balanco.condominio,
            data_prevista__gte=hoje,
            data_prevista__lte=limite,
        )
        .exclude(
            status__in=(StatusManutencao.CONCLUIDA, StatusManutencao.CANCELADA)
        )
        .select_related("local", "equipamento")
    )
    for manutencao in manutencoes:
        itens.append(
            {
                "data": manutencao.data_prevista,
                "tipo": "Manutenção",
                "titulo": manutencao.titulo,
                "origem": _local_do_servico(manutencao),
                "faixa": "",
            }
        )

    itens.sort(key=lambda item: (item["data"], item["tipo"], item["titulo"]))
    return itens


# -- Rodapé ---------------------------------------------------------------------


def _conferencia_do_saldo(balanco) -> dict:
    """Diz se o saldo conferido bate com o que a administradora informou."""
    conferido = saldo_final_conferido(balanco)
    informado = balanco.saldo_administradora
    if informado is None:
        informado = saldo_final_gravado(balanco)
    if conferido is None or informado is None:
        return {"conferido": None, "diferenca": None, "diferenca_texto": None}
    diferenca = conferido - informado
    return {
        "conferido": abs(diferenca) <= TOLERANCIA,
        "diferenca": diferenca,
        "diferenca_texto": _moeda(abs(diferenca)),
    }


# -- Texto de abertura ----------------------------------------------------------


def texto_de_abertura(dados: dict) -> str:
    """As três frases do mês, montadas só por regra a partir dos números.

    Nenhum número sai daqui que não venha dos totais: é este texto que a IA
    reescreve depois, e é contra ele que a reescrita é conferida.
    """
    numeros = dados["numeros"]
    periodo = dados["competencia"]
    entrou = _moeda(numeros["entrou"])
    saiu = _moeda(numeros["saiu"])
    frases = []

    if entrou and saiu:
        frases.append(f"Em {periodo} entrou {entrou} e saiu {saiu}.")
    elif entrou:
        frases.append(f"Em {periodo} entrou {entrou}, sem despesa registrada.")
    elif saiu:
        frases.append(f"Em {periodo} saiu {saiu}, sem receita registrada.")
    else:
        frases.append(f"Em {periodo} não há receita nem despesa registradas.")

    resultado = numeros["resultado"]
    if resultado is None:
        frases.append("O resultado do mês não pôde ser calculado.")
    elif resultado < _zero():
        frases.append(f"O mês fechou com falta de {_moeda(-resultado)}.")
    elif resultado > _zero():
        frases.append(f"O mês fechou com sobra de {_moeda(resultado)}.")
    else:
        frases.append("O mês fechou exatamente no zero, sem sobra nem falta.")

    destaque = _categoria_acima_da_media(dados["categorias"])
    if destaque is not None:
        excedente = destaque["total"] - (destaque["media"] or _zero())
        frases.append(
            f"A maior pressão veio de {destaque['nome']}, com {_moeda(destaque['total'])}"
            f" — {_moeda(excedente)} acima da média dos últimos {MESES_DA_MEDIA} meses."
        )
    else:
        frases.append(
            f"Nenhuma categoria ficou acima da média dos últimos {MESES_DA_MEDIA} meses."
        )

    return " ".join(frases)


def _categoria_acima_da_media(categorias) -> dict | None:
    """A categoria que mais passou da média, para a terceira frase."""
    acima = [item for item in categorias if item["acima_da_media"]]
    if not acima:
        return None
    return max(acima, key=lambda item: item["total"] - (item["media"] or _zero()))


# -- Reescrita pela IA local ----------------------------------------------------


def _numero_canonico(bruto: str) -> str:
    """Reduz um número a dígitos, para comparar "12.272,00" com "12272.00"."""
    digitos = re.sub(r"[.,]", "", bruto).lstrip("0")
    return digitos or "0"


def numeros_conferem(escrito: str, base: str) -> bool:
    """Diz se todo número da reescrita já estava no texto da regra.

    Um número que não aparece na regra é invenção — e invenção é descartada.
    Vale mais a regra seca do que um número errado entregue ao conselho.
    """
    if not escrito or not escrito.strip():
        return False
    permitidos = {_numero_canonico(numero) for numero in _NUMERO.findall(base)}
    return all(_numero_canonico(numero) in permitidos for numero in _NUMERO.findall(escrito))


def reescrever_com_ia(texto: str) -> str:
    """Pede à IA local uma reescrita; recusa qualquer resposta que invente número.

    Sem IA local configurada — ou se ela devolver algo com número diferente do
    texto da regra —, devolve o próprio texto da regra. A IA nunca é a fonte de
    um número: ela só troca as palavras.
    """
    from django.conf import settings

    from apps.governanca.importacao import ia_ligada

    base = str(getattr(settings, "EITHRA_INSPETOR_BASE_URL", "") or "")
    modelo = str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "").strip()
    if not ia_ligada(base, modelo):
        return texto

    resposta = llm.pedir_json_para(
        sistema=SISTEMA_DA_IA,
        pedido=f"Reescreva este resumo, sem mudar número nenhum:\n{texto}",
        base_url=base,
        modelo=modelo,
        api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        timeout=getattr(settings, "EITHRA_INSPETOR_TIMEOUT", None),
    )
    escrito = str((resposta or {}).get("texto") or "").strip()
    return escrito if numeros_conferem(escrito, texto) else texto


# -- Montagem e armazenamento ---------------------------------------------------


def montar_prestacao(
    balanco, *, versao: str = VersaoDaPrestacao.CONSELHO, hoje: date | None = None
) -> dict:
    """Monta o relatório do mês, com o texto de abertura ainda pela regra."""
    leitura = _leitura(balanco)
    dados = {
        "balanco": balanco,
        "condominio": balanco.condominio,
        "versao": versao,
        "versao_rotulo": VersaoDaPrestacao(versao).label,
        "competencia": _competencia_por_extenso(balanco.competencia),
        "numeros": _numeros(balanco),
        "numeros_anterior": _numeros_do_mes_anterior(balanco),
        "mes_anterior": None,
        "categorias": _categorias(balanco, leitura, versao=versao),
        "foi_feito": _foi_feito(balanco, versao=versao),
        "taxa_extra": _taxa_extra(balanco.condominio),
        "o_que_vem": _o_que_vem(balanco, hoje or date.today()),
        "conferencia": _conferencia_do_saldo(balanco),
    }
    anterior = dados["numeros_anterior"]
    if anterior is not None:
        dados["mes_anterior"] = _competencia_por_extenso(anterior["competencia"])
    dados["texto_abertura"] = texto_de_abertura(dados)
    return dados


def relatorio_guardado(balanco, versao: str) -> PrestacaoDeContas | None:
    """O relatório já gerado para esta versão do balanço, quando ainda valer.

    A validade é a versão do balanço: se o mês ganhou versão nova, o registro
    antigo continua no histórico, mas não é reaproveitado.
    """
    return (
        PrestacaoDeContas.objects.filter(
            balanco=balanco,
            versao_do_balanco=balanco.versao,
            versao=versao,
        )
        .select_related("gerado_por")
        .first()
    )


def _guardar(balanco, versao: str, texto: str, usuario) -> PrestacaoDeContas:
    registro, _ = PrestacaoDeContas.objects.update_or_create(
        balanco=balanco,
        versao_do_balanco=balanco.versao,
        versao=versao,
        defaults={"texto_abertura": texto, "gerado_por": usuario},
    )
    return registro


def gerar_prestacao(
    balanco,
    *,
    versao: str = VersaoDaPrestacao.CONSELHO,
    usuario=None,
    hoje: date | None = None,
    usar_ia: bool = True,
) -> dict:
    """Monta o relatório e resolve o texto de abertura, guardando-o.

    Se já houver um relatório guardado e válido para a versão do balanço, o
    texto dele é reaproveitado — não se paga a IA duas vezes pelo mesmo mês. Sem
    relatório, o texto da regra é reescrito pela IA local (quando houver) e
    guardado para as próximas visitas.
    """
    dados = montar_prestacao(balanco, versao=versao, hoje=hoje)
    guardado = relatorio_guardado(balanco, versao)
    if guardado is not None and guardado.texto_abertura:
        dados["texto_abertura"] = guardado.texto_abertura
        dados["gerado_por"] = guardado.gerado_por
        dados["gerado_em"] = guardado.gerado_em
        return dados

    texto = dados["texto_abertura"]
    if usar_ia:
        texto = reescrever_com_ia(texto)
    registro = _guardar(balanco, versao, texto, usuario)
    dados["texto_abertura"] = registro.texto_abertura
    dados["gerado_por"] = registro.gerado_por
    dados["gerado_em"] = registro.gerado_em
    return dados
