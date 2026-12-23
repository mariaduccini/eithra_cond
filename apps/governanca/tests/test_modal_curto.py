"""Os modais curtos da governança: o essencial à vista, o resto em Mais detalhes.

Vigia o recorte do formulário — os campos essenciais aparecem antes do link
"+ Mais detalhes", o resto fica depois dele. Campo obrigatório nunca fica
escondido: o tipo do documento, que dá sentido ao registro, segue à vista.
"""
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.condominios.constants import Papel

from . import apoio


def _formulario(corpo, id_modal):
    """O trecho do formulário de um modal, do id do modal até o fim do form."""
    inicio = corpo.index(f'id="{id_modal}"')
    return corpo[inicio : corpo.index("</form>", inicio)]


class ModalCurtoDeContratoTests(TestCase):
    """Objeto, fornecedor e prazos à vista; o resto fica em Mais detalhes."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("pessoa@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_novo_contrato_esconde_os_detalhes(self):
        resposta = self.client.get(reverse("governanca:contratos"))
        formulario = _formulario(resposta.content.decode(), "novo-contrato")
        self.assertIn("+ Mais detalhes (tipo, valores, cobertura)", formulario)
        referencia = formulario.index('id="mais-detalhes-contrato-novo"')
        self.assertLess(formulario.index('name="objeto"'), referencia)
        self.assertLess(formulario.index('name="fornecedor"'), referencia)
        self.assertLess(formulario.index('name="data_inicio"'), referencia)
        self.assertLess(formulario.index('name="data_fim"'), referencia)
        self.assertGreater(formulario.index('name="tipo_contrato"'), referencia)
        self.assertGreater(formulario.index('name="valor"'), referencia)

    def test_editar_contrato_esconde_os_detalhes(self):
        contrato = apoio.criar_contrato(self.condominio, self.gestao)
        resposta = self.client.get(
            reverse("governanca:contratos"),
            {
                "condominio": str(self.condominio.pk),
                "abrir": "editar",
                "item": str(contrato.pk),
            },
        )
        formulario = _formulario(resposta.content.decode(), "editar-contrato")
        referencia = formulario.index('id="mais-detalhes-contrato-edicao"')
        self.assertLess(formulario.index('name="objeto"'), referencia)
        self.assertLess(formulario.index('name="fornecedor"'), referencia)
        self.assertGreater(formulario.index('name="tipo_contrato"'), referencia)
        self.assertGreater(formulario.index('name="valor"'), referencia)


class ModalCurtoDeGarantiaTests(TestCase):
    """Descrição, fornecedor e prazos à vista; a referência e a cobertura escondidas."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("pessoa@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_nova_garantia_esconde_a_cobertura(self):
        resposta = self.client.get(reverse("governanca:garantias"))
        formulario = _formulario(resposta.content.decode(), "nova-garantia")
        self.assertIn("+ Mais detalhes (referência, cobertura)", formulario)
        referencia = formulario.index('id="mais-detalhes-garantia-nova"')
        self.assertLess(formulario.index('name="descricao"'), referencia)
        self.assertLess(formulario.index('name="fornecedor"'), referencia)
        self.assertLess(formulario.index('name="data_inicio"'), referencia)
        self.assertLess(formulario.index('name="data_fim"'), referencia)
        self.assertGreater(formulario.index('name="numero_referencia"'), referencia)
        self.assertGreater(formulario.index('name="equipamentos"'), referencia)

    def test_editar_garantia_esconde_a_cobertura(self):
        garantia = apoio.criar_garantia(self.condominio, self.gestao)
        resposta = self.client.get(
            reverse("governanca:garantias"),
            {
                "condominio": str(self.condominio.pk),
                "abrir": "editar",
                "item": str(garantia.pk),
            },
        )
        formulario = _formulario(resposta.content.decode(), "editar-garantia")
        referencia = formulario.index('id="mais-detalhes-garantia-edicao"')
        self.assertLess(formulario.index('name="descricao"'), referencia)
        self.assertLess(formulario.index('name="fornecedor"'), referencia)
        self.assertGreater(formulario.index('name="numero_referencia"'), referencia)
        self.assertGreater(formulario.index('name="equipamentos"'), referencia)


class ModalCurtoDeDocumentoTests(TestCase):
    """Título, tipo, emissor e validade à vista; o resto fica em Mais detalhes."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("pessoa@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_novo_documento_mostra_o_obrigatorio(self):
        resposta = self.client.get(reverse("governanca:documentos"))
        formulario = _formulario(resposta.content.decode(), "novo-documento")
        self.assertIn("+ Mais detalhes (referência, emissão, vínculos)", formulario)
        referencia = formulario.index('id="mais-detalhes-documento-novo"')
        self.assertLess(formulario.index('name="titulo"'), referencia)
        self.assertLess(formulario.index('name="tipo_documento"'), referencia)
        self.assertLess(formulario.index('name="emissor"'), referencia)
        self.assertLess(formulario.index('name="data_validade"'), referencia)
        self.assertGreater(formulario.index('name="numero_referencia"'), referencia)
        self.assertGreater(formulario.index('name="data_emissao"'), referencia)
        self.assertGreater(formulario.index('name="contratos"'), referencia)

    def test_editar_documento_mostra_o_obrigatorio(self):
        documento = apoio.criar_documento(self.condominio, self.gestao)
        resposta = self.client.get(
            reverse("governanca:documentos"),
            {
                "condominio": str(self.condominio.pk),
                "abrir": "editar",
                "item": str(documento.pk),
            },
        )
        formulario = _formulario(resposta.content.decode(), "editar-documento")
        referencia = formulario.index('id="mais-detalhes-documento-edicao"')
        self.assertLess(formulario.index('name="titulo"'), referencia)
        self.assertLess(formulario.index('name="tipo_documento"'), referencia)
        self.assertLess(formulario.index('name="emissor"'), referencia)
        self.assertLess(formulario.index('name="data_validade"'), referencia)
        self.assertGreater(formulario.index('name="numero_referencia"'), referencia)
        self.assertGreater(formulario.index('name="contratos"'), referencia)
