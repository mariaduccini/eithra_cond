"""A validade de um documento lida do arquivo, antes de a síndica conferir.

As regras acham o essencial de um documento comum — a data depois de "válido
até", o número depois de "nº", o tipo pelas palavras do documento. A IA local
só entra quando as regras não acham a validade, e nunca inventa data: o que ela
propõe só vale se aparecer literalmente no texto. Endereço de IA que não seja
local desliga a IA.

Os textos são sintéticos — escritos à mão, sem arquivo real e sem nome de
pessoa. A IA é simulada; nenhum teste chama serviço pago nem sai para a rede.
"""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_condominio, entrar_como
from apps.condominios.constants import Papel
from apps.governanca import leitura_validade
from apps.governanca.models import DocumentoOperacional
from apps.governanca.tests.apoio import criar_tipo_documento


class RegrasDaValidadeTests(SimpleTestCase):
    """As regras sozinhas leem o essencial de um documento."""

    def test_rotulo_valido_ate_define_a_validade(self):
        dados = leitura_validade.sugerir_do_texto(
            "Certificado de AVCB. Válido até 15/03/2027."
        )

        self.assertEqual(dados["validade"], "2027-03-15")
        self.assertIn("2027-03-15", dados["candidatos"])

    def test_duas_datas_viram_candidatos(self):
        dados = leitura_validade.sugerir_do_texto(
            "Emitido em 02/01/2026. Validade: 15/03/2027."
        )

        self.assertIn("2026-01-02", dados["candidatos"])
        self.assertIn("2027-03-15", dados["candidatos"])
        self.assertEqual(len(dados["candidatos"]), 2)

    def test_tipo_avcb_reconhecido(self):
        dados = leitura_validade.sugerir_do_texto(
            "Auto de Vistoria do Corpo de Bombeiros — AVCB."
        )

        self.assertEqual(dados["tipo"], "avcb")

    def test_validade_por_extenso(self):
        dados = leitura_validade.sugerir_do_texto(
            "Apólice de seguro. Vigência até 15 de março de 2027."
        )

        self.assertEqual(dados["tipo"], "apolice")
        self.assertEqual(dados["validade"], "2027-03-15")

    def test_numero_depois_do_rotulo(self):
        dados = leitura_validade.sugerir_do_texto(
            "Apólice nº 1234567, vigência até 10/10/2026."
        )

        self.assertEqual(dados["numero"], "1234567")


class IALocalTests(SimpleTestCase):
    """A camada de IA só roda local e nunca inventa data."""

    def test_endereco_nao_local_nao_chama_a_ia(self):
        with patch(
            "apps.governanca.leitura_validade.llm.pedir_json_para"
        ) as pedir:
            dados = leitura_validade.interpretar(
                "Documento sem validade escrita.",
                base_url="https://api.exemplo.com/v1",
                modelo="modelo-remoto",
            )

        pedir.assert_not_called()
        self.assertFalse(dados["usou_ia"])
        self.assertEqual(dados["validade"], "")

    def test_data_da_ia_ausente_do_texto_e_descartada(self):
        resposta = {"tipo": "avcb", "validade": "2099-12-31"}
        with patch(
            "apps.governanca.leitura_validade.llm.pedir_json_para",
            return_value=resposta,
        ) as pedir:
            dados = leitura_validade.interpretar(
                "Documento lido, com a data de emissão 02/01/2026 ao pé.",
                base_url="http://localhost:11434/v1",
                modelo="gemma3:4b",
            )

        pedir.assert_called_once()
        self.assertTrue(dados["usou_ia"])
        # A data inventada não está no texto: não entra.
        self.assertEqual(dados["validade"], "")

    def test_data_da_ia_que_esta_no_texto_e_aceita(self):
        resposta = {"tipo": "avcb", "validade": "2027-03-15"}
        with patch(
            "apps.governanca.leitura_validade.llm.pedir_json_para",
            return_value=resposta,
        ):
            dados = leitura_validade.interpretar(
                "AVCB. A data de encerramento consta como 15/03/2027.",
                base_url="http://localhost:11434/v1",
                modelo="gemma3:4b",
            )

        self.assertEqual(dados["validade"], "2027-03-15")

    def test_regra_que_acha_a_validade_nao_gasta_a_ia(self):
        with patch(
            "apps.governanca.leitura_validade.llm.pedir_json_para"
        ) as pedir:
            dados = leitura_validade.interpretar(
                "Válido até 15/03/2027.",
                base_url="http://localhost:11434/v1",
                modelo="gemma3:4b",
            )

        pedir.assert_not_called()
        self.assertEqual(dados["validade"], "2027-03-15")


class LerValidadeArquivoViewTests(TestCase):
    """A tela lê o arquivo escolhido e devolve a proposta, sem gravar nada."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio)
        self.url = reverse("governanca:ler_validade_arquivo")
        self.tipo = criar_tipo_documento(self.condominio, nome="AVCB")

    def _ler(self, texto, nome="avcb.pdf"):
        """Envia um arquivo e lê o texto indicado, sem tocar em PDF nem rede."""
        arquivo = SimpleUploadedFile(
            nome, b"%PDF-1.4 teste", content_type="application/pdf"
        )
        with patch(
            "apps.governanca.views.arquivos.validar_arquivo",
            return_value=(b"%PDF-1.4 teste", "application/pdf", "pdf", nome),
        ), patch(
            "apps.governanca.leitura_validade.texto_do_arquivo",
            return_value=texto,
        ):
            return self.client.post(
                self.url, {"condominio": str(self.condominio.pk), "arquivo": arquivo}
            )

    def test_arquivo_escolhido_devolve_a_validade_e_o_tipo_do_catalogo(self):
        resposta = self._ler("Auto de Vistoria do Corpo de Bombeiros — AVCB. Válido até 15/03/2027.")

        self.assertEqual(resposta.status_code, 200)
        corpo = resposta.json()
        self.assertEqual(corpo["validade"], "2027-03-15")
        # O tipo lido casa com o tipo cadastrado de mesmo nome.
        self.assertEqual(corpo["tipo"], str(self.tipo.pk))

    def test_a_leitura_nao_grava_documento(self):
        self._ler("Válido até 15/03/2027.")

        self.assertEqual(DocumentoOperacional.objects.count(), 0)

    def test_sem_arquivo_e_sem_documento_recusa_com_erro(self):
        resposta = self.client.post(
            self.url, {"condominio": str(self.condominio.pk)}
        )

        self.assertEqual(resposta.status_code, 400)
        self.assertIn("erro", resposta.json())
