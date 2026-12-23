"""O Eithra como aplicativo no celular: o manifest, o service worker e o offline.

O que estes testes travam: o manifest com os ícones que o Android exige
(inclusive o "maskable"), o service worker servido na raiz com alcance sobre
todo o site, a tela de sem internet abrindo sem depender de nada de fora e o
shell registrando o worker sem exigir entrada.
"""
import struct

from django.conf import settings
from django.test import TestCase
from django.urls import reverse


class ManifestDoAplicativoTests(TestCase):
    """O que o Android lê para montar o atalho na tela inicial."""

    def test_manifest_e_instalavel_e_tem_os_icones_do_android(self):
        resposta = self.client.get(reverse("manifest"))

        self.assertEqual(resposta.status_code, 200)
        dados = resposta.json()
        self.assertEqual(dados["display"], "standalone")
        self.assertEqual(dados["scope"], "/")
        icones = {(icone["sizes"], icone["purpose"]) for icone in dados["icons"]}
        self.assertIn(("192x192", "any"), icones)
        self.assertIn(("512x512", "any"), icones)
        # O maskable é o que permite ao Android recortar o ícone sem cortar a logo.
        self.assertIn(("512x512", "maskable"), icones)

    def test_os_icones_existem_no_tamanho_declarado(self):
        pasta = settings.STATICFILES_DIRS[0] / "img" / "pwa"
        for nome, lado in (
            ("icone-192.png", 192),
            ("icone-512.png", 512),
            ("icone-maskable-512.png", 512),
        ):
            with self.subTest(icone=nome):
                with open(pasta / nome, "rb") as arquivo:
                    cabecalho = arquivo.read(24)
                self.assertEqual(cabecalho[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack(">II", cabecalho[16:24]), (lado, lado))


class ServiceWorkerTests(TestCase):
    """O worker que guarda as telas e deixa o app abrir sem sinal."""

    def test_responde_na_raiz_com_alcance_de_todo_o_site(self):
        resposta = self.client.get("/sw.js")

        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(resposta["Content-Type"].startswith("text/javascript"))
        # Sem este cabeçalho o worker só valeria dentro de /static/.
        self.assertEqual(resposta["Service-Worker-Allowed"], "/")

    def test_nao_exige_entrada(self):
        """O navegador busca o worker sem sessão — a rota não pode pedir login."""
        resposta = self.client.get(reverse("service_worker"))

        self.assertNotEqual(resposta.status_code, 302)
        self.assertEqual(resposta.status_code, 200)

    def test_guarda_as_telas_e_descarta_ao_entrar(self):
        conteudo = self.client.get(reverse("service_worker")).content.decode()

        self.assertIn("eithra-paginas", conteudo)
        # A limpeza no login é o que protege o aparelho compartilhado da portaria.
        self.assertIn("/conta/entrar", conteudo)
        # A cópia offline da portaria vive no IndexedDB e sai junto com as telas.
        self.assertIn('deleteDatabase("eithra-portaria")', conteudo)


class TelaSemInternetTests(TestCase):
    """O aviso mostrado quando o celular perde o sinal."""

    def test_abre_sem_entrada_e_sem_dependencia_de_fora(self):
        resposta = self.client.get(reverse("offline"))

        self.assertEqual(resposta.status_code, 200)
        pagina = resposta.content.decode()
        self.assertIn("Você está sem internet", pagina)
        # Sem CSS externo a tela abre mesmo com o cache incompleto.
        self.assertNotIn('rel="stylesheet"', pagina)


class ShellDoAplicativoTests(TestCase):
    """O que toda tela do Eithra carrega para virar aplicativo."""

    def test_o_shell_registra_o_worker_e_traz_o_icone_do_iphone(self):
        resposta = self.client.get(reverse("accounts:login"))

        self.assertEqual(resposta.status_code, 200)
        pagina = resposta.content.decode()
        self.assertIn('navigator.serviceWorker.register("/sw.js")', pagina)
        self.assertIn("manifest.webmanifest", pagina)
        self.assertIn("apple-touch-icon", pagina)
