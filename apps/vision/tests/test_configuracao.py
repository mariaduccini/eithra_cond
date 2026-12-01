"""A configuração de uma câmera do Vision.

A tela ajusta o que é próprio da visão — finalidade, criticidade, vigia, análise,
manutenção e região de interesse —, e a validação é do backend. Quem enxerga as
câmeras configura; o morador recebe 403. Uma configuração incoerente é recusada:
em especial, análise ligada sem finalidade não pode chegar a analisar.
"""
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import LocalOperacional
from apps.condominios.constants import Papel
from apps.vision.constants import FinalidadeCamera

from . import apoio


class ConfiguracaoDaCameraTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.gravador = apoio.criar_gravador(self.condominio, canais=1)
        self.camera = apoio.criar_camera(self.gravador, 1)

    def _sindica(self):
        sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(sindica, self.condominio)
        self.client.force_login(sindica)
        return sindica

    def _url(self):
        return reverse("vision:configurar_camera", args=[self.camera.pk])

    def test_morador_recebe_403(self):
        morador = apoio.criar_pessoa("morador@exemplo.test", "Morador")
        apoio.criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        self.assertEqual(self.client.get(self._url()).status_code, 403)
        self.assertEqual(self.client.post(self._url(), {"nome": "x"}).status_code, 403)

    def test_sindica_abre_a_tela(self):
        self._sindica()
        resposta = self.client.get(self._url())
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, self.camera.nome)

    def test_salva_configuracao_valida(self):
        self._sindica()
        local = LocalOperacional.objects.create(
            condominio=self.condominio, nome="Portaria"
        )
        resposta = self.client.post(
            self._url(),
            {
                "nome": "Portaria — entrada",
                "local": str(local.pk),
                "finalidade": FinalidadeCamera.PORTARIA,
                "critica": "on",
                "monitoramento_ativo": "on",
                "analise_habilitada": "on",
                "timeout_s": "12",
                "roi_x": "10",
                "roi_y": "20",
                "roi_largura": "50",
                "roi_altura": "40",
            },
        )
        self.assertEqual(resposta.status_code, 302)

        self.camera.refresh_from_db()
        self.assertEqual(self.camera.equipamento.nome, "Portaria — entrada")
        self.assertEqual(self.camera.equipamento.local_id, local.pk)
        self.assertEqual(self.camera.finalidade, FinalidadeCamera.PORTARIA)
        self.assertTrue(self.camera.critica)
        self.assertTrue(self.camera.analise_habilitada)
        self.assertEqual(self.camera.timeout_s, 12)

        roi = self.camera.regiao_de_interesse
        self.assertAlmostEqual(roi[0], 0.10)
        self.assertAlmostEqual(roi[1], 0.20)
        self.assertAlmostEqual(roi[2], 0.50)
        self.assertAlmostEqual(roi[3], 0.40)

    def test_analise_sem_finalidade_e_recusada(self):
        self._sindica()
        resposta = self.client.post(
            self._url(),
            {
                "nome": "Sem finalidade",
                "analise_habilitada": "on",
                "monitoramento_ativo": "on",
            },
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "escolha a finalidade")

        self.camera.refresh_from_db()
        self.assertFalse(self.camera.analise_habilitada)

    def test_roi_parcial_e_recusada(self):
        self._sindica()
        resposta = self.client.post(
            self._url(),
            {"nome": "Parcial", "roi_x": "10", "roi_y": "20"},
        )
        self.assertEqual(resposta.status_code, 200)
        self.camera.refresh_from_db()
        self.assertIsNone(self.camera.regiao_de_interesse)

    def test_roi_fora_do_quadro_e_recusado(self):
        self._sindica()
        resposta = self.client.post(
            self._url(),
            {
                "nome": "Fora",
                "roi_x": "80",
                "roi_y": "0",
                "roi_largura": "50",
                "roi_altura": "10",
            },
        )
        self.assertEqual(resposta.status_code, 200)
        self.camera.refresh_from_db()
        self.assertIsNone(self.camera.regiao_de_interesse)

    def test_nao_muda_gravador_nem_canal(self):
        self._sindica()
        self.client.post(
            self._url(),
            {"nome": "Renomeada", "monitoramento_ativo": "on"},
        )
        self.camera.refresh_from_db()
        self.assertEqual(self.camera.gravador_id, self.gravador.pk)
        self.assertEqual(self.camera.canal, 1)

    def test_local_de_outro_condominio_nao_e_aceito(self):
        self._sindica()
        outro = apoio.criar_condominio("Outro")
        local_de_fora = LocalOperacional.objects.create(
            condominio=outro, nome="Anexo do outro"
        )
        resposta = self.client.post(
            self._url(),
            {"nome": "Câmera", "local": str(local_de_fora.pk)},
        )
        self.assertEqual(resposta.status_code, 200)
        self.camera.refresh_from_db()
        self.assertIsNone(self.camera.equipamento.local_id)
