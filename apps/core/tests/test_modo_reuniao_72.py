"""72 — menu recolhível e modo reunião: os itens que podem ir ao telão vêm marcados."""
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from apps.cadastros.tests.apoio import entrar_como
from apps.condominios.constants import Papel
from apps.governanca.tests.test_assembleia import criar_condominio


class ModoReuniaoTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertEqual(resposta.status_code, 200)
        self.html = resposta.content.decode()

    def _li_do_link(self, view_name):
        try:
            href = reverse(view_name)
        except NoReverseMatch:
            return None
        menu = self.html[self.html.index('id="layout-menu"'):self.html.index("</aside>")]
        posicao = menu.find(f'href="{href}')
        if posicao == -1:
            return None
        return menu[menu.rfind("<li", 0, posicao):posicao]

    def test_botoes_aparecem(self):
        self.assertIn("data-eithra-modo-reuniao", self.html)
        self.assertIn("data-eithra-recolher-menu", self.html)
        self.assertIn("eithra-modo-reuniao.js", self.html)

    def test_so_o_que_vai_ao_telao_vem_marcado(self):
        for view_name in ("governanca:assembleia", "core:predio", "projetos:lista"):
            with self.subTest(view_name=view_name):
                trecho = self._li_do_link(view_name)
                self.assertIsNotNone(trecho)
                self.assertIn("data-eithra-reuniao", trecho)
        for view_name in ("vision:cameras", "portaria:painel", "balancos:importacoes", "demandas:listagem"):
            with self.subTest(view_name=view_name):
                trecho = self._li_do_link(view_name)
                if trecho is not None:
                    self.assertNotIn("data-eithra-reuniao", trecho)
