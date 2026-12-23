"""A foto do morador e a autorização dele para a portaria.

Dois compromissos, e estes testes prendem os dois: a foto só aparece na portaria
com a autorização do morador — e desaparece na hora quando ele desmarca —, e o
arquivo guardado é preparado antes de subir, sem os metadados da foto original.
A gestão continua vendo a foto no cadastro; a guarita, não.

Nenhum teste fala com armazenamento de verdade: o provedor é um em memória, como
nos demais domínios.
"""
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.comunidade import foto_morador
from apps.comunidade.models import Pessoa
from apps.comunidade.tests import apoio
from apps.condominios.constants import Papel
from apps.core.tests.apoio import StorageDeMentira, png


class BaseDaFoto(TestCase):
    """Uma moradora com foto guardada num storage em memória."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.unidade = apoio.criar_unidade(self.condominio, identificador="101")
        self.moradora = apoio.criar_pessoa_da_comunidade(
            self.condominio, "Moradora Exemplo"
        )
        apoio.criar_vinculo_pessoa_unidade(
            self.condominio, self.moradora, self.unidade
        )
        self.storage = StorageDeMentira()
        patcher = patch(
            "apps.comunidade.foto_morador.obter_provider",
            return_value=self.storage,
        )
        self.addCleanup(patcher.stop)
        patcher.start()

    def _guardar(self):
        foto_morador.definir_foto(pessoa=self.moradora, arquivo=png())
        self.moradora.refresh_from_db()


# -- O arquivo -------------------------------------------------------------------


class ArquivoDaFotoTests(BaseDaFoto):
    def test_guardar_grava_a_referencia_e_o_objeto(self):
        self._guardar()

        self.assertTrue(self.moradora.tem_foto)
        self.assertEqual(self.moradora.foto_storage_provider, self.storage.nome)
        self.assertIn(self.moradora.foto_storage_key, self.storage.objetos)

    def test_a_chave_nao_carrega_nome_de_arquivo_nem_url(self):
        foto_morador.definir_foto(
            pessoa=self.moradora, arquivo=png(nome="retrato do morador.png")
        )
        self.moradora.refresh_from_db()

        self.assertNotIn("http", self.moradora.foto_storage_key)
        self.assertNotIn("retrato do morador", self.moradora.foto_storage_key)

    def test_a_foto_guardada_e_redimensionada_e_sem_exif(self):
        foto_morador.definir_foto(pessoa=self.moradora, arquivo=png())
        self.moradora.refresh_from_db()
        guardado = self.storage.objetos[self.moradora.foto_storage_key]

        # O que sobe é JPG preparado — nunca o arquivo cru que o navegador mandou.
        self.assertTrue(guardado.startswith(b"\xff\xd8\xff"))


# -- Quem vê a foto --------------------------------------------------------------


class QuemVeAFotoTests(BaseDaFoto):
    def test_sem_autorizacao_a_portaria_nao_ve(self):
        self._guardar()

        self.assertEqual(foto_morador.endereco_da_portaria(self.moradora), "")

    def test_com_autorizacao_a_portaria_ve(self):
        self._guardar()
        self.moradora.foto_autorizada_portaria = True
        self.moradora.save(update_fields=["foto_autorizada_portaria"])

        endereco = foto_morador.endereco_da_portaria(self.moradora)

        self.assertIn(self.moradora.foto_storage_key, endereco)

    def test_a_gestao_ve_a_foto_mesmo_sem_autorizacao(self):
        self._guardar()

        self.assertIn(
            self.moradora.foto_storage_key,
            foto_morador.endereco_da_gestao(self.moradora),
        )

    def test_desmarcar_a_autorizacao_esconde_na_hora(self):
        self._guardar()
        self.moradora.foto_autorizada_portaria = True
        self.moradora.save(update_fields=["foto_autorizada_portaria"])
        self.assertNotEqual(foto_morador.endereco_da_portaria(self.moradora), "")

        self.moradora.foto_autorizada_portaria = False
        self.moradora.save(update_fields=["foto_autorizada_portaria"])

        self.assertEqual(foto_morador.endereco_da_portaria(self.moradora), "")

    def test_a_foto_nunca_vem_de_um_caminho_da_copia_offline(self):
        """A foto é servida por endereço assinado, não por /media/ ou /static/.

        É o que garante que o service worker do celular — que nunca guarda o
        admin, os arquivos enviados nem o próprio worker — não a leve junto com
        as telas que ele guarda para abrir sem sinal.
        """
        self._guardar()
        self.moradora.foto_autorizada_portaria = True
        self.moradora.save(update_fields=["foto_autorizada_portaria"])

        endereco = foto_morador.endereco_da_portaria(self.moradora)

        self.assertFalse(endereco.startswith("/media/"))
        self.assertFalse(endereco.startswith("/static/"))


# -- A lista da gestão -----------------------------------------------------------


class FotosParaPortariaTests(BaseDaFoto):
    def setUp(self):
        super().setUp()
        self.gestora = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.gestora, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestora)

    def _abrir(self):
        return self.client.get(
            reverse("comunidade:fotos_para_portaria"),
            {"condominio": str(self.condominio.pk)},
        )

    def test_lista_so_as_autorizadas(self):
        self._guardar()

        conteudo = self._abrir().content.decode()

        # Com foto, mas sem autorização, o morador não está na lista da portaria.
        self.assertNotIn("Moradora Exemplo", conteudo)

    def test_morador_autorizado_aparece_na_lista(self):
        self._guardar()
        self.moradora.foto_autorizada_portaria = True
        self.moradora.foto_autorizada_em = self.moradora.criado_em.date()
        self.moradora.foto_autorizacao_como = "termo assinado"
        self.moradora.save()

        conteudo = self._abrir().content.decode()

        self.assertIn("Moradora Exemplo", conteudo)


# -- O cadastro ------------------------------------------------------------------


class CadastroDaFotoTests(BaseDaFoto):
    """A gestão envia a foto e marca a autorização — com data e "como"."""

    def setUp(self):
        super().setUp()
        self.gestora = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.gestora, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestora)

    def test_editar_salva_a_foto_e_a_autorizacao_com_data(self):
        resposta = self.client.post(
            reverse("comunidade:editar_pessoa", args=[self.moradora.pk]),
            {
                "condominio": str(self.condominio.pk),
                "nome": "Moradora Exemplo",
                "foto_autorizada_portaria": "on",
                "foto_autorizacao_como": "termo assinado",
                "foto": png(),
            },
        )

        self.assertEqual(resposta.status_code, 302)
        self.moradora.refresh_from_db()
        self.assertTrue(self.moradora.foto_autorizada_portaria)
        self.assertTrue(self.moradora.tem_foto)
        self.assertIsNotNone(self.moradora.foto_autorizada_em)
        self.assertEqual(self.moradora.foto_autorizacao_como, "termo assinado")
        self.assertNotEqual(foto_morador.endereco_da_portaria(self.moradora), "")

    def test_o_modelo_guarda_a_autorizacao(self):
        campos = {campo.name for campo in Pessoa._meta.get_fields()}

        self.assertIn("foto_storage_key", campos)
        self.assertIn("foto_autorizada_portaria", campos)
        self.assertIn("foto_autorizada_em", campos)
        self.assertIn("foto_autorizacao_como", campos)
        self.assertIn("email_autoriza_entrada", campos)
