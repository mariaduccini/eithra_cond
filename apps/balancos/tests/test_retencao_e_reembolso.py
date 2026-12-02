"""A retenção e o reembolso num balanço do modelo atual.

Dois trechos de demonstrativo real, anonimizados de propósito: nenhum nome de
pessoa, CPF ou unidade. O que se verifica é como a leitura trata o número que
NÃO é valor — o número da nota ("NF.: 37") e o número da parcela ("01/04") —
porque foi justamente esse número que já entrou na soma como se fosse dinheiro.

A retenção e o reembolso não são lançamento novo do mês: são valores que saem
da mesma nota e que o demonstrativo imprime na quebra da descrição. O valor de
cada linha é o da coluna do lançamento; o resto é documento e parcela.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from apps.balancos.categorias import CategoriaEithra
from apps.balancos.extrator_atual import _varrer
from apps.balancos.impostos import eh_retencao
from apps.balancos.natureza_despesa import NaturezaDespesa
from apps.balancos.normalizadores import chave_de_comparacao
from apps.balancos.tests.test_extracao_atual import _linhas_das_paginas


def trecho_com_retencao() -> str:
    """Nota de terceirização com as retenções na quebra da descrição.

    Colunas como no PDF real: o agrupamento e o lançamento saem à esquerda, o
    título da subconta vem recuado à direita. A linha da retenção traz o número
    da nota ("NF.: 37", dois dígitos) antes do valor retido — e é esse número
    que a leitura não pode tomar por valor.
    """
    return "\n".join(
        [
            "Despesas Detalhadas",
            "              DESPESA COM PESSOAL",
            "                              Terceirização de Mão de Obra",
            "               20/07/2026 DEB. C/C NF.: 37 - Prestador Alfa Ltda - Retenção INSS 3.796,25",
            "                              Empresas",
            "               20/07/2026 DEB. C/C NF.: 37 - Prestador Alfa Ltda - Retenção PIS/COFINS 1.756,22",
            "                              e CSLL",
            "               27/07/2026 DEB. C/C Terceirização de Mão de Obra - Prestador Alfa Ltda - 32.535,93 38.088,40 55,04%",
            "TOTAL DA CONTA DESPESA COM PESSOAL 38.088,40 55,04%",
            "TOTAL DAS DESPESAS 38.088,40",
        ]
    )


def trecho_com_reembolso() -> str:
    """O reembolso da síndica, parcelado, impresso abaixo do lançamento.

    Cada parcela ("01/04", "02/04") é uma despesa com o valor da coluna; o
    "7 -" que precede o texto é o número da nota, e não dinheiro.
    """
    return "\n".join(
        [
            "Despesas Detalhadas",
            "              DESPESA OPERACIONAL",
            "                              Serviço de Limpeza",
            "               07/07/2026 DEB. C/C Serviço de Limpeza - Prestador Beta - 924,00",
            "                              NF.: 7 - Reembolso Síndica - Parcela 01/04",
            "               07/07/2026 DEB. C/C Serviço de Limpeza - Prestador Beta - 924,00 1.848,00 2,67%",
            "                              NF.: 7 - Reembolso Síndica - Parcela 02/04",
            "TOTAL DA CONTA DESPESA OPERACIONAL 1.848,00 2,67%",
            "TOTAL DAS DESPESAS 1.848,00",
        ]
    )


def _por_trecho(despesas, trecho: str):
    """As despesas cuja descrição contém o trecho."""
    alvo = chave_de_comparacao(trecho)
    return [item for item in despesas if alvo in item.descricao_normalizada]


class RetencaoNaQuebraTests(TestCase):
    """A retenção na quebra da descrição entra com o valor da coluna."""

    @classmethod
    def setUpTestData(cls):
        cls.varredura = _varrer(_linhas_das_paginas(trecho_com_retencao()))

    def test_numero_da_nota_nao_vira_valor(self):
        # "NF.: 37": o 37 não entra como valor — nem como -37.
        valores = sorted(item.valor for item in self.varredura.despesas)
        self.assertEqual(valores, ["1756.22", "32535.93", "3796.25"])

    def test_retencao_e_despesa_de_tributos(self):
        inss = _por_trecho(self.varredura.despesas, "Retenção INSS")
        self.assertEqual(len(inss), 1)
        self.assertEqual(inss[0].valor, "3796.25")
        self.assertTrue(eh_retencao(inss[0].descricao_original))
        self.assertEqual(inss[0].categoria_eithra, CategoriaEithra.TRIBUTOS_TAXAS)
        self.assertEqual(inss[0].natureza, NaturezaDespesa.RECORRENTE_VARIAVEL)

    def test_soma_bate_com_o_total_declarado(self):
        soma = sum(Decimal(item.valor) for item in self.varredura.despesas)
        self.assertEqual(self.varredura.despesas_total, "38088.40")
        self.assertEqual(soma, Decimal("38088.40"))


class ReembolsoDaSindicaTests(TestCase):
    """O reembolso parcelado é despesa; a parcela é rótulo, não valor."""

    @classmethod
    def setUpTestData(cls):
        cls.varredura = _varrer(_linhas_das_paginas(trecho_com_reembolso()))

    def test_cada_parcela_e_despesa_com_o_valor_da_coluna(self):
        valores = [item.valor for item in self.varredura.despesas]
        self.assertEqual(valores, ["924.00", "924.00"])
        self.assertNotIn("-7.00", valores)

    def test_parcela_fica_no_lancamento_sem_virar_valor(self):
        parcelas = sorted(
            item.parcela for item in self.varredura.despesas if item.parcela
        )
        self.assertEqual(parcelas, ["1/4", "2/4"])

    def test_soma_bate_com_o_total_declarado(self):
        soma = sum(Decimal(item.valor) for item in self.varredura.despesas)
        self.assertEqual(self.varredura.despesas_total, "1848.00")
        self.assertEqual(soma, Decimal("1848.00"))
