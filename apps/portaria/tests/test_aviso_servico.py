"""A chegada e a saída do serviço agendado avisam quem pediu, num toque.

O prestador, o técnico e o fornecedor já foram esperados: quando chegam ou saem,
a portaria registra e abre, de uma vez, a conversa de WhatsApp de quem autorizou
o serviço. O que se prende aqui é a ordem de quem recebe, o texto exato das
mensagens, o link wa.me e o evento que fica no histórico do acesso. O Eithra não
envia nada — quem toca em Enviar é quem está no balcão.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from apps.portaria import avisos
from apps.portaria.constants import (
    EventoAcessoPortaria,
    StatusAutorizacaoPortaria,
    TipoAcessoPortaria,
)
from apps.portaria.models import AcessoPortaria, HistoricoAcessoPortaria
from apps.portaria.tests import apoio


class BaseDoServico(TestCase):
    """Um serviço esperado para a unidade da Maria, que autoriza o aviso."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.porteiro = criar_pessoa("portaria@exemplo.test", "Porteiro")
        criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(self.porteiro)

        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="302"
        )
        self.moradora = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio,
            nome="Maria Silva",
            whatsapp="11999998888",
            aceita_avisos_whatsapp=True,
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, self.moradora, self.unidade
        )

    def _autorizacao(self, **campos):
        base = {
            "tipo_acesso": TipoAcessoPortaria.PRESTADOR,
            "status": StatusAutorizacaoPortaria.AUTORIZADO,
            "nome": "Rafael Souza",
            "unidade": self.unidade,
        }
        base.update(campos)
        return apoio.criar_autorizacao(self.condominio, self.porteiro, **base)

    def _autorizador(self, **campos):
        base = {
            "nome": "João Souza",
            "whatsapp": "11988887777",
            "aceita_avisos_whatsapp": True,
        }
        base.update(campos)
        return comunidade_apoio.criar_pessoa_da_comunidade(self.condominio, **base)

    def _painel(self):
        return self.client.get(
            reverse("portaria:painel"), {"condominio": str(self.condominio.pk)}
        )


class DestinatarioTests(BaseDoServico):
    """Quem recebe o aviso: o autorizador, senão o morador, senão a síndica."""

    def test_autorizador_com_aceite_vence_o_morador(self):
        autorizacao = self._autorizacao(autorizador_pessoa=self._autorizador())

        destinatario = avisos.destinatario_da_autorizacao(autorizacao)

        self.assertEqual(destinatario["papel"], "autorizador")
        self.assertEqual(destinatario["whatsapp"], "11988887777")
        self.assertEqual(destinatario["primeiro_nome"], "João")

    def test_morador_da_unidade_quando_nao_ha_autorizador(self):
        autorizacao = self._autorizacao()

        destinatario = avisos.destinatario_da_autorizacao(autorizacao)

        self.assertEqual(destinatario["papel"], "morador")
        self.assertEqual(destinatario["whatsapp"], "11999998888")
        self.assertEqual(destinatario["primeiro_nome"], "Maria")

    def test_autorizador_sem_aceite_nao_entra(self):
        autorizacao = self._autorizacao(
            autorizador_pessoa=self._autorizador(aceita_avisos_whatsapp=False)
        )

        destinatario = avisos.destinatario_da_autorizacao(autorizacao)

        self.assertEqual(destinatario["papel"], "morador")

    def test_autorizador_sem_whatsapp_nao_entra(self):
        autorizacao = self._autorizacao(
            autorizador_pessoa=self._autorizador(whatsapp="")
        )

        destinatario = avisos.destinatario_da_autorizacao(autorizacao)

        self.assertEqual(destinatario["papel"], "morador")

    def test_area_comum_sem_autorizador_vai_para_a_sindica(self):
        sindica = criar_pessoa("sindica@exemplo.test", "Sônia Síndica")
        criar_vinculo(sindica, self.condominio, papel=Papel.SINDICA)
        self.condominio.whatsapp_sindica = "11977776666"
        self.condominio.save(update_fields=["whatsapp_sindica"])
        local = criar_local(self.condominio, nome="Salão de festas")

        destinatario = avisos.destinatario_servico(
            condominio=self.condominio, local=local
        )

        self.assertEqual(destinatario["papel"], "sindica")
        self.assertEqual(destinatario["whatsapp"], "11977776666")
        self.assertEqual(destinatario["primeiro_nome"], "Sônia")

    def test_ninguem_elegivel_devolve_none(self):
        self.moradora.whatsapp = ""
        self.moradora.aceita_avisos_whatsapp = False
        self.moradora.save(update_fields=["whatsapp", "aceita_avisos_whatsapp"])
        autorizacao = self._autorizacao()

        self.assertIsNone(avisos.destinatario_da_autorizacao(autorizacao))

    def test_sindica_sem_whatsapp_cadastrado_nao_entra(self):
        criar_vinculo(
            criar_pessoa("sindica@exemplo.test", "Sônia Síndica"),
            self.condominio,
            papel=Papel.SINDICA,
        )
        self.moradora.whatsapp = ""
        self.moradora.aceita_avisos_whatsapp = False
        self.moradora.save(update_fields=["whatsapp", "aceita_avisos_whatsapp"])
        autorizacao = self._autorizacao()

        self.assertIsNone(avisos.destinatario_da_autorizacao(autorizacao))


