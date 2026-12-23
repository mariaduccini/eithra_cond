"""Testes da caixa de entrada do e-mail.

Duas perguntas, e só duas:

    Que arquivo é este — e onde ele fica guardado com segurança?
    O que o Eithra mostra à gestão sobre a mensagem que chegou?

Nenhum teste toca a rede: o provedor do Gmail e o do armazenamento são falsos, e
o serviço de linguagem é congelado. O que se verifica é o contrato — o anexo é
gravado no armazenamento privado sob uma chave que não carrega o nome do
remetente; o mesmo binário entra uma vez só; o arquivo bancário é guardado e
nunca lido; e a tela só aparece para quem responde pelo condomínio.
"""
from unittest.mock import patch

from django.test import Client, TestCase, override_settings
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_pessoa, criar_vinculo
from apps.condominios.constants import Papel
from apps.core import caixa_entrada, email_acoes
from apps.core.constants import EstadoProcessamentoImportacao, TipoDeAnexo
from apps.core.email_interpretacao import AcaoProposta
from apps.core.gmail import AnexoGmail
from apps.core.models import AnexoRecebido, ItemImportacaoHistorica
from apps.core.tests.test_email_acoes import patchar_leitura
from apps.core.tests.test_leitura_email import (
    BaseLeituraTests,
    ProvedorFalso,
    criar_item,
    mensagem,
)

RECADO = "Obrigado, recebido."


# ---------------------------------------------------------------------------
# Dublês: nenhum teste fala com o Gmail nem com o armazenamento de verdade
# ---------------------------------------------------------------------------


class ArmazenamentoFalso:
    """Um bucket em memória: guarda o que lhe mandam e devolve o que tem."""

    nome = "falso"
    bucket = "teste"

    def __init__(self):
        self.enviados = {}

    def enviar(self, *, key, conteudo, content_type):
        self.enviados[key] = conteudo

    def url_assinada(self, *, key, validade_segundos):
        return f"https://exemplo.test/{key}"

    def baixar(self, *, key):
        return self.enviados[key]

    def remover(self, *, key):
        self.enviados.pop(key, None)


class GmailFalso:
    """Entrega os bytes do anexo pelo ``attachment_id`` — sem rede."""

    def __init__(self, conteudos):
        self._conteudos = conteudos
        self.baixados = []

    def baixar_anexo(self, message_id, attachment_id):
        self.baixados.append(attachment_id)
        return self._conteudos.get(attachment_id, b"")


# ---------------------------------------------------------------------------
# 1. Classificação e destino sugerido — regras locais, sem IA
# ---------------------------------------------------------------------------


class ClassificacaoTests(TestCase):
    def test_nota_fiscal_xml_vai_para_compra(self):
        self.assertEqual(
            caixa_entrada.classificar("nota-fiscal.xml"), TipoDeAnexo.NOTA_FISCAL
        )
        self.assertEqual(
            caixa_entrada.destino_sugerido(TipoDeAnexo.NOTA_FISCAL), "Compra"
        )

    def test_arquivo_bancario_vence_o_comprovante(self):
        """O CNAB é reconhecido primeiro — nunca confundido com comprovante."""
        tipo = caixa_entrada.classificar("comprovante-cnab.ret")
        self.assertEqual(tipo, TipoDeAnexo.ARQUIVO_BANCARIO)
        self.assertTrue(caixa_entrada.e_arquivo_bancario(tipo))
        self.assertEqual(caixa_entrada.destino_sugerido(tipo), "Somente guardado")

    def test_contrato_vai_para_documentos(self):
        tipo = caixa_entrada.classificar("Contrato de manutenção.pdf")
        self.assertEqual(tipo, TipoDeAnexo.CONTRATO)
        self.assertEqual(caixa_entrada.destino_sugerido(tipo), "Documentos")

    def test_imagem_por_extensao_e_por_tipo_declarado(self):
        self.assertEqual(caixa_entrada.classificar("foto.jpg"), TipoDeAnexo.IMAGEM)
        self.assertEqual(
            caixa_entrada.classificar("sem-extensao", "image/png"), TipoDeAnexo.IMAGEM
        )

    def test_tipo_desconhecido_nao_sugere_destino(self):
        self.assertEqual(caixa_entrada.classificar("arquivo.bin"), TipoDeAnexo.OUTRO)
        self.assertEqual(caixa_entrada.destino_sugerido(TipoDeAnexo.OUTRO), "")


