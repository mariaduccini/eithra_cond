"""Mão de obra é Pessoal, nunca Obras — e o que o comando faz com os meses já confirmados.

Estes testes fixam a regra ("locação de mão de obra" não é obra) e o comando de
reclassificação: sem ``--aplicar`` nada muda; com ``--aplicar`` a categoria da
máquina muda, a decisão manual permanece e os totais oficiais ficam intactos.

Fixam também a classificação pela descrição antes do grupo, a regra aprendida
com a correção, o sistema de manutenção pelo fornecedor e a tela das despesas a
classificar: a sugestão da IA não grava nada sozinha.
"""
import datetime
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.balancos import classificacao, correcoes, impostos
from apps.balancos.categorias import (
    CategoriaEithra,
    SistemaManutencao,
    categoria_para,
    categorizar,
    eh_movimentacao_interna,
    sistema_para,
)
from apps.balancos.constants import StatusImportacao
from apps.balancos.management.commands.reclassificar_balancos import (
    reclassificar_leitura,
)
from apps.balancos.management.commands.sugerir_balancos import (
    linhas_para_ia,
    rascunho_aceito,
    sugestoes_da_resposta,
)
from apps.balancos.models import ImportacaoBalanco, RegraClassificacao
from apps.balancos.natureza_despesa import NaturezaDespesa, natureza_e_motivo
from apps.balancos.tests.apoio import criar_vinculo
from apps.balancos.tests.test_models import criar_balanco, criar_pessoa
from apps.cadastros.models import Fornecedor
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio
from apps.governanca.models import ContratoFornecedor

AGOSTO = datetime.date(2026, 8, 1)


class MaoDeObraTests(TestCase):
    """A regra de categorização em si."""

    def test_locacao_de_mao_de_obra_e_pessoal(self):
        self.assertEqual(categorizar("Locação de Mão de Obra"), CategoriaEithra.PESSOAL)

    def test_obra_da_fachada_continua_obras(self):
        self.assertEqual(
            categorizar("Obra da fachada"), CategoriaEithra.OBRAS_MELHORIAS
        )

    def test_terceirizacao_e_pessoal(self):
        self.assertEqual(
            categorizar("Terceirização de serviços"), CategoriaEithra.PESSOAL
        )


def _despesa(
    descricao, valor, categoria, *, categoria_original=None, correcao=None, interna=False
):
    """Um lançamento lido, no formato que vive dentro da leitura do balanço."""
    item = {
        "id": "".join(descricao.split())[:12].lower(),
        "descricao_original": descricao,
        "descricao_normalizada": descricao.lower(),
        "valor": valor,
        "data": None,
        "fornecedor_candidato": None,
        "documento": None,
        "parcela": None,
        "categoria_original": categoria_original,
        "categoria_eithra": categoria,
        "natureza": NaturezaDespesa.NAO_DETERMINADA,
        "interna": interna,
        "confianca": "media",
    }
    if correcao:
        item["correcao"] = correcao
    return item


def _validado(*despesas):
    """Um ``dados_validados`` mínimo, válido pelo contrato, com as despesas dadas."""
    leitura = {
        "schema_versao": 1,
        "competencia": AGOSTO.isoformat(),
        "receitas_total": "1000.00",
        "despesas_total": "600.00",
        "soma_despesas_extraida": "600.00",
        "saldos": [],
        "categorias": [],
        "grupos": [],
        "receitas": [],
        "despesas": list(despesas),
        "provenance": {},
        "resumo": {},
    }
    return {
        "schema_versao": 1,
        "origem_schema_versao": 1,
        "competencia": AGOSTO.isoformat(),
        "receitas_total": "1000.00",
        "despesas_total": "600.00",
        "total_declarado_despesas": "600.00",
        "total_detalhado_identificado": "600.00",
        "valor_nao_associado": "0.00",
        "percentual_detalhamento": "100.00",
        "confirmado_com_ressalvas": False,
        "confirmado_em": None,
        "leitura": leitura,
    }


class ReclassificarLeituraTests(TestCase):
    """A releitura de uma leitura, sem banco."""

    def test_rele_categoria_e_natureza_do_que_a_maquina_classificou(self):
        leitura = _validado(
            _despesa(
                "Locação de Mão de Obra", "300.00", CategoriaEithra.OBRAS_MELHORIAS
            ),
            _despesa(
                "Serviço avulso",
                "300.00",
                CategoriaEithra.OBRAS_MELHORIAS,
                correcao={"categoria_eithra": CategoriaEithra.MANUTENCAO},
            ),
        )["leitura"]

        mudancas = reclassificar_leitura(leitura)
        de_categoria = [m for m in mudancas if m["campo"] == "categoria"]

        self.assertEqual(len(de_categoria), 1)
        self.assertEqual(de_categoria[0]["para"], CategoriaEithra.PESSOAL)
        self.assertEqual(
            leitura["despesas"][0]["categoria_eithra"], CategoriaEithra.PESSOAL
        )
        # A corrigida à mão não muda e nem aparece na lista de mudanças.
        self.assertEqual(
            leitura["despesas"][1]["categoria_eithra"], CategoriaEithra.OBRAS_MELHORIAS
        )
        self.assertNotIn(
            "Serviço avulso", [m["descricao"] for m in mudancas]
        )


