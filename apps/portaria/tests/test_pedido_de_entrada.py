"""O pedido de entrada que o morador manda por e-mail.

A portaria recebe, na mesma caixa que o condomínio usa para tudo, o recado do
morador sobre uma visita. Estes testes prendem o que o leitor promete: o que ele
consegue ler, o que ele recusa a autorizar sozinho e onde cada mensagem para —
na autorização da unidade ou na fila "para confirmar", nunca nas duas.

Nenhum teste toca a rede: as mensagens são objetos em memória, como o provedor
do Gmail devolveria, e a autenticidade é o cabeçalho que o próprio Gmail anexa.
"""
from datetime import date, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.core import gmail
from apps.core.tests.apoio import StorageDeMentira, png
from apps.portaria.constants import (
    OrigemPortaria,
    PeriodoPedidoEntrada,
    StatusAutorizacaoPortaria,
    StatusPedidoEntrada,
    TipoAcessoPortaria,
    TipoPedidoEntrada,
)
from apps.portaria.models import AutorizacaoPortaria, PedidoDeEntradaPorEmail
from apps.portaria.pedido_de_entrada import (
    confirmar_pedido,
    ler_pedido,
    processar_mensagem,
    recusar_pedido,
)
from apps.portaria.permissoes import pode_ver_pedidos_por_email
from apps.portaria.tests import apoio

# O veredito de autenticidade como o Gmail o anexa: dkim aprovado e um segundo
# sinal (spf ou dmarc) aprovado. Sem os dois, a mensagem não autoriza sozinha.
AUTENTICADO = (
    "mx.google.com; dkim=pass header.i=@exemplo.test; "
    "spf=pass smtp.mailfrom=exemplo.test; dmarc=pass header.from=exemplo.test"
)
SUSPEITO = "mx.google.com; dkim=none; spf=softfail; dmarc=fail"

# A data de referência dos testes de leitura. É uma segunda-feira, para que
# "sábado" fique a cinco dias e o cálculo da semana seja conferível.
SEGUNDA = date(2026, 6, 15)


def mensagem(message_id="msg-1", **campos):
    """Uma MensagemGmail como o provider devolveria — sem rede."""
    base = {
        "message_id": message_id,
        "thread_id": "thread-1",
        "remetente": "moradora@exemplo.test",
        "assunto": "Visita",
        "texto": "",
        "authentication_results": AUTENTICADO,
    }
    base.update(campos)
    return gmail.MensagemGmail(**base)


class BaseDoPedido(TestCase):
    """Uma moradora com e-mail marcado, ligada a uma unidade."""

    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="101"
        )
        self.moradora = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio,
            "Moradora Exemplo",
            email="moradora@exemplo.test",
            email_autoriza_entrada=True,
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, self.moradora, self.unidade
        )

    def processar(self, **campos):
        return processar_mensagem(
            condominio=self.condominio, mensagem=mensagem(**campos)
        )


# -- Leitura por regras ----------------------------------------------------------


class LeituraDoPedidoTests(TestCase):
    """O que as regras conseguem ler — sem inventar nada."""

    def test_amanha(self):
        leitura = ler_pedido("Autorizo a visita do João amanhã à tarde.", hoje=SEGUNDA)
        self.assertEqual(leitura.data, SEGUNDA + timedelta(days=1))
        self.assertEqual(leitura.periodo, PeriodoPedidoEntrada.TARDE)
        self.assertEqual(leitura.nome, "João")

    def test_sabado(self):
        leitura = ler_pedido("Autorizo a visita do Pedro no sábado.", hoje=SEGUNDA)
        self.assertEqual(leitura.data, SEGUNDA + timedelta(days=5))
        self.assertEqual(leitura.data.weekday(), 5)

    def test_data_explicita(self):
        leitura = ler_pedido("Autorizo a visita do Carlos no dia 25/12.", hoje=SEGUNDA)
        self.assertEqual(leitura.data, date(2026, 12, 25))

    def test_sem_data_cai_para_hoje(self):
        leitura = ler_pedido("Autorizo a visita da Ana.", hoje=SEGUNDA)
        self.assertEqual(leitura.data, SEGUNDA)

    def test_placa_e_tipo(self):
        leitura = ler_pedido(
            "O prestador João vem amanhã, placa ABC1D23.", hoje=SEGUNDA
        )
        self.assertEqual(leitura.placa, "ABC1D23")
        self.assertEqual(leitura.tipo_acesso, TipoAcessoPortaria.PRESTADOR)


