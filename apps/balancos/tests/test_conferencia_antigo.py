"""Testes da conferência do balancete antigo.

Dois defeitos reais motivam estes testes. O primeiro: um mês em que a leitura
não reconheceu o total de receitas — a tela precisa completá-lo pela conta do
saldo ("saldo anterior + receitas − despesas = saldo final"), sem gravar nada
antes do Publicar. O segundo: o demonstrativo antigo traz o mesmo gasto no
sintético e no analítico, e a leitura que junta os dois soma tudo em dobro — a
tela aponta o par para a gestão apagar a cópia.

Abril/2022 (Métrica) é o caso: saldo anterior 65.196,96, despesas 28.817,25 e
saldo final 84.818,65 dão receita 48.438,94 — o que o PDF traz e a leitura não
reconheceu.
"""
from django.test import TestCase
from django.urls import reverse

from apps.balancos.contratos import (
    BalancoExtraidoV1,
    DespesaExtraida,
    para_dicionario,
)
from apps.balancos.extrator_legado import ler_balanco_legado_do_texto
from apps.balancos.models import BalancoMensal
from apps.balancos.tests.test_importacao_views import BaseTelasTests
from apps.balancos.validacao_financeira import pares_repetidos
from apps.balancos.views import _proposta_da_conferencia


def texto_com_os_dois_demonstrativos() -> str:
    """O mesmo gasto no sintético e no analítico, como o PDF antigo traz.

    Sem a separação das seções, a leitura somaria a água e esgoto duas vezes —
    uma de cada demonstrativo.
    """
    return "\n".join(
        [
            "Metrica Condominial",
            "Demonstrativo SINTETICO",
            "Competencia: 04/2022",
            "Saldo anterior 65.196,96",
            "Receitas",
            "Taxa condominial 48.438,94",
            "Total de receitas 48.438,94",
            "Despesas",
            "Agua e esgoto 28.817,25",
            "Total de despesas 28.817,25",
            "Saldo final 84.818,65",
            "Demonstrativo ANALITICO",
            "Receitas",
            "Taxa condominial 48.438,94",
            "Total de receitas 48.438,94",
            "Despesas",
            "Agua e esgoto 28.817,25",
            "Total de despesas 28.817,25",
            "Saldo final 84.818,65",
        ]
    )


class TotalPelaContaDoSaldoTests(BaseTelasTests):
    """O total que a leitura não reconheceu sai da conta do saldo."""

    def _importacao_com(self, **valores):
        importacao = self.importacao_em(self.condominio_a, criado_por=self.sindica)
        lido = BalancoExtraidoV1(competencia="2022-04-01", **valores)
        importacao.resultado_extraido = para_dicionario(lido)
        importacao.save(update_fields=["resultado_extraido", "atualizado_em"])
        return importacao

    def test_a_receita_vazia_e_calculada_pelo_saldo(self):
        importacao = self._importacao_com(
            saldo_anterior="65196.96",
            receitas_total=None,
            despesas_total="28817.25",
            saldo_final="84818.65",
        )

        proposta = _proposta_da_conferencia(importacao)

        self.assertEqual(proposta["inicial"]["receitas_total"], "48.438,94")
        self.assertIn("receitas_total", proposta["calculados"])

    def test_a_despesa_vazia_e_calculada_pela_mesma_conta(self):
        importacao = self._importacao_com(
            saldo_anterior="65196.96",
            receitas_total="48438.94",
            despesas_total=None,
            saldo_final="84818.65",
        )

        proposta = _proposta_da_conferencia(importacao)

        self.assertEqual(proposta["inicial"]["despesas_total"], "28.817,25")
        self.assertIn("despesas_total", proposta["calculados"])

    def test_a_tela_avisa_que_o_total_foi_calculado(self):
        importacao = self._importacao_com(
            saldo_anterior="65196.96",
            receitas_total=None,
            despesas_total="28817.25",
            saldo_final="84818.65",
        )

        self.client.force_login(self.sindica)
        resposta = self.client.get(
            reverse("balancos:conferencia", args=[importacao.pk])
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "48.438,94")
        self.assertContains(resposta, "Calculado pelo saldo")

    def test_o_mes_sem_pdf_re_renderiza_com_o_total_calculado(self):
        """Sem PDF, o formulário volta com a receita em branco: a conta aparece."""
        self.client.force_login(self.sindica)
        resposta = self.client.post(
            reverse("balancos:publicar_sem_pdf"),
            {
                "condominio": self.condominio_a.pk,
                "mes": 4,
                "ano": 2022,
                "saldo_anterior": "65.196,96",
                "receitas_total": "",
                "despesas_total": "28.817,25",
                "saldo_final": "84.818,65",
            },
        )

        self.assertEqual(resposta.status_code, 400)
        self.assertContains(resposta, "48.438,94", status_code=400)
        self.assertContains(resposta, "Calculado pelo saldo", status_code=400)

    def test_publicar_com_o_valor_calculado_funciona(self):
        self.client.force_login(self.sindica)
        resposta = self.client.post(
            reverse("balancos:publicar_sem_pdf"),
            {
                "condominio": self.condominio_a.pk,
                "mes": 4,
                "ano": 2022,
                "saldo_anterior": "65.196,96",
                "receitas_total": "48.438,94",
                "despesas_total": "28.817,25",
                "saldo_final": "84.818,65",
            },
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(
            BalancoMensal.objects.filter(
                condominio=self.condominio_a, competencia="2022-04-01"
            ).exists()
        )


class CopiasApontadasTests(TestCase):
    """O par sintético × analítico é apontado; manter a mais completa."""

    def test_o_par_mantem_a_que_tem_fornecedor(self):
        com_fornecedor = DespesaExtraida(
            descricao_original="ÁGUA EMBASA",
            descricao_normalizada="agua embasa",
            valor="4178.30",
            fornecedor_candidato="Embasa",
        )
        sem_fornecedor = DespesaExtraida(
            descricao_original="Embasa",
            descricao_normalizada="embasa",
            valor="4178.30",
        )

        pares = pares_repetidos([com_fornecedor, sem_fornecedor])

        self.assertEqual(len(pares), 1)
        manter, apagar = pares[0]
        self.assertIs(manter, com_fornecedor)
        self.assertIs(apagar, sem_fornecedor)


class LeituraSoDoAnaliticoTests(TestCase):
    """Com os dois demonstrativos, as linhas de despesa saem só do analítico."""

    def test_a_despesa_nao_e_lida_das_duas_secoes(self):
        balanco, _ = ler_balanco_legado_do_texto(texto_com_os_dois_demonstrativos())

        agua = [
            item
            for item in balanco.despesas
            if "agua" in item.descricao_normalizada
        ]
        self.assertEqual(len(agua), 1)

    def test_os_totais_do_sintetico_continuam_lidos(self):
        balanco, _ = ler_balanco_legado_do_texto(texto_com_os_dois_demonstrativos())

        self.assertEqual(balanco.receitas_total, "48438.94")
        self.assertEqual(balanco.despesas_total, "28817.25")
