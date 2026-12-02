"""Natureza da despesa: o que é comportamento, não valor.

Recorrência não se confunde com variação do valor. Uma conta de energia é
recorrente — chega todo mês — e varia de valor; a troca de uma peça é
extraordinária, mesmo que apareça em dois meses seguidos. Por isso a natureza
tem quatro respostas e não apenas "fixa" e "variável":

* ``RECORRENTE_FIXA`` — chega todo mês com valor previsível, e o documento diz
  isso ("mensalidade", "contrato", "parcela mensal");
* ``RECORRENTE_VARIAVEL`` — chega todo mês, mas o valor acompanha o consumo
  (água, energia, gás);
* ``EXTRAORDINARIA`` — aconteceu, não é previsível (troca, reparo, obra);
* ``NAO_DETERMINADA`` — não há evidência suficiente.

``NAO_DETERMINADA`` não é fracasso: é a resposta honesta enquanto não houver
histórico. A classificação é textual e determinística. Não se conclui que algo
é recorrente só porque o fornecedor é sempre o mesmo — quem é recorrente é a
despesa, não quem a presta.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from django.db import models

from apps.balancos.categorias import CategoriaEithra
from apps.balancos.normalizadores import chave_de_comparacao, texto_para_parcela


class NaturezaDespesa(models.TextChoices):
    """Comportamento da despesa ao longo dos meses."""

    RECORRENTE_FIXA = "recorrente_fixa", "Recorrente"
    RECORRENTE_VARIAVEL = "recorrente_variavel", "Recorrente variável"
    EXTRAORDINARIA = "extraordinaria", "Extra"
    NAO_DETERMINADA = "nao_determinada", "A confirmar"


# Evidência forte de compromisso mensal.
TERMOS_RECORRENTE_FIXA = (
    "mensal",
    "mensais",
    "mensalidade",
    "mensalidades",
    "contrato",
    "contratos",
    "contratual",
    "assinatura",
    "aluguel",
    "locacao",
    "franquia",
    "folha de pagamento",
    "salario",
    "salarios",
    "encargos",
    "prestacao",
    # Prestação de serviço contratada — pessoal e administração. É compromisso
    # mensal assumido, e não gasto pontual.
    "terceirizacao",
    "controladoria",
    "administracao",
    "gestao operacional",
)

# Evidência de que o valor segue o consumo, e não um contrato. Tributo é
# recorrente e varia com a base de cálculo — retenção, INSS, imposto retido.
TERMOS_RECORRENTE_VARIAVEL = (
    "consumo",
    "consumos",
    "leitura",
    "medicao",
    "fatura",
    "faturas",
    "retencao",
    "retencoes",
    "inss",
    "imposto",
    "impostos",
    "tributo",
    "tributos",
    "pis",
    "cofins",
    "csll",
)

# Evidência de que a despesa não se repete como rotina.
TERMOS_EXTRAORDINARIA = (
    "troca",
    "trocas",
    "substituicao",
    "reparo",
    "reparos",
    "conserto",
    "consertos",
    "obra",
    "obras",
    "reforma",
    "reformas",
    "instalacao",
    "instalacoes",
    "emergencial",
    "eventual",
    "eventuais",
    "pontual",
    "pontuais",
    "peca",
    "pecas",
    "engrenagem",
    "engrenagens",
    "placa",
    "placas",
    "equipamento",
    "modernizacao",
    "ampliacao",
    "sinistro",
)

# "Mão de obra" é Pessoal: o "obra" dentro dela não pode marcar a linha como
# extraordinária. É retirada do texto antes de procurar os termos de Extra.
TERMOS_MAO_DE_OBRA = ("locacao de mao de obra", "mao de obra")

# Categorias que, por natureza, acompanham consumo: mesmo sem a palavra
# "consumo" na linha, uma conta de água é recorrente e variável.
CATEGORIAS_DE_CONSUMO = frozenset(
    {
        CategoriaEithra.AGUA,
        CategoriaEithra.ENERGIA,
        CategoriaEithra.GAS,
    }
)

# Quanto dois valores podem variar entre meses e ainda valer como "fixo".
TOLERANCIA_DA_RECORRENCIA = Decimal("0.15")

MESES_ABREVIADOS = (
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


def classificar_natureza(
    descricao: str,
    *,
    categoria_eithra: str | None = None,
    valor: str | None = None,
    historico=None,
) -> str:
    """Sugere o comportamento da despesa a partir do que o documento diz.

    Devolve só a natureza. Quem precisa mostrar o porquê usa
    ``natureza_e_motivo``, que devolve os dois.
    """
    return natureza_e_motivo(
        descricao,
        categoria_eithra=categoria_eithra,
        valor=valor,
        historico=historico,
    )[0]


def natureza_e_motivo(
    descricao: str,
    *,
    categoria_eithra: str | None = None,
    valor: str | None = None,
    historico=None,
) -> tuple[str, str]:
    """A natureza e o motivo dela, na ordem das evidências mais fortes.

    A parcela vence tudo: uma despesa "9 de 11" é um compromisso já assumido,
    mesmo que a palavra diga "troca". Depois vem o histórico do condomínio —
    o que chega todo mês é recorrente, mesmo sem a palavra "mensal". Só então a
    linha é lida pelo texto. Quando o texto traz sinais contraditórios ("troca"
    e "mensal" juntos), a resposta é ``NAO_DETERMINADA``: a dúvida honesta vale
    mais do que uma certeza inventada.
    """
    parcela = texto_para_parcela(descricao or "")
    if parcela:
        return NaturezaDespesa.RECORRENTE_FIXA, f"parcela {parcela.replace('/', ' de ')}"

    do_historico = _natureza_do_historico(historico, valor)
    if do_historico is not None:
        return do_historico

    alvo = _sem_mao_de_obra(chave_de_comparacao(descricao or ""))

    compromisso = _contem(alvo, TERMOS_RECORRENTE_FIXA)
    pontual = _contem(alvo, TERMOS_EXTRAORDINARIA)
    por_consumo = _contem(alvo, TERMOS_RECORRENTE_VARIAVEL)

    if compromisso and pontual:
        return NaturezaDespesa.NAO_DETERMINADA, ""
    if pontual:
        return NaturezaDespesa.EXTRAORDINARIA, ""
    if compromisso:
        return NaturezaDespesa.RECORRENTE_FIXA, ""
    if por_consumo or categoria_eithra in CATEGORIAS_DE_CONSUMO:
        return NaturezaDespesa.RECORRENTE_VARIAVEL, ""
    return NaturezaDespesa.NAO_DETERMINADA, ""


def _sem_mao_de_obra(alvo: str) -> str:
    """Retira "mão de obra" do texto: ali "obra" não é obra."""
    for termo in TERMOS_MAO_DE_OBRA:
        alvo = alvo.replace(termo, " ")
    return " ".join(alvo.split())


def _natureza_do_historico(historico, valor) -> tuple[str, str] | None:
    """Recorrência pelo histórico: apareceu em 2 dos 3 meses anteriores.

    ``historico`` é a lista de ocorrências anteriores da mesma chave, cada uma
    com ``competencia`` e ``valor``. Com menos de duas ocorrências não há
    histórico que baste, e a resposta é ``None`` — quem decide é o texto. Com
    duas ou mais, a despesa é recorrente; fixa quando os valores ficam dentro de
    ±15%, variável quando não ficam.
    """
    if not historico:
        return None
    meses = [item for item in historico if item.get("competencia")]
    if len(meses) < 2:
        return None

    valores = []
    for item in meses:
        numero = _decimal(item.get("valor"))
        if numero is not None:
            valores.append(numero)
    atual = _decimal(valor)
    if atual is not None:
        valores.append(atual)

    if len(valores) >= 2:
        media = sum(valores) / len(valores)
        variacao = media * TOLERANCIA_DA_RECORRENCIA
        fixa = bool(media) and all(abs(v - media) <= variacao for v in valores)
    else:
        fixa = True

    natureza = (
        NaturezaDespesa.RECORRENTE_FIXA if fixa else NaturezaDespesa.RECORRENTE_VARIAVEL
    )
    return natureza, _motivo_do_historico(meses)


def _motivo_do_historico(meses) -> str:
    """O motivo do histórico: "todo mês desde mai/2025"."""
    competencias = sorted(str(item["competencia"]) for item in meses)
    primeira = competencias[0]
    return f"todo mês desde {_mes_curto(primeira)}"


def _mes_curto(competencia: str) -> str:
    """``2025-05-01`` vira ``mai/2025``."""
    try:
        ano, mes = competencia[:7].split("-")
        indice = int(mes)
    except (ValueError, AttributeError):
        return competencia
    if 1 <= indice <= 12:
        return f"{MESES_ABREVIADOS[indice - 1]}/{ano}"
    return competencia


def _decimal(valor) -> Decimal | None:
    """Converte um texto decimal do contrato, sem levantar."""
    if valor is None:
        return None
    try:
        return Decimal(str(valor))
    except (InvalidOperation, ValueError):
        return None


def _contem(alvo: str, termos: tuple[str, ...]) -> bool:
    """Procura os termos em palavra inteira, como na categorização."""
    for termo in termos:
        padrao = rf"(?<![a-z0-9]){re.escape(termo)}(?![a-z0-9])"
        if re.search(padrao, alvo):
            return True
    return False


def rotulo(natureza: str) -> str:
    """Nome humano da natureza, para a tela."""
    try:
        return NaturezaDespesa(natureza).label
    except ValueError:
        return "A confirmar"
