"""Modais curtos das rotinas: o essencial à vista, o ritmo em botões.

O modal de registrar e o de editar mostram só o essencial e guardam o resto
atrás de "+ Mais detalhes". A repetição é escolhida em botões ("Todo dia",
"Toda semana", "Todo mês", "A cada 3 meses", "A cada 6 meses", "Todo ano",
"Outra"), mas os campos de verdade — periodicidade_tipo, intervalo, dia_semana,
dia_mes, mes_ano — continuam os mesmos: cada escolha grava igual ao formulário
antigo.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.core.constants import Prioridade
from apps.rotinas.constants import Periodicidade, TipoRotina
from apps.rotinas.models import RotinaRecorrente
from apps.rotinas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo


class BaseDoModalCurto(TestCase):
    """Uma pessoa de gestão ligada a um condomínio."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _dados(self, **campos):
        dados = {
            "condominio": str(self.condominio.pk),
            "titulo": "Verificação do ritmo",
            "tipo": TipoRotina.INSPECAO,
            "data_inicio": "2026-01-10",
            "prioridade": Prioridade.NORMAL,
        }
        dados.update(campos)
        return dados

    def _criar(self, **campos):
        resposta = self.client.post(reverse("rotinas:criar"), self._dados(**campos))
        self.assertEqual(resposta.status_code, 302)
        return RotinaRecorrente.objects.get()


class ModalDeCriarTests(BaseDoModalCurto):
    """O essencial fica à vista; o resto vai para os detalhes."""

    def test_essenciais_visiveis_e_detalhes_recolhidos(self):
        resposta = self.client.get(reverse("rotinas:listagem"))

        self.assertEqual(resposta.status_code, 200)
        html = resposta.content.decode()
        # Campo obrigatório nunca fica escondido: título e início estão à vista.
        self.assertIn('name="titulo"', html)
        self.assertIn('name="data_inicio"', html)
        # O ritmo é escolhido em botões, com as opções previstas.
        self.assertIn("data-repete", html)
        for opcao in ("dia", "semana", "mes", "3meses", "6meses", "ano", "outra"):
            self.assertIn(f'data-repete-opcao="{opcao}"', html)
        # O resto fica atrás de "+ Mais detalhes".
        self.assertIn("+ Mais detalhes", html)

    def test_inicio_assume_hoje_sem_pedir_a_data(self):
        """O início assume hoje; quem precisa de outra data abre os detalhes."""
        resposta = self.client.get(reverse("rotinas:listagem"))

        self.assertEqual(resposta.status_code, 200)
        html = resposta.content.decode()
        self.assertIn('type="hidden"', html)
        self.assertIn("data-repete-inicio=", html)


class RepeticaoGravaComoOFormularioAntigoTests(BaseDoModalCurto):
    """Cada botão de repetição grava os mesmos campos do formulário antigo."""

    def test_todo_dia(self):
        rotina = self._criar(periodicidade_tipo=Periodicidade.DIARIA, intervalo="1")

        self.assertEqual(rotina.periodicidade_tipo, Periodicidade.DIARIA)
        self.assertEqual(rotina.intervalo, 1)
        self.assertIsNone(rotina.dia_semana)
        self.assertIsNone(rotina.dia_mes)

    def test_toda_quarta(self):
        rotina = self._criar(
            periodicidade_tipo=Periodicidade.SEMANAL,
            intervalo="1",
            dia_semana="2",
        )

        self.assertEqual(rotina.periodicidade_tipo, Periodicidade.SEMANAL)
        self.assertEqual(rotina.intervalo, 1)
        self.assertEqual(rotina.dia_semana, 2)
        self.assertIsNone(rotina.dia_mes)

    def test_todo_dia_18(self):
        rotina = self._criar(
            periodicidade_tipo=Periodicidade.MENSAL,
            intervalo="1",
            dia_mes="18",
        )

        self.assertEqual(rotina.periodicidade_tipo, Periodicidade.MENSAL)
        self.assertEqual(rotina.intervalo, 1)
        self.assertEqual(rotina.dia_mes, 18)

    def test_a_cada_6_meses(self):
        rotina = self._criar(
            periodicidade_tipo=Periodicidade.MENSAL,
            intervalo="6",
            dia_mes="10",
        )

        self.assertEqual(rotina.periodicidade_tipo, Periodicidade.MENSAL)
        self.assertEqual(rotina.intervalo, 6)
        self.assertEqual(rotina.dia_mes, 10)

    def test_todo_ano_em_18_11(self):
        rotina = self._criar(
            periodicidade_tipo=Periodicidade.ANUAL,
            intervalo="1",
            dia_mes="18",
            mes_ano="11",
        )

        self.assertEqual(rotina.periodicidade_tipo, Periodicidade.ANUAL)
        self.assertEqual(rotina.intervalo, 1)
        self.assertEqual(rotina.dia_mes, 18)
        self.assertEqual(rotina.mes_ano, 11)

    def test_outra_a_cada_15_dias(self):
        rotina = self._criar(
            periodicidade_tipo=Periodicidade.INTERVALO_DIAS,
            intervalo="15",
        )

        self.assertEqual(rotina.periodicidade_tipo, Periodicidade.INTERVALO_DIAS)
        self.assertEqual(rotina.intervalo, 15)
        self.assertIsNone(rotina.dia_semana)
        self.assertIsNone(rotina.dia_mes)


class ModalDeEditarTests(BaseDoModalCurto):
    """A edição reabre com o ritmo guardado e o mesmo padrão curto."""

    def test_editar_mostra_o_essencial_e_os_detalhes(self):
        rotina = self._criar(
            titulo="Limpeza da caixa d'água",
            periodicidade_tipo=Periodicidade.MENSAL,
            intervalo="1",
            dia_mes="10",
        )
        resposta = self.client.get(
            reverse("rotinas:detalhe", args=[rotina.pk]), {"abrir": "editar"}
        )

        self.assertEqual(resposta.status_code, 200)
        html = resposta.content.decode()
        self.assertIn("data-repete", html)
        self.assertIn("+ Mais detalhes", html)
        # O ritmo guardado volta escrito nos campos de verdade.
        self.assertIn('name="periodicidade_tipo"', html)
        self.assertIn('name="dia_mes"', html)
