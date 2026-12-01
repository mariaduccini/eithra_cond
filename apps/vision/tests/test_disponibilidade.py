"""Disponibilidade: o histórico de mudanças e a reconexão progressiva.

Tudo com OpenCV simulado — nenhuma rede. O que se exercita é o que o Vision
guarda quando o estado muda: um evento por mudança (e não por batida), o
registro da recuperação, e o intervalo que cresce quando o aparelho não volta.
Nada aqui grava imagem nem abre câmera real.
"""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.vision import captura, services
from apps.vision.constants import EstadoCamera, EstadoGravador
from apps.vision.models import EventoDeDisponibilidade

from . import apoio

EMAIL_DO_ROBO = "robo@exemplo.test"


@override_settings(EITHRA_AUTOMATION_USER_EMAIL=EMAIL_DO_ROBO)
class DisponibilidadeTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        apoio.criar_pessoa(EMAIL_DO_ROBO, "Robô do Eithra")
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(self.gravador, 1)

    def _sem_conexao(self):
        return patch.object(captura, "porta_aberta", return_value=False)

    def _intervalo(self):
        """Os minutos agendados para a próxima checagem do gravador."""
        return self.gravador.proxima_checagem_em - self.gravador.ultima_checagem

    def test_mudanca_de_estado_gera_um_evento_e_repetir_nao(self):
        with self._sem_conexao():
            services.checar_gravador(self.gravador)
        self.gravador.refresh_from_db()
        self.assertEqual(self.gravador.estado, EstadoGravador.SEM_CONEXAO)
        self.assertEqual(
            EventoDeDisponibilidade.objects.filter(gravador=self.gravador).count(), 1
        )

        with self._sem_conexao():
            services.checar_gravador(self.gravador)
        self.assertEqual(
            EventoDeDisponibilidade.objects.filter(gravador=self.gravador).count(), 1
        )

    def test_volta_registra_a_recuperacao(self):
        with self._sem_conexao():
            services.checar_gravador(self.gravador)

        with patch.object(captura, "porta_aberta", return_value=True), patch.object(
            captura, "ler_quadro", return_value=captura.Leitura(quadro=apoio.quadro_ruido(3))
        ):
            services.checar_gravador(self.gravador)

        self.gravador.refresh_from_db()
        self.assertEqual(self.gravador.estado, EstadoGravador.OK)
        self.assertIsNotNone(self.gravador.ultima_recuperacao_em)
        eventos = EventoDeDisponibilidade.objects.filter(gravador=self.gravador)
        self.assertEqual(eventos.count(), 2)
        self.assertEqual(eventos.first().estado, EstadoGravador.OK)

    def test_reconexao_progressiva_dobra_ate_o_teto(self):
        esperados = [10, 20, 40, 60, 60]
        with self._sem_conexao():
            for _ in range(5):
                services.checar_gravador(self.gravador)
                self.gravador.refresh_from_db()
                self.assertEqual(self._intervalo(), timedelta(minutes=esperados.pop(0)))

    def test_checar_todos_pula_gravador_fora_da_hora(self):
        self.gravador.proxima_checagem_em = timezone.now() + timedelta(hours=1)
        self.gravador.save(update_fields=["proxima_checagem_em"])

        with patch.object(captura, "porta_aberta") as porta:
            services.checar_todos()

        porta.assert_not_called()

    def test_camera_sem_conexao_registra_a_disponibilidade(self):
        with self._sem_conexao():
            services.checar_gravador(self.gravador)

        self.camera.refresh_from_db()
        self.assertEqual(self.camera.estado, EstadoCamera.SEM_CONEXAO)
        self.assertTrue(
            EventoDeDisponibilidade.objects.filter(camera=self.camera).exists()
        )