class ComandoReclassificarTests(TestCase):
    """O comando sobre o balanço já confirmado."""

    def setUp(self):
        self.gestao = criar_pessoa()
        self.condominio = Condominio.objects.create(nome="Condomínio A")

    def _balanco(self, *despesas):
        return criar_balanco(
            self.condominio,
            self.gestao,
            competencia=AGOSTO,
            dados_validados=_validado(*despesas),
        )

    def test_sem_aplicar_nao_grava(self):
        balanco = self._balanco(
            _despesa(
                "Locação de Mão de Obra", "300.00", CategoriaEithra.OBRAS_MELHORIAS
            )
        )

        saida = StringIO()
        call_command("reclassificar_balancos", "--confirmados", stdout=saida)

        balanco.refresh_from_db()
        despesas = balanco.dados_validados["leitura"]["despesas"]
        self.assertEqual(
            despesas[0]["categoria_eithra"], CategoriaEithra.OBRAS_MELHORIAS
        )
        self.assertIn("Pessoal", saida.getvalue())
        self.assertIn("nada foi", saida.getvalue())

    def test_aplicar_reclassifica_preserva_manual_e_totais(self):
        balanco = self._balanco(
            _despesa(
                "Locação de Mão de Obra", "300.00", CategoriaEithra.OBRAS_MELHORIAS
            ),
            _despesa(
                "Serviço avulso",
                "300.00",
                CategoriaEithra.OBRAS_MELHORIAS,
                correcao={"categoria_eithra": CategoriaEithra.MANUTENCAO},
            ),
        )

        call_command("reclassificar_balancos", "--aplicar", "--confirmados")

        balanco.refresh_from_db()
        dados = balanco.dados_validados
        despesas = dados["leitura"]["despesas"]

        # A que a máquina errou passa a Pessoal.
        self.assertEqual(despesas[0]["categoria_eithra"], CategoriaEithra.PESSOAL)
        # A corrigida à mão continua como a gestão decidiu.
        self.assertEqual(
            despesas[1]["categoria_eithra"], CategoriaEithra.OBRAS_MELHORIAS
        )
        self.assertEqual(
            despesas[1]["correcao"]["categoria_eithra"], CategoriaEithra.MANUTENCAO
        )
        # Totais oficiais intactos.
        self.assertEqual(dados["receitas_total"], "1000.00")
        self.assertEqual(dados["despesas_total"], "600.00")
        # Rastreável no histórico do balanço.
        revisoes = dados["leitura"]["revisoes"]
        self.assertEqual(revisoes[-1]["tipo"], "reclassificacao")
        self.assertIn("Reclassificação automática", revisoes[-1]["justificativa"])


class ClassificacaoPelaDescricaoTests(TestCase):
    """A descrição manda; o grupo é a última pista — o conserto do "telefone"."""

    def test_telefone_no_grupo_de_agua_vira_tecnologia(self):
        self.assertEqual(
            categorizar("Telefone", categoria_original="Água, luz e telefone"),
            CategoriaEithra.TECNOLOGIA,
        )

    def test_descricao_sem_palavra_usa_o_grupo(self):
        self.assertEqual(
            categorizar("Rateio do mês", categoria_original="Energia"),
            CategoriaEithra.ENERGIA,
        )


class FornecedorComContratoTests(TestCase):
    """O fornecedor com contrato ativo decide a categoria antes das palavras."""

    def setUp(self):
        self.condominio = Condominio.objects.create(nome="Condomínio A")

    def test_categoria_vem_do_contrato_do_fornecedor(self):
        fornecedor = Fornecedor.objects.create(
            condominio=self.condominio, nome_razao_social="Atlas Elevadores Ltda"
        )
        ContratoFornecedor.objects.create(
            condominio=self.condominio,
            fornecedor=fornecedor,
            objeto="Manutenção preventiva de elevadores",
            data_inicio=datetime.date(2026, 1, 1),
            ativo=True,
        )

        categoria = categoria_para(
            self.condominio,
            descricao="Serviço mensal",
            fornecedor="Atlas Elevadores",
        )

        self.assertEqual(categoria, CategoriaEithra.ELEVADORES)


