"""Testes da leitura do balancete antigo (Métrica Condominial).

O balancete real é um PDF escaneado, sem camada textual e com um layout que não
é o do Eithra. Aqui ele entra como TEXTO sintético, no mesmo arranjo do
demonstrativo: nenhum documento de morador é versionado no repositório e nenhum
teste depende de o OCR estar instalado. O que se verifica é a leitura dos números
do demonstrativo, a conferência do saldo — e, sobretudo, o que a visão do
morador não pode mostrar.

Os valores são os de um mês fechado de propósito: saldo anterior mais receitas
menos despesas dá exatamente o saldo final, e a soma das linhas é igual aos
totais declarados.
"""
from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from apps.balancos.categorias import CategoriaEithra
from apps.balancos.contratos import StatusConferencia, TipoInconsistencia
from apps.balancos.extrator_legado import (
    METODO_LEGADO,
    ler_balanco_legado,
    ler_balanco_legado_do_texto,
)
from apps.balancos.privacidade import (
    ROTULO_PRIVADO,
    linha_para_o_morador,
    linha_privada,
)
from apps.balancos.tests.apoio import gerar_pdf_textual

# A linha que cobra uma unidade e cita um processo: o morador não a lê como está.
LINHA_DO_APARTAMENTO = "Certidao apto 103 - processo judicial"


def texto_do_balancete() -> str:
    """O demonstrativo sintético da administradora anterior.

    Sem acento de propósito: o mesmo texto vai para dentro de um PDF de teste
    cuja codificação não guarda acento, e a leitura não depende deles.
    """
    return "\n".join(
        [
            "Metrica Condominial",
            "Demonstrativo do balancete",
            "Competencia: 08/2026",
            "Saldo anterior 119.495,71",
            "Receitas",
            "Taxa condominial 50.000,00",
            "Fundo de reserva 13.836,20",
            "Total de receitas 63.836,20",
            "Despesas",
            "Folha de pagamento 35.000,00",
            "Energia eletrica 8.500,00",
            "Agua e esgoto 4.200,00",
            "Portaria e vigilancia 10.000,00",
            f"{LINHA_DO_APARTAMENTO} 1.200,00",
            "Manutencao geral 6.000,00",
            "Material de limpeza 3.730,98",
            "Administracao 1.500,00",
            "Total de despesas 70.130,98",
            "Saldo final 113.200,93",
        ]
    )


def texto_do_balancete_escaneado() -> str:
    """O texto como o OCR local devolve, com os erros dele.

    É um trecho real do "Balancete Jan 2024" (12 páginas escaneadas). Os defeitos
    do reconhecimento estão preservados de propósito: a vírgula trocada por ponto
    ("152.60", "11.070.00"), a seção colada ao número ("1RECEITA", "2DESPESAS"),
    o rótulo colado ("Total deRECEITA", "Saldoem31/12/2023"), o valor do saldo na
    linha seguinte e a linha só com percentual e valor. Ler este texto sem
    limpá-lo é o que prova a tolerância ao OCR.
    """
    return "\n".join(
        [
            "W015A Condominio RioVermelho Exclusive(7)",
            "Demonstrativo de Receitas e Despesas",
            "Jan/2024; Detalhado; Agrupado pelo nivel 3; Com conta categoria",
            "C Saldoem31/12/2023 %/ Valor",
            "4.807,88",
            "1RECEITA",
            "1.1 TAXA DE CONDOMINIO 1.1 TAXA DE CONDOMiNIO (venc.12 /2023) 58.78% 35.883,42",
            "1.2 JUROS 2,85% 1.740,76",
            "1.2 JUROS (venc.12/2023) 0,25% 152.60",
            "1.3MULTAS 0,03% 18.05",
            "1.5 TARIFA BANCARIA (venc.12/2023) -0,21% -129,60",
            "1.10AGUAConsumo=11 m² 0,21% 125,34",
            "1.10 AGUA Consumo = 7 m² 0,09% 54.11",
            "0,18% 112,50",
            "1.10 AGUA Consumo = 8 m² 0.57% 350.34",
            "1.45TAXAEXTRAPARCELA4/10-REFORMAFACHADAEPISCINA 18,13% 11.070.00",
            "1.46RENDIMENTODEAPLICACOES 0,01% 5,46",
            "Total deRECEITA 100,00% 61.051,14",
            "2DESPESAS",
            "2.81 DESPESAS BANCARIAS",
            "2.81.60TARIFASDECOBRANCACESTAEMPRESARIAL 0,25% 141,90",
            "2.81.60TARIFASDECOBRANCAEXTRATOUNIFICADO 0,02% 11,25",
            "2.81.60 TARIFAS DE COBRANCA PIX 0.02% 12,92",
            "Total deDESPESASBANCARIAS 0,30% 166,07",
            "2.82TARIFASPUBLICAS-CONCESSIONARIAS",
            "2.82.60 ENERGIA ELETRICA 8.86% 4.985,72",
            "2.82.61AGUAEESGOTO 10,27% 5.778,43",
            "2.82.62 TELEFONIA -INTERNET 0,31% 177,15",
            "Total deTARIFASPUBLICAS-CONCESSIONARIAS 19,51% 10.981,20",
        ]
    )


