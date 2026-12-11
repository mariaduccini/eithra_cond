"""O padrão das grades: uma barra só, e o valor sem quebrar.

A grade é rolável na horizontal; num contêiner rolável, o eixo "auto" puxa o
outro, e o que passasse da altura da tabela abria uma segunda barra — dentro
dela. O menu de três pontos das últimas linhas era o que esticava essa altura.
Estes testes travam a correção: o menu flutua preso à janela, a grade não
cresce por dentro, e a coluna de valor não quebra em duas linhas.
"""
from datetime import date

from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.estoque.services import criar_compra
from apps.estoque.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)


class PadraoDaGradeTests(TestCase):
    """Uma gestão com compras suficientes para a grade passar da tela."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _compras(self, quantas=30):
        for _ in range(quantas):
            criar_compra(
                condominio=self.condominio,
                criado_por=self.gestao,
                data_compra=date.today(),
            )

    def _grade(self, resposta):
        """O trecho da grade, recortado do corpo da página."""
        html = resposta.content.decode()
        inicio = html.index('class="table-responsive')
        return html[inicio : html.index("</table>", inicio)]

    def test_grade_nao_cria_rolagem_vertical_por_dentro(self):
        self._compras()

        resposta = self.client.get(reverse("compras:listagem"))

        self.assertEqual(resposta.status_code, 200)
        grade = self._grade(resposta)
        self.assertNotIn("max-height", grade)
        self.assertNotIn("overflow-y", grade)

    def test_coluna_de_valor_tem_a_classe_que_alinha(self):
        self._compras()

        resposta = self.client.get(reverse("compras:listagem"))

        self.assertContains(resposta, 'eithra-col-valor">Total</th>')
        self.assertContains(resposta, 'eithra-col-valor">')

    def test_o_menu_da_grade_flutua_preso_a_janela(self):
        caminho = finders.find("js/eithra-listagens.js")
        self.assertIsNotNone(caminho)

        with open(caminho, encoding="utf-8") as arquivo:
            script = arquivo.read()

        self.assertIn("strategy", script)
        self.assertIn("fixed", script)

    def test_a_grade_trava_a_rolagem_vertical_no_css(self):
        caminho = finders.find("css/eithra.css")
        self.assertIsNotNone(caminho)

        with open(caminho, encoding="utf-8") as arquivo:
            css = " ".join(arquivo.read().split())

        self.assertIn(".table-responsive { overflow-y: hidden; }", css)
