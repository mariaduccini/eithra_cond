"""Descoberta dos canais do gravador.

O canal só vira câmera quando entrega imagem de verdade; rodar de novo não
duplica. E quando o gravador recusa a credencial, o Vision para aquele DVR na
hora — sem repetir a senha errada e sem deixá-la escapar na mensagem.
"""
import os
from unittest.mock import patch

from django.test import TestCase

from apps.vision import captura, services
from apps.vision.constants import EstadoGravador
from apps.vision.models import ConfiguracaoCamera

from . import apoio


class DescobrirCanaisTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.gravador = apoio.criar_gravador(self.condominio, canais=3)

    def _patches(self, leituras, porta=True):
        return (
            patch.object(captura, "porta_aberta", return_value=porta),
            patch.object(captura, "ler_quadro", side_effect=leituras),
        )

    def test_cria_so_os_canais_que_entregam_imagem(self):
        leituras = [
            captura.Leitura(quadro=apoio.quadro_ruido(1)),
            captura.Leitura(),  # canal 2 mudo
            captura.Leitura(quadro=apoio.quadro_ruido(3)),
        ]
        porta, ler = self._patches(leituras)
        with porta, ler:
            linhas = services.descobrir_canais(self.gravador)

        canais = list(
            ConfiguracaoCamera.objects.filter(gravador=self.gravador)
            .order_by("canal")
            .values_list("canal", flat=True)
        )
        self.assertEqual(canais, [1, 3])
        self.assertEqual([linha["tem_imagem"] for linha in linhas], [True, False, True])

    def test_descobrir_de_novo_nao_duplica(self):
        leituras = [
            captura.Leitura(quadro=apoio.quadro_ruido(1)),
            captura.Leitura(),
            captura.Leitura(quadro=apoio.quadro_ruido(3)),
        ]
        for _ in range(2):
            porta, ler = self._patches(leituras)
            with porta, ler:
                services.descobrir_canais(self.gravador)

        self.assertEqual(
            ConfiguracaoCamera.objects.filter(gravador=self.gravador).count(), 2
        )

    def test_credencial_recusada_para_o_gravador_na_primeira_tentativa(self):
        porta, ler = self._patches([captura.Leitura(recusada=True)])
        with porta, ler as ler_mock:
            with self.assertRaises(services.ErroDeVision):
                services.descobrir_canais(self.gravador)

        # Tentou só o primeiro canal: não insiste numa senha já recusada.
        self.assertEqual(ler_mock.call_count, 1)
        self.gravador.refresh_from_db()
        self.assertEqual(self.gravador.estado, EstadoGravador.CREDENCIAL_RECUSADA)

    def test_senha_nao_aparece_na_excecao(self):
        self.gravador.variavel_senha = "EITHRA_DVR01_SENHA"
        self.gravador.variavel_usuario = "EITHRA_DVR01_USUARIO"
        self.gravador.save(update_fields=["variavel_senha", "variavel_usuario"])

        porta, ler = self._patches([captura.Leitura(recusada=True)])
        with patch.dict(
            os.environ,
            {"EITHRA_DVR01_SENHA": "segredo-123", "EITHRA_DVR01_USUARIO": "admin"},
        ):
            with porta, ler:
                with self.assertRaises(services.ErroDeVision) as erro:
                    services.descobrir_canais(self.gravador)

        self.assertNotIn("segredo-123", str(erro.exception))
