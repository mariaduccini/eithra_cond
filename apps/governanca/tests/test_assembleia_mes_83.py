"""83 — Seção 0 mês a mês, na versão dos moradores, no lugar da prestação da Solução."""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.balancos.models import BalancoMensal
from apps.cadastros.tests.apoio import criar_pessoa, criar_vinculo
from apps.condominios.constants import Papel
from apps.governanca.assembleia_mes import TODOS, visao
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade


def leitura(receitas=(), categorias=(), saldos=()):
    return {"receitas": list(receitas), "categorias": list(categorias), "saldos": list(saldos)}


class MesAMesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        criar_unidade(cls.condominio, "Ap 1", Decimal("0.5"))

    def setUp(self):
        self.client.force_login(self.gestao)

    def mes(self, competencia, anterior, receitas, despesas, detalhe=None):
        dados = {
            "saldo_anterior": str(anterior),
            "receitas_total": str(receitas),
            "despesas_total": str(despesas),
            "leitura": detalhe or leitura(),
        }
        return BalancoMensal.objects.create(
            condominio=self.condominio, criado_por=self.gestao,
            competencia=competencia, dados_validados=dados,
        )

    def test_todos_soma_o_ano_e_ignora_o_ano_anterior(self):
        self.mes(date(2025, 12, 1), 1000, 999, 1)
        self.mes(date(2026, 9, 1), 30000, 60000, 58000)
        self.mes(date(2026, 10, 1), 32000, 64000, 60000)
        dados = visao(self.condominio, TODOS)
        self.assertEqual(dados["entrou"], "R$ 124.000,00")
        self.assertEqual(dados["saiu"], "R$ 118.000,00")
        self.assertEqual(dados["saldo_inicial"], "R$ 30.000,00")
        self.assertEqual(dados["saldo_final"], "R$ 36.000,00")
        self.assertEqual(len(dados["opcoes"]), 3)  # todos + set + out; dez/2025 fora

    def test_escolhe_um_mes(self):
        self.mes(date(2026, 9, 1), 30000, 60000, 58000)
        self.mes(date(2026, 10, 1), 32000, 64000, 60000)
        dados = visao(self.condominio, "2026-09")
        self.assertEqual(dados["titulo"], "Setembro de 2026")
        self.assertEqual(dados["saldo_final"], "R$ 32.000,00")
        self.assertEqual(visao(self.condominio, "2019-01")["escolha"], TODOS)

    def test_receitas_sem_unidade_e_sem_interna(self):
        detalhe = leitura(receitas=[
            {"categoria_original": "Taxa condominial", "valor": "900.00"},
            {"descricao_normalizada": "acordo apto 1203", "valor": "100.00"},
            {"categoria_original": "Transferência", "valor": "5000.00", "interna": True},
        ])
        self.mes(date(2026, 10, 1), 0, 1000, 500, detalhe)
        nomes = [linha["nome"] for linha in visao(self.condominio, TODOS)["de_onde"]]
        self.assertIn("Taxa condominial", nomes)
        self.assertFalse(any("1203" in nome for nome in nomes))
        self.assertFalse(any("Transfer" in nome for nome in nomes))

    def test_tela_troca_a_prestacao_da_solucao(self):
        self.mes(date(2026, 10, 1), 32000, 64000, 60000)
        url = reverse("governanca:assembleia")
        resposta = self.client.get(f"{url}?condominio={self.condominio.pk}&mes=2026-10")
        self.assertContains(resposta, "Contas · Outubro de 2026")
        self.assertContains(resposta, 'data-eithra-ocultavel="mes-a-mes"')
        self.assertContains(resposta, 'name="mes"')
        self.assertNotContains(resposta, "Grupo Solução")
        self.assertNotContains(resposta, "63.050,95")

    def test_sem_balanco_nao_quebra(self):
        self.assertIsNone(visao(self.condominio, TODOS))
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertEqual(resposta.status_code, 200)