class SistemaDeManutencaoTests(TestCase):
    """O sistema separa a manutenção por equipamento, sem mexer no valor."""

    def test_bsa_e_bombas_e_agua(self):
        self.assertEqual(
            sistema_para("Manutenção preventiva", fornecedor="BSA"),
            SistemaManutencao.BOMBAS_E_AGUA,
        )

    def test_ps_eletro_e_gerador(self):
        self.assertEqual(
            sistema_para("Serviço mensal", fornecedor="PS Eletro"),
            SistemaManutencao.GERADOR,
        )


class RegraAprendidaTests(TestCase):
    """A correção vira regra e o mês seguinte já nasce classificado."""

    def setUp(self):
        self.gestao = criar_pessoa()
        self.condominio = Condominio.objects.create(nome="Condomínio A")

    def test_correcao_cria_regra_e_proximo_mes_usa(self):
        balanco = criar_balanco(
            self.condominio,
            self.gestao,
            competencia=AGOSTO,
            dados_validados=_validado(
                _despesa(
                    "Serviço recorrente 08/2026",
                    "300.00",
                    CategoriaEithra.NAO_CLASSIFICADO,
                )
            ),
        )
        leitura = balanco.dados_validados["leitura"]
        correcoes.aplicar_correcao(
            leitura,
            lancamento_id=leitura["despesas"][0]["id"],
            campos={"categoria_eithra": CategoriaEithra.MANUTENCAO},
            justificativa="É manutenção do mês.",
            usuario=self.gestao,
            condominio=self.condominio,
        )

        regra = RegraClassificacao.objects.get(condominio=self.condominio)
        self.assertEqual(regra.categoria, CategoriaEithra.MANUTENCAO)

        # O mês seguinte, com a mesma despesa, nasce pela regra.
        proximo = _validado(
            _despesa(
                "Serviço recorrente 09/2026",
                "310.00",
                CategoriaEithra.NAO_CLASSIFICADO,
            )
        )["leitura"]
        reclassificar_leitura(proximo, condominio=self.condominio)

        self.assertEqual(
            proximo["despesas"][0]["categoria_eithra"], CategoriaEithra.MANUTENCAO
        )


class TelaClassificarTests(TestCase):
    """A tela das despesas a classificar: sugestão não grava; confirmar, sim."""

    def setUp(self):
        self.gestao = criar_pessoa(email="sindica@exemplo.com.br", nome="Síndica")
        self.condominio = Condominio.objects.create(nome="Condomínio A")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.balanco = criar_balanco(
            self.condominio,
            self.gestao,
            competencia=AGOSTO,
            dados_validados=_validado(
                _despesa(
                    "Despesa sem pista", "200.00", CategoriaEithra.NAO_CLASSIFICADO
                )
            ),
        )
        self.client.force_login(self.gestao)

    def _leitura(self):
        return self.balanco.dados_validados["leitura"]

    def test_sugestao_da_ia_nao_grava_sem_confirmacao(self):
        with mock.patch(
            "apps.core.llm.pedir_json",
            return_value={"categoria": CategoriaEithra.MANUTENCAO},
        ):
            linhas = classificacao.linhas_a_classificar(
                self._leitura(), condominio=self.condominio
            )

        self.assertEqual(linhas[0]["sugestao"], CategoriaEithra.MANUTENCAO)
        self.assertEqual(linhas[0]["sugestao_origem"], classificacao.ORIGEM_IA)
        # A sugestão não gravou nada: nem regra, nem categoria no lançamento.
        self.assertFalse(RegraClassificacao.objects.exists())
        self.balanco.refresh_from_db()
        self.assertEqual(
            self._leitura()["despesas"][0]["categoria_eithra"],
            CategoriaEithra.NAO_CLASSIFICADO,
        )

    def test_confirmar_classifica_cria_regra_e_preserva_totais(self):
        resposta = self.client.post(
            reverse("balancos:classificar_confirmar", args=[self.balanco.pk]),
            {
                "lancamento_id": self._leitura()["despesas"][0]["id"],
                "categoria": CategoriaEithra.MANUTENCAO,
            },
        )

        self.assertEqual(resposta.status_code, 302)
        self.balanco.refresh_from_db()
        dados = self.balanco.dados_validados
        efetivas = correcoes.despesas_efetivas(dados["leitura"])
        self.assertEqual(efetivas[0]["categoria_eithra"], CategoriaEithra.MANUTENCAO)
        # O que foi lido não é reescrito: a decisão vive na correção.
        self.assertEqual(
            efetivas[0]["lido"]["categoria_eithra"], CategoriaEithra.NAO_CLASSIFICADO
        )
        self.assertTrue(
            RegraClassificacao.objects.filter(
                condominio=self.condominio, categoria=CategoriaEithra.MANUTENCAO
            ).exists()
        )
        # Totais oficiais intactos.
        self.assertEqual(dados["receitas_total"], "1000.00")
        self.assertEqual(dados["despesas_total"], "600.00")


