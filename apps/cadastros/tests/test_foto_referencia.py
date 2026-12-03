"""A foto de referência de um equipamento: o arquivo, a referência e o que se vê.

A foto de referência é como o equipamento é quando está bom — a placa, a
etiqueta, o estado que serve de comparação quando algo falha. Aqui se verifica
o que a sustenta: a imagem é conferida pelo conteúdo real, vai para o
armazenamento privado e fica guardada apenas como referência; trocar não apaga a
anterior; a lista mostra a miniatura de quem já tem; e quem não responde pelo
condomínio é recusado.

O armazenamento nunca é o real: o provedor em memória é quem responde a tudo.
"""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cadastros import foto_referencia
from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_pessoa,
    entrar_como,
)
from apps.condominios.constants import Papel
from apps.core.tests.apoio import StorageDeMentira, jpg
from apps.demandas.tests.apoio import heic

BUCKET = "bucket-de-fotos-de-teste"

AJUSTES = dict(
    MANUTENCOES_STORAGE_BUCKET=BUCKET,
    MANUTENCOES_MAX_FOTO_BYTES=1 * 1024 * 1024,
)


def arquivo_que_nao_e_imagem(nome="anotacao.jpg"):
    """Um arquivo que só tem nome de imagem. O conteúdo não é imagem nenhuma."""
    return SimpleUploadedFile(nome, b"isto nao e uma imagem", content_type="image/jpeg")


@override_settings(**AJUSTES)
class FotoDeReferenciaTests(TestCase):
    """Guardar, trocar e mostrar a foto — sempre longe do armazenamento real."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.equipamento = criar_equipamento(self.condominio)
        self.provider = StorageDeMentira(bucket=BUCKET)
        self.obter = patch(
            "apps.manutencoes.evidencias.obter_provider",
            return_value=self.provider,
        )
        self.obter.start()
        self.addCleanup(self.obter.stop)

    def url(self):
        return reverse("cadastros:foto_referencia", args=[self.equipamento.pk])

    def test_jpg_grava_a_referencia_e_mostra_a_miniatura(self):
        pessoa = entrar_como(self.client, Papel.ADMINISTRADORA, self.condominio)
        self.client.post(self.url(), {"foto": jpg("referencia.jpg")})

        self.equipamento.refresh_from_db()
        self.assertTrue(self.equipamento.tem_foto_referencia)
        self.assertEqual(self.equipamento.foto_referencia_storage_provider, "mentira")
        self.assertEqual(self.equipamento.foto_referencia_storage_bucket, BUCKET)
        self.assertEqual(self.equipamento.foto_referencia_por, pessoa)
        self.assertIsNotNone(self.equipamento.foto_referencia_em)
        chave = self.equipamento.foto_referencia_storage_key
        self.assertIn(chave, self.provider.objetos)

        resposta = self.client.get(
            reverse("cadastros:equipamentos") + f"?condominio={self.condominio.pk}"
        )
        self.assertContains(resposta, "eithra-foto-referencia-thumb")
        self.assertContains(resposta, chave)

    def test_foto_de_celular_heic_vira_jpg(self):
        entrar_como(self.client, Papel.ADMINISTRADORA, self.condominio)
        self.client.post(self.url(), {"foto": heic("celular.heic")})

        self.equipamento.refresh_from_db()
        chave = self.equipamento.foto_referencia_storage_key
        self.assertTrue(chave.endswith(".jpg"))
        self.assertTrue(self.provider.objetos[chave].startswith(b"\xff\xd8"))

    def test_arquivo_que_nao_e_imagem_e_recusado(self):
        entrar_como(self.client, Papel.ADMINISTRADORA, self.condominio)
        self.client.post(self.url(), {"foto": arquivo_que_nao_e_imagem()})

        self.equipamento.refresh_from_db()
        self.assertFalse(self.equipamento.tem_foto_referencia)
        self.assertEqual(self.provider.objetos, {})

    def test_trocar_nao_apaga_a_foto_anterior(self):
        entrar_como(self.client, Papel.ADMINISTRADORA, self.condominio)

        self.client.post(self.url(), {"foto": jpg("primeira.jpg")})
        self.equipamento.refresh_from_db()
        primeira = self.equipamento.foto_referencia_storage_key

        self.client.post(self.url(), {"foto": jpg("segunda.jpg", marca="2")})
        self.equipamento.refresh_from_db()
        segunda = self.equipamento.foto_referencia_storage_key

        self.assertNotEqual(primeira, segunda)
        self.assertIn(primeira, self.provider.objetos)
        self.assertIn(segunda, self.provider.objetos)
        self.assertEqual(self.provider.removidos, [])

    def test_filtro_sem_foto_conta_so_os_que_faltam(self):
        gestora = criar_pessoa("gestora@exemplo.test")
        com_foto = criar_equipamento(self.condominio, nome="Elevador")
        foto_referencia.definir_foto(
            equipamento=com_foto, arquivo=jpg("referencia.jpg"), usuario=gestora
        )
        entrar_como(self.client, Papel.ADMINISTRADORA, self.condominio)

        resposta = self.client.get(
            reverse("cadastros:equipamentos")
            + f"?condominio={self.condominio.pk}&sem_foto=1"
        )

        self.assertTrue(resposta.context["somente_sem_foto"])
        self.assertEqual(resposta.context["total_sem_foto"], 1)
        self.assertEqual(len(resposta.context["equipamentos"]), 1)
        self.assertEqual(
            resposta.context["equipamentos"][0]["nome"], self.equipamento.nome
        )

    def test_quem_nao_gerencia_recebe_403(self):
        entrar_como(
            self.client, Papel.SUPERVISORA, self.condominio, "supervisora@exemplo.test"
        )
        resposta = self.client.post(self.url(), {"foto": jpg("referencia.jpg")})

        self.assertEqual(resposta.status_code, 403)
        self.equipamento.refresh_from_db()
        self.assertFalse(self.equipamento.tem_foto_referencia)
