"""A encomenda espera na portaria até o morador retirar.

O entregador não sobe: toda encomenda fica na portaria, num bloco próprio — e
sai de lá só quando alguém a leva, com quem retirou e quem entregou guardados.
Estes testes prendem o que a operação decide: a encomenda não é presença de
gente, o "Entregue" fecha com os dois lados registrados, o atalho do apartamento
entrega várias de uma vez e o lembrete marca o que passou do prazo.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.portaria.constants import TipoAcessoPortaria
from apps.portaria.services import resumo_do_turno
from apps.portaria.tests import apoio


class BaseDaEncomenda(TestCase):
    """Uma portaria com porteiro e uma unidade com moradora."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.porteiro = criar_pessoa("portaria@exemplo.test", "Porteiro")
        criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(self.porteiro)

        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="902"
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

    def _encomenda(self, **campos):
        base = {
            "tipo_acesso": TipoAcessoPortaria.DELIVERY,
            "nome": "Entrega",
            "unidade": self.unidade,
            "empresa": "Correios",
        }
        base.update(campos)
        return apoio.criar_acesso(self.condominio, self.porteiro, **base)

    def _painel(self):
        return self.client.get(
            reverse("portaria:painel"), {"condominio": str(self.condominio.pk)}
        )

    def _valores_do_resumo(self, resposta):
        return {item["rotulo"]: item["valor"] for item in resposta.context["resumo"]}


class BlocoNaPortariaTests(BaseDaEncomenda):
    """A encomenda tem bloco próprio e não conta como quem está dentro."""

    def test_encomenda_nao_aparece_em_aqui_agora(self):
        acesso = self._encomenda()

        resposta = self._painel()

        self.assertNotIn(
            acesso.pk, [linha["pk"] for linha in resposta.context["aqui_agora"]]
        )

    def test_encomenda_aparece_em_na_portaria(self):
        acesso = self._encomenda()

        resposta = self._painel()

        linha = next(
            item
            for item in resposta.context["na_portaria"]
            if item["pk"] == acesso.pk
        )
        self.assertEqual(linha["transportadora"], "Correios")

    def test_contadores_separam_encomenda_de_presenca(self):
        self._encomenda()
        apoio.criar_acesso(self.condominio, self.porteiro)

        valores = self._valores_do_resumo(self._painel())

        self.assertEqual(valores["Na portaria"], 1)
        self.assertEqual(valores["Aqui agora"], 1)

    def test_um_painel_traz_o_titulo_do_bloco(self):
        self._encomenda()

        resposta = self._painel()

        self.assertContains(resposta, "Na portaria")


class EntregueTests(BaseDaEncomenda):
    """O "Entregue" fecha a encomenda com quem levou e quem entregou."""

    def _entregar(self, acessos, **campos):
        dados = {"condominio": str(self.condominio.pk)}
        dados["acessos"] = [str(acesso.pk) for acesso in acessos]
        dados.update(campos)
        return self.client.post(reverse("portaria:entregar"), dados)

    def test_entregue_grava_quem_retirou_e_quem_entregou(self):
        acesso = self._encomenda()

        resposta = self._entregar(
            [acesso], retirada_por_pessoa=str(self.moradora.pk)
        )

        self.assertEqual(resposta.status_code, 302)
        acesso.refresh_from_db()
        self.assertIsNotNone(acesso.saida_em)
        self.assertEqual(acesso.retirada_por_pessoa_id, self.moradora.pk)
        self.assertEqual(acesso.saida_registrada_por_id, self.porteiro.pk)

    def test_entregue_tira_a_encomenda_do_bloco(self):
        acesso = self._encomenda()

        self._entregar([acesso], retirada_por_pessoa=str(self.moradora.pk))

        self.assertEqual(self._painel().context["na_portaria"], [])

    def test_entregue_com_outra_pessoa_grava_o_nome(self):
        acesso = self._encomenda()

        self._entregar(
            [acesso], retirada_por_pessoa="", retirada_por_nome="João Vizinho"
        )

        acesso.refresh_from_db()
        self.assertIsNone(acesso.retirada_por_pessoa_id)
        self.assertEqual(acesso.retirada_por_nome, "João Vizinho")

    def test_entregar_todas_da_unidade_fecha_as_duas(self):
        primeira = self._encomenda(nome="Entrega A")
        segunda = self._encomenda(nome="Entrega B", empresa="Amazon")

        self._entregar(
            [primeira, segunda], retirada_por_pessoa=str(self.moradora.pk)
        )

        primeira.refresh_from_db()
        segunda.refresh_from_db()
        self.assertIsNotNone(primeira.saida_em)
        self.assertIsNotNone(segunda.saida_em)


class LembreteTests(BaseDaEncomenda):
    """O que espera demais ganha o chip âmbar do prazo."""

    def _lembrete(self):
        return self._painel().context["na_portaria"][0]["lembrete"]

    def test_encomenda_com_tres_dias_ganha_chip(self):
        self._encomenda(entrada_em=timezone.now() - timedelta(days=4))

        self.assertEqual(self._lembrete()["rotulo"], "3 dias")

    def test_chip_de_tres_dias_aparece_na_tela(self):
        self._encomenda(entrada_em=timezone.now() - timedelta(days=4))

        resposta = self._painel()

        self.assertContains(resposta, "3 dias")
        self.assertContains(resposta, "Avisar de novo")

    def test_delivery_com_trinta_minutos_ganha_chip(self):
        self._encomenda(
            empresa="iFood/Delivery", entrada_em=timezone.now() - timedelta(minutes=40)
        )

        self.assertEqual(self._lembrete()["rotulo"], "30 min")

    def test_delivery_recente_nao_tem_lembrete(self):
        self._encomenda(
            empresa="iFood/Delivery", entrada_em=timezone.now() - timedelta(minutes=10)
        )

        self.assertIsNone(self._lembrete())


class ResumoDoTurnoTests(BaseDaEncomenda):
    """O resumo continua listando o que não foi entregue, com o tempo na portaria."""

    def test_resumo_mostra_ha_quantos_dias(self):
        self._encomenda(entrada_em=timezone.now() - timedelta(days=4))
        agora = timezone.localtime()

        resumo = resumo_do_turno(
            self.condominio, agora - timedelta(days=5), agora
        )

        bloco = next(
            item for item in resumo["blocos"] if item["chave"] == "encomendas"
        )
        self.assertIn("há 4 dias", bloco["itens"][0]["detalhe"])
