"""73 — esclarecimentos na seção 0: aparecem com balanço, sem nome nem unidade."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_pessoa, criar_vinculo
from apps.condominios.constants import Papel
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class EsclarecimentosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        criar_unidade(cls.condominio, "Ap 1", Decimal("0.5"))
        preencher(cls.condominio, cls.gestao, 3, receita=1000, despesa=800)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_cartoes_aparecem_com_olhinho(self):
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertContains(resposta, "Os números do portal da Solução")
        self.assertContains(resposta, "A conta antiga no Bradesco")
        self.assertContains(resposta, 'data-eithra-ocultavel="esclarece-portal"')
        self.assertContains(resposta, 'data-eithra-ocultavel="esclarece-bradesco"')