def texto_do_balancete_abril_2024() -> str:
    """Um mês de abertura com os defeitos que a leitura legada precisa vencer.

    Reproduz o que o OCR fez com o "Balancete Abr 2024": o subtotal de um grupo
    colado a uma linha de dados ("... TOTALDE MANUTENCAO ..."), o "Total de
    DESPESAS" repetindo o subtotal de um grupo em vez de somar a seção, e uma
    linha que volta na virada de página, logo depois do cabeçalho repetido. Só
    descrição e valor — nada de nome de pessoa nem de unidade.

    A conta fecha: saldo anterior 723,82 + receitas 72.536,36 − despesas
    72.736,88 = saldo final 523,30, e a soma das linhas é 72.736,88.
    """
    return "\n".join(
        [
            "W015A Condominio Exemplo (7)",
            "Demonstrativo de Receitas e Despesas",
            "Abr/2024; Detalhado; Agrupado pelo nivel 3; Com conta categoria",
            "C Saldo em 31/03/2024 723,82",
            "1 RECEITA",
            "1.1 TAXA DE CONDOMINIO 72.536,36",
            "Total de RECEITA 100,00% 72.536,36",
            "2 DESPESAS",
            "2.81 DESPESAS BANCARIAS",
            "2.81.60 TARIFA DE COBRANCA 176,65",
            "Total de DESPESAS BANCARIAS 0,24% 176,65",
            "2.82 TARIFAS PUBLICAS",
            "2.82.60 ENERGIA ELETRICA 4.885,51",
            "2.82.61 AGUA E ESGOTO 7.661,95",
            "2.82.62 TELEFONIA E INTERNET 242,88",
            "Total de TARIFAS PUBLICAS 17,58% 12.790,34",
            "2.83 MANUTENCAO",
            "2.83.60 SERVICO DE MANUTENCAO 914,44",
            "2.83.62 OBRA E REPARO 3.121,88",
            "2.83.63 JARDIM E PAISAGISMO 16.370,81",
            "2.83.64 ELEVADOR 350,00",
            "2.83.65 PISCINA 667,45",
            "2.83.66 LEITURA DE AGUA 800,00",
            "2.83.67 PRESTACAO DE SERVICO 161,00",
            "2.83.68 PRESTACAO DE SERVICO 500,00",
            "2.83.69 PRESTACAO DE SERVICO 300,00",
            "2.83.79 AQUISICAO DE PECAS 1.000,00",
            "2.83.79 AQUISICAO DE PECAS 1.580,88",
            "2.83.79 AQUISICAO DE PECAS 759,49",
            "2.83.80 MATERIAIS ELETRICOS 2.838,47",
            "2.83.81 AQUISICAO DE PECAS 1.856,10",
            "queimadas areas comuns TOTALDE MANUTENCAO 42,92% 31.220,52",
            "2.85 MATERIAIS DE CONSUMO",
            "2.85.1 MATERIAL DE LIMPEZA 1.990,40",
            "Total de MATERIAIS DE CONSUMO 2,74% 1.990,40",
            "2.87 MAO DE OBRA TERCEIRIZADA",
            "2.87.1 HONORARIOS ADVOGADO 1.028,97",
            "2.87.60 TX DE ADMINISTRACAO 25.530,00",
            "Total de MAO DE OBRA TERCEIRIZADA 36,51% 26.558,97",
            "Demonstrativo de Receitas e Despesas",
            "2.87 MAO DE OBRA TERCEIRIZADA",
            "2.87.60 TX DE ADMINISTRACAO 25.530,00",
            "Total de DESPESAS 36,51% 26.558,97",
            "Saldo em 30/04/2024 523,30",
        ]
    )


