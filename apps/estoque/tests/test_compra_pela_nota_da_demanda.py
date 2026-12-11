"""A compra que a demanda registra começando pela nota.

O atalho "Registrar compra" da demanda abre um modal curto no próprio detalhe: a
entrada é o arquivo. Com nota, o mesmo serviço de importação da tela de compras
guarda o arquivo, roda a leitura local e leva à conferência — a compra já nasce
ligada à demanda. Sem nota, bastam valor e fornecedor. Em nenhum dos caminhos a
tela pergunta Documento, Observação nem Manutenção de origem: a data é hoje, a
observação é o título da demanda e a manutenção ligada vem sozinha. Nenhum dado
real entra aqui.
"""
from datetime import date
from decimal import Decimal
import re
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.balancos.tests.apoio import StorageDeMentira, pdf_textual
from apps.condominios.constants import Papel
from apps.estoque.constants import DestinoDoItem, StatusCompra
from apps.estoque.models import Compra, DocumentoCompra
from apps.estoque.services import (
    adicionar_item_compra,
    configurar_reembolso_compra,
    criar_compra,
)
from apps.estoque.tests.apoio import (
    criar_condominio,
    criar_fornecedor,
    criar_pessoa,
    criar_vinculo,
)
from apps.demandas.services import criar_demanda
from apps.manutencoes.services import criar_manutencao

NOTA = "\n".join(
    [
        "FORNECEDOR: Casa das Bombas Ltda",
        "CNPJ: 11.222.333/0001-81",
        "VALOR TOTAL DA NOTA: R$ 541,00",
    ]
)


