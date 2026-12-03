"""O aviso de serviço cujo link chega depois do toque, sem janela aberta.

Caso raro: o botão do painel não tinha destinatário no momento do clique, mas o
servidor encontrou um (a síndica cadastrou o WhatsApp depois que a tela abriu) e
devolveu o link. Como o navegador bloqueia ``window.open`` fora do gesto, o link
vira um botão no recado — e é o toque nesse botão que confirma o aviso no
histórico do acesso. Aqui se prende o link devolvido pelo servidor, o registro
idempotente do evento e a marca do botão no painel.
"""
from django.test import TestCase
from django.urls import reverse

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.portaria.constants import (
    EventoAcessoPortaria,
    StatusAutorizacaoPortaria,
    TipoAcessoPortaria,
)
from apps.portaria.models import AcessoPortaria, HistoricoAcessoPortaria
from apps.portaria.tests import apoio


class BaseDoAvisoSemJanela(TestCase):
    """Um serviço agendado para a unidade da Maria, que autoriza o aviso."""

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

    def _acesso(self, autorizacao):
        return apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.PRESTADOR,
            nome="Rafael Souza",
            unidade=self.unidade,
            autorizacao=autorizacao,
        )

    def _postar_aviso(self, acesso, tipo):
        return self.client.post(
            reverse("portaria:registrar_aviso_do_servico"),
            {
                "condominio": str(self.condominio.pk),
                "acesso": str(acesso.pk),
                "tipo": tipo,
            },
        )

    def _painel(self):
        return self.client.get(
            reverse("portaria:painel"), {"condominio": str(self.condominio.pk)}
        )


class LinkDoServidorTests(BaseDoAvisoSemJanela):
    """O servidor descobre o destinatário e devolve o link, mesmo sem a tela saber."""

    def test_chegou_json_devolve_o_link_do_destinatario_do_servidor(self):
        autorizacao = self._autorizacao()

        resposta = self.client.post(
            reverse("portaria:chegou", args=[autorizacao.pk]),
            {"condominio": str(self.condominio.pk)},
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(resposta.status_code, 200)
        lido = resposta.json()
        self.assertTrue(lido["ok"])
        self.assertEqual(lido["destinatario"], "Maria Silva")
        self.assertIn("https://wa.me/5511999998888", lido["link"])
        self.assertEqual(lido["tipo"], "entrada")
        self.assertTrue(lido["acesso"])


class RegistrarAvisoDoServicoTests(BaseDoAvisoSemJanela):
    """O toque no botão do recado confirma o aviso, sem duplicar o histórico."""

    def test_grava_o_aviso_uma_vez_e_nao_duplica(self):
        autorizacao = self._autorizacao()
        acesso = self._acesso(autorizacao)

        primeira = self._postar_aviso(acesso, "entrada")
        segunda = self._postar_aviso(acesso, "entrada")

        self.assertEqual(primeira.status_code, 200)
        self.assertTrue(primeira.json()["ok"])
        self.assertEqual(segunda.status_code, 200)
        self.assertEqual(
            HistoricoAcessoPortaria.objects.filter(
                acesso=acesso, evento=EventoAcessoPortaria.AVISO_ENTRADA
            ).count(),
            1,
        )

    def test_sem_acesso_a_portaria_nao_registra(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)
        autorizacao = self._autorizacao()
        acesso = self._acesso(autorizacao)

        resposta = self._postar_aviso(acesso, "entrada")

        self.assertEqual(resposta.status_code, 404)
        self.assertFalse(HistoricoAcessoPortaria.objects.filter(acesso=acesso).exists())


class MarcadorDoRecadoTests(BaseDoAvisoSemJanela):
    """O painel traz o marcador do botão do recado que o script monta."""

    def test_painel_tem_o_marcador_do_recado_com_botao(self):
        self._autorizacao()

        resposta = self._painel()

        self.assertContains(resposta, "data-eithra-recado-acao")
