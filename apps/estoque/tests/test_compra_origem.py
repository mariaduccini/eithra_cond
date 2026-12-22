"""A origem da compra: de onde ela veio e como isso aparece na tela.

O que se fixa aqui: a migração que classifica o que já existia (balancete pela
ponte da linha, nota pelo documento anexado, o resto lançada na tela); a leitura
de nota e o F2 gravando a origem dali para frente; e a tela dizendo de onde cada
compra veio — na lista, nos chips e no detalhe. As canceladas saem da lista
principal e ficam na aba própria.
"""
import importlib
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.apps import apps as registro
from django.test import TestCase
from django.urls import reverse

from apps.balancos.models import BalancoMensal, VinculoDePagamento
from apps.balancos.tests.apoio import StorageDeMentira, pdf_textual
from apps.condominios.constants import Papel
from apps.estoque.constants import (
    OrigemCompra,
    StatusCompra,
    TipoDocumentoCompra,
)
from apps.estoque.models import Compra, DocumentoCompra
from apps.estoque.services import (
    criar_compra_com_documento,
    marcar_origem_do_balancete,
)
from apps.estoque.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)

# A função de preenchimento da migração, chamada direto para classificar o que
# já existia sem ter de voltar o banco de esquema.
MIGRACAO = importlib.import_module(
    "apps.estoque.migrations.0006_compra_origem_e_competencia"
)
SETEMBRO = date(2026, 9, 1)