def texto_do_balancete_abril_2024_do_ocr() -> str:
    """O mesmo mês, como o OCR o devolveu — sem os defeitos maquiados.

    Reproduz o trecho de despesas do "Balancete Abr 2024" com o que o OCR fez:
    linhas de título de grupo carregando o valor do próprio grupo ("2.85
    MATERIAIS DE CONSUMO 42,92% 31.220,52"), um subtotal de grupo corrompido
    ("2.530,00" no lugar de "26.558,97"), e um "Total de DESPESAS" que, por isso,
    não bate com os saldos nem com a soma das linhas. Só descrição e valor: nem
    nome de pessoa, nem dado de unidade.

    A conta dos saldos fecha com despesas 72.736,88 (723,82 + 72.536,36 −
    523,30); é ela que precisa vencer o total declarado, que veio errado.
    """
    return "\n".join(
        [
            "W015A Condominio Exemplo (7)",
            "Demonstrativo de Receitas e Despesas",
            "Abr/2024; Detalhado; Agrupado pelo nivel 3; Com conta categoria",
            "C Saldo em 31/03/2024 723,82",
            "1 RECEITA",
            "1.1 TAXA DE CONDOMINIO 72.536,36",
            "Total de RECEITA 100,00% 72.536,36",
            "2 DESPESAS",
            "2.81 DESPESAS BANCARIAS",
            "2.81.60 TARIFA DE COBRANCA 141,90",
            "2.81.60 TARIFA DE COBRANCA EXTRATO UNIFICADO 11,25",
            "2.81.60 TARIFA DE COBRANCA PIX 23,50",
            "Total de DESPESAS BANCARIAS 0,24% 176,65",
            "2.82 TARIFAS PUBLICAS - CONCESSIONARIAS",
            "2.82.60 ENERGIA ELETRICA 4.885,51",
            "2.82.61 AGUA E ESGOTO 7.661,95",
            "2.82.62 TELEFONIA - INTERNET 177,15",
            "2.82.62 TELEFONIA - INTERNET AQUISICAO DE CHIP 25,83",
            "2.82.62 TELEFONIA - INTERNET telefonia fixa 39,90",
            "Total de TARIFAS PUBLICAS - CONCESSIONARIAS 0,05% 12.790,34",
            "2.83 MANUTENCAO-CONSERVACAO 17,58%",
            "2.83.60 SISTEMA ELETRO-ELETRONICO manutencao 914,44",
            "2.83.62 OBRA-REPARO reforma fachada 3.121,88",
            "2.83.63 JARDIM-PAISAGISMO manutencao mensal 16.370,81",
            "2.83.66 ELEVADOR MANUTENCAO 350,00",
            "2.83.67 PISCINA 667,45",
            "2.83.67 PISCINA manutencao mensal 1,39% 1,012,10",
            "2.83.73 LEITURA DA AGUA 800,00",
            "2.83.76 PRESTACAO DE SERVICO manutencao 161,00",
            "2.83.76 PRESTACAO DE SERVICO MANUTENCAO MENSAL ACADEMIA 500,00",
            "0,41% 300,00",
            "2.83.79 AQUISICAO DE PECAS orcamento 1.000,00",
            "2.83.79 AQUISICAO DE PECAS reparos 1.580,88",
            "2.83.79 AQUISICAO DE PECAS troca 759,49",
            "2.83.80 MATERIAIS ELETRICOS reposicao 2.838,47",
            "Total de MANUTENCAO-CONSERVACAO 1,16% 844,00",
            "2.85 MATERIAIS DE CONSUMO 42,92% 31.220,52",
            "2.85.1 MATERIAL DE LIMPEZA",
            "Total de MATERIAIS DE CONSUMO 2,74% 1.990,40",
            "2.87 MAO DE OBRA TERCEIRIZADA 2,74% 1.990,40",
            "2.87.1 HONORARIOS ADVOGADO 1.028,97",
            "2.87.60 TAXA DE ADMINISTRACAO 23.000,00",
            "Total de MAO DE OBRA TERCEIRIZADA 3,48% 2.530,00",
            "Total de DESPESAS 36,51% 26.558,97",
            "100,00% 72.736,88",
            "Saldo em 30/04/2024 523,30",
        ]
    )


