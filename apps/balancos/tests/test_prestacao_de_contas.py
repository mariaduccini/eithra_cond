"""A prestação de contas do mês: números, privacidade, texto e guarda.

Fixam o que a folha do conselho promete: os números do mês batem com o balanço
confirmado; a versão dos moradores não deixa passar fornecedor nem o que
identifica pessoa; o texto de abertura nasce dos números certos; uma reescrita
da IA que invente número é descartada inteira; e uma versão nova do mês deixa o
relatório guardado de fora. A página imprimível também é aberta aqui, para o
template não quebrar sem ninguém perceber.
"""
from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.balancos import prestacao
from apps.balancos.categorias import CategoriaEithra
from apps.balancos.constants import VersaoDaPrestacao
from apps.balancos.models import PrestacaoDeContas
from apps.balancos.tests.apoio import (
    criar_balanco_confirmado,
    criar_pessoa,
    criar_vinculo,
    linha_de_despesa,
)
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio


def _com_categorias(balanco, *categorias):
    """Escreve as categorias agregadas no estado validado do mês confirmado."""
    dados = balanco.dados_validados
    dados["leitura"]["categorias"] = list(categorias)
    balanco.dados_validados = dados
    balanco.save(update_fields=["dados_validados"])
    return balanco


class PrestacaoDeContasTests(TestCase):
    """O relatório do mês, montado a partir do balanço confirmado."""

    def setUp(self):
        self.pessoa = criar_pessoa("sindica@example.com", nome="Síndica de Teste")
        self.condominio = Condominio.objects.create(nome="Condomínio Eithra")
        criar_vinculo(self.pessoa, self.condominio, papel=Papel.SINDICA)

    def test_numeros_do_mes_batem_com_o_balanco(self):
        balanco = criar_balanco_confirmado(self.condominio, self.pessoa)

        dados = prestacao.montar_prestacao(balanco)

        self.assertEqual(dados["numeros"]["entrou"], Decimal("1000.00"))
        self.assertEqual(dados["numeros"]["saiu"], Decimal("600.00"))
        self.assertEqual(dados["numeros"]["resultado"], Decimal("400.00"))
        self.assertEqual(dados["numeros"]["entrou_texto"], "R$ 1.000,00")
        self.assertEqual(dados["numeros"]["resultado_texto"], "R$ 400,00")

    def test_versao_moradores_esconde_fornecedor_e_pessoa(self):
        despesa = linha_de_despesa(
            "Salário do zelador", "800.00", fornecedor="Zeladoria LTDA"
        )
        despesa["categoria_eithra"] = CategoriaEithra.PESSOAL
        balanco = criar_balanco_confirmado(self.condominio, self.pessoa, despesa)
        _com_categorias(
            balanco, {"categoria": CategoriaEithra.PESSOAL, "total": "800.00"}
        )

        conselho = prestacao.montar_prestacao(
            balanco, versao=VersaoDaPrestacao.CONSELHO
        )
        moradores = prestacao.montar_prestacao(
            balanco, versao=VersaoDaPrestacao.MORADORES
        )

        linha_conselho = conselho["categorias"][0]["lancamentos"][0]
        linha_morador = moradores["categorias"][0]["lancamentos"][0]
        self.assertEqual(linha_conselho["descricao"], "Salário do zelador")
        self.assertEqual(linha_conselho["fornecedor"], "Zeladoria LTDA")
        # Para os moradores a linha mostra o grupo do balanço, não o histórico
        # do banco — que aqui traz "Salário do zelador" e o fornecedor.
        self.assertEqual(linha_morador["descricao"], "Manutenção")
        self.assertEqual(linha_morador["fornecedor"], "")
        self.assertNotIn("Zeladoria", str(moradores["categorias"]))
        self.assertNotIn("Salário", str(moradores["categorias"]))

    def test_texto_de_abertura_traz_os_numeros_do_mes(self):
        balanco = criar_balanco_confirmado(self.condominio, self.pessoa)

        texto = prestacao.montar_prestacao(balanco)["texto_abertura"]

        self.assertIn("R$ 1.000,00", texto)
        self.assertIn("R$ 600,00", texto)
        self.assertIn("R$ 400,00", texto)

    def test_ia_com_numero_diferente_e_descartada(self):
        base = "Em outubro entrou R$ 1.000,00 e saiu R$ 600,00."

        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=True):
            with mock.patch(
                "apps.core.llm.pedir_json_para",
                return_value={"texto": "Neste mês entraram R$ 9.999,00."},
            ):
                self.assertEqual(prestacao.reescrever_com_ia(base), base)

    @override_settings(
        EITHRA_INSPETOR_BASE_URL="http://localhost:11434",
        EITHRA_INSPETOR_MODEL="gemma3:4b",
    )
    def test_ia_com_os_mesmos_numeros_e_aceita(self):
        base = "Em outubro entrou R$ 1.000,00 e saiu R$ 600,00."
        reescrito = "Neste mês, entraram R$ 1.000,00 e saíram R$ 600,00."

        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=True):
            with mock.patch(
                "apps.core.llm.pedir_json_para", return_value={"texto": reescrito}
            ):
                self.assertEqual(prestacao.reescrever_com_ia(base), reescrito)

    def test_nova_versao_do_balanco_invalida_o_relatorio_guardado(self):
        balanco = criar_balanco_confirmado(self.condominio, self.pessoa)
        prestacao.gerar_prestacao(
            balanco,
            versao=VersaoDaPrestacao.CONSELHO,
            usuario=self.pessoa,
            usar_ia=False,
        )
        self.assertIsNotNone(
            prestacao.relatorio_guardado(balanco, VersaoDaPrestacao.CONSELHO)
        )

        balanco.versao = 2
        balanco.save(update_fields=["versao"])

        self.assertIsNone(
            prestacao.relatorio_guardado(balanco, VersaoDaPrestacao.CONSELHO)
        )
        prestacao.gerar_prestacao(
            balanco,
            versao=VersaoDaPrestacao.CONSELHO,
            usuario=self.pessoa,
            usar_ia=False,
        )
        self.assertEqual(PrestacaoDeContas.objects.filter(balanco=balanco).count(), 2)

    def test_pagina_imprimivel_renderiza(self):
        balanco = criar_balanco_confirmado(self.condominio, self.pessoa)
        self.client.force_login(self.pessoa)

        resposta = self.client.get(
            reverse("balancos:prestacao_de_contas", args=[balanco.pk])
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Prestação de contas")
