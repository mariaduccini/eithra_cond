"""O "Meu dia" saiu de vez: a URL antiga volta para o painel.

A tela que reunia o dia de cada um foi substituída pelo painel, que reúne o que
pede atenção. O endereço continua existindo só para não quebrar atalhos: quem
chega nele é levado para a Home.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)


class RedirecionamentoDoMeuDiaTests(TestCase):
    """Quem abre a URL antiga volta ao painel."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.operador = criar_pessoa("operador@exemplo.test", "Operador")
        criar_vinculo(self.operador, self.condominio, Papel.OPERACIONAL)

    def test_meu_dia_redireciona_para_a_home(self):
        self.client.force_login(self.operador)
        self.assertRedirects(
            self.client.get(reverse("core:meu_dia")), reverse("core:home")
        )

    def test_sem_login_nao_abre(self):
        # Continua exigindo acesso: quem não entrou é levado ao login.
        resposta = self.client.get(reverse("core:meu_dia"))
        self.assertEqual(resposta.status_code, 302)