# -- O que autoriza --------------------------------------------------------------


class AutorizaSozinhoTests(BaseDoPedido):
    """Remetente marcado, autenticado e legível: a entrada já está autorizada."""

    def test_pedido_autenticado_cria_autorizacao_para_a_data_certa(self):
        hoje = timezone.localdate()

        resultado = self.processar(
            texto="Autorizo a visita do João amanhã à tarde. Placa ABC1D23."
        )

        self.assertTrue(resultado)
        pedido = PedidoDeEntradaPorEmail.objects.get()
        self.assertEqual(pedido.status, StatusPedidoEntrada.AUTORIZADO)
        autorizacao = pedido.autorizacao
        self.assertIsNotNone(autorizacao)
        self.assertEqual(autorizacao.origem, OrigemPortaria.EMAIL)
        self.assertEqual(autorizacao.unidade, self.unidade)
        self.assertEqual(autorizacao.nome, "João")
        self.assertEqual(autorizacao.inicio_previsto.date(), hoje + timedelta(days=1))
        self.assertEqual(autorizacao.placa, "ABC1D23")
        self.assertIn("e-mail do morador", autorizacao.observacao)

    def test_autorizacao_do_email_entra_na_tela_como_esperada(self):
        hoje = timezone.localdate()

        self.processar(texto="Autorizo a visita da Ana hoje às 15h.")

        autorizacao = AutorizacaoPortaria.objects.get(origem=OrigemPortaria.EMAIL)
        self.assertEqual(autorizacao.status, StatusAutorizacaoPortaria.AUTORIZADO)
        self.assertEqual(autorizacao.inicio_previsto.date(), hoje)

    def test_reingestao_nao_duplica(self):
        for _ in range(2):
            self.assertTrue(
                self.processar(texto="Autorizo a visita do João amanhã.")
            )

        self.assertEqual(PedidoDeEntradaPorEmail.objects.count(), 1)
        self.assertEqual(
            AutorizacaoPortaria.objects.filter(origem=OrigemPortaria.EMAIL).count(), 1
        )


# -- O que fica para confirmar ---------------------------------------------------


class PrecisaConfirmarTests(BaseDoPedido):
    """O que faltou: não autoriza nada, mas o porteiro vê o pedido."""

    def test_sem_autenticacao_fica_para_confirmar(self):
        resultado = self.processar(
            texto="Autorizo a visita do João amanhã.",
            authentication_results=SUSPEITO,
        )

        self.assertTrue(resultado)
        pedido = PedidoDeEntradaPorEmail.objects.get()
        self.assertEqual(pedido.status, StatusPedidoEntrada.AGUARDANDO)
        self.assertIsNone(pedido.autorizacao)
        self.assertIn("não autenticado", pedido.motivo)

    def test_remetente_desconhecido_nao_autoriza(self):
        resultado = self.processar(
            remetente="estranho@fora.test",
            texto="Autorizo a visita do João amanhã.",
        )

        self.assertTrue(resultado)
        pedido = PedidoDeEntradaPorEmail.objects.get()
        self.assertEqual(pedido.status, StatusPedidoEntrada.AGUARDANDO)
        self.assertIsNone(pedido.pessoa)
        self.assertIn("Remetente não cadastrado", pedido.motivo)
        self.assertEqual(
            AutorizacaoPortaria.objects.filter(origem=OrigemPortaria.EMAIL).count(), 0
        )

    def test_sem_marca_nao_autoriza(self):
        self.moradora.email_autoriza_entrada = False
        self.moradora.save(update_fields=["email_autoriza_entrada"])

        self.processar(texto="Autorizo a visita do João amanhã.")

        pedido = PedidoDeEntradaPorEmail.objects.get()
        self.assertEqual(pedido.status, StatusPedidoEntrada.AGUARDANDO)
        self.assertIn("sem autorização declarada", pedido.motivo)

    def test_pedido_para_outra_unidade_nao_autoriza(self):
        comunidade_apoio.criar_unidade(self.condominio, identificador="202")

        self.processar(texto="Autorizo a visita do João no apto 202 amanhã.")

        pedido = PedidoDeEntradaPorEmail.objects.get()
        self.assertEqual(pedido.status, StatusPedidoEntrada.AGUARDANDO)
        self.assertIn("outra unidade", pedido.motivo)


