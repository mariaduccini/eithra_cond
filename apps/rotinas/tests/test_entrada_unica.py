"""Atividades programadas com uma porta de entrada só (§J2A).

Rotina da equipe e manutenção de equipamento aparecem na mesma lista, na mesma
rota. A porta é o menu — "Atividades programadas", sem item de "Planos" —, e
quem chega por um link interno chega já recortado pelo que pediu.
"""
from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.core.context_processors import NAVIGATION
from apps.manutencoes.constants import FrequenciaUnidade
from apps.manutencoes.services import criar_plano_preventivo
from apps.rotinas.constants import Periodicidade
from apps.rotinas.services import criar_rotina
from apps.rotinas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)


class BaseDaEntradaUnica(TestCase):
    """Um condomínio com Administradora e uma pessoa de gestão que o opera."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")

        cls.administradora = criar_pessoa(
            "administradora@exemplo.test", "Administradora"
        )
        criar_vinculo(cls.administradora, cls.condominio, papel=Papel.ADMINISTRADORA)

        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _rotina(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Limpeza da caixa d'água",
            "data_inicio": date(2026, 1, 10),
            "periodicidade_tipo": Periodicidade.MENSAL,
            "dia_mes": 10,
        }
        base.update(campos)
        return criar_rotina(**base)

    def _plano(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Revisão do reservatório",
            "frequencia_unidade": FrequenciaUnidade.MESES,
            "frequencia_intervalo": 1,
            "proxima_data_prevista": date(2026, 2, 1),
        }
        base.update(campos)
        return criar_plano_preventivo(**base)

    def _linhas(self, **params):
        resposta = self.client.get(reverse("rotinas:listagem"), params)
        self.assertEqual(resposta.status_code, 200)
        return resposta, resposta.context["rotinas"]


class MenuTests(BaseDaEntradaUnica):
    """A porta única: o menu fala de atividades, e não de planos."""

    def test_menu_nao_mostra_planos(self):
        rotulos = [item["label"] for item in NAVIGATION]
        self.assertNotIn("Planos", rotulos)
        self.assertNotIn("Planos preventivos", rotulos)
        self.assertIn("Atividades programadas", rotulos)

    def test_atividades_programadas_aponta_para_a_lista_unica(self):
        item = next(i for i in NAVIGATION if i["label"] == "Atividades programadas")
        self.assertEqual(item["view_name"], "rotinas:listagem")


class LinkInternoTests(BaseDaEntradaUnica):
    """Os links internos agora levam à lista unificada, já recortada."""

    def test_botao_de_manutencoes_leva_a_lista_filtrada(self):
        resposta = self.client.get(reverse("manutencoes:listagem"))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(
            resposta, f"{reverse('rotinas:listagem')}?origem=manutencao"
        )

    def test_atividades_do_link_interno_mostram_so_planos(self):
        self._rotina(titulo="Lavar a caixa")
        self._plano(titulo="Trocar o filtro")

        _, linhas = self._linhas(origem="manutencao")

        self.assertEqual([linha["titulo"] for linha in linhas], ["Trocar o filtro"])


class ListaUnificadaTests(BaseDaEntradaUnica):
    """As duas origens na mesma lista, na ordem de atenção."""

    def test_mostra_as_duas_origens_juntas(self):
        self._rotina(titulo="Lavar a caixa")
        self._plano(titulo="Trocar o filtro")

        _, linhas = self._linhas()

        origens = {linha["titulo"]: linha["origem_rotulo"] for linha in linhas}
        self.assertEqual(origens["Lavar a caixa"], "Rotina da equipe")
        self.assertEqual(origens["Trocar o filtro"], "Manutenção de equipamento")

    def test_origem_rotina_recorta_so_as_rotinas(self):
        self._rotina(titulo="Lavar a caixa")
        self._plano(titulo="Trocar o filtro")

        _, linhas = self._linhas(origem="rotina")

        self.assertEqual([linha["titulo"] for linha in linhas], ["Lavar a caixa"])

    def test_o_vencido_vem_primeiro(self):
        self._rotina(
            titulo="Rotina futura",
            data_inicio=timezone.localdate() + timedelta(days=5),
            periodicidade_tipo=Periodicidade.DIARIA,
            intervalo=1,
            dia_mes=None,
        )
        self._plano(
            titulo="Plano vencido",
            proxima_data_prevista=timezone.localdate() - timedelta(days=2),
        )

        _, linhas = self._linhas()

        self.assertEqual(linhas[0]["titulo"], "Plano vencido")

    def test_plano_abre_a_edicao_na_propria_lista(self):
        plano = self._plano()

        _, linhas = self._linhas(origem="manutencao")

        # A edição da regra não tira mais a pessoa da lista: o mesmo endereço
        # abre o modal aqui, e a linha leva para ele.
        self.assertEqual(
            linhas[0]["url"],
            f"{reverse('rotinas:listagem')}?abrir=editar_plano&item={plano.pk}",
        )


class NovaAtividadeTests(BaseDaEntradaUnica):
    """O modal de registro oferece as duas portas grandes."""

    def test_oferece_manutencao_e_rotina(self):
        resposta = self.client.get(reverse("rotinas:listagem"))

        self.assertContains(resposta, "Nova atividade")
        self.assertContains(resposta, "Manutenção de equipamento")
        self.assertContains(resposta, "Rotina da equipe")
        self.assertContains(
            resposta, f"{reverse('manutencoes:planos')}?abrir=criar"
        )

    def test_porta_de_plano_abre_o_modal_existente(self):
        resposta = self.client.get(reverse("manutencoes:planos"), {"abrir": "criar"})

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context["modal_aberto"], "criar")

    def test_plano_salvo_volta_para_a_lista_unificada(self):
        resposta = self.client.post(
            reverse("manutencoes:criar_plano"),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "Revisão do reservatório",
                "frequencia": "todo_mes",
                "proxima_data_prevista": "2026-12-01",
            },
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(resposta.url, reverse("rotinas:listagem"))


class PareceRepetidaTests(BaseDaEntradaUnica):
    """O aviso de repetição aponta o par, sem criar nem fundir nada."""

    def test_titulos_iguais_recebem_o_aviso(self):
        self._rotina(titulo="Lavar a caixa")

        _, linhas = self._linhas()

        self.assertFalse(linhas[0]["parece_repetida"])

        self._rotina(titulo="Lavar a caixa")
        _, linhas = self._linhas()

        self.assertTrue(all(linha["parece_repetida"] for linha in linhas))