class AjusteDeLancamentoTests(TestCase):
    """O modal de ajuste: um toque na categoria certa, o resto pronto.

    Verifica a forma do modal (sem grupo digitável), a sugestão pela palavra,
    o chip de motivo que dispensa texto, a recusa de mudar valor sem texto e a
    aplicação aos parecidos — só nos meses ainda não confirmados.
    """

    def setUp(self):
        self.gestao = criar_pessoa(email="sindica@exemplo.com.br", nome="Síndica")
        self.condominio = Condominio.objects.create(nome="Condomínio A")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _mes(self, *despesas, competencia=AGOSTO):
        """Um mês confirmado, com o detalhamento já agregado como a tela espera."""
        validado = _validado(*despesas)
        correcoes.recalcular_agregados(validado["leitura"])
        return criar_balanco(
            self.condominio,
            self.gestao,
            competencia=competencia,
            dados_validados=validado,
        )

    def _telefone(self, valor="140.00", competencia=AGOSTO):
        """O caso real: o telefone lido como Água, que a sugestão corrige."""
        return self._mes(
            _despesa(
                "DEB. C/C Telefone - Tim SA Telefone/Internet",
                valor,
                CategoriaEithra.AGUA,
            ),
            competencia=competencia,
        )

    def _abrir(self, balanco):
        return self.client.get(reverse("balancos:balanco", args=[balanco.pk]))

    def test_modal_nao_tem_campo_de_grupo(self):
        resposta = self._abrir(self._telefone())

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "No balancete:")
        self.assertNotContains(resposta, 'name="grupo"')

    def test_sugestao_de_telefone_e_tecnologia(self):
        resposta = self._abrir(self._telefone())

        self.assertContains(resposta, 'data-sugestao="tecnologia"')
        # "internet" aparece antes de "telefone" na regra de Tecnologia.
        self.assertContains(resposta, 'data-sugestao-palavra="internet"')

    def test_chip_classificacao_errada_sem_texto_salva(self):
        balanco = self._telefone()
        lancamento_id = balanco.dados_validados["leitura"]["despesas"][0]["id"]

        resposta = self.client.post(
            reverse("balancos:corrigir_lancamento", args=[balanco.pk]),
            {
                "lancamento_id": lancamento_id,
                "descricao": "DEB. C/C Telefone - Tim SA Telefone/Internet",
                "valor": "140,00",
                "valor_lido": "140.00",
                "categoria": CategoriaEithra.TECNOLOGIA,
                "natureza": "recorrente_fixa",
                "motivo": "classificacao_errada",
                "justificativa": "",
            },
            follow=True,
        )

        self.assertContains(resposta, "Correção registrada.")
        balanco.refresh_from_db()
        efetivas = correcoes.despesas_efetivas(balanco.dados_validados["leitura"])
        self.assertEqual(efetivas[0]["categoria_eithra"], CategoriaEithra.TECNOLOGIA)

    def test_mudanca_de_valor_sem_texto_e_recusada(self):
        balanco = self._telefone()
        lancamento_id = balanco.dados_validados["leitura"]["despesas"][0]["id"]

        resposta = self.client.post(
            reverse("balancos:corrigir_lancamento", args=[balanco.pk]),
            {
                "lancamento_id": lancamento_id,
                "descricao": "DEB. C/C Telefone - Tim SA Telefone/Internet",
                "valor": "999,00",
                "valor_lido": "140.00",
                "categoria": CategoriaEithra.TECNOLOGIA,
                "natureza": "recorrente_fixa",
                "motivo": "valor_errado",
                "justificativa": "",
            },
            follow=True,
        )

        self.assertContains(resposta, "Explique a mudança de valor no texto do ajuste.")
        balanco.refresh_from_db()
        efetivas = correcoes.despesas_efetivas(balanco.dados_validados["leitura"])
        self.assertEqual(efetivas[0]["valor"], "140.00")

    def test_aplicar_aos_parecidos_muda_so_nao_confirmados(self):
        balanco = self._telefone()
        julho = self._telefone(competencia=datetime.date(2026, 7, 1))
        importacao = ImportacaoBalanco.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            nome_original="setembro.pdf",
            mime_type="application/pdf",
            tamanho_bytes=64,
            sha256="a" * 64,
            status=StatusImportacao.PRONTO,
            resultado_extraido={
                "competencia": datetime.date(2026, 9, 1).isoformat(),
                "despesas": [
                    _despesa(
                        "DEB. C/C Telefone - Tim SA Telefone/Internet",
                        "150.00",
                        CategoriaEithra.AGUA,
                    )
                ],
            },
        )
        lancamento_id = balanco.dados_validados["leitura"]["despesas"][0]["id"]

        resposta = self.client.post(
            reverse("balancos:corrigir_lancamento", args=[balanco.pk]),
            {
                "lancamento_id": lancamento_id,
                "descricao": "DEB. C/C Telefone - Tim SA Telefone/Internet",
                "valor": "140,00",
                "valor_lido": "140.00",
                "categoria": CategoriaEithra.TECNOLOGIA,
                "natureza": "recorrente_fixa",
                "motivo": "classificacao_errada",
                "justificativa": "",
                "aplicar_parecidos": "on",
            },
            follow=True,
        )

        self.assertContains(resposta, "Correção registrada.")
        # O parecido do mês não confirmado recebe a categoria.
        importacao.refresh_from_db()
        self.assertEqual(
            importacao.resultado_extraido["despesas"][0]["categoria_eithra"],
            CategoriaEithra.TECNOLOGIA,
        )
        # O mês já confirmado não se toca por aqui.
        julho.refresh_from_db()
        efetivas_julho = correcoes.despesas_efetivas(
            julho.dados_validados["leitura"]
        )
        self.assertEqual(efetivas_julho[0]["categoria_eithra"], CategoriaEithra.AGUA)
        # Nenhum valor nem total muda.
        balanco.refresh_from_db()
        self.assertEqual(balanco.dados_validados["despesas_total"], "600.00")
        self.assertEqual(
            importacao.resultado_extraido["despesas"][0]["valor"], "150.00"
        )

    def test_extraordinarias_nao_aparece_nas_opcoes(self):
        resposta = self._abrir(self._telefone())

        self.assertNotContains(resposta, 'data-categoria="extraordinarias"')


