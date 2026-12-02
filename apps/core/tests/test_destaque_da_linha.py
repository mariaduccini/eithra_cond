"""O destaque das linhas nas listas: um tom só, o mais forte."""
from datetime import timedelta

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.core.detalhe import destaque_da_linha
from apps.manutencoes.services import criar_manutencao
from apps.manutencoes.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo


class DestaqueDaLinhaTests(SimpleTestCase):
    def test_perigo_vence_atencao(self):
        self.assertEqual(destaque_da_linha("warning", "danger"), "danger")

    def test_atencao_quando_nao_ha_perigo(self):
        self.assertEqual(destaque_da_linha("secondary", "warning"), "warning")

    def test_tons_comuns_nao_destacam(self):
        self.assertEqual(destaque_da_linha("secondary", "success", ""), "")

    def test_linha_encerrada_nunca_destaca(self):
        self.assertEqual(destaque_da_linha("danger", encerrada=True), "")


class DestaqueNaListaDeManutencoesTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def test_manutencao_atrasada_ganha_borda_vermelha(self):
        criar_manutencao(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Trocar bomba",
            data_prevista=timezone.localdate() - timedelta(days=2),
        )
        resposta = self.client.get(reverse("manutencoes:listagem"))
        self.assertContains(resposta, "eithra-linha-destaque--danger")

    def test_prioridade_normal_nao_vira_selo(self):
        criar_manutencao(
            condominio=self.condominio, criado_por=self.gestao, titulo="Limpar caixa"
        )
        resposta = self.client.get(reverse("manutencoes:listagem"))
        self.assertNotContains(resposta, "eithra-linha-destaque")
        self.assertNotContains(resposta, ">Normal</span>")


class QuantosFiltrosTests(SimpleTestCase):
    class _Form:
        def __init__(self, dados):
            self.cleaned_data = dados

        def is_valid(self):
            return True

    def test_conta_so_o_que_esta_escondido(self):
        from apps.core.filtros import quantos_filtros

        form = self._Form({"busca": "bomba", "status": "aberta", "tipo": "", "minhas": True})
        self.assertEqual(quantos_filtros(form), 2)