# ---------------------------------------------------------------------------
# 2. Guardar o anexo no armazenamento privado
# ---------------------------------------------------------------------------


@override_settings(EITHRA_GMAIL_ATIVO=True)
class GuardarAnexosTests(BaseLeituraTests):
    def guardar(self, *, anexos, conteudos, storage=None):
        item = criar_item(self.condominio, message_id="msg-anexo")
        storage = storage or ArmazenamentoFalso()
        gmail_falso = GmailFalso(conteudos)
        guardados = caixa_entrada.guardar_anexos(
            item=item,
            mensagem=mensagem(message_id="msg-anexo", anexos=tuple(anexos)),
            provedor=gmail_falso,
            storage=storage,
        )
        return item, guardados, storage, gmail_falso

    def test_guarda_o_anexo_sem_expor_o_nome_do_remetente(self):
        pdf = b"%PDF-1.4 nota fiscal"
        _, guardados, storage, _ = self.guardar(
            anexos=[AnexoGmail(attachment_id="a1", nome="nota-fiscal.pdf", mime_type="application/pdf")],
            conteudos={"a1": pdf},
        )

        self.assertEqual(len(guardados), 1)
        anexo = guardados[0]
        self.assertEqual(anexo.tipo, TipoDeAnexo.NOTA_FISCAL)
        self.assertFalse(anexo.guardado_apenas)
        # A chave é só de identificadores: o nome do remetente não entra nela.
        self.assertNotIn("nota-fiscal.pdf", anexo.storage_key)
        self.assertTrue(anexo.storage_key.startswith("caixa-de-entrada/"))
        self.assertEqual(storage.enviados[anexo.storage_key], pdf)

    def test_o_mesmo_arquivo_entra_uma_vez(self):
        pdf = b"%PDF-1.4 arquivo repetido"
        anexos = [
            AnexoGmail(attachment_id="a1", nome="comprovante-1.pdf"),
            AnexoGmail(attachment_id="a2", nome="comprovante-2.pdf"),
        ]

        _, guardados, _, _ = self.guardar(anexos=anexos, conteudos={"a1": pdf, "a2": pdf})

        self.assertEqual(len(guardados), 1)
        self.assertEqual(AnexoRecebido.objects.filter(condominio=self.condominio).count(), 1)

    def test_arquivo_bancario_e_guardado_e_nunca_lido(self):
        cnab = b"0010000000000000RETORNO BANCARIO CRU"
        with patch(
            "apps.core.llm.pedir_json", side_effect=AssertionError("IA foi chamada")
        ):
            _, guardados, storage, _ = self.guardar(
                anexos=[AnexoGmail(attachment_id="a1", nome="retorno.ret")],
                conteudos={"a1": cnab},
            )

        self.assertEqual(len(guardados), 1)
        anexo = guardados[0]
        self.assertTrue(anexo.guardado_apenas)
        # O conteúdo vai intacto ao storage: nada o abre nem o interpreta.
        self.assertEqual(storage.enviados[anexo.storage_key], cnab)

    def test_anexo_passado_do_limite_fica_de_fora(self):
        with override_settings(CAIXA_ENTRADA_MAX_ANEXO_BYTES=10):
            _, guardados, _, _ = self.guardar(
                anexos=[AnexoGmail(attachment_id="a1", nome="grande.pdf")],
                conteudos={"a1": b"x" * 50},
            )

        self.assertEqual(guardados, [])
        self.assertEqual(AnexoRecebido.objects.count(), 0)

    def test_falha_de_um_anexo_nao_derruba_os_outros(self):
        anexos = [
            AnexoGmail(attachment_id="quebrado", nome="nota.pdf"),
            AnexoGmail(attachment_id="ok", nome="comprovante.pdf"),
        ]

        _, guardados, _, _ = self.guardar(
            anexos=anexos, conteudos={"ok": b"conteudo bom"}
        )

        self.assertEqual(len(guardados), 1)
        self.assertEqual(guardados[0].nome_original, "comprovante.pdf")


