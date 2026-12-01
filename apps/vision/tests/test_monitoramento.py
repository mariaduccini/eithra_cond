"""Monitoramento robusto: manutenção, limites, suspeita e degradação.

Tudo com OpenCV e rede simulados — nenhuma câmera real. O que se exercita são as
decisões que protegem a operação: a câmera em manutenção some da rodada e volta
sozinha; a rodada tem teto de duração; a imagem parada vira **suspeita** antes de
virar congelamento; a degradação não vira demanda por padrão; e os limites são
configuráveis sem tocar no código.
"""
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.demandas.models import Demanda
from apps.vision import captura, configuracao, eventos, services
from apps.vision.constants import (
    CHECAGENS_PARA_CONGELADO,
    EstadoCamera,
    TipoDeEvento,
)
from apps.vision.models import EventoVision

from . import apoio

EMAIL_DO_ROBO = "robo@exemplo.test"


def _ler_serie(*quadros):
    """Ler_quadro devolvendo um quadro diferente a cada chamada, em ordem."""
    fila = [captura.Leitura(quadro=q) for q in quadros]

    def proximo(*_args, **_kwargs):
        return fila.pop(0) if fila else captura.Leitura()

    return proximo


@override_settings(EITHRA_AUTOMATION_USER_EMAIL=EMAIL_DO_ROBO)
class MonitoramentoTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        apoio.criar_pessoa(EMAIL_DO_ROBO, "Robô do Eithra")
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)

    def _checar(self, *quadros):
        """Roda uma checagem com a porta aberta e a série de quadros dada."""
        with patch.object(captura, "porta_aberta", return_value=True), patch.object(
            captura, "ler_quadro", side_effect=_ler_serie(*quadros)
        ):
            services.checar_gravador(self.gravador)

    # -- manutenção programada ----------------------------------------------

    def test_camera_em_manutencao_sai_da_rodada_e_volta_sozinha(self):
        camera = apoio.criar_camera(
            self.gravador,
            1,
            manutencao_ate=timezone.now() + timedelta(hours=2),
        )
        with patch.object(captura, "porta_aberta"):
            services.checar_gravador(self.gravador)
        # Nem chega a abrir a porta: nenhuma câmera a checar.
        self.assertFalse(camera in services._cameras_ativas(self.gravador))

        # Passado o horário, a câmera volta sozinha à rodada.
        camera.manutencao_ate = timezone.now() - timedelta(minutes=1)
        camera.save(update_fields=["manutencao_ate"])
        self.assertIn(camera, services._cameras_ativas(self.gravador))

    # -- limite de duração da rodada ----------------------------------------

    def test_rodada_que_ja_passou_do_prazo_nao_abre_porta(self):
        apoio.criar_camera(self.gravador, 1)
        prazo = timezone.now() - timedelta(seconds=1)
        with patch.object(captura, "porta_aberta") as porta:
            services.checar_todos(prazo=prazo)
        porta.assert_not_called()

    # -- suspeita de congelamento -------------------------------------------

    def test_imagem_parada_vira_suspeita_antes_de_confirmar(self):
        camera = apoio.criar_camera(self.gravador, 1)
        quadro = apoio.quadro_ruido(7)
        for _ in range(CHECAGENS_PARA_CONGELADO + 1):
            self._checar(quadro)

        camera.refresh_from_db()
        # Sem duração suficiente ainda não se afirma nada.
        self.assertNotEqual(camera.estado, EstadoCamera.IMAGEM_CONGELADA)

        # A repetição já dura acima do mínimo de suspeita: declara suspeita.
        camera.congelado_desde = timezone.now() - timedelta(
            minutes=configuracao.suspeita_congelado_min() + 1
        )
        camera.save(update_fields=["congelado_desde"])
        self._checar(quadro)

        camera.refresh_from_db()
        self.assertEqual(camera.estado, EstadoCamera.SUSPEITA_CONGELADO)
        self.assertEqual(camera.falhas_seguidas, 0)
        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 0
        )

    # -- degradação ---------------------------------------------------------

    def test_degradacao_nao_vira_demanda_por_padrao(self):
        camera = apoio.criar_camera(self.gravador, 1)
        self._checar(
            apoio.quadro_escuro(1),
            apoio.quadro_escuro(2),
            apoio.quadro_escuro(3),
        )
        camera.refresh_from_db()
        self.assertEqual(camera.estado, EstadoCamera.DEGRADADA)
        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 0
        )

    @override_settings(EITHRA_VISION={"degradada_gera_aviso": True})
    def test_degradacao_persistente_com_politica_ligada_cria_aviso(self):
        camera = apoio.criar_camera(self.gravador, 1)
        camera.degradada_desde = timezone.now() - timedelta(
            minutes=configuracao.degradada_limite_min() + 1
        )
        camera.save(update_fields=["degradada_desde"])

        self._checar(apoio.quadro_escuro(9))
        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 1
        )

    # -- configurabilidade --------------------------------------------------

    def test_limites_vem_do_settings(self):
        self.assertEqual(configuracao.falhas_para_aviso(), 3)
        with override_settings(EITHRA_VISION={"falhas_para_aviso": 7}):
            self.assertEqual(configuracao.falhas_para_aviso(), 7)
        # Fora do override, volta ao padrão.
        self.assertEqual(configuracao.falhas_para_aviso(), 3)

    def test_timeout_da_camera_usa_o_proprio_quando_definido(self):
        camera = apoio.criar_camera(self.gravador, 1, timeout_s=15)
        self.assertEqual(configuracao.timeout_da_camera(camera), 15000)

        camera.timeout_s = 0
        self.assertEqual(
            configuracao.timeout_da_camera(camera), configuracao.timeout_rtsp_ms()
        )

    # -- falha coletiva -----------------------------------------------------

    def test_queda_do_gravador_nao_gera_demanda_por_camera(self):
        apoio.criar_camera(self.gravador, 1)
        apoio.criar_camera(self.gravador, 2)
        with patch.object(captura, "porta_aberta", return_value=False):
            for _ in range(4):
                services.checar_gravador(self.gravador)
        # Uma causa (o DVR fora) → uma demanda, e não duas.
        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 1
        )

    # -- retenção das observações -------------------------------------------

    def test_limpar_observacoes_apaga_so_as_antigas_em_aberto(self):
        camera = apoio.criar_camera(self.gravador, 1)
        antiga = EventoVision.objects.create(
            condominio=self.condominio,
            camera=camera,
            rotulo="pessoa",
            tipo=TipoDeEvento.OBSERVACAO,
            quando=timezone.now()
            - timedelta(days=configuracao.retencao_observacao_dias() + 1),
        )
        recente = EventoVision.objects.create(
            condominio=self.condominio,
            camera=camera,
            rotulo="pessoa",
            tipo=TipoDeEvento.OBSERVACAO,
        )
        sugestao_antiga = EventoVision.objects.create(
            condominio=self.condominio,
            camera=camera,
            rotulo="pessoa",
            tipo=TipoDeEvento.SUGESTAO,
            quando=timezone.now()
            - timedelta(days=configuracao.retencao_observacao_dias() + 1),
        )

        apagadas = eventos.limpar_observacoes_antigas()
        self.assertEqual(apagadas, 1)
        self.assertFalse(EventoVision.objects.filter(pk=antiga.pk).exists())
        self.assertTrue(EventoVision.objects.filter(pk=recente.pk).exists())
        self.assertTrue(EventoVision.objects.filter(pk=sugestao_antiga.pk).exists())


__all__ = ["MonitoramentoTests"]
