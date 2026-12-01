"""A gestão das regras operacionais do Vision.

A tela cria, ajusta e liga regras. A regra nasce **desligada** — quem cria não a
liga de uma vez —, e a ativação é uma decisão à parte. A associação às câmeras é
pela finalidade delas. Só quem enxerga o condomínio mexe nas regras; o morador
recebe 403.
"""
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.vision import eventos
from apps.vision.constants import (
    EstadoDoEvento,
    FinalidadeCamera,
    ResultadoDaRegra,
    TipoDeEvento,
)
from apps.vision.deteccao import Deteccao
from apps.vision.models import EventoVision, RegraOperacional

from . import apoio

EMAIL_DO_ROBO = "robo@exemplo.test"


def _deteccao(confianca=0.9, rotulo="pessoa"):
    return Deteccao(
        rotulo=rotulo,
        confianca=confianca,
        caixa={"x": 0.1, "y": 0.1, "largura": 0.2, "altura": 0.2},
    )


class GestaoDeRegrasTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(self.gravador, 1)

    def _sindica(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        self.client.force_login(sindica)
        return sindica

    def _dados(self, **campos):
        dados = {
            "nome": "Pessoa na garagem",
            "rotulo": "pessoa",
            "janela_min": "10",
            "repeticoes": "3",
            "resultado": ResultadoDaRegra.SUGESTAO,
            "condominio": str(self.condominio.pk),
        }
        dados.update(campos)
        return dados

    def test_morador_recebe_403(self):
        morador = apoio.criar_pessoa("morador@exemplo.test", "Morador")
        apoio.criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        self.assertEqual(self.client.get(reverse("vision:regras")).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("vision:salvar_regra"), self._dados()).status_code,
            403,
        )

    def test_sindica_ve_a_tela(self):
        self._sindica()
        self.assertEqual(self.client.get(reverse("vision:regras")).status_code, 200)

    def test_regra_nasce_desligada(self):
        usuario = self._sindica()
        resposta = self.client.post(reverse("vision:salvar_regra"), self._dados())
        self.assertEqual(resposta.status_code, 302)

        regra = RegraOperacional.objects.get()
        self.assertFalse(regra.ativa)
        self.assertEqual(regra.criado_por, usuario)
        self.assertEqual(regra.atualizado_por, usuario)

    def test_ativa_e_desliga(self):
        self._sindica()
        self.client.post(reverse("vision:salvar_regra"), self._dados())
        regra = RegraOperacional.objects.get()

        self.client.post(reverse("vision:alternar_regra", args=[regra.pk]))
        regra.refresh_from_db()
        self.assertTrue(regra.ativa)

        self.client.post(reverse("vision:alternar_regra", args=[regra.pk]))
        regra.refresh_from_db()
        self.assertFalse(regra.ativa)

    def test_editar_regra_nao_cria_outra(self):
        self._sindica()
        self.client.post(reverse("vision:salvar_regra"), self._dados())
        regra = RegraOperacional.objects.get()

        self.client.post(
            reverse("vision:editar_regra", args=[regra.pk]),
            self._dados(nome="Pessoa na portaria", repeticoes="5"),
        )
        self.assertEqual(RegraOperacional.objects.count(), 1)
        regra.refresh_from_db()
        self.assertEqual(regra.nome, "Pessoa na portaria")
        self.assertEqual(regra.repeticoes, 5)

    def test_regra_de_outro_condominio_nao_e_alcancada(self):
        self._sindica()
        outro = apoio.criar_condominio("Outro")
        de_fora = RegraOperacional.objects.create(
            condominio=outro, nome="De fora", rotulo="pessoa"
        )
        resposta = self.client.post(
            reverse("vision:alternar_regra", args=[de_fora.pk])
        )
        self.assertEqual(resposta.status_code, 404)


@override_settings(EITHRA_AUTOMATION_USER_EMAIL=EMAIL_DO_ROBO)
class ConfiancaDaRegraTests(TestCase):
    """A confiança mínima da regra: detecção fraca não dispara regra exigente."""

    def setUp(self):
        self.condominio = apoio.criar_condominio()
        apoio.criar_pessoa(EMAIL_DO_ROBO, "Robô do Eithra")
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(
            self.gravador,
            1,
            analise_habilitada=True,
            finalidade=FinalidadeCamera.GARAGEM,
        )

    def test_deteccao_abaixo_da_confianca_da_regra_nao_promove(self):
        RegraOperacional.objects.create(
            condominio=self.condominio,
            nome="Exigente",
            rotulo="pessoa",
            ativa=True,
            repeticoes=1,
            confianca_min=0.95,
            resultado=ResultadoDaRegra.SUGESTAO,
        )
        # Confiança 0.8 passa do corte geral (0.5) mas não da regra (0.95).
        eventos.avaliar_deteccoes(self.camera, [_deteccao(confianca=0.8)])
        eventos.avaliar_deteccoes(self.camera, [_deteccao(confianca=0.8)])
        evento = EventoVision.objects.get()
        self.assertEqual(evento.tipo, TipoDeEvento.OBSERVACAO)

    def test_deteccao_acima_da_confianca_da_regra_promove(self):
        RegraOperacional.objects.create(
            condominio=self.condominio,
            nome="Exigente",
            rotulo="pessoa",
            ativa=True,
            repeticoes=1,
            confianca_min=0.9,
            resultado=ResultadoDaRegra.ALERTA,
        )
        eventos.avaliar_deteccoes(self.camera, [_deteccao(confianca=0.95)])
        eventos.avaliar_deteccoes(self.camera, [_deteccao(confianca=0.95)])
        evento = EventoVision.objects.get()
        self.assertEqual(evento.tipo, TipoDeEvento.ALERTA)
        self.assertEqual(evento.estado, EstadoDoEvento.ABERTO)