# -- Cancelamento ----------------------------------------------------------------


class CancelamentoTests(BaseDoPedido):
    def test_cancelamento_autenticado_cancela_a_autorizacao(self):
        self.processar(
            message_id="m1", texto="Autorizo a visita do João amanhã."
        )
        autorizacao = AutorizacaoPortaria.objects.get(origem=OrigemPortaria.EMAIL)

        self.processar(
            message_id="m2",
            texto="Cancelando: o João não vem mais amanhã.",
        )

        autorizacao.refresh_from_db()
        self.assertEqual(autorizacao.status, StatusAutorizacaoPortaria.NAO_AUTORIZADO)
        pedido = PedidoDeEntradaPorEmail.objects.get(message_id="m2")
        self.assertEqual(pedido.status, StatusPedidoEntrada.CANCELADO)
        self.assertEqual(pedido.tipo, TipoPedidoEntrada.CANCELAMENTO)


# -- O que não é pedido ----------------------------------------------------------


class NaoEPedidoTests(BaseDoPedido):
    def test_mensagem_comum_do_morador_marcado_fica_fora(self):
        resultado = self.processar(texto="Segue a ata da reunião de ontem em anexo.")

        self.assertFalse(resultado)
        self.assertEqual(PedidoDeEntradaPorEmail.objects.count(), 0)

    def test_aviso_sem_pedido_fica_fora(self):
        resultado = self.processar(
            remetente="avisos@condominio.test",
            texto="Informamos que o elevador voltou a funcionar.",
        )

        self.assertFalse(resultado)
        self.assertEqual(PedidoDeEntradaPorEmail.objects.count(), 0)


# -- Confirmar e recusar o que ficou pendente ------------------------------------


class ConfirmacaoManualTests(BaseDoPedido):
    def setUp(self):
        super().setUp()
        self.porteiro = apoio.criar_pessoa("porteiro@exemplo.test", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)

    def _pendente(self):
        self.processar(
            texto="Autorizo a visita do João amanhã.",
            authentication_results=SUSPEITO,
        )
        return PedidoDeEntradaPorEmail.objects.get()

    def test_confirmar_com_o_morador_cria_a_autorizacao(self):
        pedido = self._pendente()

        confirmar_pedido(pedido=pedido, usuario=self.porteiro)

        pedido.refresh_from_db()
        self.assertEqual(pedido.status, StatusPedidoEntrada.AUTORIZADO)
        self.assertIsNotNone(pedido.autorizacao)
        self.assertEqual(pedido.autorizacao.origem, OrigemPortaria.EMAIL)
        self.assertEqual(pedido.confirmado_por, self.porteiro)
        self.assertIsNotNone(pedido.confirmado_em)

    def test_recusar_nao_autoriza_nada(self):
        pedido = self._pendente()

        recusar_pedido(pedido=pedido, usuario=self.porteiro)

        pedido.refresh_from_db()
        self.assertEqual(pedido.status, StatusPedidoEntrada.RECUSADO)
        self.assertIsNone(pedido.autorizacao)
        self.assertEqual(pedido.confirmado_por, self.porteiro)


# -- Só a síndica vê o histórico completo ----------------------------------------


class HistoricoCompletoTests(BaseDoPedido):
    """O histórico com o texto lido e o veredito é da gestão, não da guarita."""

    def test_porteiro_nao_ve(self):
        self.assertFalse(pode_ver_pedidos_por_email(self._conta(Papel.PORTEIRO), self.condominio))

    def test_sindica_ve(self):
        self.assertTrue(pode_ver_pedidos_por_email(self._conta(Papel.SINDICA), self.condominio))

    def _conta(self, papel):
        usuario = apoio.criar_pessoa(f"{papel.value}@exemplo.test", papel.value)
        apoio.criar_vinculo(usuario, self.condominio, papel=papel)
        return usuario


