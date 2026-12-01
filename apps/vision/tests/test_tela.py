"""A tela das câmeras: quem entra, e as duas decisões que ela oferece.

A visão é infraestrutura do condomínio: a síndica e a supervisão enxergam; o
morador recebe 403, e não uma versão recortada. As duas alterações da tela —
dizer o local da câmera e marcá-la como crítica — são conferidas no backend.
"""
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import LocalOperacional
from apps.condominios.constants import Papel

from . import apoio


class TelaDasCamerasTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(self.gravador, 1)

    def test_morador_recebe_403(self):
        morador = apoio.criar_pessoa("morador@exemplo.test", "Morador")
        apoio.criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        resposta = self.client.get(reverse("vision:cameras"))
        self.assertEqual(resposta.status_code, 403)

    def test_sindica_ve_a_tela(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        self.client.force_login(sindica)

        resposta = self.client.get(reverse("vision:cameras"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, self.gravador.nome)

    def test_sindica_define_o_local_da_camera(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        self.client.force_login(sindica)
        local = LocalOperacional.objects.create(
            condominio=self.condominio, nome="Portaria"
        )

        resposta = self.client.post(
            reverse("vision:definir_local", args=[self.camera.pk]),
            {"local": str(local.pk), "condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.status_code, 302)
        self.camera.equipamento.refresh_from_db()
        self.assertEqual(self.camera.equipamento.local, local)

    def test_sindica_alterna_a_marca_critica(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        self.client.force_login(sindica)

        self.client.post(
            reverse("vision:alternar_critica", args=[self.camera.pk]),
            {"condominio": str(self.condominio.pk)},
        )
        self.camera.refresh_from_db()
        self.assertTrue(self.camera.critica)

    def test_morador_nao_alterna_a_marca_critica(self):
        morador = apoio.criar_pessoa("morador@exemplo.test", "Morador")
        apoio.criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        resposta = self.client.post(
            reverse("vision:alternar_critica", args=[self.camera.pk]),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.status_code, 403)
        self.camera.refresh_from_db()
        self.assertFalse(self.camera.critica)
