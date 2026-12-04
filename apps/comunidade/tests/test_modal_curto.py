"""Os modais curtos da comunidade: o essencial à vista, o resto em Mais detalhes.

Vigia o recorte do formulário da pessoa — nome, tipo (em botões), WhatsApp e o
aceite de avisos ficam à vista; o resto vai para o "+ Mais detalhes". O tipo da
pessoa, por ter poucas alternativas, é escolha em botões.
"""
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_condominio, entrar_como
from apps.comunidade.tests import apoio
from apps.condominios.constants import Papel


def _formulario(corpo, id_modal):
    """O trecho do formulário de um modal, do id do modal até o fim do form."""
    inicio = corpo.index(f'id="{id_modal}"')
    return corpo[inicio : corpo.index("</form>", inicio)]


class ModalCurtoDePessoaTests(TestCase):
    """Nome, tipo, WhatsApp e aceite à vista; o resto fica em Mais detalhes."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        entrar_como(self.client, Papel.SINDICA, self.condominio)

    def test_nova_pessoa_mostra_so_o_essencial(self):
        resposta = self.client.get(reverse("comunidade:pessoas"))
        formulario = _formulario(resposta.content.decode(), "nova-pessoa")
        self.assertIn(
            "+ Mais detalhes (telefone, nome social, e-mail, documento)", formulario
        )
        referencia = formulario.index('id="mais-detalhes-pessoa"')
        self.assertLess(formulario.index('name="nome"'), referencia)
        self.assertLess(formulario.index('name="tipo_pessoa"'), referencia)
        self.assertLess(formulario.index('name="whatsapp"'), referencia)
        self.assertLess(formulario.index('name="aceita_avisos_whatsapp"'), referencia)
        self.assertGreater(formulario.index('name="nome_social"'), referencia)
        self.assertGreater(formulario.index('name="telefone"'), referencia)
        self.assertGreater(formulario.index('name="documento"'), referencia)

    def test_tipo_pessoa_vira_botoes(self):
        resposta = self.client.get(reverse("comunidade:pessoas"))
        formulario = _formulario(resposta.content.decode(), "nova-pessoa")
        self.assertIn('type="radio"', formulario)
        self.assertIn('name="tipo_pessoa"', formulario)
        self.assertIn("btn-check", formulario)

    def test_editar_pessoa_mostra_so_o_essencial(self):
        pessoa = apoio.criar_pessoa_da_comunidade(self.condominio)
        resposta = self.client.get(
            reverse("comunidade:pessoa", args=[pessoa.pk]),
            {"condominio": str(self.condominio.pk)},
        )
        formulario = _formulario(resposta.content.decode(), "editar-pessoa")
        referencia = formulario.index('id="mais-detalhes-pessoa-edicao"')
        self.assertLess(formulario.index('name="nome"'), referencia)
        self.assertLess(formulario.index('name="tipo_pessoa"'), referencia)
        self.assertLess(formulario.index('name="whatsapp"'), referencia)
        self.assertLess(formulario.index('name="aceita_avisos_whatsapp"'), referencia)
        self.assertGreater(formulario.index('name="nome_social"'), referencia)
        self.assertGreater(formulario.index('name="telefone"'), referencia)
