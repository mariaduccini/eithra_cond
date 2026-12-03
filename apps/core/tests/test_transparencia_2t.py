"""Transparência 2t: saldo conferido, conferência e painel enxuto.

Estes testes vigiam a camada da gestão que entrou na transparência: o saldo do
mês pela conta (saldo anterior + receitas - despesas) no lugar do número solto
do balancete, os avisos de conferência (balancete x conta, cadeia entre meses e
o saldo da administradora) e a leitura de doze meses sem inventar mês ausente.
"""
from datetime import date

from django.test import TestCase
from django.urls import reverse

from apps.balancos.constants import StatusBalanco
from apps.balancos.models import BalancoMensal
from apps.condominios.constants import Papel
from apps.core.views import _meses_vigentes
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)


def _balanco(
    condominio,
    usuario,
    competencia,
    status,
    *,
    receitas,
    despesas,
    saldo=None,
    saldo_anterior=None,
    saldo_administradora=None,
    categorias=None,
    versao=1,
    substitui=None,
):
    """Cria só agregados de teste; nenhum documento ou lançamento real."""
    return BalancoMensal.objects.create(
        condominio=condominio,
        criado_por=usuario,
        validado_por=usuario,
        validado_em="2026-01-02T10:00:00Z",
        competencia=competencia,
        status=status,
        versao=versao,
        substitui=substitui,
        saldo_administradora=saldo_administradora,
        dados_validados={
            "schema_versao": 1,
            "origem_schema_versao": 1,
            "saldo_anterior": saldo_anterior,
            "receitas_total": receitas,
            "despesas_total": despesas,
            "saldo_final": saldo,
            "leitura": {
                "schema_versao": 1,
                "categorias": categorias or [],
            },
        },
    )


class BaseTransparencia2TTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Condomínio Alpha")
        self.gestao = criar_pessoa("gestao.2t@example.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        self.morador = criar_pessoa("morador.2t@example.test", "Morador")
        criar_vinculo(self.morador, self.condominio, Papel.MORADOR)

    def _abrir(self, balanco):
        self.client.force_login(self.gestao)
        return self.client.get(reverse("core:transparencia", args=[balanco.pk]))


class SaldoConferidoDaTransparenciaTests(BaseTransparencia2TTests):
    def test_saldo_conferido_corrige_saldo_gravado_errado_e_avisa(self):
        # 30.000 + 50.000 - 45.000 = 35.000, mas o balancete declarou 1.000.
        balanco = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 10, 1),
            StatusBalanco.VALIDADO,
            receitas="50000.00",
            despesas="45000.00",
            saldo_anterior="30000.00",
            saldo="1000.00",
        )

        resposta = self._abrir(balanco)

        self.assertEqual(resposta.context["saldo_conferido"], "R$ 35.000,00")
        self.assertContains(resposta, "O balancete diz")
        self.assertContains(resposta, "pela conta do mês dá R$ 35.000,00")
        self.assertContains(resposta, "Corrigir o balanço")


class AvisoDeCadeiaTests(BaseTransparencia2TTests):
    def test_quebra_de_cadeia_entre_dois_meses_gera_aviso(self):
        _balanco(
            self.condominio,
            self.gestao,
            date(2026, 9, 1),
            StatusBalanco.VALIDADO,
            receitas="10000.00",
            despesas="9000.00",
            saldo_anterior="20000.00",  # conferido: 21.000
        )
        outubro = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 10, 1),
            StatusBalanco.VALIDADO,
            receitas="10000.00",
            despesas="9000.00",
            saldo_anterior="15000.00",  # deveria ser 21.000: diferença de 6.000
        )

        resposta = self._abrir(outubro)

        self.assertContains(resposta, "Saldo inicial de Outubro de 2026")
        self.assertContains(resposta, "não bate com o final de Setembro de 2026")
        self.assertContains(resposta, "R$ 6.000,00")
        self.assertContains(resposta, "Conferir o balanço")