class CategoriasReaisTests(TestCase):
    """Os casos reais que a regra de categorização precisava alcançar."""

    def test_avcb_e_obra_do_sistema_de_incendio(self):
        descricao = "AVCB Implantação/adequação sistema de incêndio 1 de 10"

        self.assertEqual(categorizar(descricao), CategoriaEithra.OBRAS_MELHORIAS)
        self.assertEqual(sistema_para(descricao), SistemaManutencao.INCENDIO)

    def test_taxa_de_incendio_e_tributo(self):
        self.assertEqual(
            categorizar("Taxa de incêndio"), CategoriaEithra.TRIBUTOS_TAXAS
        )

    def test_retencao_da_nfs_e_tributo(self):
        self.assertEqual(
            categorizar("RETENÇÃO DE CONTRIBUIÇÕES retenções da NFS-e"),
            CategoriaEithra.TRIBUTOS_TAXAS,
        )

    def test_retencao_de_inss_de_nota_nao_e_pessoal(self):
        self.assertEqual(
            categorizar("Retenção INSS - GS Facilities"),
            CategoriaEithra.TRIBUTOS_TAXAS,
        )

    def test_inss_com_folha_de_pagamento_continua_pessoal(self):
        self.assertEqual(
            categorizar("INSS sobre folha de pagamento"), CategoriaEithra.PESSOAL
        )

    def test_seguro_obrigatorio_e_seguros(self):
        self.assertEqual(
            categorizar("SEGURO OBRIGATÓRIO 5 de 6"), CategoriaEithra.SEGUROS
        )

    def test_polias_sao_manutencao_e_jardim_tem_sistema(self):
        self.assertEqual(
            categorizar("Parcelamentos polias em 12 vezes 9 de 11"),
            CategoriaEithra.MANUTENCAO,
        )
        self.assertEqual(
            sistema_para("Jardinagem mensal"), SistemaManutencao.LIMPEZA_E_JARDIM
        )