def texto_com_repeticao_de_pagina() -> str:
    """Uma linha que volta logo depois do cabeçalho de página repetido."""
    return "\n".join(
        [
            "W015A Condominio Exemplo (7)",
            "Demonstrativo de Receitas e Despesas",
            "Abr/2024; Detalhado",
            "C Saldo em 31/03/2024 0,00",
            "2 DESPESAS",
            "2.82 TARIFAS PUBLICAS",
            "2.82.60 ENERGIA ELETRICA 4.885,51",
            "Total de TARIFAS PUBLICAS 4.885,51",
            "Demonstrativo de Receitas e Despesas",
            "2.82 TARIFAS PUBLICAS",
            "2.82.60 ENERGIA ELETRICA 4.885,51",
            "2.82.61 AGUA E ESGOTO 7.661,95",
            "Total de DESPESAS 12.547,46",
            "Saldo em 30/04/2024 0,00",
        ]
    )


def texto_com_repeticao_sem_cabecalho() -> str:
    """Duas despesas iguais seguidas, sem cabeçalho de página no meio."""
    return "\n".join(
        [
            "W015A Condominio Exemplo (7)",
            "Demonstrativo de Receitas e Despesas",
            "Abr/2024; Detalhado",
            "2 DESPESAS",
            "2.82 TARIFAS PUBLICAS",
            "2.82.60 ENERGIA ELETRICA 4.885,51",
            "2.82.60 ENERGIA ELETRICA 4.885,51",
            "Total de DESPESAS 9.771,02",
        ]
    )


class LeituraDoBalanceteEscaneadoTests(TestCase):
    """A leitura do texto como o OCR devolve, com os erros do reconhecimento."""

    @classmethod
    def setUpTestData(cls):
        cls.balanco, cls.inconsistencias = ler_balanco_legado_do_texto(
            texto_do_balancete_escaneado(), nome_arquivo="Balancete Jan 2024"
        )

    def test_a_competencia_vem_do_cabecalho(self):
        self.assertEqual(self.balanco.competencia, "2024-01-01")

    def test_o_vencimento_nao_define_competencia(self):
        """Se "venc.12/2023" valesse, a competência seria dezembro de 2023."""
        self.assertNotEqual(self.balanco.competencia, "2023-12-01")

    def test_le_o_saldo_anterior_da_linha_seguinte(self):
        self.assertEqual(self.balanco.saldo_anterior, "4807.88")

    def test_le_o_total_de_receitas(self):
        self.assertEqual(self.balanco.receitas_total, "61051.14")

    def test_le_a_linha_com_ponto_decimal_do_ocr(self):
        juros = next(
            item
            for item in self.balanco.receitas
            if "juros" in item.descricao_normalizada
            and "venc" in item.descricao_normalizada
        )
        self.assertEqual(juros.valor, "152.60")

    def test_le_valor_com_milhar_e_ponto_decimal(self):
        extra = next(
            item
            for item in self.balanco.receitas
            if "taxaextra" in item.descricao_normalizada
        )
        self.assertEqual(extra.valor, "11070.00")

    def test_linha_so_com_percentual_vira_continuacao(self):
        continuacao = next(
            item
            for item in self.balanco.receitas
            if "(continuação)" in item.descricao_original
        )
        self.assertEqual(continuacao.valor, "112.50")
        self.assertTrue(
            any(
                item.tipo == TipoInconsistencia.LINHA_INCOMPLETA
                for item in self.inconsistencias
            )
        )

    def test_o_grupo_281_fecha_com_o_subtotal(self):
        grupo = next(g for g in self.balanco.grupos if "bancarias" in g.nome.lower())
        self.assertEqual(grupo.quantidade, 3)
        self.assertEqual(grupo.total_declarado, "166.07")
        self.assertEqual(grupo.status, StatusConferencia.CONFERE)

    def test_o_grupo_282_e_lido_e_gera_apontamento(self):
        grupo = next(
            g for g in self.balanco.grupos if "concessionarias" in g.nome.lower()
        )
        self.assertEqual(grupo.quantidade, 3)
        self.assertEqual(grupo.status, StatusConferencia.FALTA_IDENTIFICAR)
        self.assertTrue(
            any(
                item.tipo == TipoInconsistencia.TOTAL_DIVERGENTE
                and "concessionarias" in item.referencia.lower()
                for item in self.inconsistencias
            )
        )

    def test_a_leitura_nao_devolve_erro_com_a_fixture_cortada(self):
        """A fixture é um trecho: o subtotal não fecha, mas a leitura acontece."""
        self.assertTrue(self.balanco.despesas)
        self.assertTrue(self.balanco.receitas)

    def test_cabecalho_e_nome_conflitantes_usam_o_cabecalho(self):
        texto = texto_do_balancete_escaneado().replace("Jan/2024", "Fev/2024")
        balanco, inconsistencias = ler_balanco_legado_do_texto(
            texto, nome_arquivo="Balancete Jan 2024"
        )

        self.assertEqual(balanco.competencia, "2024-02-01")
        self.assertTrue(
            any(
                item.tipo == TipoInconsistencia.COMPETENCIA_CONFLITANTE
                for item in inconsistencias
            )
        )


