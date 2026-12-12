"""A tela do Inspetor: quem entra, quem recebe 403 e o que cada ação faz.

A regra de acesso mora no domínio, e a tela pergunta a ele — nunca ao menu nem
a um identificador trazido pelo navegador. Aqui se trava o que o morador e o
porteiro não podem, que a supervisão só lê, e que as ações — inspecionar, não
se aplica e abrir demanda — chegam por POST e produzem o que prometem. O bloco
da Home também entra: ele é de quem responde pelo condomínio.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.models import Demanda
from apps.inspecao import servicos
from apps.inspecao.models import AchadoInspecao, OrigemInspecao, SituacaoAchado
from apps.inspecao.tests.apoio import (
    BackupJaVerificadoMixin,
    criar_condominio,
    criar_pessoa,
    criar_tipo_documento,
    criar_vinculo,
)


class BaseDaTelaTests(BackupJaVerificadoMixin, TestCase):
    """Um condomínio e a gestão que responde por ele."""

    def setUp(self):
        self.registrar_backup_verificado()
        self.condominio = criar_condominio()
        self.sindica = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.sindica, self.condominio, Papel.SINDICA)

    def url_painel(self):
        return reverse("inspecao:painel")

    def um_achado(self):
        """Roda as regras com um documento obrigatório em falta."""
        criar_tipo_documento(self.condominio, "AVCB")
        servicos.inspecionar(self.condominio)
        return AchadoInspecao.objects.get(condominio=self.condominio)


class AcessoATelaTests(BaseDaTelaTests):
    """Morador e porteiro recebem 403; a gestão entra."""

    def test_sindica_entra(self):
        self.client.force_login(self.sindica)

        resposta = self.client.get(self.url_painel())

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Inspetor do prédio")

    def test_morador_recebe_403(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, Papel.MORADOR)
        self.client.force_login(morador)

        self.assertEqual(self.client.get(self.url_painel()).status_code, 403)

    def test_porteiro_recebe_403(self):
        porteiro = criar_pessoa("porteiro@exemplo.test", "Porteiro")
        criar_vinculo(porteiro, self.condominio, Papel.PORTEIRO)
        self.client.force_login(porteiro)

        self.assertEqual(self.client.get(self.url_painel()).status_code, 403)

    def test_supervisao_le_mas_nao_gerencia(self):
        supervisora = criar_pessoa("sup@exemplo.test", "Supervisão")
        criar_vinculo(supervisora, self.condominio, Papel.SUPERVISORA)
        self.client.force_login(supervisora)

        self.assertEqual(self.client.get(self.url_painel()).status_code, 200)
        # A supervisão não roda a inspeção: a ação é recusada.
        resposta = self.client.post(
            reverse("inspecao:inspecionar"),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.status_code, 403)


class AcoesDaTelaTests(BaseDaTelaTests):
    """Cada ação por POST produz o que promete."""

    def test_inspecionar_agora_roda_as_regras(self):
        self.client.force_login(self.sindica)

        resposta = self.client.post(
            reverse("inspecao:inspecionar"),
            {"condominio": str(self.condominio.pk)},
        )

        self.assertEqual(resposta.status_code, 302)
        inspecao = self.condominio.inspecoes_do_predio.first()
        self.assertEqual(inspecao.origem, OrigemInspecao.MANUAL)
        self.assertIsNotNone(inspecao.concluida_em)

    def test_nao_se_aplica_com_justificativa_marca(self):
        achado = self.um_achado()
        self.client.force_login(self.sindica)

        resposta = self.client.post(
            reverse("inspecao:nao_se_aplica", args=[achado.pk]),
            {
                "condominio": str(self.condominio.pk),
                "justificativa": "O condomínio é isento neste caso.",
            },
        )

        self.assertEqual(resposta.status_code, 302)
        achado.refresh_from_db()
        self.assertEqual(achado.situacao, SituacaoAchado.NAO_SE_APLICA)

    def test_nao_se_aplica_sem_justificativa_nao_marca(self):
        achado = self.um_achado()
        self.client.force_login(self.sindica)

        self.client.post(
            reverse("inspecao:nao_se_aplica", args=[achado.pk]),
            {"condominio": str(self.condominio.pk)},
        )

        achado.refresh_from_db()
        self.assertEqual(achado.situacao, SituacaoAchado.ABERTO)

    def test_abrir_demanda_cria_e_liga(self):
        achado = self.um_achado()
        self.client.force_login(self.sindica)

        resposta = self.client.post(
            reverse("inspecao:abrir_demanda", args=[achado.pk]),
            {"condominio": str(self.condominio.pk)},
        )

        achado.refresh_from_db()
        self.assertIsNotNone(achado.demanda_id)
        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(resposta.url, reverse("demandas:detalhe", args=[achado.demanda_id]))
        self.assertEqual(Demanda.objects.get(pk=achado.demanda_id).condominio_id, self.condominio.pk)


class BlocoDaHomeTests(BaseDaTelaTests):
    """O inspetor aparece para quem responde pelo condomínio, como número."""

    def test_gestao_ve_o_numero_do_inspetor_na_faixa(self):
        criar_tipo_documento(self.condominio, "AVCB")
        servicos.inspecionar(self.condominio)
        self.client.force_login(self.sindica)

        resposta = self.client.get(reverse("core:home"))

        # O antigo bloco "Inspetor" saiu da Home; o que entrou é o número da
        # faixa, que leva ao painel do inspetor.
        self.assertContains(resposta, "Urgentes do inspetor")
        self.assertContains(resposta, reverse("inspecao:painel"))
        self.assertNotContains(resposta, "A conferência do prédio")

    def test_morador_nao_ve_o_bloco(self):
        criar_tipo_documento(self.condominio, "AVCB")
        servicos.inspecionar(self.condominio)
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, Papel.MORADOR)
        self.client.force_login(morador)

        resposta = self.client.get(reverse("core:home"))

        self.assertNotContains(resposta, "Urgentes do inspetor")
        self.assertNotContains(resposta, "A conferência do prédio")
