"""O "Completar" do detalhe: um modal curto só com o que falta."""
from django.urls import reverse

from apps.manutencoes.tests.test_listagens import BaseDaListagemObjetiva


class CompletarTests(BaseDaListagemObjetiva):
    def _detalhe(self, manutencao):
        resposta = self.client.get(reverse("manutencoes:detalhe", args=[manutencao.pk]))
        self.assertEqual(resposta.status_code, 200)
        return resposta.content.decode()

    def test_mostra_so_os_campos_vazios(self):
        manutencao = self._manutencao("Analisar a vazão de água")
        html = self._detalhe(manutencao)
        self.assertIn('id="completar-manutencao"', html)
        inicio = html.index('id="completar-manutencao"')
        modal = html[inicio:html.index("</form>", inicio)]
        # O que falta aparece como campo de verdade.
        self.assertIn('name="equipamento"', modal)
        self.assertIn('name="custo_real"', modal)
        self.assertNotIn('type="hidden" name="custo_real"', modal)
        # O que já existe segue escondido, com o valor atual.
        self.assertIn('type="hidden" name="titulo"', modal)

    def test_completar_grava_sem_perder_o_resto(self):
        manutencao = self._manutencao("Analisar a vazão de água")
        html = self._detalhe(manutencao)
        inicio = html.index('id="completar-manutencao"')
        modal = html[inicio:html.index("</form>", inicio)]
        self.assertIn("Analisar a vazão de água", modal)