class MensagemTests(TestCase):
    """O texto sai pronto para o WhatsApp — sem tela no meio."""

    def test_entrada_com_empresa_e_motivo(self):
        texto = avisos.mensagem_de_entrada(
            primeiro_nome="Maria",
            nome="Rafael Souza",
            empresa="Bombas Eithra",
            hora="09:30",
            motivo="consertar a bomba",
            destino="302",
            condominio="Alpha",
        )

        self.assertEqual(
            texto,
            "🔧 Olá, Maria! Rafael Souza, Bombas Eithra chegou às 09:30, "
            "para consertar a bomba, destino: 302. Portaria Alpha.",
        )

    def test_entrada_sem_empresa_e_sem_motivo(self):
        texto = avisos.mensagem_de_entrada(
            primeiro_nome="Maria",
            nome="Rafael Souza",
            empresa="",
            hora="09:30",
            motivo="",
            destino="302",
            condominio="Alpha",
        )

        self.assertEqual(
            texto,
            "🔧 Olá, Maria! Rafael Souza chegou às 09:30, destino: 302. "
            "Portaria Alpha.",
        )

    def test_saida_com_empresa(self):
        texto = avisos.mensagem_de_saida(
            primeiro_nome="Maria",
            nome="Rafael Souza",
            empresa="Bombas Eithra",
            hora="11:35",
            duracao="1 h 05 min",
            condominio="Alpha",
        )

        self.assertEqual(
            texto,
            "✅ Olá, Maria! Rafael Souza, Bombas Eithra saiu às 11:35 "
            "(ficou 1 h 05 min). Portaria Alpha.",
        )

    def test_saida_sem_empresa(self):
        texto = avisos.mensagem_de_saida(
            primeiro_nome="Maria",
            nome="Rafael Souza",
            empresa="",
            hora="09:40",
            duracao="40 min",
            condominio="Alpha",
        )

        self.assertEqual(
            texto,
            "✅ Olá, Maria! Rafael Souza saiu às 09:40 (ficou 40 min). "
            "Portaria Alpha.",
        )

    def test_duracao_com_hora_e_minuto(self):
        inicio = timezone.localtime().replace(
            hour=9, minute=0, second=0, microsecond=0
        )

        self.assertEqual(
            avisos._duracao(inicio, inicio + timedelta(hours=1, minutes=5)),
            "1 h 05 min",
        )

    def test_duracao_so_em_minutos(self):
        inicio = timezone.localtime().replace(
            hour=9, minute=0, second=0, microsecond=0
        )

        self.assertEqual(
            avisos._duracao(inicio, inicio + timedelta(minutes=40)), "40 min"
        )


