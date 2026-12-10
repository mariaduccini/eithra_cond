"""Comprovantes anexos ao balancete: extração, casamento, compra e duplicidade.

Os PDFs são sintéticos e a leitura é simulada: nenhum arquivo real entra aqui e
nenhum OCR roda. O que se prova é o que o módulo decide a partir do texto — o
número do comprovante casando com a linha, a linha de material virando compra
confirmada com a nota anexada, a de serviço recebendo só o anexo e a
duplicidade aparecendo como aviso, nunca como exclusão.
"""
import hashlib
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from apps.balancos.comprovantes import (
    TOLERANCIA_DE_VALOR,
    casar,
    comprovantes_do_pdf,
    linha_e_compra,
    mascarar_cpf,
    pagos_em_dobro,
    possiveis_lancamentos_em_dobro,
    reler_comprovantes,
)
from apps.balancos.models import BalancoMensal, DocumentoBalanco, VinculoDePagamento
from apps.balancos.tests.apoio import (
    COMPETENCIA_PADRAO,
    criar_balanco_confirmado,
    criar_pessoa,
    criar_vinculo,
    gerar_pdf_textual,
    linha_de_despesa,
)
from apps.estoque.models import Compra, DocumentoCompra
from apps.estoque.tests.apoio import criar_condominio
from apps.governanca.models import DocumentoOperacional


def _linhas(*linhas):
    """As linhas efetivas de um balanço, como o módulo as vê ao casar."""
    return [dict(linha) for linha in linhas]


def _fornecedor(nome):
    """Um fornecedor de mentira, só com o nome que a comparação lê."""
    return SimpleNamespace(nome_razao_social=nome, nome_fantasia="")


class SeparacaoTests(TestCase):
    """O PDF do balancete é partido nos seus comprovantes pelo cabeçalho."""

    def test_agrupa_paginas_pelo_cabecalho(self):
        pdf = gerar_pdf_textual(
            "Demonstrativo de Despesas",
            "Comprovante de Despesa 0001\n01/02\nNota fiscal",
            "Comprovante de Despesa 0001\n02/02\nContinuação",
            "Comprovante de Despesa 0002\n01/01\nRecibo",
        )

        comprovantes = comprovantes_do_pdf(pdf)

        self.assertEqual([c.numero for c in comprovantes], ["0001", "0002"])
        self.assertEqual(comprovantes[0].paginas, (2, 3))
        self.assertEqual(comprovantes[1].paginas, (4,))
        self.assertTrue(comprovantes[0].conteudo.startswith(b"%PDF"))

    def test_pagina_sem_cabecalho_nao_cria_comprovante(self):
        pdf = gerar_pdf_textual(
            "Índice sem comprovante",
            "Página de moldura",
            "Comprovante de Despesa 0007\n01/01",
        )

        comprovantes = comprovantes_do_pdf(pdf)

        self.assertEqual(len(comprovantes), 1)
        self.assertEqual(comprovantes[0].numero, "0007")


class MascaraTests(TestCase):
    """CPF não fica escrito; CNPJ permanece."""

    def test_mascara_cpf_e_preserva_cnpj(self):
        texto = "CPF 123.456.789-09 e CNPJ 12.345.678/0001-99"

        mascarado = mascarar_cpf(texto)

        self.assertNotIn("123.456.789", mascarado)
        self.assertIn("***.***.***-**", mascarado)
        self.assertIn("12.345.678/0001-99", mascarado)