class BaseDeOrigem(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao-origem@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _compra(self, **campos):
        base = {"condominio": self.condominio, "criado_por": self.gestao}
        base.update(campos)
        return Compra.objects.create(**base)

    def _do_balancete(self):
        """Uma compra ligada a uma linha do balancete, como o F2 a deixa."""
        compra = self._compra(data_compra=SETEMBRO)
        balanco = BalancoMensal.objects.create(
            condominio=self.condominio, competencia=SETEMBRO, criado_por=self.gestao
        )
        VinculoDePagamento.objects.create(
            balanco=balanco,
            linha_id="L1",
            competencia=SETEMBRO,
            descricao="Material p/ elevador",
            valor=Decimal("120.00"),
            compra=compra,
            criado_por=self.gestao,
        )
        return compra, balanco

    def _da_nota(self, nome="nota.pdf"):
        """Uma compra com a nota anexada."""
        compra = self._compra()
        DocumentoCompra.objects.create(
            compra=compra,
            tipo_documento=TipoDocumentoCompra.NOTA_FISCAL,
            nome_original=nome,
            storage_provider="mentira",
            storage_key=f"notas/{nome}",
            mime_type="application/pdf",
            sha256="a" * 64,
            criado_por=self.gestao,
        )
        return compra

    def _fixar_origem(self, compra, origem, competencia=None):
        compra.origem = origem
        compra.competencia_balancete = competencia
        compra.save(update_fields=["origem", "competencia_balancete"])
        return compra


class MigracaoClassificaOrigemTests(BaseDeOrigem):
    """A migração reconhece cada ponte: balancete, nota ou tela."""

    def test_migracao_classifica_balancete_nota_e_tela(self):
        compra_balancete, balanco = self._do_balancete()
        compra_nota = self._da_nota()
        compra_tela = self._compra()

        MIGRACAO.marcar_origens(registro, None)

        compra_balancete.refresh_from_db()
        compra_nota.refresh_from_db()
        compra_tela.refresh_from_db()
        self.assertEqual(compra_balancete.origem, OrigemCompra.BALANCETE)
        self.assertEqual(compra_balancete.competencia_balancete, balanco.competencia)
        self.assertEqual(compra_nota.origem, OrigemCompra.NOTA)
        self.assertIsNone(compra_nota.competencia_balancete)
        self.assertEqual(compra_tela.origem, OrigemCompra.TELA)
        self.assertIsNone(compra_tela.competencia_balancete)


class LeituraEGravacaoDaOrigemTests(TestCase):
    """A leitura de nota e o F2 passam a gravar a origem dali para frente."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao-leitura@exemplo.test", "Gestão")
        patcher = patch(
            "apps.estoque.services._provedor_documentos_compra",
            return_value=StorageDeMentira("documentos-compras"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_leitura_da_nota_grava_origem_nota(self):
        compra, _ = criar_compra_com_documento(
            condominio=self.condominio,
            criado_por=self.gestao,
            arquivo=pdf_textual("Nota de teste", nome="nota.pdf"),
            tipo_documento=TipoDocumentoCompra.NOTA_FISCAL,
        )

        self.assertEqual(compra.origem, OrigemCompra.NOTA)

    def test_o_f2_marca_a_compra_do_balancete(self):
        compra = Compra.objects.create(
            condominio=self.condominio, criado_por=self.gestao
        )

        marcar_origem_do_balancete(compra=compra, competencia=SETEMBRO)

        compra.refresh_from_db()
        self.assertEqual(compra.origem, OrigemCompra.BALANCETE)
        self.assertEqual(compra.competencia_balancete, SETEMBRO)


class OrigemNaListaTests(BaseDeOrigem):
    """A lista diz de onde cada compra veio, e os chips contam os recortes."""

    def test_a_lista_mostra_de_onde_a_compra_veio(self):
        compra, balanco = self._do_balancete()
        self._fixar_origem(compra, OrigemCompra.BALANCETE, balanco.competencia)

        resposta = self.client.get(reverse("compras:listagem"))

        self.assertContains(resposta, "Do balancete de 09/2026")

    def test_os_chips_contam_os_recortes(self):
        compra_balancete, balanco = self._do_balancete()
        self._fixar_origem(compra_balancete, OrigemCompra.BALANCETE, balanco.competencia)
        self._fixar_origem(self._da_nota(), OrigemCompra.NOTA)
        self._compra()
        self._compra(status=StatusCompra.CANCELADA)

        resposta = self.client.get(reverse("compras:listagem"))

        totais = {chip["chave"]: chip["total"] for chip in resposta.context["chips"]}
        self.assertEqual(totais["revisao"], 3)
        self.assertEqual(totais["balancete"], 1)
        self.assertEqual(totais["lancadas"], 2)
        self.assertEqual(resposta.context["aba_canceladas"]["total"], 1)

    def test_as_canceladas_ficam_fora_da_lista_principal(self):
        cancelada = self._compra(status=StatusCompra.CANCELADA)
        visivel = self._compra()

        resposta = self.client.get(reverse("compras:listagem"))
        na_lista = [linha["pk"] for linha in resposta.context["compras"]]
        self.assertNotIn(cancelada.pk, na_lista)
        self.assertIn(visivel.pk, na_lista)

        na_aba = self.client.get(
            reverse("compras:listagem"), {"chip": "canceladas"}
        )
        self.assertEqual(
            [linha["pk"] for linha in na_aba.context["compras"]], [cancelada.pk]
        )


class DetalheDaOrigemTests(BaseDeOrigem):
    """A página da compra diz a origem por extenso."""

    def test_o_detalhe_diz_que_veio_do_balancete(self):
        compra, balanco = self._do_balancete()
        self._fixar_origem(compra, OrigemCompra.BALANCETE, balanco.competencia)

        resposta = self.client.get(reverse("compras:detalhe", args=[compra.pk]))

        self.assertContains(resposta, "Do balancete de 09/2026")

    def test_o_detalhe_diz_que_foi_lida_da_nota(self):
        compra = self._fixar_origem(self._da_nota("cupom.pdf"), OrigemCompra.NOTA)

        resposta = self.client.get(reverse("compras:detalhe", args=[compra.pk]))

        self.assertContains(resposta, "Lida da nota")
        self.assertContains(resposta, "cupom.pdf")


class AcessoDaOrigemTests(BaseDeOrigem):
    """Quem não enxerga o módulo recebe 404, como em todo o estoque."""

    def test_morador_nao_ve_a_lista_de_compras(self):
        morador = criar_pessoa("morador-origem@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        self.assertEqual(
            self.client.get(reverse("compras:listagem")).status_code, 404
        )
