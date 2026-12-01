"""A organização do módulo Vision: visão geral e histórico.

A visão geral reúne o estado das câmeras e as áreas do módulo; o histórico é a
leitura das mudanças de estado no tempo. Quem enxerga as câmeras enxerga as duas;
o morador recebe 403.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.vision.constants import EstadoCamera
from apps.vision.models import EventoDeDisponibilidade

from . import apoio


class NavegacaoDoVisionTests(TestCase):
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
            self.client.get(reverse("vision:visao_geral")).status_code, 403
        )
        self.assertEqual(
            self.client.get(reverse("vision:historico")).status_code, 403
        )

    def test_visao_geral_abre_e_mostra_as_areas(self):
        self._sindica()
        resposta = self.client.get(reverse("vision:visao_geral"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Câmeras")
        self.assertContains(resposta, "Atenção")
        self.assertContains(resposta, "Regras")
        self.assertContains(resposta, "Histórico")

    def test_cameras_aponta_para_a_visao_geral(self):
        self._sindica()
        resposta = self.client.get(reverse("vision:cameras"))
        self.assertContains(resposta, reverse("vision:visao_geral"))

    def test_historico_mostra_as_mudancas_de_estado(self):
        self._sindica()
        EventoDeDisponibilidade.objects.create(
            condominio=self.condominio,
            gravador=self.gravador,
            camera=self.camera,
            estado_anterior=EstadoCamera.OK,
            estado=EstadoCamera.SEM_IMAGEM,
            descricao="Sem imagem na rodada.",
        )
        resposta = self.client.get(reverse("vision:historico"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, self.camera.nome)
        self.assertContains(resposta, "Sem imagem na rodada.")