class CasamentoTests(TestCase):
    """O comprovante encontra a sua linha pelo número, pela nota ou pelo valor."""

    def test_casa_pelo_numero_do_documento(self):
        linhas = _linhas(
            {"id": "a", "documento": "0001", "descricao": "Material", "valor": "100.00"},
            {"id": "b", "documento": "0002", "descricao": "Serviço", "valor": "100.00"},
        )

        casamento = casar(
            numero="0001", dados={}, linhas=linhas, competencia=COMPETENCIA_PADRAO
        )

        self.assertEqual(casamento.estado, "casado")
        self.assertEqual(casamento.linha["id"], "a")

    def test_casa_pelo_numero_da_nota(self):
        linhas = _linhas(
            {"id": "a", "documento": None, "descricao": "NF.: 3455 - Solulimp", "valor": "10.00"},
            {"id": "b", "documento": None, "descricao": "Outra", "valor": "20.00"},
        )

        casamento = casar(
            numero="0009",
            dados={"numero_documento": "3455"},
            linhas=linhas,
            competencia=COMPETENCIA_PADRAO,
        )

        self.assertEqual(casamento.estado, "casado")
        self.assertEqual(casamento.linha["id"], "a")

    def test_casa_pelo_valor_com_tolerancia(self):
        linhas = _linhas(
            {"id": "a", "documento": None, "descricao": "Compra", "valor": "100.00"},
        )

        casamento = casar(
            numero="0009",
            dados={"valor_total": "100.03"},
            linhas=linhas,
            competencia=COMPETENCIA_PADRAO,
        )

        self.assertEqual(casamento.estado, "casado")
        self.assertLessEqual(
            Decimal("100.03") - Decimal("100.00"), TOLERANCIA_DE_VALOR
        )

    def test_ambiguo_com_duas_linhas_do_mesmo_valor(self):
        linhas = _linhas(
            {"id": "a", "documento": None, "descricao": "Compra A", "valor": "100.00"},
            {"id": "b", "documento": None, "descricao": "Compra B", "valor": "100.00"},
        )

        casamento = casar(
            numero="0009",
            dados={"valor_total": "100.00"},
            linhas=linhas,
            competencia=COMPETENCIA_PADRAO,
        )

        self.assertEqual(casamento.estado, "ambiguo")
        self.assertEqual(len(casamento.candidatas), 2)

    def test_sem_linha_quando_nada_bate(self):
        linhas = _linhas(
            {"id": "a", "documento": "0001", "descricao": "Compra", "valor": "100.00"},
        )

        casamento = casar(
            numero="0099",
            dados={"valor_total": "55.00"},
            linhas=linhas,
            competencia=COMPETENCIA_PADRAO,
        )

        self.assertEqual(casamento.estado, "sem_linha")

    def test_desempata_pelo_fornecedor(self):
        linhas = _linhas(
            {"id": "a", "documento": None, "descricao": "Compra Solulimp", "valor": "100.00"},
            {"id": "b", "documento": None, "descricao": "Compra Atlas", "valor": "100.00"},
        )

        casamento = casar(
            numero="0009",
            dados={"valor_total": "100.00"},
            linhas=linhas,
            competencia=COMPETENCIA_PADRAO,
            fornecedor=_fornecedor("Solulimp Distribuidora"),
        )

        self.assertEqual(casamento.estado, "casado")
        self.assertEqual(casamento.linha["id"], "a")


class CompraOuServicoTests(TestCase):
    """A linha comprou algo, ou contratou um serviço?"""

    def test_material_por_descricao(self):
        self.assertTrue(linha_e_compra({"descricao": "Material de Limpeza - Solulimp"}))

    def test_material_por_descricao_real_do_balancete(self):
        """A descrição real começa pela data; o material vem depois do 'DEB. C/C'."""
        self.assertTrue(
            linha_e_compra(
                {
                    "descricao": "25/09/2026 DEB. C/C Material p/ Elevador - "
                    "Elevadores Atlas Schindler",
                    "grupo": "MANUTENÇÃO GERAL",
                }
            )
        )

    def test_servico_por_descricao_real_do_balancete(self):
        """Manutenção de elevador não é compra, mesmo com o mesmo fornecedor."""
        self.assertFalse(
            linha_e_compra(
                {
                    "descricao": "25/09/2026 DEB. C/C Manutenção de Elevador - "
                    "Elevadores Atlas",
                    "grupo": "MANUTENÇÃO GERAL",
                }
            )
        )

    def test_peca_por_descricao(self):
        self.assertTrue(linha_e_compra({"descricao": "Peças para bombas"}))

    def test_por_grupo_de_compra(self):
        self.assertTrue(
            linha_e_compra({"descricao": "Diversos", "grupo": "MATERIAL DE CONSUMO"})
        )

    def test_servico_nao_e_compra(self):
        self.assertFalse(
            linha_e_compra(
                {"descricao": "Terceirização de Mão de Obra", "grupo": "MANUTENÇÃO GERAL"}
            )
        )


