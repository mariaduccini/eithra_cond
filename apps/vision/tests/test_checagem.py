"""Checagem de disponibilidade: o estado, o aviso e a volta da imagem.

Tudo aqui usa OpenCV simulado — nenhuma rede, nenhuma imagem real. O que se
exercita é a decisão do Vision: o que conta como "sem imagem", o que conta como
"imagem congelada", quando a gestão é incomodada com uma demanda e quando o
silêncio registra que a imagem voltou.
"""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.demandas.constants import PrioridadeDemanda, StatusDemanda
from apps.demandas.models import Demanda
from apps.vision import captura, services
from apps.vision.constants import (
    CONGELADO_MINIMO_MIN,
    EstadoCamera,
    EstadoGravador,
)

from . import apoio

EMAIL_DO_ROBO = "robo@exemplo.test"


@override_settings(EITHRA_AUTOMATION_USER_EMAIL=EMAIL_DO_ROBO)
class ChecagemTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        apoio.criar_pessoa(EMAIL_DO_ROBO, "Robô do Eithra")
        self.gravador = apoio.criar_gravador(self.condominio, canais=2)

    def _ler(self, leitura):
        """Porta aberta e o quadro que o teste mandar."""
        return (
            patch.object(captura, "porta_aberta", return_value=True),
            patch.object(captura, "ler_quadro", return_value=leitura),
        )

    def test_tcp_fechado_marca_sem_conexao_sem_abrir_rtsp(self):
        camera = apoio.criar_camera(self.gravador, 1)
        with patch.object(captura, "porta_aberta", return_value=False), patch.object(
            captura, "ler_quadro"
        ) as ler:
            services.checar_gravador(self.gravador)

        ler.assert_not_called()
        self.gravador.refresh_from_db()
        camera.refresh_from_db()
        self.assertEqual(self.gravador.estado, EstadoGravador.SEM_CONEXAO)
        self.assertEqual(camera.estado, EstadoCamera.SEM_CONEXAO)

    def test_quadro_preto_e_sem_imagem(self):
        camera = apoio.criar_camera(self.gravador, 1)
        porta, ler = self._ler(captura.Leitura(quadro=apoio.quadro_preto()))
        with porta, ler:
            services.checar_gravador(self.gravador)

        camera.refresh_from_db()
        self.assertEqual(camera.estado, EstadoCamera.SEM_IMAGEM)
        self.assertEqual(camera.falhas_seguidas, 1)

    def test_tres_quadros_iguais_por_tempo_viram_imagem_congelada(self):
        camera = apoio.criar_camera(self.gravador, 1)
        porta, ler = self._ler(captura.Leitura(quadro=apoio.quadro_ruido(7)))
        # Duas leituras iguais já bastam para a comparação; falta a duração.
        with porta, ler:
            for _ in range(2):
                services.checar_gravador(self.gravador)

        camera.refresh_from_db()
        self.assertNotEqual(camera.estado, EstadoCamera.IMAGEM_CONGELADA)
        # Envelhece o marco de congelamento: a imagem está parada há tempo.
        camera.congelado_desde = timezone.now() - timedelta(
            minutes=CONGELADO_MINIMO_MIN + 1
        )
        camera.save(update_fields=["congelado_desde"])

        with porta, ler:
            services.checar_gravador(self.gravador)

        camera.refresh_from_db()
        self.assertEqual(camera.estado, EstadoCamera.IMAGEM_CONGELADA)

    def test_imagem_degradada_nao_vira_demanda(self):
        """Muito escura não é "sem imagem": chegou, mas sem utilidade — sem chamado."""
        camera = apoio.criar_camera(self.gravador, 1)
        escuro = apoio.quadro_escuro()
        porta, ler = self._ler(captura.Leitura(quadro=escuro))
        with porta, ler:
            for _ in range(4):
                services.checar_gravador(self.gravador)

        camera.refresh_from_db()
        self.assertEqual(camera.estado, EstadoCamera.DEGRADADA)
        self.assertEqual(camera.falhas_seguidas, 0)
        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 0
        )

    def test_camera_em_manutencao_nao_e_checada(self):
        """Monitoramento desligado retira a câmera da rodada sem apagá-la."""
        camera = apoio.criar_camera(self.gravador, 1, monitoramento_ativo=False)
        porta, ler = self._ler(captura.Leitura(quadro=apoio.quadro_preto()))
        with porta, ler as ler_mock:
            services.checar_gravador(self.gravador)

        ler_mock.assert_not_called()
        camera.refresh_from_db()
        self.assertIsNone(camera.ultima_checagem)

    def test_queda_do_gravador_nao_gera_demanda_por_camera(self):
        """Falha coletiva é uma causa só: o DVR responde, não cada câmera."""
        apoio.criar_camera(self.gravador, 1)
        apoio.criar_camera(self.gravador, 2)
        with patch.object(captura, "porta_aberta", return_value=False):
            for _ in range(3):
                services.checar_gravador(self.gravador)

        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 1
        )

    def test_tres_falhas_criam_uma_demanda_e_a_quarta_nao_duplica(self):
        camera = apoio.criar_camera(self.gravador, 1)
        porta, ler = self._ler(captura.Leitura(quadro=apoio.quadro_preto()))
        with porta, ler:
            for _ in range(3):
                services.checar_gravador(self.gravador)

        camera.refresh_from_db()
        self.assertIsNotNone(camera.demanda_aberta)
        self.assertEqual(Demanda.objects.filter(condominio=self.condominio).count(), 1)

        with porta, ler:
            services.checar_gravador(self.gravador)

        self.assertEqual(Demanda.objects.filter(condominio=self.condominio).count(), 1)

    def test_volta_ao_normal_registra_e_nao_conclui(self):
        camera = apoio.criar_camera(self.gravador, 1)
        preto = captura.Leitura(quadro=apoio.quadro_preto())
        porta, ler = self._ler(preto)
        with porta, ler:
            for _ in range(3):
                services.checar_gravador(self.gravador)

        camera.refresh_from_db()
        demanda = camera.demanda_aberta
        self.assertIsNotNone(demanda)

        porta, ler = self._ler(captura.Leitura(quadro=apoio.quadro_ruido(9)))
        with porta, ler:
            services.checar_gravador(self.gravador)

        camera.refresh_from_db()
        self.assertEqual(camera.estado, EstadoCamera.OK)
        self.assertIsNone(camera.demanda_aberta)
        self.assertTrue(
            demanda.historico.filter(
                descricao__icontains="voltou a mandar imagem"
            ).exists()
        )
        demanda.refresh_from_db()
        self.assertNotEqual(demanda.status, StatusDemanda.CONCLUIDA)

    def test_camera_critica_sobe_o_aviso_com_prioridade_alta(self):
        camera = apoio.criar_camera(self.gravador, 1, critica=True)
        porta, ler = self._ler(captura.Leitura(quadro=apoio.quadro_preto()))
        with porta, ler:
            for _ in range(3):
                services.checar_gravador(self.gravador)

        camera.refresh_from_db()
        self.assertEqual(camera.demanda_aberta.prioridade, PrioridadeDemanda.ALTA)

    def test_credencial_recusada_marca_o_gravador_e_para_a_rodada(self):
        apoio.criar_camera(self.gravador, 1)
        apoio.criar_camera(self.gravador, 2)
        porta, ler = self._ler(captura.Leitura(recusada=True))
        with porta, ler as ler_mock:
            services.checar_gravador(self.gravador)

        # Só a primeira câmera foi tentada: sem credencial válida, não insiste.
        self.assertEqual(ler_mock.call_count, 1)
        self.gravador.refresh_from_db()
        self.assertEqual(self.gravador.estado, EstadoGravador.CREDENCIAL_RECUSADA)


class ResponsavelTests(TestCase):
    """O aviso é da supervisão; sem supervisão ativa, sobe para a síndica."""

    def setUp(self):
        self.condominio = apoio.criar_condominio()

    def test_sem_supervisao_o_responsavel_e_a_sindica(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        self.assertEqual(
            services.responsavel_do_condominio(self.condominio), sindica
        )

    def test_com_supervisao_o_responsavel_e_a_supervisao(self):
        from apps.condominios.constants import Papel

        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        supervisora = apoio.criar_pessoa("supervisora@exemplo.test", "Supervisão")
        apoio.criar_vinculo(supervisora, self.condominio, papel=Papel.SUPERVISORA)

        self.assertEqual(
            services.responsavel_do_condominio(self.condominio), supervisora
        )
