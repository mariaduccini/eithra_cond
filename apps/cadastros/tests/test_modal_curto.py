"""Os modais curtos dos cadastros: o essencial à vista, o resto em Mais detalhes.

Vigia o recorte do formulário — os campos essenciais aparecem antes do link
"+ Mais detalhes", o resto fica depois dele — e as escolhas curtas em botões.
Campo obrigatório nunca fica escondido.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel

from .apoio import (
    criar_condominio,
    criar_equipamento,
    criar_fornecedor,
    criar_local,
    entrar_como,
)


def _formulario(corpo, id_modal):
    """O trecho do formulário de um modal, do id do modal até o fim do form."""
    inicio = corpo.index(f'id="{id_modal}"')
    return corpo[inicio : corpo.index("</form>", inicio)]


class ModalCurtoDeLocalTests(TestCase):
    """Nome e tipo à vista; a descrição fica em Mais detalhes."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        entrar_como(self.client, Papel.SINDICA, self.condominio)

    def test_novo_local_esconde_a_descricao(self):
        resposta = self.client.get(reverse("cadastros:locais"))
        corpo = resposta.content.decode()
        formulario = _formulario(corpo, "novo-local")
        self.assertIn("+ Mais detalhes (descrição)", formulario)
        referencia = formulario.index('id="mais-detalhes-local"')
        self.assertLess(formulario.index('name="nome"'), referencia)
        self.assertLess(formulario.index('name="tipo_local"'), referencia)
        self.assertGreater(formulario.index('name="descricao"'), referencia)

    def test_editar_local_esconde_a_descricao(self):
        local = criar_local(self.condominio)
        resposta = self.client.get(
            reverse("cadastros:locais"),
            {
                "condominio": str(self.condominio.pk),
                "abrir": "editar",
                "item": str(local.pk),
            },
        )
        formulario = _formulario(resposta.content.decode(), "editar-local")
        self.assertIn("+ Mais detalhes (descrição)", formulario)
        referencia = formulario.index('id="mais-detalhes-local-edicao"')
        self.assertLess(formulario.index('name="nome"'), referencia)
        self.assertLess(formulario.index('name="tipo_local"'), referencia)
        self.assertGreater(formulario.index('name="descricao"'), referencia)


class ModalCurtoDeEquipamentoTests(TestCase):
    """Nome, tipo e local à vista; o resto fica em Mais detalhes."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        entrar_como(self.client, Papel.SINDICA, self.condominio)

    def test_novo_equipamento_esconde_os_detalhes(self):
        resposta = self.client.get(reverse("cadastros:equipamentos"))
        formulario = _formulario(resposta.content.decode(), "novo-equipamento")
        referencia = formulario.index('id="mais-detalhes-equipamento"')
        self.assertLess(formulario.index('name="nome"'), referencia)
        self.assertLess(formulario.index('name="tipo_equipamento"'), referencia)
        self.assertLess(formulario.index('name="local"'), referencia)
        self.assertGreater(formulario.index('name="fabricante"'), referencia)
        self.assertGreater(formulario.index('name="numero_serie"'), referencia)

    def test_editar_equipamento_esconde_os_detalhes(self):
        equipamento = criar_equipamento(self.condominio)
        resposta = self.client.get(
            reverse("cadastros:equipamentos"),
            {
                "condominio": str(self.condominio.pk),
                "abrir": "editar",
                "item": str(equipamento.pk),
            },
        )
        formulario = _formulario(resposta.content.decode(), "editar-equipamento")
        referencia = formulario.index('id="mais-detalhes-equipamento-edicao"')
        self.assertLess(formulario.index('name="nome"'), referencia)
        self.assertLess(formulario.index('name="local"'), referencia)
        self.assertGreater(formulario.index('name="fabricante"'), referencia)
        self.assertGreater(formulario.index('name="numero_serie"'), referencia)


class ModalCurtoDeFornecedorTests(TestCase):
    """Nome, telefone e especialidades à vista; o tipo e o resto em Mais detalhes."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        entrar_como(self.client, Papel.SINDICA, self.condominio)

    def test_novo_fornecedor_mostra_so_o_essencial(self):
        resposta = self.client.get(reverse("cadastros:fornecedores"))
        formulario = _formulario(resposta.content.decode(), "novo-fornecedor")
        referencia = formulario.index('id="mais-detalhes-fornecedor"')
        self.assertLess(formulario.index('name="nome_razao_social"'), referencia)
        self.assertLess(formulario.index('name="telefone"'), referencia)
        self.assertLess(formulario.index('name="especialidades"'), referencia)
        self.assertGreater(formulario.index('name="tipo_pessoa"'), referencia)
        self.assertGreater(formulario.index('name="documento"'), referencia)

    def test_editar_fornecedor_mostra_so_o_essencial(self):
        fornecedor = criar_fornecedor(self.condominio)
        resposta = self.client.get(
            reverse("cadastros:fornecedores"),
            {
                "condominio": str(self.condominio.pk),
                "abrir": "editar",
                "item": str(fornecedor.pk),
            },
        )
        formulario = _formulario(resposta.content.decode(), "editar-fornecedor")
        referencia = formulario.index('id="mais-detalhes-fornecedor-edicao"')
        self.assertLess(formulario.index('name="nome_razao_social"'), referencia)
        self.assertLess(formulario.index('name="telefone"'), referencia)
        self.assertLess(formulario.index('name="especialidades"'), referencia)
        self.assertGreater(formulario.index('name="tipo_pessoa"'), referencia)

    def test_tipo_pessoa_vira_botoes(self):
        resposta = self.client.get(reverse("cadastros:fornecedores"))
        formulario = _formulario(resposta.content.decode(), "novo-fornecedor")
        self.assertIn('type="radio"', formulario)
        self.assertIn('name="tipo_pessoa"', formulario)
        self.assertIn("btn-check", formulario)
