"""Segurança do Vision: a credencial nunca sai da memória, e a trava segura a vez.

A senha da câmera só existe dentro da URL RTSP montada em memória. O que estes
testes garantem é que ela não vaza por texto, e que duas checagens não rodam ao
mesmo tempo.
"""
from django.test import SimpleTestCase

from apps.vision.seguranca import sem_credencial
from apps.vision.trava import Trava, TravaOcupada


class SemCredencialTests(SimpleTestCase):
    """O texto que vai para tela, log ou exceção não carrega usuário e senha."""

    def test_esconde_usuario_e_senha_da_url(self):
        url = "rtsp://admin:segredo-123@192.0.2.5:554/cam/realmonitor?channel=1"
        limpa = sem_credencial(url)
        self.assertNotIn("segredo-123", limpa)
        self.assertNotIn("admin", limpa)
        self.assertIn("***@192.0.2.5:554", limpa)

    def test_texto_sem_credencial_volta_como_veio(self):
        texto = "O gravador DVR01 não respondeu em 192.0.2.5:554."
        self.assertEqual(sem_credencial(texto), texto)

    def test_senha_com_arroba_nao_escapa(self):
        # A senha contém "@": mesmo assim, nada dela (nem o usuário) pode sobrar.
        url = "rtsp://admin:p@ss:w0rd@192.0.2.5:554/cam/realmonitor?channel=1"
        limpa = sem_credencial(url)
        self.assertNotIn("p@ss", limpa)
        self.assertNotIn("admin", limpa)
        self.assertIn("***@192.0.2.5:554", limpa)

    def test_usuario_sem_senha_tambem_e_escondido(self):
        # Sem ":" na credencial, antes a máscara não pegava — agora pega.
        url = "rtsp://admin@192.0.2.5:554/cam/realmonitor?channel=1"
        limpa = sem_credencial(url)
        self.assertNotIn("admin", limpa)
        self.assertIn("***@192.0.2.5:554", limpa)

    def test_url_sem_credencial_nao_e_mexida(self):
        url = "rtsp://192.0.2.5:554/cam/realmonitor?channel=1"
        self.assertEqual(sem_credencial(url), url)

    def test_texto_vazio_e_aceito(self):
        self.assertEqual(sem_credencial(""), "")


class TravaTests(SimpleTestCase):
    """A trava por arquivo impede duas checagens simultâneas."""

    def test_segunda_trava_do_mesmo_nome_e_recusada(self):
        nome = f"vision-teste-{id(self)}.lock"
        with Trava(nome):
            with self.assertRaises(TravaOcupada):
                with Trava(nome):
                    pass

    def test_trava_libera_depois_de_sair(self):
        nome = f"vision-teste-{id(self)}-livre.lock"
        with Trava(nome):
            self.assertTrue(Trava(nome).caminho.exists())
        # Solta, a mesma trava pode ser obtida de novo.
        with Trava(nome):
            pass