class NaturezaReaisTests(TestCase):
    """A parcela vence o termo de Extra, e "mão de obra" não é obra."""

    def test_avcb_com_parcela_e_recorrente_fixa(self):
        natureza, motivo = natureza_e_motivo(
            "AVCB Implantação/adequação sistema de incêndio 1 de 10",
            categoria_eithra=CategoriaEithra.OBRAS_MELHORIAS,
        )

        self.assertEqual(natureza, NaturezaDespesa.RECORRENTE_FIXA)
        self.assertEqual(motivo, "parcela 1 de 10")

    def test_terceirizacao_com_parcela_nao_e_extra(self):
        natureza, motivo = natureza_e_motivo(
            "TERCEIRIZAÇÃO Parcela 01 de 02", categoria_eithra=CategoriaEithra.PESSOAL
        )

        self.assertEqual(natureza, NaturezaDespesa.RECORRENTE_FIXA)
        self.assertEqual(motivo, "parcela 1 de 2")

    def test_terceirizacao_de_mao_de_obra_nao_e_extra(self):
        natureza, _ = natureza_e_motivo(
            "DEB. C/C Terceirização de Mão de Obra - GS Facilities S/A",
            categoria_eithra=CategoriaEithra.PESSOAL,
        )

        self.assertNotEqual(natureza, NaturezaDespesa.EXTRAORDINARIA)

    def test_seguro_obrigatorio_com_parcela_e_recorrente_fixa(self):
        natureza, motivo = natureza_e_motivo(
            "SEGURO OBRIGATÓRIO 5 de 6", categoria_eithra=CategoriaEithra.SEGUROS
        )

        self.assertEqual(natureza, NaturezaDespesa.RECORRENTE_FIXA)
        self.assertEqual(motivo, "parcela 5 de 6")

    def test_polias_em_parcela_sao_recorrentes_fixas(self):
        descricao = "Parcelamentos polias em 12 vezes 9 de 11"
        natureza, motivo = natureza_e_motivo(
            descricao, categoria_eithra=CategoriaEithra.MANUTENCAO
        )

        self.assertEqual(natureza, NaturezaDespesa.RECORRENTE_FIXA)
        self.assertEqual(motivo, "parcela 9 de 11")

    def test_engrenagem_continua_extra(self):
        natureza, _ = natureza_e_motivo(
            "Engrenagem interna motor", categoria_eithra=CategoriaEithra.MANUTENCAO
        )

        self.assertEqual(natureza, NaturezaDespesa.EXTRAORDINARIA)

    def test_servicos_contratados_sao_recorrentes_fixas(self):
        # Pessoal e administração contratados: compromisso mensal, nunca
        # extraordinária.
        for descricao in (
            "Terceirização de Mão de Obra",
            "Taxa de Controladoria",
            "Serviço de Administração",
            "Prestação de Serviço - Condo Group",
            "Gestão Operacional",
        ):
            with self.subTest(descricao=descricao):
                natureza, _ = natureza_e_motivo(
                    descricao, categoria_eithra=CategoriaEithra.PESSOAL
                )
                self.assertEqual(natureza, NaturezaDespesa.RECORRENTE_FIXA)

    def test_tributos_retencao_sao_recorrentes_variaveis(self):
        for descricao in ("Retenção PIS/COFINS", "INSS", "Imposto retido"):
            with self.subTest(descricao=descricao):
                natureza, _ = natureza_e_motivo(
                    descricao, categoria_eithra=CategoriaEithra.TRIBUTOS_TAXAS
                )
                self.assertEqual(natureza, NaturezaDespesa.RECORRENTE_VARIAVEL)


class RetencoesTests(TestCase):
    """A retenção de nota é tributo, liga-se à nota e vira pergunta, não despesa."""

    def _nota_da_gs(self):
        nota = _despesa(
            "Terceirização de Mão de Obra - GS Facilities S/A",
            "10000.00",
            CategoriaEithra.PESSOAL,
        )
        nota["fornecedor_candidato"] = "GS Facilities"
        return nota

    def test_retencao_liga_a_nota_citada(self):
        nota = self._nota_da_gs()
        retencao = _despesa(
            "Retenção INSS - GS Facilities", "1100.00", CategoriaEithra.TRIBUTOS_TAXAS
        )
        despesas = [nota, retencao]
        correcoes.identificar_despesas(despesas)

        self.assertEqual(retencao["nota_vinculada"], nota["id"])
        self.assertEqual(
            impostos.retido_da_nota(despesas, nota["id"]),
            [{"grupo": "INSS", "valor": Decimal("1100.00")}],
        )

    def test_nota_de_mao_de_obra_sem_retencao_vira_pergunta(self):
        nota = self._nota_da_gs()
        correcoes.identificar_despesas([nota])

        perguntas = impostos.perguntas_de_retencao(
            [
                {
                    "id": nota["id"],
                    "descricao": nota["descricao_original"],
                    "valor": nota["valor"],
                    "fornecedor": "GS Facilities",
                }
            ]
        )

        self.assertTrue(perguntas)
        self.assertIn("GS Facilities", perguntas[0])


class TransferenciaEntreContasTests(TestCase):
    """A transferência entre contas não é gasto: sai dos agregados."""

    def test_linha_de_transferencia_e_marcada_interna(self):
        self.assertTrue(eh_movimentacao_interna("TRANSFERÊNCIA ENTRE CONTAS"))
        self.assertFalse(eh_movimentacao_interna("Taxa de manutenção"))

    def test_transferencia_sai_dos_agregados_e_total_nao_muda(self):
        validado = _validado(
            _despesa("Taxa de manutenção", "1000.00", CategoriaEithra.MANUTENCAO),
            _despesa(
                "TRANSFERÊNCIA ENTRE CONTAS",
                "500.00",
                CategoriaEithra.NAO_CLASSIFICADO,
                interna=True,
            ),
        )
        validado["despesas_total"] = "1500.00"
        validado["total_declarado_despesas"] = "1500.00"
        leitura = validado["leitura"]

        correcoes.recalcular_agregados(leitura)

        totais = {item["categoria"]: item["total"] for item in leitura["categorias"]}
        self.assertEqual(totais.get(CategoriaEithra.MANUTENCAO), "1000.00")
        # A linha interna não vira categoria nenhuma.
        self.assertNotIn(CategoriaEithra.NAO_CLASSIFICADO, totais)
        # O total oficial do documento continua o que ele declarou.
        self.assertEqual(validado["despesas_total"], "1500.00")

    def test_reclassificar_marca_a_transferencia_como_interna(self):
        """A releitura dos já gravados também marca a movimentação interna."""
        leitura = _validado(
            _despesa("TRANSFERÊNCIA ENTRE CONTAS", "500.00", CategoriaEithra.OUTROS)
        )["leitura"]

        mudancas = reclassificar_leitura(leitura)

        self.assertIn("interna", [m["campo"] for m in mudancas])
        self.assertTrue(leitura["despesas"][0]["interna"])

        correcoes.recalcular_agregados(leitura)
        self.assertEqual(leitura["categorias"], [])


