"""Caso real do relato de voz: equipamento certo, sem repetir a pergunta, passado.

A fala conta uma visita que já aconteceu ("esteve hoje"), nomeia um equipamento
do cadastro pelo nome ("elevador social") e diz para que o prestador veio
("consertar"). Nada disso pode ser perguntado de volta, e o equipamento nomeado
vence qualquer outro critério (§ decisões 2, 3 e 4).
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.cadastros.tests import apoio as cadastros_apoio
from apps.condominios.constants import Papel
from apps.core.interpretacao import Estado
from apps.portaria import interpretacao
from apps.portaria.constants import IntencaoPortaria
from apps.portaria.tests import apoio


def _hoje():
    return timezone.localdate().isoformat()


def _ontem():
    return (timezone.localdate() - timedelta(days=1)).isoformat()


class RelatoDeVisitaTests(TestCase):
    """Um condomínio com os dois elevadores e a Atlas no cadastro."""

    def setUp(self):
        self.usuario = apoio.criar_pessoa("porteiro@teste.com", "Porteiro")
        self.condominio = apoio.criar_condominio()
        apoio.criar_vinculo(self.usuario, self.condominio, papel=Papel.PORTEIRO)
        cadastros_apoio.criar_fornecedor(
            self.condominio,
            nome_razao_social="Atlas Elevadores Ltda.",
            nome_fantasia="Atlas",
        )
        cadastros_apoio.criar_equipamento(self.condominio, nome="Elevador social")
        cadastros_apoio.criar_equipamento(self.condominio, nome="Elevador de serviço")

    def _ler(self, fala):
        return interpretacao.interpretar(fala, condominio=self.condominio)

    def test_frase_do_caso_real_escolhe_o_elevador_social(self):
        leitura = self._ler(
            "O prestador de serviço da Atlas esteve hoje no condomínio para "
            "consertar o elevador social."
        )

        self.assertEqual(leitura.tipo, IntencaoPortaria.CHEGADA)
        self.assertEqual(leitura.entidade("empresa").valor, "Atlas")
        servico = leitura.entidade("servico")
        self.assertEqual(servico.valor, "Elevador social")
        self.assertEqual(servico.estado, Estado.CONFIRMADA)
        self.assertEqual(leitura.entidade("motivo").valor, "corretiva")
        self.assertEqual(leitura.entidade("visita").valor, _hoje())
        self.assertEqual(leitura.perguntas, ())

    def test_tecnico_veio_arrumar_o_elevador_social(self):
        leitura = self._ler("o técnico da Atlas veio arrumar o elevador social")

        self.assertEqual(leitura.entidade("servico").valor, "Elevador social")
        self.assertEqual(leitura.entidade("motivo").valor, "corretiva")
        self.assertEqual(leitura.entidade("visita").valor, _hoje())
        self.assertEqual(leitura.perguntas, ())

    def test_atlas_esta_aqui_vai_para_o_elevador_de_servico(self):
        leitura = self._ler("a Atlas está aqui para o elevador de serviço")

        self.assertEqual(leitura.entidade("servico").valor, "Elevador de serviço")
        self.assertEqual(leitura.entidade("servico").estado, Estado.CONFIRMADA)
        # Está aqui agora: a visita não nasceu encerrada, e não há motivo dito.
        self.assertNotIn("visita", leitura.entidades)
        self.assertNotIn("motivo", leitura.entidades)
        self.assertEqual(leitura.perguntas, ())

    def test_chegou_a_atlas_sem_servico(self):
        leitura = self._ler("chegou a Atlas")

        self.assertEqual(leitura.tipo, IntencaoPortaria.CHEGADA)
        self.assertEqual(leitura.entidade("empresa").valor, "Atlas")
        self.assertNotIn("servico", leitura.entidades)
        self.assertNotIn("visita", leitura.entidades)
        self.assertEqual(leitura.perguntas, ())

    def test_atlas_esteve_ontem_no_elevador_social(self):
        leitura = self._ler("a Atlas esteve ontem no elevador social")

        self.assertEqual(leitura.entidade("servico").valor, "Elevador social")
        visita = leitura.entidade("visita")
        self.assertIsNotNone(visita)
        self.assertEqual(visita.valor, _ontem())
        self.assertEqual(leitura.perguntas, ())