class ChegadaUmCliqueTests(BaseDoServico):
    """O toque de chegada registra o acesso e devolve o link, sem sair do painel."""

    def test_chegou_json_registra_e_devolve_o_link(self):
        autorizacao = self._autorizacao(autorizador_pessoa=self._autorizador())

        resposta = self.client.post(
            reverse("portaria:chegou", args=[autorizacao.pk]),
            {"condominio": str(self.condominio.pk)},
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(resposta.status_code, 200)
        lido = resposta.json()
        self.assertTrue(lido["ok"])
        self.assertEqual(lido["destinatario"], "João Souza")
        acesso = AcessoPortaria.objects.get(autorizacao=autorizacao)
        destinatario = avisos.destinatario_da_autorizacao(autorizacao)
        self.assertEqual(lido["link"], avisos.link_de_entrada(acesso, destinatario))
        self.assertIn("https://wa.me/5511988887777", lido["link"])
        self.assertTrue(
            HistoricoAcessoPortaria.objects.filter(
                acesso=acesso, evento=EventoAcessoPortaria.AVISO_ENTRADA
            ).exists()
        )

    def test_chegou_json_sem_destinatario_nao_grava_aviso(self):
        self.moradora.whatsapp = ""
        self.moradora.aceita_avisos_whatsapp = False
        self.moradora.save(update_fields=["whatsapp", "aceita_avisos_whatsapp"])
        autorizacao = self._autorizacao()

        resposta = self.client.post(
            reverse("portaria:chegou", args=[autorizacao.pk]),
            {"condominio": str(self.condominio.pk)},
            HTTP_ACCEPT="application/json",
        )

        lido = resposta.json()
        self.assertTrue(lido["ok"])
        self.assertEqual(lido["link"], "")
        self.assertEqual(lido["destinatario"], "")
        acesso = AcessoPortaria.objects.get(autorizacao=autorizacao)
        self.assertFalse(HistoricoAcessoPortaria.objects.filter(acesso=acesso).exists())

    def test_chegou_sem_json_continua_redirecionando(self):
        autorizacao = self._autorizacao()

        resposta = self.client.post(
            reverse("portaria:chegou", args=[autorizacao.pk]),
            {"condominio": str(self.condominio.pk)},
        )

        self.assertEqual(resposta.status_code, 302)

    def test_chegou_exige_permissao(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)
        autorizacao = self._autorizacao()

        resposta = self.client.post(
            reverse("portaria:chegou", args=[autorizacao.pk]),
            {"condominio": str(self.condominio.pk)},
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(resposta.status_code, 404)


class SaidaUmCliqueTests(BaseDoServico):
    """O toque de saída registra a saída e devolve o aviso, num toque só."""

    def _acesso(self, autorizacao):
        return apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.PRESTADOR,
            nome="Rafael Souza",
            unidade=self.unidade,
            autorizacao=autorizacao,
        )

    def _sair(self, acesso):
        return self.client.post(
            reverse("portaria:saiu", args=[acesso.pk]),
            {"condominio": str(self.condominio.pk)},
            HTTP_ACCEPT="application/json",
        )

    def test_saiu_json_registra_a_saida_e_grava_o_aviso(self):
        autorizacao = self._autorizacao(autorizador_pessoa=self._autorizador())
        acesso = self._acesso(autorizacao)

        resposta = self._sair(acesso)

        self.assertEqual(resposta.status_code, 200)
        lido = resposta.json()
        self.assertTrue(lido["ok"])
        acesso.refresh_from_db()
        self.assertIsNotNone(acesso.saida_em)
        destinatario = avisos.destinatario_da_autorizacao(autorizacao)
        self.assertEqual(lido["link"], avisos.link_de_saida(acesso, destinatario))
        self.assertTrue(
            HistoricoAcessoPortaria.objects.filter(
                acesso=acesso, evento=EventoAcessoPortaria.AVISO_SAIDA
            ).exists()
        )

    def test_segunda_saida_devolve_400(self):
        autorizacao = self._autorizacao()
        acesso = self._acesso(autorizacao)
        self._sair(acesso)

        resposta = self._sair(acesso)

        self.assertEqual(resposta.status_code, 400)
        self.assertFalse(resposta.json()["ok"])


class IconesTests(BaseDoServico):
    """O ícone novo é só do serviço agendado; visitante e entrega continuam."""

    def test_servico_agendado_mostra_o_icone_de_entrada(self):
        self._autorizacao()

        resposta = self._painel()

        self.assertContains(resposta, "bx-log-in-circle")

    def test_visitante_nao_mostra_o_icone_novo(self):
        apoio.criar_autorizacao(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.VISITANTE,
            status=StatusAutorizacaoPortaria.AUTORIZADO,
            nome="Visita Comum",
            unidade=self.unidade,
        )

        resposta = self._painel()

        self.assertNotContains(resposta, "bx-log-in-circle")

    def test_delivery_nao_mostra_o_icone_de_saida_novo(self):
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.DELIVERY,
            nome="Encomenda",
            empresa="Correios",
            unidade=self.unidade,
        )

        resposta = self._painel()

        self.assertNotContains(resposta, "bx-log-out-circle")


class ToqueDoServicoTests(BaseDoServico):
    """O toque do serviço agendado só abre janela quando há destinatário.

    O atributo ``data-destinatario`` marca quem será avisado. Sem ele, o toque
    registra sem abrir aba nenhuma — a janela vazia piscaria no celular e
    confundiria o porteiro. É esse atributo que o script do painel consulta para
    decidir se abre a conversa.
    """

    def test_botao_sem_destinatario_nao_leva_data_destinatario(self):
        self.moradora.whatsapp = ""
        self.moradora.aceita_avisos_whatsapp = False
        self.moradora.save(update_fields=["whatsapp", "aceita_avisos_whatsapp"])
        self._autorizacao()

        resposta = self._painel()

        self.assertContains(resposta, "data-eithra-aviso-servico")
        self.assertNotContains(resposta, "data-destinatario")

    def test_botao_com_destinatario_leva_data_destinatario(self):
        self._autorizacao()

        resposta = self._painel()

        self.assertContains(resposta, 'data-destinatario="Maria"')


class WhatsappDaSindicaTests(TestCase):
    """O número da síndica é guardado como se disca: só dígitos."""

    def test_guarda_so_digitos(self):
        condominio = criar_condominio("Alpha")
        condominio.whatsapp_sindica = "(11) 98888-7777"

        condominio.save()
        condominio.refresh_from_db()

        self.assertEqual(condominio.whatsapp_sindica, "11988887777")