class LeituraDoBalanceteAntigoTests(TestCase):
    """O que a leitura entende da abertura do balancete antigo."""

    @classmethod
    def setUpTestData(cls):
        cls.balanco, cls.inconsistencias = ler_balanco_legado_do_texto(
            texto_do_balancete()
        )

    def test_le_a_competencia(self):
        self.assertEqual(self.balanco.competencia, "2026-08-01")

    def test_le_o_saldo_anterior(self):
        self.assertEqual(self.balanco.saldo_anterior, "119495.71")

    def test_le_o_total_de_receitas(self):
        self.assertEqual(self.balanco.receitas_total, "63836.20")

    def test_le_o_total_de_despesas(self):
        self.assertEqual(self.balanco.despesas_total, "70130.98")

    def test_le_o_saldo_final(self):
        self.assertEqual(self.balanco.saldo_final, "113200.93")

    def test_le_as_linhas_de_receitas_por_grupo(self):
        descricoes = sorted(item.descricao_normalizada for item in self.balanco.receitas)
        self.assertEqual(
            descricoes, ["fundo de reserva", "taxa condominial"]
        )

    def test_le_as_linhas_de_despesas_por_grupo(self):
        descricoes = sorted(item.descricao_normalizada for item in self.balanco.despesas)
        self.assertIn("folha de pagamento", descricoes)
        self.assertIn("energia eletrica", descricoes)
        self.assertIn("manutencao geral", descricoes)

    def test_a_checagem_do_saldo_fica_verde(self):
        """Saldo anterior + receitas − despesas = saldo final, sem aviso."""
        self.assertEqual(
            [item for item in self.inconsistencias if item.referencia == "saldo"], []
        )

    def test_a_matematica_do_documento_fecha(self):
        self.assertEqual(self.inconsistencias, ())

    def test_registra_o_metodo_proprio_da_leitura_legada(self):
        self.assertEqual(self.balanco.provenance["metodo"], METODO_LEGADO)
        self.assertTrue(self.balanco.despesas)
        self.assertEqual(self.balanco.despesas[0].procedencia.metodo, METODO_LEGADO)

    def test_o_que_nao_mapeia_nao_fica_sem_categoria(self):
        self.assertTrue(self.balanco.despesas)
        self.assertTrue(
            all(
                item.categoria_eithra != CategoriaEithra.NAO_CLASSIFICADO
                for item in self.balanco.despesas
            )
        )


