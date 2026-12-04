"""Modais curtos do plano preventivo: o essencial à vista, o ritmo em botões.

O modal de registrar e o de editar mostram só o essencial — o que fazer, de
quanto em quanto tempo, onde e quando volta — e guardam o resto atrás de
"+ Mais detalhes". A frequência é escolhida em botões ("Todo dia", "Toda
semana", "Todo mês", "A cada 3 meses", "A cada 6 meses", "Todo ano", "Outra"),
mas os campos de verdade do plano (frequencia, frequencia_intervalo_personalizado,
frequencia_unidade_personalizada) continuam os mesmos: cada escolha grava igual
ao formulário antigo.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.manutencoes.constants import FrequenciaUnidade
from apps.manutencoes.models import PlanoPreventivo
from apps.manutencoes.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo


class BaseDoModalCurto(TestCase):
    """Um condomínio com a Administradora e uma pessoa de gestão que o opera."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        administradora = criar_pessoa("administradora@exemplo.test", "Administradora")
        criar_vinculo(administradora, self.condominio, papel=Papel.ADMINISTRADORA)
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _dados(self, **campos):
        dados = {
            "condominio": str(self.condominio.pk),
            "titulo": "Revisão do reservatório",
            "proxima_data_prevista": "2026-12-01",
        }
        dados.update(campos)
        return dados

    def _criar(self, **campos):
        resposta = self.client.post(
            reverse("manutencoes:criar_plano"), self._dados(**campos)
        )
        self.assertEqual(resposta.status_code, 302)
        return PlanoPreventivo.objects.get()


class ModalDeCriarTests(BaseDoModalCurto):
    """O essencial fica à vista; o resto vai para os detalhes."""

    def test_essenciais_visiveis_e_detalhes_recolhidos(self):
        resposta = self.client.get(reverse("manutencoes:planos"))

        self.assertEqual(resposta.status_code, 200)
        html = resposta.content.decode()
        # Campo obrigatório nunca fica escondido: título e próxima data à vista.
        self.assertIn('name="titulo"', html)
        self.assertIn('name="proxima_data_prevista"', html)
        # O ritmo é escolhido em botões, com as opções previstas.
        self.assertIn("data-repete", html)
        for opcao in ("dia", "semana", "mes", "3meses", "6meses", "ano", "outra"):
            self.assertIn(f'data-repete-opcao="{opcao}"', html)
        # Os campos de verdade da frequência continuam no formulário.
        self.assertIn('name="frequencia"', html)
        self.assertIn('name="frequencia_intervalo_personalizado"', html)
        self.assertIn('name="frequencia_unidade_personalizada"', html)
        # O resto fica atrás de "+ Mais detalhes".
        self.assertIn("+ Mais detalhes", html)


class FrequenciaGravaComoOFormularioAntigoTests(BaseDoModalCurto):
    """Cada botão de ritmo grava os mesmos campos do formulário antigo."""

    def test_todo_dia(self):
        plano = self._criar(
            frequencia="personalizar",
            frequencia_intervalo_personalizado="1",
            frequencia_unidade_personalizada=FrequenciaUnidade.DIAS,
        )

        self.assertEqual(plano.frequencia_unidade, FrequenciaUnidade.DIAS)
        self.assertEqual(plano.frequencia_intervalo, 1)

    def test_toda_semana(self):
        plano = self._criar(
            frequencia="personalizar",
            frequencia_intervalo_personalizado="7",
            frequencia_unidade_personalizada=FrequenciaUnidade.DIAS,
        )

        self.assertEqual(plano.frequencia_unidade, FrequenciaUnidade.DIAS)
        self.assertEqual(plano.frequencia_intervalo, 7)

    def test_todo_mes(self):
        plano = self._criar(frequencia="todo_mes")

        self.assertEqual(plano.frequencia_unidade, FrequenciaUnidade.MESES)
        self.assertEqual(plano.frequencia_intervalo, 1)

    def test_a_cada_6_meses(self):
        plano = self._criar(
            frequencia="personalizar",
            frequencia_intervalo_personalizado="6",
            frequencia_unidade_personalizada=FrequenciaUnidade.MESES,
        )

        self.assertEqual(plano.frequencia_unidade, FrequenciaUnidade.MESES)
        self.assertEqual(plano.frequencia_intervalo, 6)

    def test_todo_ano(self):
        plano = self._criar(frequencia="todo_ano")

        self.assertEqual(plano.frequencia_unidade, FrequenciaUnidade.ANOS)
        self.assertEqual(plano.frequencia_intervalo, 1)

    def test_outra_a_cada_15_dias(self):
        plano = self._criar(
            frequencia="personalizar",
            frequencia_intervalo_personalizado="15",
            frequencia_unidade_personalizada=FrequenciaUnidade.DIAS,
        )

        self.assertEqual(plano.frequencia_unidade, FrequenciaUnidade.DIAS)
        self.assertEqual(plano.frequencia_intervalo, 15)


class ModalDeEditarTests(BaseDoModalCurto):
    """A edição reabre com o ritmo guardado e o mesmo padrão curto."""

    def test_editar_mostra_o_essencial_e_os_detalhes(self):
        plano = self._criar(frequencia="todo_mes")
        resposta = self.client.get(
            reverse("manutencoes:planos"), {"abrir": "editar", "item": str(plano.pk)}
        )

        self.assertEqual(resposta.status_code, 200)
        html = resposta.content.decode()
        self.assertIn("data-repete", html)
        self.assertIn("+ Mais detalhes", html)
        self.assertIn('name="proxima_data_prevista"', html)
