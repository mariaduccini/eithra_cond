"""O saldo final não pode ser a linha de ajuste.

O documento abre o resumo com o saldo anterior, lança a linha de ajuste que
corrige a conta e só depois imprime o saldo final. Antes, a primeira linha com
cara de saldo ganhava — e o ajuste virava o saldo do mês. Aqui o texto é
sintético: nenhum dado de morador entra no repositório e nenhum PDF real é lido.
"""
from __future__ import annotations

from django.test import TestCase

from apps.balancos.extrator_atual import ler_balanco_atual
from apps.balancos.tests.apoio import gerar_pdf_textual


class SaldoFinalComAjusteTests(TestCase):
    """A linha de ajuste não é saldo; o fechamento escolhe o candidato certo."""

    def _ler(self, *linhas: str):
        return ler_balanco_atual(gerar_pdf_textual("\n".join(linhas)))

    def test_ajuste_antes_do_saldo_final_nao_vence(self):
        balanco, _ = self._ler(
            "Resumo Financeiro",
            "AJUSTE DE SALDO 649,46",
            "SALDO FINAL 22.558,00",
        )

        self.assertEqual(balanco.saldo_final, "22558.00")

    def test_escolhe_o_candidato_que_fecha_a_conta(self):
        balanco, _ = self._ler(
            "Resumo Financeiro",
            "Saldo anterior 10.000,00",
            "Saldo atual 8.000,00",
            "Receitas 30.000,00",
            "Despesas 22.000,00",
            "Saldo atual 18.000,00",
        )

        self.assertEqual(balanco.saldo_anterior, "10000.00")
        self.assertEqual(balanco.saldo_final, "18000.00")

    def test_sem_candidato_que_feche_vale_o_ultimo(self):
        balanco, _ = self._ler(
            "Resumo Financeiro",
            "Saldo anterior 10.000,00",
            "Saldo atual 8.000,00",
            "Receitas 30.000,00",
            "Despesas 22.000,00",
            "Saldo atual 5.000,00",
        )

        self.assertEqual(balanco.saldo_final, "5000.00")

    def test_estorno_nao_vira_saldo_anterior(self):
        balanco, _ = self._ler(
            "Resumo Financeiro",
            "ESTORNO SALDO ANTERIOR 10,00",
            "SALDO FINAL 1.000,00",
        )

        self.assertIsNone(balanco.saldo_anterior)
        self.assertEqual(balanco.saldo_final, "1000.00")
