"""Os impostos das notas e as retenções que eles geram.

Um dicionário fixo e curto — o que cada sigla quer dizer — e a ligação entre a
linha de retenção e a nota a que ela pertence. Nada aqui inventa valor: a
conferência da retenção é sempre um aviso para a gestão, nunca um lançamento.

A retenção não é despesa nova: é dinheiro que o condomínio deixa de pagar ao
prestador e recolhe ao governo. Por isso ela aparece debaixo da nota, e não
como um gasto solto — e a soma que falta vira pergunta, não acusação.
"""
from __future__ import annotations

from decimal import Decimal

from apps.balancos.normalizadores import chave_de_comparacao, texto_para_decimal

# Uma linha de explicação para cada imposto, na linguagem de quem lê o balanço.
EXPLICACOES = {
    "INSS": "Contribuição previdenciária retida do prestador de serviço (11%).",
    "PIS": "Contribuição sobre o faturamento, retida na nota (0,65%).",
    "COFINS": "Contribuição sobre o faturamento, retida na nota (3%).",
    "CSLL": "Contribuição sobre o lucro, retida na nota (1%).",
    "IRRF": "Imposto de renda retido na fonte sobre o serviço.",
    "ISS": "Imposto sobre serviços, retido pelo tomador quando a lei exige.",
}

# Alíquotas esperadas numa nota de terceirização/mão de obra. Servem só à
# conferência por aviso: não geram lançamento nenhum.
ALIQUOTA_INSS = Decimal("0.11")
ALIQUOTA_PIS_COFINS_CSLL = Decimal("0.0465")

GRUPO_INSS = "INSS"
GRUPO_PIS_COFINS_CSLL = "PIS/COFINS/CSLL"

TERMOS_RETENCAO = ("retencao", "retencoes", "retido", "imposto retido")
TERMOS_MAO_DE_OBRA = ("terceirizacao", "mao de obra")
_IMPOSTOS = ("inss", "pis", "cofins", "csll", "irrf", "iss")


def _descricao(item: dict) -> str:
    """A descrição da linha, lida ou efetiva: os dois formatos convivem aqui."""
    return item.get("descricao") or item.get("descricao_original") or ""


def eh_retencao(descricao: str | None) -> bool:
    """Diz se a linha é uma retenção de imposto, e não uma despesa comum."""
    alvo = chave_de_comparacao(descricao or "")
    return any(termo in alvo for termo in TERMOS_RETENCAO)


def eh_mao_de_obra(descricao: str | None) -> bool:
    """Diz se a linha é uma nota de terceirização ou mão de obra."""
    alvo = chave_de_comparacao(descricao or "")
    return any(termo in alvo for termo in TERMOS_MAO_DE_OBRA)


def impostos_da_linha(descricao: str | None) -> tuple[str, ...]:
    """Os impostos citados numa linha, na ordem do dicionário fixo."""
    alvo = chave_de_comparacao(descricao or "")
    return tuple(sigla for sigla in EXPLICACOES if sigla.lower() in alvo)


def grupo_do_imposto(descricao: str | None) -> str | None:
    """A que grupo o valor da linha pertence: INSS ou PIS/COFINS/CSLL."""
    impostos = impostos_da_linha(descricao)
    tem_inss = "INSS" in impostos
    tem_psc = any(sigla in impostos for sigla in ("PIS", "COFINS", "CSLL"))
    if tem_inss and tem_psc:
        return f"{GRUPO_INSS}/{GRUPO_PIS_COFINS_CSLL}"
    if tem_inss:
        return GRUPO_INSS
    if tem_psc:
        return GRUPO_PIS_COFINS_CSLL
    return None