class HistoricoDaNaturezaTests(TestCase):
    """O lançamento visto em 2 dos 3 meses anteriores vira recorrente."""

    def test_apareceu_em_dois_meses_vira_recorrente_com_motivo(self):
        leitura = _validado(
            _despesa("Rateio do mês", "500.00", CategoriaEithra.NAO_CLASSIFICADO)
        )["leitura"]
        chave = correcoes.chave_do_lancamento("Rateio do mês")
        historico = {
            chave: [
                {"competencia": "2026-06-01", "valor": "480.00"},
                {"competencia": "2026-07-01", "valor": "505.00"},
            ]
        }

        mudancas = reclassificar_leitura(leitura, historico=historico)

        de_natureza = [m for m in mudancas if m["campo"] == "natureza"]
        self.assertEqual(len(de_natureza), 1)
        self.assertEqual(de_natureza[0]["para"], NaturezaDespesa.RECORRENTE_FIXA)
        self.assertEqual(
            leitura["despesas"][0]["natureza"], NaturezaDespesa.RECORRENTE_FIXA
        )
        self.assertEqual(
            leitura["despesas"][0]["motivo_natureza"], "todo mês desde jun/2026"
        )

    def test_sem_historico_suficiente_o_texto_decide(self):
        leitura = _validado(
            _despesa("Rateio do mês", "500.00", CategoriaEithra.NAO_CLASSIFICADO)
        )["leitura"]
        chave = correcoes.chave_do_lancamento("Rateio do mês")
        historico = {chave: [{"competencia": "2026-07-01", "valor": "505.00"}]}

        mudancas = reclassificar_leitura(leitura, historico=historico)

        self.assertEqual([m for m in mudancas if m["campo"] == "natureza"], [])
        self.assertEqual(
            leitura["despesas"][0]["natureza"], NaturezaDespesa.NAO_DETERMINADA
        )


class RascunhoDoResumoTests(TestCase):
    """O resumo da IA local é recusado inteiro se inventar um número."""

    def test_resumo_com_numero_dos_totais_e_aceito(self):
        totais = [{"categoria": CategoriaEithra.MANUTENCAO, "valor": "1200.00"}]

        self.assertTrue(
            rascunho_aceito("O mês gastou R$ 1.200,00 com manutenção.", totais)
        )

    def test_resumo_com_numero_inventado_e_recusado(self):
        totais = [{"categoria": CategoriaEithra.MANUTENCAO, "valor": "1200.00"}]

        self.assertFalse(
            rascunho_aceito(
                "O mês gastou R$ 1.200,00 com manutenção e R$ 999,00 com água.",
                totais,
            )
        )

    def test_sugestao_inventada_e_descartada(self):
        sugestoes = sugestoes_da_resposta(
            {"sugestoes": [{"id": "abc", "categoria": "nao_existe"}]}, ["abc"]
        )

        self.assertEqual(sugestoes, {})


class LinhasParaIaTests(TestCase):
    """Pessoa e unidade nunca saem para a IA local."""

    def test_pessoal_e_unidade_ficam_de_fora(self):
        leitura = _validado(
            _despesa("Salário de Maria Silva", "2000.00", CategoriaEithra.PESSOAL),
            _despesa(
                "Reparo no apartamento 101",
                "300.00",
                CategoriaEithra.NAO_CLASSIFICADO,
            ),
            _despesa("Serviço sem pista", "300.00", CategoriaEithra.NAO_CLASSIFICADO),
        )["leitura"]

        descricoes = [linha["descricao"] for linha in linhas_para_ia(leitura)]

        self.assertIn("Serviço sem pista", descricoes)
        self.assertNotIn("Salário de Maria Silva", descricoes)
        self.assertNotIn("Reparo no apartamento 101", descricoes)