class HistoricoNaTelaTests(BaseDoPedido):
    def setUp(self):
        super().setUp()
        self.porteiro = apoio.criar_pessoa("porteiro@exemplo.test", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.sindica = apoio.criar_pessoa("sindica@exemplo.test", "Síndica")
        apoio.criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)

    def _url(self):
        return f"{reverse('portaria:historico_pedidos_email')}?condominio={self.condominio.pk}"

    def test_porteiro_recebe_recusa(self):
        self.client.force_login(self.porteiro)

        self.assertEqual(self.client.get(self._url()).status_code, 403)

    def test_sindica_abre_o_historico(self):
        self.client.force_login(self.sindica)

        resposta = self.client.get(self._url())

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Pedidos de entrada por e-mail")


class ConfirmarPelaTelaTests(BaseDoPedido):
    def setUp(self):
        super().setUp()
        self.porteiro = apoio.criar_pessoa("porteiro@exemplo.test", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(self.porteiro)

    def _pendente(self):
        self.processar(
            texto="Autorizo a visita do João amanhã.",
            authentication_results=SUSPEITO,
        )
        return PedidoDeEntradaPorEmail.objects.get()

    def test_porteiro_confirma_pela_tela(self):
        pedido = self._pendente()

        resposta = self.client.post(
            reverse("portaria:confirmar_pedido_email", args=[pedido.pk]),
            {"condominio": str(self.condominio.pk)},
        )

        self.assertEqual(resposta.status_code, 302)
        pedido.refresh_from_db()
        self.assertEqual(pedido.status, StatusPedidoEntrada.AUTORIZADO)

    def test_porteiro_recusa_pela_tela(self):
        pedido = self._pendente()

        resposta = self.client.post(
            reverse("portaria:recusar_pedido_email", args=[pedido.pk]),
            {"condominio": str(self.condominio.pk)},
        )

        self.assertEqual(resposta.status_code, 302)
        pedido.refresh_from_db()
        self.assertEqual(pedido.status, StatusPedidoEntrada.RECUSADO)


# -- A foto do morador na busca da portaria --------------------------------------


class FotoNaBuscaDaPortariaTests(BaseDoPedido):
    """A foto só chega à guarita com a autorização do morador."""

    def setUp(self):
        super().setUp()
        self.porteiro = apoio.criar_pessoa("porteiro@exemplo.test", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(self.porteiro)
        self.storage = StorageDeMentira()
        patcher = patch(
            "apps.comunidade.foto_morador.obter_provider",
            return_value=self.storage,
        )
        self.addCleanup(patcher.stop)
        patcher.start()

    def _buscar(self):
        return self.client.get(
            reverse("portaria:buscar_portaria"),
            {"q": "Moradora", "condominio": str(self.condominio.pk)},
        ).content.decode()

    def _moradora_com_foto(self, *, autorizada):
        from apps.comunidade import foto_morador

        foto_morador.definir_foto(pessoa=self.moradora, arquivo=png())
        self.moradora.foto_autorizada_portaria = autorizada
        self.moradora.save(update_fields=["foto_autorizada_portaria"])

    def test_sem_autorizacao_a_foto_nao_aparece(self):
        self._moradora_com_foto(autorizada=False)

        self.assertNotIn("eithra-avatar-foto", self._buscar())

    def test_com_autorizacao_a_foto_aparece(self):
        self._moradora_com_foto(autorizada=True)

        self.assertIn("eithra-avatar-foto", self._buscar())

    def test_desmarcar_esconde_na_hora(self):
        self._moradora_com_foto(autorizada=True)
        self.assertIn("eithra-avatar-foto", self._buscar())

        self.moradora.foto_autorizada_portaria = False
        self.moradora.save(update_fields=["foto_autorizada_portaria"])

        self.assertNotIn("eithra-avatar-foto", self._buscar())
