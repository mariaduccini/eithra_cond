"""O padrão de listagem, lote 1: cinco telas com chips e ações.

Documentos, estoque, contratos, equipamentos e comunicação passam a usar o
mesmo esqueleto de listagem das demandas: chips de filtro rápido com o contador
saindo da mesma base que a lista, as duas ações do dia a dia como ícone na
coluna fixa e o resto no "⋮", o que sobra no menu. Aqui se trava o que cada
tela promete por cima do componente ``components/_listagem.html``: o número do
chip bate com as linhas que ele mostra, a paginação aparece com volume e um
filtro já existente da URL continua valendo junto com o chip.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import Equipamento
from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_fornecedor,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from apps.comunicacao.constants import StatusComunicacao
from apps.comunicacao.models import Comunicacao
from apps.condominios.constants import Papel
from apps.estoque.constants import TipoMovimentacaoEstoque
from apps.estoque.models import ItemEstoque
from apps.estoque.services import registrar_movimentacao
from apps.governanca.models import (
    ContratoFornecedor,
    DocumentoOperacional,
    TipoDocumento,
)


class PadraoLote1Tests(TestCase):
    """As cinco telas do lote 1, no mesmo padrão de chips e ações."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.sindica = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.sindica)

    # -- Apoio -----------------------------------------------------------------

    def _chips(self, resposta):
        return {chip["chave"]: chip for chip in resposta.context["chips"]}

    def _tipo_de_documento(self):
        if not hasattr(self, "_tipo_doc"):
            self._tipo_doc = TipoDocumento.objects.create(
                condominio=self.condominio, nome="Laudo"
            )
        return self._tipo_doc

    def _documento(self, titulo, *, validade=None):
        return DocumentoOperacional.objects.create(
            condominio=self.condominio,
            tipo_documento=self._tipo_de_documento(),
            titulo=titulo,
            data_validade=validade,
            criado_por=self.sindica,
        )

    def _contrato(self, objeto, *, fim):
        if not hasattr(self, "_fornecedor"):
            self._fornecedor = criar_fornecedor(self.condominio)
        return ContratoFornecedor.objects.create(
            condominio=self.condominio,
            fornecedor=self._fornecedor,
            objeto=objeto,
            data_inicio=fim - timedelta(days=365),
            data_fim=fim,
            criado_por=self.sindica,
        )

    def _equipamento(self, nome, *, local=None):
        return Equipamento.objects.create(
            condominio=self.condominio, nome=nome, local=local
        )

    def _item(self, nome, *, minimo=0):
        return ItemEstoque.objects.create(
            condominio=self.condominio, nome=nome, estoque_minimo=minimo
        )

    def _comunicacao(self, titulo, *, status=StatusComunicacao.RASCUNHO):
        # "Pronta" exige arquivo e data de geração (restrição do banco).
        pronta = status == StatusComunicacao.PRONTA
        return Comunicacao.objects.create(
            condominio=self.condominio,
            titulo=titulo,
            status=status,
            storage_key="cards/teste.png" if pronta else "",
            gerado_em=timezone.now() if pronta else None,
            criado_por=self.sindica,
        )

    # -- Documentos ------------------------------------------------------------

    def test_documentos_o_chip_de_vencidos_bate_com_as_linhas(self):
        hoje = timezone.localdate()
        self._documento("AVCB vencido", validade=hoje - timedelta(days=5))
        self._documento("Laudo vencido", validade=hoje - timedelta(days=1))
        self._documento("Laudo vigente", validade=hoje + timedelta(days=90))

        listagem = self.client.get(
            reverse("governanca:documentos"),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(listagem.status_code, 200)
        self.assertContains(listagem, "eithra-chips-filtro")
        self.assertEqual(self._chips(listagem)["vencidos"]["total"], 2)

        filtrado = self.client.get(
            reverse("governanca:documentos"),
            {"condominio": str(self.condominio.pk), "chip": "vencidos"},
        )
        self.assertEqual(len(filtrado.context["documentos"]), 2)

    # -- Estoque ---------------------------------------------------------------

    def test_estoque_o_chip_de_zerados_bate_com_as_linhas(self):
        self._item("Filtro de água", minimo=5)
        self._item("Lâmpada", minimo=10)
        com_saldo = self._item("Papel toalha", minimo=2)
        registrar_movimentacao(
            condominio=self.condominio,
            item=com_saldo,
            usuario=self.sindica,
            tipo=TipoMovimentacaoEstoque.AJUSTE_ENTRADA,
            quantidade=10,
            motivo="Contagem inicial",
        )

        listagem = self.client.get(reverse("estoque:itens"))
        self.assertEqual(listagem.status_code, 200)
        self.assertContains(listagem, "eithra-chips-filtro")
        self.assertEqual(self._chips(listagem)["zerados"]["total"], 2)

        filtrado = self.client.get(reverse("estoque:itens"), {"chip": "zerados"})
        self.assertEqual(len(filtrado.context["itens"]), 2)

    def test_estoque_o_filtro_da_url_continua_valendo_com_o_chip(self):
        self._item("Filtro de água", minimo=5)
        self._item("Filtro de óleo", minimo=5)
        self._item("Lâmpada", minimo=5)

        resposta = self.client.get(
            reverse("estoque:itens"), {"busca": "Filtro", "chip": "zerados"}
        )

        self.assertEqual(resposta.status_code, 200)
        nomes = {linha["nome"] for linha in resposta.context["itens"]}
        self.assertEqual(nomes, {"Filtro de água", "Filtro de óleo"})

    # -- Contratos -------------------------------------------------------------

    def test_contratos_o_chip_de_vencidos_bate_com_as_linhas(self):
        hoje = timezone.localdate()
        self._contrato("Portaria", fim=hoje - timedelta(days=10))
        self._contrato("Limpeza", fim=hoje + timedelta(days=365))

        listagem = self.client.get(
            reverse("governanca:contratos"),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(listagem.status_code, 200)
        self.assertContains(listagem, "eithra-chips-filtro")
        self.assertEqual(self._chips(listagem)["vencidos"]["total"], 1)

        filtrado = self.client.get(
            reverse("governanca:contratos"),
            {"condominio": str(self.condominio.pk), "chip": "vencidos"},
        )
        self.assertEqual(len(filtrado.context["contratos"]), 1)

    # -- Equipamentos ----------------------------------------------------------

    def test_equipamentos_o_chip_de_sem_local_bate_com_as_linhas(self):
        self._equipamento("Bomba de recalque", local=criar_local(self.condominio))
        self._equipamento("Portão da garagem")
        self._equipamento("Elevador")

        listagem = self.client.get(reverse("cadastros:equipamentos"))
        self.assertEqual(listagem.status_code, 200)
        self.assertContains(listagem, "eithra-chips-filtro")
        self.assertEqual(self._chips(listagem)["sem_local"]["total"], 2)

        filtrado = self.client.get(
            reverse("cadastros:equipamentos"), {"chip": "sem_local"}
        )
        self.assertEqual(len(filtrado.context["equipamentos"]), 2)

    # -- Comunicação -----------------------------------------------------------

    def test_comunicacao_o_chip_de_rascunhos_bate_com_as_linhas(self):
        self._comunicacao("Falta de água")
        self._comunicacao("Manutenção do elevador")
        self._comunicacao("Piscina liberada", status=StatusComunicacao.PRONTA)

        listagem = self.client.get(reverse("comunicacao:listagem"))
        self.assertEqual(listagem.status_code, 200)
        self.assertContains(listagem, "eithra-chips-filtro")
        self.assertEqual(self._chips(listagem)["rascunhos"]["total"], 2)

        filtrado = self.client.get(
            reverse("comunicacao:listagem"), {"chip": "rascunhos"}
        )
        self.assertEqual(len(filtrado.context["comunicacoes"]), 2)

    def test_comunicacao_com_volume_mostra_a_paginacao(self):
        for numero in range(1, 26):
            self._comunicacao(f"Comunicado {numero:02d}")

        resposta = self.client.get(reverse("comunicacao:listagem"))

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(len(resposta.context["comunicacoes"]), 20)
        self.assertContains(resposta, "Mostrando 1–20 de 25 registros")
