"""A coluna de ações da listagem de demandas.

A célula reúne três controles lado a lado — concluir, contar novidade e o menu
de três pontos. Se a coluna for estreita demais, o ⋮ estoura para fora da
tabela e some atrás da barra de rolagem horizontal. Estes testes travam o que
faz os três ficarem sempre à vista: a largura da coluna, medida pela soma real
dos controles, e a coluna fixa à direita no CSS.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.services import criar_demanda
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo

# Os três controles da célula, cada um pelo próprio ícone: concluir, contar
# novidade e o menu de três pontos.
ICONES_DAS_ACOES = (
    "bx-check-circle",
    "bx-message-rounded-dots",
    "bx-dots-vertical-rounded",
)

# A largura mínima da coluna: três botões de ícone e o respiro entre eles.
LARGURA_MINIMA_REM = 8.75


class AcoesVisiveisTests(TestCase):
    """Uma demanda da gestão traz os três controles na linha da lista."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        criar_demanda(
            condominio=cls.condominio,
            criado_por=cls.gestao,
            titulo="Portão da garagem travando",
            descricao="Abre pela metade e volta.",
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _abrir(self, **parametros):
        resposta = self.client.get(reverse("demandas:listagem"), parametros)
        self.assertEqual(resposta.status_code, 200)
        return resposta

    def _celula_de_acoes(self, resposta):
        """O trecho de uma célula de ações, já recortado do corpo da tabela."""
        html = resposta.content.decode()
        corpo = html[html.index("<tbody>") : html.index("</tbody>")]
        inicio = corpo.index("eithra-col-acoes")
        return corpo[inicio : corpo.index("</td>", inicio)]

    def test_a_celula_traz_os_tres_controles(self):
        celula = self._celula_de_acoes(self._abrir())
        for icone in ICONES_DAS_ACOES:
            self.assertIn(icone, celula)

    def test_a_coluna_tem_largura_para_os_tres_controles(self):
        """O CSS reserva, para a coluna, a largura dos três ícones."""
        css = Path(settings.BASE_DIR, "static", "css", "eithra.css").read_text(
            encoding="utf-8"
        )
        regra = re.search(
            r"\.eithra-operational-table\s+\.eithra-col-acoes\s*\{([^}]*)\}", css
        )
        self.assertIsNotNone(regra, "Falta a regra da coluna de ações da listagem.")
        corpo = regra.group(1)

        # A coluna fica presa à direita, para o ⋮ não sair da tela ao rolar.
        self.assertIn("position: sticky", corpo)
        # E os ícones nunca quebram para uma segunda linha.
        self.assertIn("white-space: nowrap", corpo)

        largura = re.search(r"inline-size:\s*([\d.]+)rem", corpo)
        self.assertIsNotNone(largura, "A coluna de ações precisa de largura em rem.")
        self.assertGreaterEqual(float(largura.group(1)), LARGURA_MINIMA_REM)

    def test_a_linha_com_o_menu_aberto_sobe_acima_das_demais(self):
        """O menu ⋮ nunca pode ficar atrás dos ícones das linhas de baixo.

        A célula de ações é `sticky` e cria um contexto de empilhamento próprio,
        com o mesmo z-index de todas as linhas. Sem subir a linha que está com o
        menu aberto, ela pintava por trás dos ícones da linha seguinte.
        """
        css = Path(settings.BASE_DIR, "static", "css", "eithra.css").read_text(
            encoding="utf-8"
        )
        regra = re.search(
            r"tr:has\(\.dropdown-menu\.show\)\s+\.eithra-col-acoes\s*\{([^}]*)\}",
            css,
        )
        self.assertIsNotNone(
            regra, "Falta a regra que sobe a linha com o menu de ações aberto."
        )
        self.assertIn("z-index", regra.group(1))