class DuplicidadeTests(TestCase):
    """Duplicidade se mostra como pergunta; nada é apagado."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.usuario = criar_pessoa("duplicidade@exemplo.test")

    def test_linha_marcada_como_duplicidade(self):
        balanco = criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa("Pg em duplicidade - Tarifa", "136.80"),
            linha_de_despesa("Material de Limpeza", "50.00"),
        )

        avisos = pagos_em_dobro(balanco)

        self.assertEqual(len(avisos), 1)
        self.assertEqual(avisos[0]["aviso"], "Pago em dobro: cobrar devolução")

    def test_mesma_nota_e_parcela_em_meses_distintos(self):
        criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa("Compra - NF.: 3455", "100.00", parcela="01/02"),
            competencia=date(2026, 5, 1),
        )
        criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa("Compra - NF.: 3455", "100.00", parcela="01/02"),
            competencia=date(2026, 6, 1),
        )

        avisos = possiveis_lancamentos_em_dobro(self.condominio)

        self.assertEqual(len(avisos), 1)
        self.assertEqual(avisos[0]["nota"], "3455")

    def test_parcelas_diferentes_nao_sao_duplicidade(self):
        criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa("Compra - NF.: 3455", "100.00", parcela="01/02"),
            competencia=date(2026, 5, 1),
        )
        criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa("Compra - NF.: 3455", "100.00", parcela="02/02"),
            competencia=date(2026, 6, 1),
        )

        self.assertEqual(possiveis_lancamentos_em_dobro(self.condominio), [])


PDF_DE_COMPROVANTE = gerar_pdf_textual(
    "Demonstrativo de Despesas",
    "Comprovante de Despesa 0001\n01/01\nNOTA FISCAL - Solulimp",
    "Comprovante de Despesa 0002\n01/01\nRECIBO - Elevadores Atlas",
)
DADOS_DO_COMPROVANTE = {
    "fornecedor": "Solulimp Distribuidora",
    "cnpj": "12345678000199",
    "numero_documento": "3455",
    "data_compra": "2026-10-05",
    "valor_total": "1017.00",
    "itens": [
        {
            "descricao": "Detergente",
            "quantidade": 1,
            "valor_unitario": "1017.00",
            "valor_total": "1017.00",
            "unidade": "unidade",
        }
    ],
}


class ReleituraTests(TestCase):
    """A releitura casa comprovante e linha e guarda o que prova a despesa."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.usuario = criar_pessoa("releitura@exemplo.test")
        criar_vinculo(self.usuario, self.condominio)

        self.balanco = criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa(
                "Material de Limpeza - Solulimp - NF.: 3455",
                "1017.00",
                grupo="Material",
                documento="0001",
            ),
            linha_de_despesa(
                "Manutenção de Elevador - Elevadores Atlas",
                "502.06",
                grupo="Manutenção",
                documento="0002",
            ),
        )
        DocumentoBalanco.objects.create(
            balanco=self.balanco,
            nome_original="balancete.pdf",
            storage_key="chave/balancete.pdf",
            sha256=hashlib.sha256(PDF_DE_COMPROVANTE).hexdigest(),
            enviado_por=self.usuario,
        )

        resposta = ("lido", DADOS_DO_COMPROVANTE, "")
        for alvo in (
            "apps.balancos.comprovantes._baixar_pdf_privado",
            "apps.balancos.comprovantes.sugerir_dados",
            "apps.estoque.leitura_compra.sugerir_dados",
        ):
            valor = (
                (PDF_DE_COMPROVANTE, 1.0)
                if alvo.endswith("_baixar_pdf_privado")
                else resposta
            )
            patcher = patch(alvo, return_value=valor)
            patcher.start()
            self.addCleanup(patcher.stop)

        for alvo in (
            "apps.estoque.services._provedor_documentos_compra",
            "apps.governanca.arquivos.obter_provider",
        ):
            from apps.balancos.tests.apoio import StorageDeMentira

            patcher = patch(alvo, return_value=StorageDeMentira("teste"))
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_sem_gravar_nao_escreve(self):
        resumo = reler_comprovantes(self.balanco, usuario=self.usuario, gravar=False)

        self.assertEqual(resumo.comprovantes, 2)
        self.assertEqual(resumo.casados, 2)
        self.assertEqual(Compra.objects.count(), 0)
        self.assertEqual(DocumentoOperacional.objects.count(), 0)
        self.assertEqual(VinculoDePagamento.objects.count(), 0)

    def test_gravar_cria_compra_documento_e_vinculo(self):
        resumo = reler_comprovantes(self.balanco, usuario=self.usuario, gravar=True)

        self.assertEqual(resumo.casados, 2)
        self.assertEqual(resumo.compras, 1)
        self.assertEqual(resumo.anexados, 2)

        compra = Compra.objects.get()
        self.assertEqual(compra.condominio, self.condominio)
        self.assertEqual(compra.itens.count(), 1)
        self.assertEqual(DocumentoCompra.objects.filter(compra=compra).count(), 1)

        vinculo = VinculoDePagamento.objects.get()
        self.assertEqual(vinculo.compra_id, compra.pk)

        # O serviço recebe só o anexo: nenhum vínculo aponta para ele.
        self.assertEqual(DocumentoOperacional.objects.count(), 2)
        self.assertTrue(
            DocumentoOperacional.objects.filter(balanco=self.balanco).exists()
        )

    def test_leitura_de_mentira_nao_inventa_dado(self):
        """Sem número, sem nota e sem valor, o comprovante não acha linha nem cria compra."""
        outro = criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa("Despesa qualquer", "10.00"),
            competencia=date(2026, 9, 1),
        )
        DocumentoBalanco.objects.create(
            balanco=outro,
            nome_original="balancete-set.pdf",
            storage_key="chave/balancete-set.pdf",
            sha256=hashlib.sha256(PDF_DE_COMPROVANTE).hexdigest(),
            enviado_por=self.usuario,
        )
        with patch(
            "apps.balancos.comprovantes.sugerir_dados",
            return_value=("lido", {"itens": []}, ""),
        ):
            resumo = reler_comprovantes(outro, usuario=self.usuario, gravar=True)

        self.assertEqual(resumo.sem_linha, 2)
        self.assertEqual(Compra.objects.count(), 0)


