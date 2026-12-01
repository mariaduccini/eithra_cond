"""Os indicadores do Vision: a conta e o denominador, sem esconder o que falta.

O ponto que estes testes vigiam é o "sem avaliação": uma câmera que o Vision não
olhou não pode aparecer como disponível. E os indicadores de tempo têm de somar
os intervalos certos — inclusive a queda do gravador, que derruba todos os canais
de uma vez.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.vision import indicadores
from apps.vision.constants import (
    EstadoCamera,
    EstadoDoEvento,
    FinalidadeCamera,
    TipoDeEvento,
)
from apps.vision.models import EventoDeDisponibilidade, EventoVision

from . import apoio


class ResumoDeCamerasTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.gravador = apoio.criar_gravador(self.condominio, canais=3)

    def test_sem_avaliacao_nao_e_disponivel(self):
        """Câmera sem checagem não conta como boa: sem avaliadas, é None."""
        apoio.criar_camera(self.gravador, 1)  # sem ultima_checagem

        resumo = indicadores.resumo_de_cameras(self.condominio)

        self.assertEqual(resumo["total"], 1)
        self.assertEqual(resumo["avaliadas"], 0)
        self.assertEqual(resumo["sem_avaliacao"], 1)
        self.assertIsNone(resumo["disponibilidade"])

    def test_disponibilidade_usa_so_as_avaliadas(self):
        agora = timezone.now()
        boa = apoio.criar_camera(
            self.gravador,
            1,
            estado=EstadoCamera.OK,
            ultima_checagem=agora,
        )
        ruim = apoio.criar_camera(
            self.gravador,
            2,
            estado=EstadoCamera.SEM_IMAGEM,
            ultima_checagem=agora,
        )
        apoio.criar_camera(self.gravador, 3)  # sem avaliação, fora do denominador

        resumo = indicadores.resumo_de_cameras(self.condominio)

        self.assertEqual(resumo["total"], 3)
        self.assertEqual(resumo["avaliadas"], 2)
        self.assertEqual(resumo["sem_avaliacao"], 1)
        self.assertEqual(resumo["ok"], 1)
        self.assertEqual(resumo["com_problema"], 1)
        self.assertEqual(resumo["disponibilidade"], 0.5)
        self.assertIn(boa, indicadores.cameras_do_condominio(self.condominio))
        self.assertIn(ruim, indicadores.cameras_do_condominio(self.condominio))

    def test_monitoramento_desligado_sai_da_conta(self):
        agora = timezone.now()
        apoio.criar_camera(
            self.gravador,
            1,
            estado=EstadoCamera.OK,
            ultima_checagem=agora,
            monitoramento_ativo=False,
        )

        resumo = indicadores.resumo_de_cameras(self.condominio)

        self.assertEqual(resumo["avaliadas"], 0)
        self.assertIsNone(resumo["disponibilidade"])
        self.assertEqual(len(indicadores.cameras_sem_avaliacao(self.condominio)), 1)


class DisponibilidadeAgrupadaTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()

    def test_por_gravador_e_por_local(self):
        agora = timezone.now()
        dvr1 = apoio.criar_gravador(self.condominio, nome="DVR01", canais=2)
        dvr2 = apoio.criar_gravador(self.condominio, nome="DVR02", canais=2)
        apoio.criar_camera(
            dvr1, 1, estado=EstadoCamera.OK, ultima_checagem=agora
        )
        apoio.criar_camera(
            dvr1, 2, estado=EstadoCamera.SEM_IMAGEM, ultima_checagem=agora
        )
        apoio.criar_camera(dvr2, 1, estado=EstadoCamera.OK, ultima_checagem=agora)

        por_gravador = indicadores.disponibilidade_por_gravador(self.condominio)
        nomes = {grupo["rotulo"]: grupo for grupo in por_gravador}
        self.assertEqual(nomes["DVR01"]["avaliadas"], 2)
        self.assertEqual(nomes["DVR01"]["ok"], 1)
        self.assertEqual(nomes["DVR01"]["disponibilidade"], 0.5)
        self.assertEqual(nomes["DVR02"]["disponibilidade"], 1.0)

        por_local = indicadores.disponibilidade_por_local(self.condominio)
        # Sem local cadastrado, todas caem no grupo "Sem local".
        self.assertEqual(len(por_local), 1)
        self.assertEqual(por_local[0]["rotulo"], "Sem local")
        self.assertEqual(por_local[0]["avaliadas"], 3)


class JanelaDeTempoTests(TestCase):
    """O tempo indisponível, a recuperação e as falhas, numa janela fechada.

    A câmera começa "ok" no início da janela, cai por duas horas e volta. Numa
    janela de dez horas, isso dá 20% de indisponibilidade e uma recuperação de
    duas horas.
    """

    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(
            self.gravador, 1, estado=EstadoCamera.OK
        )
        self.desde = timezone.now() - timedelta(hours=10)
        self.agora = self.desde + timedelta(hours=10)
        self._evento(self.desde, EstadoCamera.OK)  # estado inicial conhecido
        self._evento(self.desde + timedelta(hours=2), EstadoCamera.SEM_IMAGEM)
        self._evento(self.desde + timedelta(hours=4), EstadoCamera.OK)

    def _evento(self, quando, estado):
        EventoDeDisponibilidade.objects.create(
            condominio=self.condominio,
            gravador=self.gravador,
            camera=self.camera,
            estado_anterior="",
            estado=estado,
            criado_em=quando,
        )

    def test_tempo_indisponivel(self):
        resultado = indicadores.tempo_indisponivel(
            self.condominio, self.desde, self.agora
        )
        self.assertEqual(resultado["avaliadas"], 1)
        self.assertEqual(resultado["segundos_observados"], 36000)
        self.assertEqual(resultado["segundos_indisponivel"], 7200)
        self.assertAlmostEqual(resultado["fracao_indisponivel"], 0.2)

    def test_recuperacao_media(self):
        resultado = indicadores.tempo_de_recuperacao(
            self.condominio, self.desde, self.agora
        )
        self.assertEqual(resultado["recuperacoes"], 1)
        self.assertEqual(resultado["media_segundos"], 7200)

    def test_falhas_e_recorrentes(self):
        resultado = indicadores.falhas_no_periodo(
            self.condominio, self.desde, self.agora, minimo=1
        )
        self.assertEqual(resultado["total"], 1)
        self.assertEqual(resultado["por_camera"][self.camera.pk], 1)
        self.assertEqual(resultado["recorrentes"], [self.camera])

    def test_sem_estado_inicial_nao_entra(self):
        """Sem transição antes da janela, não se sabe como estava — e sai da conta."""
        outro = apoio.criar_condominio("Outro")
        gravador = apoio.criar_gravador(outro, canais=1)
        apoio.criar_camera(gravador, 1, estado=EstadoCamera.OK)

        resultado = indicadores.tempo_indisponivel(outro, self.desde, self.agora)

        self.assertEqual(resultado["avaliadas"], 0)
        self.assertIsNone(resultado["fracao_indisponivel"])

    def test_queda_do_gravador_derruba_a_camera(self):
        """Um evento do gravador, sem câmera, já torna a câmera indisponível."""
        evento = EventoDeDisponibilidade.objects.create(
            condominio=self.condominio,
            gravador=self.gravador,
            camera=None,
            estado=EstadoCamera.SEM_CONEXAO,
            criado_em=self.desde + timedelta(hours=6),
        )
        resultado = indicadores.falhas_no_periodo(
            self.condominio, self.desde, self.agora
        )
        # A queda às 6h soma-se à das 2h: duas quedas na janela.
        self.assertEqual(resultado["total"], 2)
        self.assertIsNotNone(evento.pk)


class AtencaoEContextoTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(
            self.gravador, 1, finalidade=FinalidadeCamera.GARAGEM
        )

    def test_degradacao_persistente_respeita_o_limite(self):
        agora = timezone.now()
        antiga = apoio.criar_camera(
            self.gravador,
            2,
            estado=EstadoCamera.DEGRADADA,
            degradada_desde=agora - timedelta(minutes=40),
        )
        nova = apoio.criar_camera(
            self.gravador,
            3,
            estado=EstadoCamera.DEGRADADA,
            degradada_desde=agora - timedelta(minutes=10),
        )

        degradadas = indicadores.degradacao_persistente(
            self.condominio, agora=agora, limite_min=30
        )

        self.assertIn(antiga, degradadas)
        self.assertNotIn(nova, degradadas)

    def test_eventos_pendentes_e_decisoes(self):
        EventoVision.objects.create(
            condominio=self.condominio,
            gravador=self.gravador,
            camera=self.camera,
            tipo=TipoDeEvento.SUGESTAO,
            rotulo="pessoa",
            estado=EstadoDoEvento.ABERTO,
        )
        EventoVision.objects.create(
            condominio=self.condominio,
            gravador=self.gravador,
            camera=self.camera,
            tipo=TipoDeEvento.ALERTA,
            rotulo="pessoa",
            estado=EstadoDoEvento.ABERTO,
        )
        EventoVision.objects.create(
            condominio=self.condominio,
            gravador=self.gravador,
            camera=self.camera,
            tipo=TipoDeEvento.SUGESTAO,
            rotulo="pessoa",
            estado=EstadoDoEvento.CONFIRMADO,
        )

        self.assertEqual(indicadores.eventos_pendentes(self.condominio), 2)

        decisoes = indicadores.decisoes_sobre_sugestoes(self.condominio)
        self.assertEqual(decisoes["confirmadas"], 1)
        self.assertEqual(decisoes["descartadas"], 0)
        self.assertEqual(decisoes["demandas_originadas"], 0)


class TelaDeIndicadoresTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(self.gravador, 1)

    def _sindica(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        self.client.force_login(sindica)
        return sindica

    def test_morador_recebe_403(self):
        morador = apoio.criar_pessoa("morador@exemplo.test", "Morador")
        apoio.criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        self.assertEqual(
            self.client.get(reverse("vision:indicadores")).status_code, 403
        )

    def test_tela_abre_e_explica_o_denominador(self):
        self._sindica()
        resposta = self.client.get(reverse("vision:indicadores"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Disponibilidade atual")
        self.assertContains(resposta, "Sem avaliação")

    def test_visao_geral_aponta_para_os_indicadores(self):
        self._sindica()
        resposta = self.client.get(reverse("vision:visao_geral"))
        self.assertContains(resposta, reverse("vision:indicadores"))