class SaldoDaAdministradoraTests(BaseTransparencia2TTests):
    def test_diferente_mostra_a_diferenca_em_ambar(self):
        balanco = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 10, 1),
            StatusBalanco.VALIDADO,
            receitas="10000.00",
            despesas="9000.00",
            saldo_anterior="30000.00",  # conferido: 31.000
            saldo_administradora="35660.70",
        )

        resposta = self._abrir(balanco)

        self.assertContains(resposta, "A administradora informou")
        self.assertContains(resposta, "eithra-aviso-financeiro--ambar")
        self.assertContains(resposta, "diferença de R$ 4.660,70")

    def test_igual_nao_gera_aviso(self):
        balanco = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 10, 1),
            StatusBalanco.VALIDADO,
            receitas="10000.00",
            despesas="9000.00",
            saldo_anterior="30000.00",  # conferido: 31.000
            saldo_administradora="31000.00",
        )

        resposta = self._abrir(balanco)

        self.assertNotContains(resposta, "A administradora informou")
        self.assertNotContains(resposta, "eithra-aviso-financeiro--ambar")


class GraficoDoSaldoTests(BaseTransparencia2TTests):
    def test_mes_faltando_nao_vira_zero_na_linha(self):
        _balanco(
            self.condominio,
            self.gestao,
            date(2026, 1, 1),
            StatusBalanco.VALIDADO,
            receitas="1000.00",
            despesas="500.00",
            saldo_anterior="10000.00",
        )
        marco = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 3, 1),
            StatusBalanco.VALIDADO,
            receitas="1000.00",
            despesas="500.00",
            saldo_anterior="10500.00",
        )

        resposta = self._abrir(marco)
        grafico = resposta.context["visao_geral"]["grafico"]

        # O eixo cobre janeiro, fevereiro (sem balanço) e março.
        self.assertEqual(
            [coluna["competencia"] for coluna in grafico["linha_do_tempo"]],
            ["jan/26", "fev/26", "mar/26"],
        )
        vazios = [coluna for coluna in grafico["linha_do_tempo"] if coluna["vazio"]]
        self.assertEqual(len(vazios), 1)
        self.assertEqual(vazios[0]["competencia"], "fev/26")
        # Fevereiro não vira ponto: só janeiro e março são desenhados.
        self.assertEqual(
            [ponto["competencia"] for ponto in grafico["pontos"]],
            ["jan/26", "mar/26"],
        )
        # Nenhum ponto da linha vale zero: fevereiro é ausência, não saldo nulo.
        self.assertFalse(
            any(ponto["valor"] == "R$ 0,00" for ponto in grafico["pontos"])
        )


class VersaoVigenteTests(BaseTransparencia2TTests):
    def test_evolucao_com_duas_versoes_usa_so_a_vigente(self):
        antiga = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 1, 1),
            StatusBalanco.SUBSTITUIDO,
            receitas="1000.00",
            despesas="500.00",
            saldo_anterior="10000.00",
            versao=1,
        )
        vigente = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 1, 1),
            StatusBalanco.VALIDADO,
            receitas="9999.00",
            despesas="500.00",
            saldo_anterior="10000.00",
            versao=2,
            substitui=antiga,
        )

        vigentes = _meses_vigentes(
            BalancoMensal.objects.filter(condominio=self.condominio)
        )

        self.assertEqual(
            [(mes.competencia, mes.versao) for mes in vigentes],
            [(date(2026, 1, 1), 2)],
        )
        self.assertEqual(vigentes[0].pk, vigente.pk)


class BlocoSemDadoTests(BaseTransparencia2TTests):
    def test_bloco_sem_dado_nao_aparece(self):
        balanco = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 10, 1),
            StatusBalanco.VALIDADO,
            receitas="10000.00",
            despesas="9000.00",
            saldo_anterior="30000.00",
        )

        resposta = self._abrir(balanco)

        self.assertNotContains(resposta, "De onde veio o dinheiro")
        self.assertNotContains(resposta, "Evolução dos períodos disponíveis")
        self.assertNotContains(resposta, "Ver por natureza / por fornecedor")
        self.assertContains(
            resposta, "Este balanço não traz despesas classificadas por categoria."
        )


class MoradorNaoVeNaoPublicadoTests(BaseTransparencia2TTests):
    def test_morador_continua_sem_ver_balanco_nao_publicado(self):
        validado = _balanco(
            self.condominio,
            self.gestao,
            date(2026, 10, 1),
            StatusBalanco.VALIDADO,
            receitas="10000.00",
            despesas="9000.00",
            saldo_anterior="30000.00",
        )

        self.client.force_login(self.morador)
        resposta = self.client.get(
            reverse("core:transparencia", args=[validado.pk])
        )

        self.assertEqual(resposta.status_code, 404)
