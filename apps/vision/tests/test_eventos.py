"""O motor de eventos: da detecção à sugestão, e a decisão humana.

Nenhuma imagem real entra aqui: a detecção é montada à mão, com o rótulo e a
confiança que o teste quiser. O que se exercita é a escada do motor — uma
detecção só é indício; repetida na janela, vira a mesma ocorrência; repetida o
bastante, vira sugestão — e a decisão da gestão: confirmar cria a demanda pelo
fluxo de sempre; descartar não cria nada. O Vision propõe, a pessoa decide.
"""
from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from apps.demandas.models import Demanda
from apps.vision import eventos
from apps.vision.constants import (
    JANELA_DE_DEDUPLICACAO_MIN,
    REPETICOES_PARA_SUGESTAO,
    EstadoDoEvento,
    TipoDeEvento,
)
from apps.vision.deteccao import Deteccao
from apps.vision.models import EventoVision

from . import apoio

EMAIL_DO_ROBO = "robo@exemplo.test"


def _deteccao(confianca=0.9, rotulo="pessoa"):
    return Deteccao(
        rotulo=rotulo,
        confianca=confianca,
        caixa={"x": 0.1, "y": 0.1, "largura": 0.2, "altura": 0.2},
    )


@override_settings(EITHRA_AUTOMATION_USER_EMAIL=EMAIL_DO_ROBO)
class MotorDeEventosTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        apoio.criar_pessoa(EMAIL_DO_ROBO, "Robô do Eithra")
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(self.gravador, 1, analise_habilitada=True)

    def _sugestao(self, **campos):
        campos.setdefault("tipo", TipoDeEvento.SUGESTAO)
        return EventoVision.objects.create(
            condominio=self.condominio,
            gravador=self.gravador,
            camera=self.camera,
            rotulo="pessoa",
            confianca=0.9,
            **campos,
        )

    def test_camera_sem_analise_nao_gera_evento(self):
        self.camera.analise_habilitada = False
        self.camera.save(update_fields=["analise_habilitada"])
        self.assertEqual(eventos.avaliar_deteccoes(self.camera, [_deteccao()]), [])
        self.assertEqual(EventoVision.objects.count(), 0)

    def test_confianca_abaixo_do_limite_e_ignorada(self):
        eventos.avaliar_deteccoes(self.camera, [_deteccao(confianca=0.2)])
        self.assertEqual(EventoVision.objects.count(), 0)

    def test_primeira_deteccao_abre_ocorrencia(self):
        tocados = eventos.avaliar_deteccoes(self.camera, [_deteccao()])
        self.assertEqual(len(tocados), 1)
        evento = EventoVision.objects.get()
        self.assertEqual(evento.rotulo, "pessoa")
        self.assertEqual(evento.tipo, TipoDeEvento.EVENTO)
        self.assertEqual(evento.estado, EstadoDoEvento.ABERTO)

    def test_camera_critica_abre_como_alerta(self):
        self.camera.critica = True
        self.camera.save(update_fields=["critica"])
        eventos.avaliar_deteccoes(self.camera, [_deteccao()])
        self.assertEqual(EventoVision.objects.get().tipo, TipoDeEvento.ALERTA)

    def test_repeticao_na_janela_nao_duplica(self):
        for _ in range(2):
            eventos.avaliar_deteccoes(self.camera, [_deteccao()])
        self.assertEqual(EventoVision.objects.count(), 1)
        self.assertEqual(EventoVision.objects.get().repeticoes, 2)

    def test_fora_da_janela_abre_nova_ocorrencia(self):
        eventos.avaliar_deteccoes(self.camera, [_deteccao()])
        depois = timezone.now() + timedelta(minutes=JANELA_DE_DEDUPLICACAO_MIN + 1)
        eventos.avaliar_deteccoes(self.camera, [_deteccao()], agora=depois)
        self.assertEqual(EventoVision.objects.count(), 2)

    def test_repeticao_suficiente_vira_sugestao(self):
        for _ in range(REPETICOES_PARA_SUGESTAO):
            eventos.avaliar_deteccoes(self.camera, [_deteccao()])
        evento = EventoVision.objects.get()
        self.assertEqual(evento.tipo, TipoDeEvento.SUGESTAO)
        self.assertTrue(evento.e_sugestao)

    def test_fora_da_regiao_de_interesse_e_ignorada(self):
        self.camera.regiao_de_interesse = {
            "x": 0.8,
            "y": 0.8,
            "largura": 0.1,
            "altura": 0.1,
        }
        self.camera.save(update_fields=["regiao_de_interesse"])
        eventos.avaliar_deteccoes(self.camera, [_deteccao()])
        self.assertEqual(EventoVision.objects.count(), 0)

    def test_confirmar_sugestao_cria_demanda(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        evento = self._sugestao()

        demanda = eventos.confirmar_sugestao(evento, sindica)
        evento.refresh_from_db()

        self.assertEqual(evento.estado, EstadoDoEvento.CONFIRMADO)
        self.assertEqual(evento.demanda, demanda)
        self.assertEqual(evento.confirmado_por, sindica)
        self.assertEqual(
            Demanda.objects.filter(condominio=self.condominio).count(), 1
        )

    def test_confirmar_evento_que_nao_e_sugestao_falha(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        evento = self._sugestao(tipo=TipoDeEvento.ALERTA)

        with self.assertRaises(eventos.ErroDeEvento):
            eventos.confirmar_sugestao(evento, sindica)

    def test_descartar_nao_cria_demanda(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        evento = self._sugestao()

        eventos.descartar_sugestao(evento, sindica)
        evento.refresh_from_db()

        self.assertEqual(evento.estado, EstadoDoEvento.DESCARTADO)
        self.assertEqual(Demanda.objects.filter(condominio=self.condominio).count(), 0)

    def test_concluir_duas_vezes_falha(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        evento = self._sugestao()

        eventos.descartar_sugestao(evento, sindica)
        with self.assertRaises(eventos.ErroDeEvento):
            eventos.descartar_sugestao(evento, sindica)

    def test_listar_atencao_so_traz_alerta_e_sugestao_abertos(self):
        self._sugestao(tipo=TipoDeEvento.EVENTO)
        self._sugestao(tipo=TipoDeEvento.ALERTA)
        self._sugestao(tipo=TipoDeEvento.SUGESTAO)
        self._sugestao(tipo=TipoDeEvento.ALERTA, estado=EstadoDoEvento.DESCARTADO)

        tipos = {evento.tipo for evento in eventos.listar_atencao(self.condominio)}
        self.assertEqual(tipos, {TipoDeEvento.ALERTA, TipoDeEvento.SUGESTAO})
