"""O destaque das linhas nas listas: um tom só, o mais forte."""
from django.test import SimpleTestCase

from apps.core.detalhe import destaque_da_linha


class DestaqueDaLinhaTests(SimpleTestCase):
    def test_perigo_vence_atencao(self):
        self.assertEqual(destaque_da_linha("warning", "danger"), "danger")

    def test_atencao_quando_nao_ha_perigo(self):
        self.assertEqual(destaque_da_linha("secondary", "warning"), "warning")

    def test_tons_comuns_nao_destacam(self):
        self.assertEqual(destaque_da_linha("secondary", "success", ""), "")

    def test_linha_encerrada_nunca_destaca(self):
        self.assertEqual(destaque_da_linha("danger", encerrada=True), "")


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