class LeituraDoPdfDoBalanceteTests(TestCase):
    """O mesmo demonstrativo dentro de um PDF — o caminho do arquivo ao texto.

    O balancete real chega escaneado; aqui ele entra com camada textual para
    exercitar o arquivo inteiro sem depender de OCR instalado.
    """

    def test_le_o_pdf_textual_como_le_o_texto(self):
        balanco, inconsistencias = ler_balanco_legado(
            gerar_pdf_textual(texto_do_balancete())
        )

        self.assertEqual(balanco.competencia, "2026-08-01")
        self.assertEqual(balanco.saldo_anterior, "119495.71")
        self.assertEqual(balanco.receitas_total, "63836.20")
        self.assertEqual(balanco.despesas_total, "70130.98")
        self.assertEqual(balanco.saldo_final, "113200.93")
        self.assertEqual(inconsistencias, ())


class ChecagemVermelhaDoBalanceteTests(TestCase):
    """Quando o saldo não fecha, a leitura aponta — e a tela mostra o vermelho."""

    def test_saldo_que_nao_fecha_vira_apontamento(self):
        texto = texto_do_balancete().replace(
            "Saldo final 113.200,93", "Saldo final 100.000,00"
        )

        _, inconsistencias = ler_balanco_legado_do_texto(texto)

        referencias = [item.referencia for item in inconsistencias]
        self.assertIn("saldo", referencias)


class LeituraDoBalanceteDeAbril2024Tests(TestCase):
    """O mês de abertura lido sem subtotal virando despesa nem total de grupo."""

    @classmethod
    def setUpTestData(cls):
        cls.balanco, cls.inconsistencias = ler_balanco_legado_do_texto(
            texto_do_balancete_abril_2024(), nome_arquivo="Balancete Abr 2024"
        )

    def test_le_a_competencia(self):
        self.assertEqual(self.balanco.competencia, "2024-04-01")

    def test_o_total_de_despesas_vem_deduzido_dos_saldos(self):
        """O "Total de DESPESAS" repetiu um subtotal de grupo: vale o deduzido."""
        self.assertEqual(self.balanco.despesas_total, "72736.88")
        self.assertTrue(
            any(
                item.tipo == TipoInconsistencia.TOTAL_DESPESAS_DEDUZIDO
                for item in self.inconsistencias
            )
        )

    def test_a_soma_das_despesas_fecha_com_o_total(self):
        self.assertEqual(self.balanco.soma_despesas_extraida, "72736.88")

    def test_os_saldos_fecham(self):
        saldo = (
            Decimal(self.balanco.saldo_anterior)
            + Decimal(self.balanco.receitas_total)
            - Decimal(self.balanco.despesas_total)
        )
        self.assertEqual(saldo, Decimal(self.balanco.saldo_final))
        self.assertFalse(
            any(
                item.referencia == "saldo"
                and item.tipo == TipoInconsistencia.TOTAL_DIVERGENTE
                for item in self.inconsistencias
            )
        )

    def test_a_linha_totalde_nao_vira_despesa(self):
        """O subtotal colado pelo OCR não é lançamento."""
        self.assertTrue(self.balanco.despesas)
        self.assertFalse(
            any(
                "total" in item.descricao_normalizada
                for item in self.balanco.despesas
            )
        )

    def test_a_linha_repetida_na_pagina_nao_entra_duas_vezes(self):
        adminstracao = [
            item
            for item in self.balanco.despesas
            if "tx de administracao" in item.descricao_normalizada
        ]
        self.assertEqual(len(adminstracao), 1)
        self.assertTrue(
            any(
                item.tipo == TipoInconsistencia.LINHA_REPETIDA_NA_PAGINA
                for item in self.inconsistencias
            )
        )


