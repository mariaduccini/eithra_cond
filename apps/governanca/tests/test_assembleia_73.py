"""73 — esclarecimentos na seção 0: aparecem com balanço, sem nome nem unidade."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import entrar_como
from apps.condominios.constants import Papel
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class EsclarecimentosTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        gestao = entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        preencher(self.condominio, gestao, 3, receita=1000, despesa=800)

    def test_cartoes_aparecem_com_olhinho(self):
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertContains(resposta, "Os números do portal da Solução")
        self.assertContains(resposta, "A conta antiga no Bradesco")
        self.assertContains(resposta, 'data-eithra-ocultavel="esclarece-portal"')
        self.assertContains(resposta, 'data-eithra-ocultavel="esclarece-bradesco"')
