"""Testes da tela de conferência do balanço.

Antes de publicar, a tela é de leitura: com dezenas de lançamentos, cada linha
aberta num campo viraria a tela inteira num formulário. Verifica-se aqui que as
linhas nascem fechadas (só o texto à vista), que cada uma traz o ícone de
corrigir, que um mês sem PDF não abre linha alguma e que publicar pela tela
continua funcionando.
"""
from datetime import date

from django.urls import reverse

from apps.balancos.constants import LayoutBalanco
from apps.balancos.extrator_legado import extrair_balanco_legado
from apps.balancos.models import BalancoMensal
from apps.balancos.tests.apoio import gerar_pdf_textual
from apps.balancos.tests.test_extracao_legado import texto_do_balancete
from apps.balancos.tests.test_importacao_views import BaseTelasTests


class ConferenciaTelaTests(BaseTelasTests):
    """A conferência nasce em leitura; editar cada linha é sob demanda."""

    def _importacao_legada(self):
        importacao = self.importacao_em(self.condominio_a, criado_por=self.sindica)
        importacao.layout_detectado = LayoutBalanco.LEGADO
        importacao.save(update_fields=["layout_detectado", "atualizado_em"])
        extrair_balanco_legado(
            importacao, conteudo=gerar_pdf_textual(texto_do_balancete())
        )
        importacao.refresh_from_db()
        return importacao

    def _abrir(self, importacao):
        self.client.force_login(self.sindica)
        return self.client.get(reverse("balancos:conferencia", args=[importacao.pk]))

    def test_as_linhas_nascem_fechadas_com_o_valor_a_vista(self):
        """A tela abre como leitura: o texto aparece, a caixa de edição não."""
        importacao = self._importacao_legada()
        resposta = self._abrir(importacao)

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "data-eithra-original-descricao")
        self.assertContains(resposta, "Taxa condominial")
        self.assertContains(resposta, "50.000,00")
        # A caixa de edição nasce escondida — só a leitura fica à vista.
        self.assertContains(resposta, "eithra-linha-form d-none")

    def test_cada_linha_traz_o_icone_de_corrigir(self):
        importacao = self._importacao_legada()
        resposta = self._abrir(importacao)

        self.assertContains(resposta, "data-eithra-editar-linha")
        self.assertContains(resposta, "Corrigir linha")
        self.assertContains(resposta, "Adicionar receita")
        self.assertContains(resposta, "Adicionar despesa")

    def test_mes_sem_pdf_abre_sem_linha_alguma(self):
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("balancos:lancar_sem_pdf"))

        self.assertEqual(resposta.status_code, 200)
        self.assertNotContains(resposta, "data-eithra-original-descricao")

    def test_publicar_pela_tela_continua_funcionando(self):
        importacao = self._importacao_legada()
        self.client.force_login(self.sindica)
        resposta = self.client.post(
            reverse("balancos:publicar_conferencia", args=[importacao.pk]),
            {
                "condominio": self.condominio_a.pk,
                "mes": 8,
                "ano": 2026,
                "saldo_anterior": "119.495,71",
                "receitas_total": "63.836,20",
                "despesas_total": "70.130,98",
                "saldo_final": "113.200,93",
                "receita_descricao": ["Taxa condominial"],
                "receita_valor": ["63.836,20"],
                "despesa_descricao": ["Folha de pagamento"],
                "despesa_valor": ["70.130,98"],
            },
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(
            BalancoMensal.objects.filter(
                condominio=self.condominio_a, competencia=date(2026, 8, 1)
            ).exists()
        )