class BaseDaCompraPelaNota(TestCase):
    """Uma gestão ligada ao condomínio, uma demanda e o storage de mentira."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)
        self.storage = StorageDeMentira("documentos-compras")
        patcher = patch(
            "apps.estoque.services._provedor_documentos_compra",
            return_value=self.storage,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _demanda(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Comprar lâmpadas para o corredor",
        }
        base.update(campos)
        return criar_demanda(**base)

    def _abrir_detalhe(self, demanda):
        return self.client.get(reverse("demandas:detalhe", args=[demanda.pk]))

    def _postar(self, demanda, arquivo, **extra):
        dados = {}
        if arquivo is not None:
            dados["arquivo"] = arquivo
        dados.update(extra)
        return self.client.post(
            reverse("demandas:registrar_compra", args=[demanda.pk]), dados
        )


class ModalCurtoDaDemandaTests(BaseDaCompraPelaNota):
    """O detalhe da demanda começa pela nota: arquivo à vista, formulário atrás."""

    def test_o_detalhe_traz_o_modal_com_area_de_arquivo(self):
        demanda = self._demanda()

        resposta = self._abrir_detalhe(demanda)

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'type="file"')
        self.assertContains(resposta, 'name="arquivo"')
        self.assertContains(
            resposta, reverse("demandas:registrar_compra", args=[demanda.pk])
        )
        self.assertContains(resposta, "Não tenho nota")
        self.assertContains(resposta, "Paguei no meu cartão (reembolso)")

    def test_o_modal_nao_pergunta_documento_observacao_nem_manutencao(self):
        demanda = self._demanda()

        resposta = self._abrir_detalhe(demanda)

        self.assertNotContains(resposta, "id_numero_documento")
        self.assertNotContains(resposta, "id_observacao")
        self.assertNotContains(resposta, "id_manutencao_origem")
        self.assertNotContains(resposta, "Manutenção de origem")


class NotaDaDemandaTests(BaseDaCompraPelaNota):
    """Com a nota, a compra nasce ligada e a leitura leva à conferência."""

    def test_a_nota_guarda_a_compra_ligada_e_leva_a_conferencia(self):
        demanda = self._demanda()

        resposta = self._postar(demanda, pdf_textual(NOTA))

        self.assertEqual(resposta.status_code, 302)
        compra = Compra.objects.get()
        self.assertEqual(resposta.url, reverse("compras:detalhe", args=[compra.pk]))
        self.assertEqual(compra.demanda_origem_id, demanda.pk)
        self.assertEqual(compra.status, StatusCompra.RASCUNHO)
        documento = DocumentoCompra.objects.get(compra=compra)
        self.assertIn(documento.storage_key, self.storage.objetos)

    def test_a_observacao_e_o_titulo_e_a_manutencao_vem_sozinha(self):
        demanda = self._demanda(titulo="Comprar lâmpadas para o corredor")
        manutencao = criar_manutencao(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Trocar a fiação do corredor",
            demanda_origem=demanda,
        )

        self._postar(demanda, pdf_textual(NOTA))

        compra = Compra.objects.get()
        self.assertEqual(compra.observacao, "Comprar lâmpadas para o corredor")
        self.assertEqual(compra.manutencao_origem_id, manutencao.pk)

    def test_o_detalhe_da_demanda_mostra_a_compra_registrada(self):
        demanda = self._demanda()

        self._postar(demanda, pdf_textual(NOTA))
        compra = Compra.objects.get()

        resposta = self._abrir_detalhe(demanda)
        self.assertContains(resposta, "Compra registrada")
        self.assertContains(resposta, reverse("compras:detalhe", args=[compra.pk]))


class SemNotaDaDemandaTests(BaseDaCompraPelaNota):
    """Sem nota, bastam valor e fornecedor — a compra continua ligada à demanda."""

    def test_sem_nota_cria_a_compra_ligada_com_a_linha_do_valor(self):
        demanda = self._demanda()
        fornecedor = criar_fornecedor(self.condominio, "Elétrica Central")

        resposta = self._postar(
            demanda,
            None,
            **{
                "condominio": str(self.condominio.pk),
                "data_compra": date.today().isoformat(),
                "valor_total": "89,90",
                "fornecedor": str(fornecedor.pk),
            },
        )

        self.assertEqual(resposta.status_code, 302)
        compra = Compra.objects.get()
        self.assertEqual(compra.demanda_origem_id, demanda.pk)
        self.assertEqual(compra.fornecedor_id, fornecedor.pk)
        self.assertEqual(compra.observacao, demanda.titulo)
        self.assertEqual(compra.itens.get().valor_total, Decimal("89.90"))

    def test_sem_nota_pago_no_cartao_registra_reembolso(self):
        demanda = self._demanda()

        self._postar(
            demanda,
            None,
            **{
                "condominio": str(self.condominio.pk),
                "data_compra": date.today().isoformat(),
                "valor_total": "89,90",
                "pago_no_meu_cartao": "on",
            },
        )

        compra = Compra.objects.get()
        self.assertTrue(compra.precisa_reembolso)
        self.assertEqual(compra.reembolso_para, self.gestao)


class PermissaoDaCompraPelaNotaTests(BaseDaCompraPelaNota):
    """A operação vê a demanda, mas não abre compra por ela."""

    def _operacional(self):
        operacional = criar_pessoa("operacional@exemplo.test", "Operacional")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        return operacional

    def test_quem_nao_pode_registrar_compra_nao_ve_o_atalho(self):
        demanda = self._demanda()
        self.client.force_login(self._operacional())

        resposta = self._abrir_detalhe(demanda)

        self.assertEqual(resposta.status_code, 200)
        self.assertNotContains(resposta, 'name="arquivo"')
        self.assertNotContains(resposta, "Não tenho nota")

    def test_quem_nao_pode_registrar_compra_recebe_403(self):
        demanda = self._demanda()
        self.client.force_login(self._operacional())

        resposta = self._postar(demanda, pdf_textual(NOTA))

        self.assertEqual(resposta.status_code, 403)
        self.assertEqual(Compra.objects.count(), 0)


class ConfirmacaoComSugestoesTests(BaseDaCompraPelaNota):
    """O modal de confirmação abre preenchido pela leitura da nota."""

    def _compra_pela_nota(self):
        demanda = self._demanda()
        self._postar(demanda, pdf_textual(NOTA))
        return Compra.objects.get()

    def _com_uma_linha(self, compra, valor="541.00"):
        adicionar_item_compra(
            compra=compra,
            descricao="Material da nota",
            quantidade=Decimal("1"),
            valor_unitario=Decimal(valor),
            destino=DestinoDoItem.USO_IMEDIATO,
        )
        return compra

    def _abrir_compra(self, compra):
        return self.client.get(reverse("compras:detalhe", args=[compra.pk]))

    def _html(self, compra):
        return self._abrir_compra(compra).content.decode()

    def test_o_modal_de_confirmar_traz_o_total_lido_da_nota(self):
        compra = self._compra_pela_nota()

        resposta = self._abrir_compra(compra)

        self.assertContains(resposta, 'name="confirmar-valor_total"')
        self.assertContains(resposta, 'value="541,00"')
        self.assertContains(resposta, "Casa das Bombas Ltda")
        self.assertContains(resposta, "lido da nota")

    def test_cnpj_sem_cadastro_vem_marcado_e_confirma_cria_o_fornecedor(self):
        compra = self._com_uma_linha(self._compra_pela_nota())

        chip = re.search(
            r'<input[^>]*name="autorizar_fornecedor_novo"[^>]*>',
            self._html(compra),
        )
        self.assertIsNotNone(chip)
        self.assertIn("checked", chip.group(0))

        resposta = self.client.post(
            reverse("compras:confirmar", args=[compra.pk]),
            {
                "confirmar-condominio": str(self.condominio.pk),
                "confirmar-data_compra": date.today().isoformat(),
                "confirmar-fornecedor": "",
                "confirmar-forma_pagamento": "",
                "confirmar-numero_documento": "",
                "confirmar-observacao": "",
                "confirmar-manutencao_origem": "",
                "autorizar_fornecedor_novo": "on",
            },
        )

        self.assertEqual(resposta.status_code, 302)
        compra.refresh_from_db()
        self.assertEqual(compra.status, StatusCompra.CONFIRMADA)
        self.assertIsNotNone(compra.fornecedor_id)
        self.assertEqual(
            compra.fornecedor.nome_razao_social, "Casa das Bombas Ltda"
        )

    def test_o_toggle_de_reembolso_ja_vem_ligado_quando_a_compra_pede(self):
        compra = self._com_uma_linha(self._compra_pela_nota())
        configurar_reembolso_compra(
            compra=compra,
            comprada_por_outra_pessoa=True,
            precisa_reembolso=True,
            reembolso_para=self.gestao,
            valor_reembolso=Decimal("541.00"),
        )

        toggle = re.search(
            r'<input[^>]*name="paguei_com_meu_dinheiro"[^>]*>',
            self._html(compra),
        )
        self.assertIsNotNone(toggle)
        self.assertIn("checked", toggle.group(0))

    def test_os_tres_controles_antigos_de_reembolso_nao_aparecem(self):
        compra = self._compra_pela_nota()

        resposta = self._abrir_compra(compra)

        self.assertNotContains(resposta, "id_comprada_por_outra_pessoa")
        self.assertNotContains(resposta, "id_precisa_reembolso")
        self.assertNotContains(resposta, "data-reembolso-pessoa")


class TelaDoRascunhoTests(BaseDaCompraPelaNota):
    """O rascunho mostra o que a nota leu, em vez de parecer vazio."""

    NOTA_COMPLETA = "\n".join(
        [
            "FORNECEDOR: Casa das Bombas Ltda",
            "CNPJ: 11.222.333/0001-81",
            "DATA DA COMPRA: 15/11/2026",
            "VALOR TOTAL DA NOTA: R$ 541,00",
        ]
    )
    NOTA_COM_ITEM = "\n".join(
        [
            "FORNECEDOR: Casa das Bombas Ltda",
            "CNPJ: 11.222.333/0001-81",
            "VALOR TOTAL DA NOTA: R$ 12,50",
            "ITEM: Lampada LED | QTD: 2 | VALOR UNITARIO: 6,25 | TOTAL: 12,50",
        ]
    )

    def _detalhe(self, compra):
        return self.client.get(reverse("compras:detalhe", args=[compra.pk]))

    def _compra_pela_nota(self, texto):
        demanda = self._demanda()
        self._postar(demanda, pdf_textual(texto))
        return Compra.objects.get()

    def test_o_titulo_do_rascunho_traz_o_que_a_nota_leu(self):
        compra = self._compra_pela_nota(self.NOTA_COMPLETA)

        resposta = self._detalhe(compra)

        self.assertContains(
            resposta, "Casa das Bombas Ltda · R$ 541,00 · 15/11/2026"
        )
        self.assertContains(resposta, "Rascunho")
        self.assertNotContains(resposta, "Sem data")

    def test_os_itens_sugeridos_aparecem_na_grade(self):
        compra = self._compra_pela_nota(self.NOTA_COM_ITEM)

        resposta = self._detalhe(compra)

        self.assertContains(resposta, "Lampada LED")
        self.assertContains(resposta, "sugerido pela nota")
        self.assertContains(resposta, "Item novo")
        self.assertNotContains(resposta, "Nenhum item ainda")

    def test_sem_leitura_o_titulo_e_o_vazio_continuam(self):
        compra = criar_compra(
            condominio=self.condominio,
            criado_por=self.gestao,
            data_compra=None,
            numero_documento="NF-1",
        )

        resposta = self._detalhe(compra)

        self.assertContains(resposta, "Compra · sem data")
        self.assertContains(resposta, "Nenhum item ainda")