# ---------------------------------------------------------------------------
# 3. A tela da caixa de entrada
# ---------------------------------------------------------------------------


@override_settings(EITHRA_GMAIL_ATIVO=True)
class TelaDaCaixaTests(BaseLeituraTests):
    def setUp(self):
        super().setUp()
        self.sindica = criar_pessoa("sindica.caixa@exemplo.test", "Síndica")
        criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)
        self.cliente = Client()

    def aguardando(self, *, message_id="msg-x", assunto="Conta de luz do salão"):
        item = criar_item(self.condominio, message_id=message_id, assunto=assunto)
        objetos = ItemImportacaoHistorica.objects
        item = objetos.alterar_estado_processamento(
            item=item, novo_estado=EstadoProcessamentoImportacao.PROCESSANDO
        )
        return objetos.alterar_estado_processamento(
            item=item, novo_estado=EstadoProcessamentoImportacao.AGUARDANDO_CONFIRMACAO
        )

    def anexo(self, item, *, nome="nota-fiscal.pdf", sha="a" * 64):
        return AnexoRecebido.objects.create(
            item=item,
            condominio=self.condominio,
            nome_original=nome,
            tipo=TipoDeAnexo.NOTA_FISCAL,
            storage_provider="local",
            storage_bucket="teste",
            storage_key=f"caixa-de-entrada/{sha}.pdf",
            sha256=sha,
        )

    def test_exige_login(self):
        resposta = self.cliente.get(reverse("core:caixa_entrada"))
        self.assertEqual(resposta.status_code, 302)

    def test_morador_recebe_403(self):
        morador = criar_pessoa("morador.caixa@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.cliente.force_login(morador)

        resposta = self.cliente.get(reverse("core:caixa_entrada"))

        self.assertEqual(resposta.status_code, 403)

    def test_a_gestao_ve_a_mensagem_e_o_destino_do_anexo(self):
        item = self.aguardando(assunto="Nota fiscal do elevador")
        self.anexo(item)
        self.cliente.force_login(self.sindica)

        resposta = self.cliente.get(reverse("core:caixa_entrada"))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Nota fiscal do elevador")
        self.assertContains(resposta, "Compra")

    def test_mensagem_de_outro_condominio_nao_aparece(self):
        self.aguardando(message_id="meu", assunto="Mensagem do meu condomínio")
        alheio = criar_item(self.outro, message_id="outro", assunto="Mensagem alheia")
        objetos = ItemImportacaoHistorica.objects
        alheio = objetos.alterar_estado_processamento(
            item=alheio, novo_estado=EstadoProcessamentoImportacao.PROCESSANDO
        )
        objetos.alterar_estado_processamento(
            item=alheio, novo_estado=EstadoProcessamentoImportacao.AGUARDANDO_CONFIRMACAO
        )
        self.cliente.force_login(self.sindica)

        resposta = self.cliente.get(reverse("core:caixa_entrada"))

        self.assertContains(resposta, "Mensagem do meu condomínio")
        self.assertNotContains(resposta, "Mensagem alheia")

    def test_gmail_desligado_avisa_e_nao_lista(self):
        self.aguardando()
        self.cliente.force_login(self.sindica)

        with override_settings(EITHRA_GMAIL_ATIVO=False):
            resposta = self.cliente.get(reverse("core:caixa_entrada"))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "desligada")

    def test_descartar_nao_apaga_o_arquivo(self):
        """Concluir sem ação não toca no arquivo guardado."""
        item = self.aguardando(assunto="Agradecimento")
        anexo = self.anexo(item)
        provedor = ProvedorFalso(
            mensagem=mensagem(texto=RECADO, assunto="Agradecimento")
        )

        with patchar_leitura():
            resultado = email_acoes.confirmar_acao_email(
                item, AcaoProposta.NENHUMA, usuario=self.sindica, provedor=provedor
            )

        self.assertTrue(resultado.executado)
        self.assertTrue(AnexoRecebido.objects.filter(pk=anexo.pk).exists())
