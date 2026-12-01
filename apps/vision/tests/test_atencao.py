"""A tela de atenção: quem entra, e as duas decisões que ela oferece.

A tela mostra o que a análise viu e ainda espera uma decisão. Quem enxerga as
câmeras decide; o morador recebe 403 — e nada é criado por engano. Confirmar
cria a demanda pelo fluxo de sempre; descartar não cria nada.
"""
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.models import Demanda
from apps.vision.constants import EstadoDoEvento, TipoDeEvento
from apps.vision.models import EventoVision

from . import apoio

EMAIL_DO_ROBO = "robo@exemplo.test"


@override_settings(EITHRA_AUTOMATION_USER_EMAIL=EMAIL_DO_ROBO)
class TelaDeAtencaoTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        apoio.criar_pessoa(EMAIL_DO_ROBO, "Robô do Eithra")
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(self.gravador, 1)

    def _evento(self, tipo=TipoDeEvento.SUGESTAO):
        return EventoVision.objects.create(
            condominio=self.condominio,
            gravador=self.gravador,
            camera=self.camera,
            tipo=tipo,
            rotulo="pessoa",
            confianca=0.9,
        )

    def _sindica(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        self.client.force_login(sindica)
        return sindica

    def test_morador_recebe_403(self):
        morador = apoio.criar_pessoa("morador@exemplo.test", "Morador")
        apoio.criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        resposta = self.client.get(reverse("vision:atencao"))
        self.assertEqual(resposta.status_code, 403)

    def test_sindica_ve_a_tela(self):
        self._sindica()
        self._evento()

        resposta = self.client.get(reverse("vision:atencao"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "pessoa")

    def test_confirmar_cria_demanda(self):
        self._sindica()
        evento = self._evento()

        resposta = self.client.post(
            reverse("vision:confirmar_evento", args=[evento.pk]),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.status_code, 302)

        evento.refresh_from_db()
        self.assertEqual(evento.estado, EstadoDoEvento.CONFIRMADO)
        self.assertIsNotNone(evento.demanda)
        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 1
        )

    def test_descartar_nao_cria_demanda(self):
        self._sindica()
        evento = self._evento(tipo=TipoDeEvento.ALERTA)

        resposta = self.client.post(
            reverse("vision:descartar_evento", args=[evento.pk]),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.status_code, 302)

        evento.refresh_from_db()
        self.assertEqual(evento.estado, EstadoDoEvento.DESCARTADO)
        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 0
        )

    def test_morador_nao_decide(self):
        morador = apoio.criar_pessoa("morador@exemplo.test", "Morador")
        apoio.criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)
        evento = self._evento()

        resposta = self.client.post(
            reverse("vision:descartar_evento", args=[evento.pk]),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.status_code, 403)

        evento.refresh_from_db()
        self.assertEqual(evento.estado, EstadoDoEvento.ABERTO)
