"""A tela dos balanços agrupada por ano: números do topo, mês que falta, resultado."""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from apps.balancos.views import _anos_da_lista, _moeda_com_sinal, _numeros_do_topo


def _linha(ano, mes, receitas, despesas, saldo="1000.00"):
    resultado = Decimal(receitas) - Decimal(despesas)
    return {
        "pk": f"{ano}-{mes}",
        "data": date(ano, mes, 1),
        "mes": str(mes),
        "competencia": f"{mes}/{ano}",
        "resultado_valor": resultado,
        "saldo": f"R$ {saldo}",
    }


class ListaPorAnoTests(SimpleTestCase):
    def test_agrupa_por_ano_e_abre_o_mais_recente(self):
        linhas = [_linha(2025, 2, "10", "5"), _linha(2025, 1, "10", "5"), _linha(2024, 12, "1", "2")]
        anos = _anos_da_lista(linhas)
        self.assertEqual([ano["ano"] for ano in anos], [2025, 2024])
        self.assertTrue(anos[0]["aberto"])
        self.assertFalse(anos[1]["aberto"])
        self.assertEqual(anos[0]["resultado"], "+ R$ 10,00")
        self.assertTrue(anos[1]["resultado_negativo"])

    def test_diz_o_mes_que_falta_no_meio(self):
        linhas = [_linha(2024, 3, "1", "1"), _linha(2024, 1, "1", "1")]
        anos = _anos_da_lista(linhas)
        self.assertIn("fevereiro", anos[0]["faltando"])

    def test_moeda_com_sinal(self):
        self.assertEqual(_moeda_com_sinal(Decimal("-825.32")), "− R$ 825,32")
        self.assertEqual(_moeda_com_sinal(Decimal("5290.21")), "+ R$ 5.290,21")

    def test_numeros_do_topo(self):
        linhas = [_linha(2024, 3, "1", "1", saldo="31.483,75"), _linha(2024, 1, "1", "1")]
        anos = _anos_da_lista(linhas)
        numeros = _numeros_do_topo(linhas, anos, [])
        self.assertEqual(numeros["saldo"], "R$ 31.483,75")
        self.assertTrue(any("fev/2024" in p for p in numeros["pendencias"]))
