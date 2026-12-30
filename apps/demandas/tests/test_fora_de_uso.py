"""A marca "fora de uso": só com confirmação de gente, e só na demanda.

Fora de uso não é a situação "parado": é a marca que diz que o equipamento ou o
lugar não pode ser usado agora. Ela nunca nasce sozinha no service — a leitura do
relato só propõe o chip na revisão, e quem confirma é a gestão. Some quando a
pendência encerra e alimenta a lista da portaria agrupada pelo equipamento.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.core.predio import fora_de_uso_agora
from apps.demandas.constants import StatusDemanda, TipoEventoDemanda
from apps.demandas.models import parece_fora_de_uso
from apps.demandas.services import alterar_status, criar_demanda, definir_fora_de_uso
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)


class MarcaSoComConfirmacaoTests(TestCase):
    """O service nunca marca sozinho: só a marca vinda de alguém vale."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao-fu@exemplo.test", "Gestão")

    def test_relato_de_equipamento_parado_nao_marca_sozinho(self):
        elevador = criar_equipamento(self.condominio, nome="Elevador 2")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou",
            equipamento=elevador,
        )

        self.assertFalse(demanda.fora_de_uso)
        self.assertIsNone(demanda.fora_de_uso_desde)

    def test_marca_confirmada_grava_com_a_data(self):
        elevador = criar_equipamento(self.condominio, nome="Elevador 2")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou",
            equipamento=elevador,
            fora_de_uso=True,
        )

        self.assertTrue(demanda.fora_de_uso)
        self.assertIsNotNone(demanda.fora_de_uso_desde)

    def test_compra_parada_nao_aparece_em_fora_de_uso(self):
        local = criar_local(self.condominio, nome="Hall de entrada")
        criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Comprar tapete quebrado para o hall",
            local=local,
        )

        self.assertEqual(fora_de_uso_agora(self.condominio), [])


class PareceForaDeUsoTests(TestCase):
    """A leitura do relato: palavra inteira e sem tropeçar na negação."""

    def test_palavra_no_meio_nao_conta(self):
        self.assertFalse(parece_fora_de_uso("material separado para a obra"))

    def test_negacao_desfaz_a_leitura(self):
        self.assertFalse(parece_fora_de_uso("o portão não está travado"))

    def test_o_fato_continua_valendo(self):
        self.assertTrue(parece_fora_de_uso("o portão travou de novo"))


class PropostaNoWizardTests(TestCase):
    """A revisão continua propondo o chip, mesmo sem marcar nada no service."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao-wizard-fu@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.local = criar_local(cls.condominio, "Casa de bombas")

    def test_a_revisao_propoe_o_chip(self):
        self.client.force_login(self.gestao)
        resposta = self.client.post(
            reverse("demandas:criar"),
            {
                "condominio": str(self.condominio.pk),
                "relato": "a bomba parou",
                "local": str(self.local.pk),
                "wizard": "descricao",
            },
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(resposta.context["sugestoes"]["fora_de_uso"]["proposto"])


class SaidaAutomaticaTests(TestCase):
    """Concluir tira da lista e deixa o rastro no histórico."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao-saida@exemplo.test", "Gestão")

    def test_concluir_tira_da_lista_e_registra_historico(self):
        elevador = criar_equipamento(self.condominio, nome="Elevador 2")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou",
            equipamento=elevador,
            fora_de_uso=True,
        )
        self.assertEqual(len(fora_de_uso_agora(self.condominio)), 1)

        alterar_status(
            demanda=demanda,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )

        demanda.refresh_from_db()
        self.assertFalse(demanda.fora_de_uso)
        self.assertIsNone(demanda.fora_de_uso_desde)
        self.assertEqual(fora_de_uso_agora(self.condominio), [])
        self.assertTrue(
            demanda.historico.filter(
                tipo_evento=TipoEventoDemanda.FORA_DE_USO,
                descricao="Voltou a funcionar",
            ).exists()
        )

    def test_duas_demandas_no_mesmo_equipamento_so_saem_com_as_duas(self):
        elevador = criar_equipamento(self.condominio, nome="Elevador 2")
        primeira = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou de manhã",
            equipamento=elevador,
            fora_de_uso=True,
        )
        segunda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="O elevador 2 parou de novo",
            equipamento=elevador,
            fora_de_uso=True,
        )
        self.assertEqual(len(fora_de_uso_agora(self.condominio)), 1)

        alterar_status(
            demanda=primeira,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )
        self.assertEqual(len(fora_de_uso_agora(self.condominio)), 1)

        alterar_status(
            demanda=segunda,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )
        self.assertEqual(fora_de_uso_agora(self.condominio), [])


class MarcaManualTests(TestCase):
    """O mesmo item liga e desliga a marca, sempre com registro."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao-manual@exemplo.test", "Gestão")

    def test_marcar_e_desmarcar_pelo_servico(self):
        local = criar_local(self.condominio, nome="Salão de festas")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintura do salão",
            local=local,
        )
        self.assertFalse(demanda.fora_de_uso)

        definir_fora_de_uso(demanda=demanda, usuario=self.gestao, fora=True)
        demanda.refresh_from_db()
        self.assertTrue(demanda.fora_de_uso)
        self.assertEqual(len(fora_de_uso_agora(self.condominio)), 1)

        definir_fora_de_uso(demanda=demanda, usuario=self.gestao, fora=False)
        demanda.refresh_from_db()
        self.assertFalse(demanda.fora_de_uso)
        self.assertEqual(fora_de_uso_agora(self.condominio), [])
        self.assertEqual(
            demanda.historico.filter(
                tipo_evento=TipoEventoDemanda.FORA_DE_USO
            ).count(),
            2,
        )