@override_settings(EITHRA_INSPETOR_MODEL="gemma3:4b")
class SugerirBalancosTests(TestCase):
    """O comando da madrugada sugere e escreve o rascunho, sem decidir nada."""

    def setUp(self):
        self.gestao = criar_pessoa()
        self.condominio = Condominio.objects.create(nome="Condomínio A")

    def _balanco(self, despesa):
        balanco = criar_balanco(
            self.condominio,
            self.gestao,
            competencia=AGOSTO,
            dados_validados=_validado(despesa),
        )
        return balanco, balanco.dados_validados["leitura"]

    def test_categoria_valida_vira_sugestao_e_nao_grava_decisao(self):
        despesa = _despesa(
            "Serviço sem pista", "300.00", CategoriaEithra.NAO_CLASSIFICADO
        )
        balanco, _ = self._balanco(despesa)

        with mock.patch(
            "apps.core.llm.pedir_json_para",
            return_value={
                "sugestoes": [
                    {
                        "id": despesa["id"],
                        "categoria": CategoriaEithra.MANUTENCAO,
                        "motivo": "parece manutenção",
                    }
                ]
            },
        ):
            call_command("sugerir_balancos", "--condominio", str(self.condominio.pk))

        balanco.refresh_from_db()
        leitura = balanco.dados_validados["leitura"]
        self.assertEqual(
            leitura["sugestoes_ia"][despesa["id"]]["categoria"],
            CategoriaEithra.MANUTENCAO,
        )
        # Nenhuma decisão foi tomada: a categoria do lançamento segue em aberto.
        efetivas = correcoes.despesas_efetivas(leitura)
        self.assertEqual(efetivas[0]["categoria_eithra"], CategoriaEithra.NAO_CLASSIFICADO)
        self.assertFalse(RegraClassificacao.objects.exists())

    def test_categoria_inventada_e_descartada(self):
        despesa = _despesa(
            "Serviço sem pista", "300.00", CategoriaEithra.NAO_CLASSIFICADO
        )
        balanco, _ = self._balanco(despesa)

        with mock.patch(
            "apps.core.llm.pedir_json_para",
            return_value={
                "sugestoes": [{"id": despesa["id"], "categoria": "nao_existe"}]
            },
        ):
            call_command("sugerir_balancos", "--condominio", str(self.condominio.pk))

        balanco.refresh_from_db()
        leitura = balanco.dados_validados["leitura"]
        self.assertNotIn("sugestoes_ia", leitura)

    def test_resumo_com_numero_dos_totais_e_gravado(self):
        despesa = _despesa(
            "Serviço sem pista", "1200.00", CategoriaEithra.NAO_CLASSIFICADO
        )
        validado = _validado(despesa)
        validado["leitura"]["categorias"] = [
            {"categoria": CategoriaEithra.MANUTENCAO, "total": "1200.00"}
        ]
        balanco = criar_balanco(
            self.condominio,
            self.gestao,
            competencia=AGOSTO,
            dados_validados=validado,
        )

        with mock.patch(
            "apps.core.llm.pedir_json_para",
            side_effect=[
                {"sugestoes": []},
                {"resumo": "O mês gastou R$ 1.200,00 com manutenção."},
            ],
        ):
            call_command("sugerir_balancos", "--condominio", str(self.condominio.pk))

        balanco.refresh_from_db()
        self.assertEqual(
            balanco.dados_validados["leitura"]["resumo_ia"],
            "O mês gastou R$ 1.200,00 com manutenção.",
        )

    def test_resumo_com_numero_inventado_nao_e_gravado(self):
        despesa = _despesa(
            "Serviço sem pista", "1200.00", CategoriaEithra.NAO_CLASSIFICADO
        )
        validado = _validado(despesa)
        validado["leitura"]["categorias"] = [
            {"categoria": CategoriaEithra.MANUTENCAO, "total": "1200.00"}
        ]
        balanco = criar_balanco(
            self.condominio,
            self.gestao,
            competencia=AGOSTO,
            dados_validados=validado,
        )

        with mock.patch(
            "apps.core.llm.pedir_json_para",
            side_effect=[
                {"sugestoes": []},
                {"resumo": "O mês gastou R$ 9.999,00 com tudo."},
            ],
        ):
            call_command("sugerir_balancos", "--condominio", str(self.condominio.pk))

        balanco.refresh_from_db()
        self.assertNotIn("resumo_ia", balanco.dados_validados["leitura"])

    @override_settings(EITHRA_INSPETOR_MODEL="")
    def test_sem_ollama_sai_sem_erro(self):
        _despesa_lida = _despesa(
            "Serviço sem pista", "300.00", CategoriaEithra.NAO_CLASSIFICADO
        )
        self._balanco(_despesa_lida)

        saida = StringIO()
        call_command("sugerir_balancos", stdout=saida)

        self.assertIn("não está configurada", saida.getvalue())
