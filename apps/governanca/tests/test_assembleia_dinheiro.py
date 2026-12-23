"""68 — "Onde está o dinheiro" vem dos balanços confirmados e muda sozinho com um mês novo."""
from datetime import date

from django.test import TestCase

from apps.balancos.models import BalancoMensal
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa
from apps.governanca.assembleia_dinheiro import onde_esta_o_dinheiro


class OndeEstaODinheiroTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.c = criar_condominio("Dinheiro")
        cls.autor = criar_pessoa("autor@exemplo.test", "Usuário Gestão")

    def mes(self, competencia, anterior, receitas, despesas, saldos=None):
        dados = {"saldo_anterior": str(anterior), "receitas_total": str(receitas),
                 "despesas_total": str(despesas), "leitura": {"saldos": saldos or []}}
        return BalancoMensal.objects.create(condominio=self.c, criado_por=self.autor,
                                            competencia=competencia, dados_validados=dados)

    def test_mes_novo_muda_o_caixa_sozinho(self):
        self.mes(date(2026, 9, 1), 30000, 60000, 57691, [{"identificacao": "CDB Fácil", "valor": "16240.51"}])
        self.assertEqual(onde_esta_o_dinheiro(self.c)["mes"], "set/2026")
        self.mes(date(2026, 10, 1), 32309, 64000, 60648)
        leitura = onde_esta_o_dinheiro(self.c)
        self.assertEqual(leitura["mes"], "out/2026")
        self.assertEqual(leitura["caixa"], "R$ 35.661,00")

    def test_sem_balanco_nao_quebra(self):
        self.assertIsNone(onde_esta_o_dinheiro(self.c))
