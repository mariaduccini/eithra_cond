"""A passagem de turno: o resumo automático, o recado e a leitura confirmada.

Quem encerra o turno deixa um retrato do que ficou pendente — encomenda não
retirada, gente que entrou e não saiu, esperado que não chegou. Quem entra lê o
recado e marca "Li", e a marcação guarda quem leu e quando. O que se prende aqui
é o recorte do resumo (o que é do turno e o que não é), a leitura que grava e
esconde o card, e o histórico que só a síndica e a supervisão veem.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.portaria import services
from apps.portaria.constants import TipoAcessoPortaria
from apps.portaria.models import PassagemDeTurno
from apps.portaria.tests import apoio


def agora():
    return timezone.localtime()


class BaseDoTurno(TestCase):
    """Um condomínio com portaria e uma unidade, para o turno passar."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.porteiro = criar_pessoa("portaria@exemplo.test", "Porteiro Plantao")
        criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(self.porteiro)
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="101"
        )

    def _chaves_do_resumo(self, inicio, momento):
        resumo = services.resumo_do_turno(self.condominio, inicio, momento)
        return [bloco["chave"] for bloco in resumo["blocos"]]


class ResumoDoTurnoTests(BaseDoTurno):
    """O que entra no resumo e o que fica de fora."""

    def test_resumo_traz_encomenda_pessoa_e_esperado(self):
        momento = agora()
        inicio = momento - timedelta(hours=2)
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.DELIVERY,
            nome="Entrega Rapida",
            empresa="Entrega Rapida",
            unidade=self.unidade,
            entrada_em=momento - timedelta(hours=1),
        )
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.VISITANTE,
            nome="Visitante Dentro",
            unidade=self.unidade,
            entrada_em=momento - timedelta(minutes=40),
        )
        apoio.criar_autorizacao(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.TECNICO,
            nome="Tecnico Esperado",
            unidade=self.unidade,
            inicio_previsto=momento - timedelta(minutes=10),
            fim_previsto=momento + timedelta(hours=1),
        )

        chaves = self._chaves_do_resumo(inicio, momento)

        self.assertIn("encomendas", chaves)
        self.assertIn("acessos", chaves)
        self.assertIn("esperados", chaves)

    def test_resumo_nao_traz_o_que_e_de_outro_turno(self):
        momento = agora()
        inicio = momento - timedelta(hours=1)
        # A encomenda continua aberta, mas entrou antes de este turno começar.
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.DELIVERY,
            nome="Encomenda Antiga",
            unidade=self.unidade,
            entrada_em=inicio - timedelta(hours=1),
        )

        self.assertEqual(self._chaves_do_resumo(inicio, momento), [])

    def test_bloco_vazio_nao_aparece(self):
        momento = agora()
        inicio = momento - timedelta(hours=1)
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.CORREIOS,
            nome="Correios",
            unidade=self.unidade,
            entrada_em=momento - timedelta(minutes=5),
        )

        self.assertEqual(self._chaves_do_resumo(inicio, momento), ["encomendas"])


class LeituraDoTurnoTests(BaseDoTurno):
    """O recado no topo e a marcação de leitura."""

    def _painel(self):
        return self.client.get(
            reverse("portaria:painel") + f"?condominio={self.condominio.pk}"
        )

    def test_li_grava_quem_leu_e_esconde_o_card(self):
        passagem = services.entregar_turno(
            condominio=self.condominio,
            usuario=self.porteiro,
            recado="Cuidado com o portao.",
        )
        self.assertIsNone(passagem.recebido_em)

        painel = self._painel()
        self.assertContains(painel, "Recado do turno anterior")
        self.assertContains(painel, "Cuidado com o portao.")

        resposta = self.client.post(
            reverse("portaria:ler_turno"),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertIn(str(self.condominio.pk), resposta["Location"])

        passagem.refresh_from_db()
        self.assertEqual(passagem.recebido_por, self.porteiro)
        self.assertIsNotNone(passagem.recebido_em)

        self.assertNotContains(self._painel(), "Recado do turno anterior")

    def test_segunda_passagem_comeca_na_primeira(self):
        momento = agora()
        primeira = services.entregar_turno(
            condominio=self.condominio,
            usuario=self.porteiro,
            agora=momento - timedelta(hours=3),
        )

        inicio = services.inicio_do_resumo(self.condominio, momento)

        self.assertEqual(inicio, primeira.entregue_em)

    def test_entregar_turno_congela_o_resumo(self):
        momento = agora()
        services.entregar_turno(
            condominio=self.condominio,
            usuario=self.porteiro,
            agora=momento - timedelta(hours=3),
        )
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            tipo_acesso=TipoAcessoPortaria.VISITANTE,
            nome="Visitante do Turno",
            unidade=self.unidade,
            entrada_em=momento - timedelta(hours=1),
        )

        entregue = services.entregar_turno(
            condominio=self.condominio, usuario=self.porteiro, agora=momento
        )

        chaves = [bloco["chave"] for bloco in entregue.resumo["blocos"]]
        self.assertEqual(chaves, ["acessos"])


class PermissaoTests(BaseDoTurno):
    """Quem vê o histórico das passagens."""

    def test_porteiro_nao_ve_o_historico(self):
        resposta = self.client.get(
            reverse("portaria:passagens") + f"?condominio={self.condominio.pk}"
        )

        self.assertEqual(resposta.status_code, 403)

    def test_morador_nao_ve_o_historico(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        resposta = self.client.get(
            reverse("portaria:passagens") + f"?condominio={self.condominio.pk}"
        )

        self.assertEqual(resposta.status_code, 403)
        self.assertFalse(PassagemDeTurno.objects.exists())

    def test_sindica_ve_quem_entregou_e_quem_recebeu(self):
        services.entregar_turno(condominio=self.condominio, usuario=self.porteiro)
        sindica = criar_pessoa("sindica@exemplo.test", "Sindica Alpha")
        criar_vinculo(sindica, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(sindica)

        resposta = self.client.get(
            reverse("portaria:passagens") + f"?condominio={self.condominio.pk}"
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Entregue por Porteiro")
        self.assertContains(resposta, "Ainda não lida")
