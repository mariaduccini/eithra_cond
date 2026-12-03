"""O balancete que passa do limite: reduzir antes de recusar.

Um balanço escaneado pode chegar com dezenas de MB. O limite existe para
recusar cedo um arquivo absurdo — não para obrigar a gestão a compactar por
fora. Antes de recusar, o Eithra tenta reduzir o PDF; só recusa se ele
continuar acima do limite, e a recusa diz o tamanho, o limite e o que fazer.

O PDF daqui é sintético e não se parece com nenhum documento real.
"""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from apps.balancos.compressao_pdf import reduzir_pdf
from apps.balancos.models import ImportacaoBalanco
from apps.balancos.services import (
    ErroDeValidacaoDeArquivo,
    formatar_tamanho,
    preparar_conteudo,
)
from apps.balancos.tests.apoio import (
    StorageDeMentira,
    criar_pessoa,
    criar_vinculo,
    gerar_pdf_textual,
)
from apps.condominios.models import Condominio

# Um balancete sintético com muitas linhas iguais: é grande como um documento
# escaneado de verdade, mas comprime de sobra — o caso em que a redução resolve.
TEXTO_LONGO = "\n".join(["Despesa sintética: manutenção do condomínio"] * 8000)

# Limite de teste entre o tamanho original (centenas de KB) e o reduzido
# (poucos KB): dá margem para a redução acontecer sem depender de um valor exato.
LIMITE_REDUTIVEL = 120_000


def pdf_grande(nome="balanco.pdf"):
    """Um PDF sintético que passa do limite antes de ser reduzido."""
    conteudo = gerar_pdf_textual(TEXTO_LONGO)
    return SimpleUploadedFile(nome, conteudo, content_type="application/pdf")


class ReducaoDoPdfTests(SimpleTestCase):
    """O redutor encolhe o que dá e nunca devolve algo maior."""

    def test_reduz_um_pdf_com_folga_para_comprimir(self):
        conteudo = gerar_pdf_textual(TEXTO_LONGO)
        self.assertGreater(len(conteudo), LIMITE_REDUTIVEL)

        reduzido = reduzir_pdf(conteudo, alvo=LIMITE_REDUTIVEL)

        self.assertLess(len(reduzido), len(conteudo))
        self.assertLessEqual(len(reduzido), LIMITE_REDUTIVEL)

    def test_nao_mexe_no_pdf_que_ja_cabe(self):
        conteudo = gerar_pdf_textual("Documento pequeno.")
        self.assertIs(reduzir_pdf(conteudo, alvo=10 * 1024 * 1024), conteudo)


class PreparoDoArquivoTests(SimpleTestCase):
    """O tamanho é decidido depois de tentar reduzir, nunca antes."""

    @override_settings(BALANCOS_MAX_UPLOAD_BYTES=LIMITE_REDUTIVEL)
    def test_pdf_grande_cabe_depois_de_reduzido(self):
        arquivo = pdf_grande()
        self.assertGreater(arquivo.size, LIMITE_REDUTIVEL)

        conteudo = preparar_conteudo(arquivo)

        self.assertLessEqual(len(conteudo), LIMITE_REDUTIVEL)

    @override_settings(BALANCOS_MAX_UPLOAD_BYTES=100)
    def test_recusa_com_tamanho_limite_e_o_que_fazer(self):
        arquivo = pdf_grande()
        with self.assertRaises(ErroDeValidacaoDeArquivo) as capturado:
            preparar_conteudo(arquivo)

        esperado = (
            f"O arquivo tem {formatar_tamanho(arquivo.size)}. "
            "O limite é 100 bytes. "
            "Envie o PDF compactado ou só as páginas do balancete."
        )
        self.assertEqual(str(capturado.exception), esperado)


class UploadGrandeNaTelaTests(TestCase):
    """A recusa por tamanho volta para a tela, com o arquivo escolhido."""

    def setUp(self):
        self.condominio = Condominio.objects.create(nome="Condomínio Grande")
        self.sindica = criar_pessoa("sindica.grande@exemplo.com.br", "Síndica")
        criar_vinculo(self.sindica, self.condominio)
        self.provider = StorageDeMentira()
        self.obter_provider = patch(
            "apps.balancos.services.obter_provider", return_value=self.provider
        )
        self.obter_provider.start()
        self.addCleanup(self.obter_provider.stop)

    def _enviar(self):
        return self.client.post(
            reverse("balancos:importar"),
            {"condominio": str(self.condominio.pk), "arquivo": pdf_grande()},
        )

    @override_settings(BALANCOS_MAX_UPLOAD_BYTES=100)
    def test_o_aviso_chega_com_o_tamanho_e_o_limite(self):
        self.client.force_login(self.sindica)

        resposta = self._enviar()

        self.assertEqual(resposta.status_code, 400)
        corpo = resposta.content.decode()
        self.assertIn("O limite é 100 bytes.", corpo)
        self.assertIn("Envie o PDF compactado ou só as páginas do balancete.", corpo)
        self.assertEqual(ImportacaoBalanco.objects.count(), 0)

    @override_settings(BALANCOS_MAX_UPLOAD_BYTES=LIMITE_REDUTIVEL)
    def test_pdf_grande_reduzido_e_recebido(self):
        self.client.force_login(self.sindica)

        resposta = self._enviar()

        self.assertEqual(resposta.status_code, 302)
        importacao = ImportacaoBalanco.objects.get()
        self.assertLessEqual(importacao.tamanho_bytes, LIMITE_REDUTIVEL)
