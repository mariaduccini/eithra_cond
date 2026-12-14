"""71 — Simular na seção 2: cada cartão com valor leva o número cru; nada é gravado."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import entrar_como
from apps.condominios.constants import Papel
from apps.governanca.constants import ClasseProjeto
from apps.governanca.models import Projeto, ProjetoItem
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class SimularTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.5"))
        preencher(self.condominio, self.gestao, 12, receita=1000, despesa=800)

    def _get(self):
        return self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")

    def test_cartao_com_valor_leva_o_numero_cru(self):
        projeto = Projeto.objects.create(condominio=self.condominio, nome="Obra de teste",
                                         classe=ClasseProjeto.CRITICA, criado_por=self.gestao)
        ProjetoItem.objects.create(projeto=projeto, nome="Etapa", valor_previsto=Decimal("1234.50"))
        resposta = self._get()
        self.assertContains(resposta, 'data-eithra-valor="1234.50"')
        self.assertContains(resposta, "data-eithra-sim")

    def test_simular_nao_tem_formulario_que_grava(self):
        resposta = self._get()
        html = resposta.content.decode()
        inicio = html.index("data-eithra-sim-form")
        trecho = html[inicio - 200: inicio + 400]
        self.assertNotIn("method=", trecho)
        self.assertNotIn("csrf", trecho)