class BalancoDoMesTests(TestCase):
    """O retrato do mês conta as linhas com e sem comprovante."""

    def test_linhas_sem_comprovante(self):
        from apps.balancos.comprovantes import comprovantes_do_balanco

        condominio = criar_condominio("Alpha")
        usuario = criar_pessoa("retrato@exemplo.test")
        balanco = criar_balanco_confirmado(
            condominio,
            usuario,
            linha_de_despesa("Comprovada", "10.00", documento="0001"),
            linha_de_despesa("Sem nota", "20.00"),
        )
        DocumentoBalanco.objects.create(
            balanco=balanco,
            nome_original="balancete.pdf",
            storage_key="chave/balancete.pdf",
            sha256=hashlib.sha256(PDF_DE_COMPROVANTE).hexdigest(),
            enviado_por=usuario,
        )
        with patch(
            "apps.balancos.comprovantes._baixar_pdf_privado",
            return_value=(PDF_DE_COMPROVANTE, 1.0),
        ):
            retrato = comprovantes_do_balanco(balanco)

        self.assertEqual(retrato["total_de_linhas"], 2)
        self.assertEqual(retrato["linhas_com_comprovante"], 1)
        self.assertEqual(len(retrato["linhas_sem_comprovante"]), 1)
        self.assertIn("0002", retrato["comprovantes_sem_linha"])