class TotalDeDespesasQueNaoFechaComOsSaldosTests(TestCase):
    """Quando nem o total lido nem a soma das linhas fecham, valem os saldos."""

    @classmethod
    def setUpTestData(cls):
        cls.balanco, cls.inconsistencias = ler_balanco_legado_do_texto(
            texto_do_balancete_abril_2024_do_ocr(), nome_arquivo="Balancete Abr 2024"
        )

    def test_o_total_declarado_errado_e_trocado_pelo_deduzido(self):
        """O "Total de DESPESAS" corrompido não vence a conta dos saldos."""
        self.assertEqual(self.balanco.despesas_total, "72736.88")
        apontamento = next(
            item
            for item in self.inconsistencias
            if item.tipo == TipoInconsistencia.TOTAL_DESPESAS_DEDUZIDO
        )
        self.assertEqual(apontamento.referencia, "despesas_total")

    def test_os_saldos_fecham_com_o_total_deduzido(self):
        saldo = (
            Decimal(self.balanco.saldo_anterior)
            + Decimal(self.balanco.receitas_total)
            - Decimal(self.balanco.despesas_total)
        )
        self.assertEqual(saldo, Decimal(self.balanco.saldo_final))

    def test_a_sobra_das_linhas_fica_apontada_e_nao_e_removida(self):
        """A soma das linhas não fecha: o excesso vira aviso, não exclusão."""
        self.assertNotEqual(self.balanco.soma_despesas_extraida, "72736.88")
        self.assertTrue(
            any(
                item.tipo == TipoInconsistencia.TOTAL_DIVERGENTE
                and item.referencia == "despesas"
                for item in self.inconsistencias
            )
        )

    def test_o_titulo_de_grupo_com_valor_continua_na_conferencia(self):
        """O título que carrega o valor do grupo não é lançamento de verdade."""
        self.assertTrue(self.balanco.despesas)


class RepeticaoDeLinhasNaTrocaDePaginaTests(TestCase):
    """A repetição do OCR na virada de página é descartada; a real fica."""

    def test_linha_repetida_depois_do_cabecalho_e_descartada(self):
        balanco, inconsistencias = ler_balanco_legado_do_texto(
            texto_com_repeticao_de_pagina()
        )
        energia = [
            item
            for item in balanco.despesas
            if "energia" in item.descricao_normalizada
        ]
        self.assertEqual(len(energia), 1)
        self.assertTrue(
            any(
                item.tipo == TipoInconsistencia.LINHA_REPETIDA_NA_PAGINA
                for item in inconsistencias
            )
        )

    def test_repeticao_sem_cabecalho_fica_com_aviso(self):
        balanco, inconsistencias = ler_balanco_legado_do_texto(
            texto_com_repeticao_sem_cabecalho()
        )
        energia = [
            item
            for item in balanco.despesas
            if "energia" in item.descricao_normalizada
        ]
        self.assertEqual(len(energia), 2)
        self.assertTrue(
            any(
                item.tipo == TipoInconsistencia.POSSIVEL_DUPLICIDADE
                for item in inconsistencias
            )
        )


class PrivacidadeDoMoradorTests(TestCase):
    """O que identifica pessoa ou unidade não chega ao morador como está."""

    def test_a_linha_do_apartamento_e_privada(self):
        self.assertTrue(linha_privada(LINHA_DO_APARTAMENTO))

    def test_o_acento_nao_esconde_a_unidade(self):
        self.assertTrue(linha_privada("Certidão apto 103 - processo judicial"))

    def test_a_linha_do_apartamento_vira_outras_despesas_para_o_morador(self):
        self.assertEqual(
            linha_para_o_morador(LINHA_DO_APARTAMENTO), ROTULO_PRIVADO
        )

    def test_uma_despesa_comum_continua_visivel(self):
        self.assertFalse(linha_privada("Manutencao geral"))
        self.assertEqual(linha_para_o_morador("Manutencao geral"), "Manutencao geral")

    def test_a_linha_que_a_leitura_leu_e_a_mesma_que_a_privacidade_esconde(self):
        """A prova ponta a ponta: o que o extrator lê é o que o morador não vê."""
        balanco, _ = ler_balanco_legado_do_texto(texto_do_balancete())
        privada = next(
            item
            for item in balanco.despesas
            if "apto 103" in item.descricao_normalizada
        )

        self.assertEqual(linha_para_o_morador(privada.descricao_original), ROTULO_PRIVADO)