def vincular_retencoes(despesas) -> None:
    """Liga cada linha de retenção à nota a que ela pertence.

    Casa o fornecedor da nota com o nome citado na retenção — "Retenção INSS"
    que menciona "GS Facilities" fica presa à nota da GS. Escreve o ``id`` da
    nota no campo ``nota_vinculada`` da retenção. Sem fornecedor citado, ou sem
    nota no mesmo balanço, nada é ligado: ausência continua ausência.
    """
    notas: list[tuple[str, str]] = []
    for despesa in despesas:
        if eh_retencao(despesa.get("descricao_original")):
            continue
        fornecedor = despesa.get("fornecedor_candidato")
        nota_id = despesa.get("id")
        if fornecedor and nota_id:
            notas.append((fornecedor, nota_id))

    for despesa in despesas:
        if not eh_retencao(despesa.get("descricao_original")):
            continue
        alvo = chave_de_comparacao(despesa.get("descricao_original") or "")
        for fornecedor, nota_id in notas:
            if _fornecedor_no_texto(fornecedor, alvo):
                despesa["nota_vinculada"] = nota_id
                break


def _fornecedor_no_texto(fornecedor: str, alvo: str) -> bool:
    """Diz se o nome do fornecedor aparece citado no texto da retenção."""
    palavras = [p for p in chave_de_comparacao(fornecedor).split() if len(p) >= 3]
    return any(palavra in alvo.split() for palavra in palavras)


def retido_da_nota(despesas, nota_id: str) -> list[dict]:
    """O que foi retido de uma nota: por grupo, o valor lançado.

    ``despesas`` são os lançamentos como valem hoje (com ``id``, ``descricao``
    e ``valor``). Devolve uma lista de ``{"grupo", "valor"}`` para a tela
    mostrar debaixo da nota.
    """
    grupos: dict[str, Decimal] = {}
    for despesa in despesas:
        if despesa.get("nota_vinculada") != nota_id:
            continue
        if not eh_retencao(_descricao(despesa)):
            continue
        grupo = grupo_do_imposto(_descricao(despesa)) or "Retenções"
        valor = texto_para_decimal(despesa.get("valor")) or Decimal("0.00")
        grupos[grupo] = grupos.get(grupo, Decimal("0.00")) + valor
    return [{"grupo": grupo, "valor": valor} for grupo, valor in grupos.items()]


def perguntas_de_retencao(despesas) -> list[str]:
    """Avisos de nota sem a retenção esperada, para a gestão confirmar.

    Só para notas de terceirização/mão de obra: compara o retido com o esperado
    (≈11% de INSS e ≈4,65% de PIS/COFINS/CSLL). Quando o lançado fica abaixo do
    esperado, nasce a pergunta — que nunca aparece para o morador.
    """
    perguntas = []
    for despesa in despesas:
        if not eh_mao_de_obra(_descricao(despesa)):
            continue
        if eh_retencao(_descricao(despesa)):
            continue
        nota_id = despesa.get("id")
        if not nota_id:
            continue
        base = texto_para_decimal(despesa.get("valor")) or Decimal("0.00")
        if base <= 0:
            continue

        esperado = {
            GRUPO_INSS: (base * ALIQUOTA_INSS).quantize(Decimal("0.01")),
            GRUPO_PIS_COFINS_CSLL: (base * ALIQUOTA_PIS_COFINS_CSLL).quantize(
                Decimal("0.01")
            ),
        }
        lancado: dict[str, Decimal] = {}
        for item in retido_da_nota(despesas, nota_id):
            lancado[item["grupo"]] = item["valor"]

        for grupo, valor_esperado in esperado.items():
            valor_lancado = lancado.get(grupo, Decimal("0.00"))
            if valor_lancado >= valor_esperado:
                continue
            fornecedor = despesa.get("fornecedor") or "o prestador"
            perguntas.append(
                f"Confirmar com a administradora: a retenção da nota {fornecedor} "
                f"foi feita? Esperado ≈ {_moeda(valor_esperado)}, "
                f"lançado {_moeda(valor_lancado)}."
            )
    return perguntas


def _moeda(valor: Decimal) -> str:
    """Formata um valor em reais como a gestão lê."""
    texto = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {texto}"
