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

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.balancos.tests.apoio import StorageDeMentira, pdf_textual
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio
from apps.estoque.constants import (
    DestinoDoItem,
    StatusCompra,
    TipoDocumentoCompra,
    TipoMovimentacaoEstoque,
    UnidadeMedida,
)
from apps.estoque.leitura_compra import _linhas_por_ia, _propostas, processar_texto
from apps.estoque.forms import FiltroDeComprasForm
from apps.estoque.models import (
    Compra,
    DocumentoCompra,
    ItemEstoque,
    MovimentacaoEstoque,
)
from apps.estoque.services import (
    adicionar_item_compra,
    configurar_reembolso_compra,
    confirmar_compra,
    criar_compra,
    criar_compra_com_documento,
    selecionar_item_extraido,
)
from apps.estoque.tests.apoio import (
    criar_condominio,
    criar_fornecedor,
    criar_item_estoque,
    criar_pessoa,
    criar_vinculo,
)
from apps.estoque.views import _compra_para_linha, _compras_filtradas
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
        # A reserva com IA só entra quando as regras não acham linhas; nos testes
        # ela fica desligada, para nenhum caso chamar o provedor de verdade. O
        # teste de privacidade liga e desliga a IA sozinho, dentro do próprio caso.
        ia = patch("apps.core.llm.disponivel", return_value=False)
        ia.start()
        self.addCleanup(ia.stop)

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

    def _compra_com_documento(self, texto, demanda=None):
        """Uma compra de rascunho com a nota já lida, sem passar pela tela.

        A data segue a regra da tela: a que a nota trouxe vira a data da compra
        (sem data, fica vazia e a tela sugere a do envio com o rótulo "confira").
        """
        compra, documento = criar_compra_com_documento(
            condominio=self.condominio,
            criado_por=self.gestao,
            arquivo=pdf_textual(texto),
            tipo_documento=TipoDocumentoCompra.NOTA_FISCAL,
            demanda_origem=demanda,
        )
        data_da_nota = (documento.dados_extraidos or {}).get("data_compra")
        if data_da_nota:
            compra.data_compra = date.fromisoformat(data_da_nota)
            compra.save(update_fields=["data_compra"])
        return compra, documento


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
        self.assertContains(resposta, "Cadastrar item novo")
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


CHAVE_55 = "35261211222333000181550020000396931123456780"

NOTA_DANFE = "\n".join(
    [
        "CHAVE DE ACESSO " + CHAVE_55,
        "RECEBEMOS DE HIDROAZUL COMERCIO LTDA OS PRODUTOS CONSTANTES DA NOTA",
        "DATA DA EMISSAO 08/12/2026",
        "DESCRICAO QTD UN VL UNIT VL TOTAL",
        "FLOC GEL HIDROAZUL 4UN 5 UN 39,40 197,00",
        "VALOR DO FRETE 13,99",
        "VALOR TOTAL DA NOTA R$ 210,99",
    ]
)


class ItensNovosDaNotaTests(BaseDaCompraPelaNota):
    """A linha lida cai em um caso só: liga, cadastra ou é despesa."""

    NOTA_LAMPADA = "\n".join(
        [
            "FORNECEDOR: Casa das Bombas Ltda",
            "CNPJ: 11.222.333/0001-81",
            "LAMPADA LED 9W BULBO OUROLUX 2 UN 6,25 12,50",
            "VALOR TOTAL DA NOTA: R$ 12,50",
        ]
    )
    NOTA_FLOCGEL = "\n".join(
        [
            "FORNECEDOR: Casa das Bombas Ltda",
            "CNPJ: 11.222.333/0001-81",
            "DATA DA EMISSAO 08/12/2026",
            "FLOCGEL 1KG HIDROALL 1 UN 60,00 60,00",
            "VALOR TOTAL DA NOTA: R$ 60,00",
        ]
    )
    NOTA_FLOCGEL_DUPLO = "\n".join(
        [
            "FORNECEDOR: Casa das Bombas Ltda",
            "CNPJ: 11.222.333/0001-81",
            "DATA DA EMISSAO 08/12/2026",
            "FLOCGEL 1KG HIDROALL 1 UN 60,00 60,00",
            "FLOCGEL 1KG HIDROALL 1 UN 60,00 60,00",
            "VALOR TOTAL DA NOTA: R$ 120,00",
        ]
    )
    NOTA_FRETE = "\n".join(
        [
            "FORNECEDOR: Transportadora Bahia Ltda",
            "VALOR DO FRETE: 13,99",
            "VALOR TOTAL DA NOTA: R$ 13,99",
        ]
    )

    def test_nome_parecido_liga_ao_item_do_cadastro(self):
        item = criar_item_estoque(
            self.condominio, self.gestao, nome="Lâmpada LED 9W"
        )

        _compra, documento = self._compra_com_documento(self.NOTA_LAMPADA)

        itens = documento.dados_extraidos["itens"]
        self.assertEqual(len(itens), 1)
        self.assertEqual(itens[0]["caso"], "mesmo")
        self.assertEqual(itens[0]["item_estoque_sugerido"], str(item.pk))

    def test_sem_cadastro_cria_item_novo_com_entrada(self):
        compra, _documento = self._compra_com_documento(self.NOTA_FLOCGEL)

        confirmar_compra(compra=compra, usuario=self.gestao)

        item = ItemEstoque.objects.get(nome="Flocgel 1 kg")
        self.assertEqual(item.unidade, UnidadeMedida.QUILO)
        self.assertEqual(item.categoria_texto, "piscina")
        self.assertEqual(item.estoque_minimo, Decimal("0"))
        entrada = MovimentacaoEstoque.objects.get(
            item=item, tipo=TipoMovimentacaoEstoque.ENTRADA_COMPRA
        )
        self.assertEqual(entrada.quantidade, Decimal("1"))

    def test_duas_linhas_iguais_viram_um_item_novo(self):
        compra, documento = self._compra_com_documento(self.NOTA_FLOCGEL_DUPLO)

        itens = documento.dados_extraidos["itens"]
        self.assertEqual(len(itens), 2)
        self.assertTrue(all(proposta["caso"] == "novo" for proposta in itens))

        confirmar_compra(compra=compra, usuario=self.gestao)

        self.assertEqual(
            ItemEstoque.objects.filter(nome="Flocgel 1 kg").count(), 1
        )

    def test_frete_vira_despesa_sem_item_e_soma_no_total(self):
        dados = processar_texto(self.NOTA_FRETE)

        self.assertEqual(len(dados["itens"]), 1)
        self.assertEqual(dados["itens"][0]["caso"], "despesa")
        self.assertEqual(dados["itens"][0]["valor_total"], "13.99")
        self.assertFalse(dados["itens"][0].get("item_estoque_sugerido"))
        self.assertTrue(dados["conferencia"]["bate"])

    def test_trocar_o_chip_de_novo_para_mesmo_liga_ao_item(self):
        item = criar_item_estoque(self.condominio, self.gestao, nome="Cloro granulado")
        _compra, documento = self._compra_com_documento(self.NOTA_FLOCGEL)
        self.assertEqual(documento.dados_extraidos["itens"][0]["caso"], "novo")

        selecionar_item_extraido(documento=documento, indice=0, item=item)

        documento.refresh_from_db()
        proposta = documento.dados_extraidos["itens"][0]
        self.assertEqual(proposta["caso"], "mesmo")
        self.assertEqual(proposta["item_estoque_sugerido"], str(item.pk))
        self.assertNotIn("minimo_pendente", proposta)


class LeituraIncompletaTests(BaseDaCompraPelaNota):
    """A leitura proativa quando a nota veio sem data, número ou linhas."""

    NOTA_SEM_LINHAS = "\n".join(
        [
            "FORNECEDOR: GJL VENDAS LTDA",
            "CNPJ: 11.222.333/0001-81",
            "DESCRICAO QTD UN VL UNIT VL TOTAL",
            "VALOR TOTAL DA NOTA: R$ 210,99",
        ]
    )

    def test_data_de_emissao_e_lida_do_texto(self):
        dados = processar_texto("DATA DE EMISSAO: 05/12/2026")

        self.assertEqual(dados["data_compra"], "2026-12-05")
        self.assertTrue(dados["data_da_nota"])

    def test_sem_data_a_confirmacao_sugere_a_do_envio_com_confira(self):
        compra, _documento = self._compra_com_documento(NOTA)

        resposta = self.client.get(reverse("compras:detalhe", args=[compra.pk]))

        sugestoes = resposta.context["sugestoes_compra"]
        self.assertFalse(sugestoes["data_da_nota"])
        self.assertEqual(
            sugestoes["data_sugerida_envio"], date.today().isoformat()
        )
        self.assertEqual(
            resposta.context["formulario_confirmacao"]["data_compra"].value(),
            date.today().isoformat(),
        )
        self.assertContains(resposta, "confira")

    def test_a_chave_de_44_digitos_e_guardada(self):
        dados = processar_texto("CHAVE DE ACESSO " + CHAVE_55)

        self.assertEqual(dados["chave_acesso"], CHAVE_55)
        self.assertEqual(dados["numero_documento"], "39693")
        self.assertEqual(dados["serie_documento"], "2")

    def test_sem_linhas_o_sistema_junta_tudo_na_linha_da_demanda(self):
        demanda = self._demanda(
            titulo="Compra emergencial de flocgel para piscina"
        )

        _compra, documento = self._compra_com_documento(
            self.NOTA_SEM_LINHAS, demanda=demanda
        )

        itens = documento.dados_extraidos["itens"]
        self.assertEqual(len(itens), 1)
        self.assertEqual(
            itens[0]["descricao"], "Compra emergencial de flocgel para piscina"
        )
        self.assertEqual(itens[0]["valor_total"], "210.99")
        self.assertEqual(itens[0]["caso"], "novo")
        self.assertIn("não consegui separar", documento.dados_extraidos["aviso_itens"].lower())


class LeituraGenericaTests(BaseDaCompraPelaNota):
    """A leitura que serve para DANFE, cupom e recibo, sem depender do layout."""

    CUPOM = "\n".join(
        [
            "MERCADO DO BAIRRO LTDA",
            "CNPJ 11.222.333/0001-81",
            "DETERGENTE NEUTRO",
            "2 x 10,00 = 20,00",
            "SABAO EM PO",
            "1 x 5,50 = 5,50",
            "VALOR A PAGAR R$ 25,50",
        ]
    )
    RECIBO = "\n".join(
        [
            "RECIBO DE PAGAMENTO",
            "Recebi de Jose da Silva a quantia de R$ 350,00 referente a conserto "
            "do portao.",
            "Salvador, 03/12/2026",
        ]
    )

    def test_danfe_le_numero_serie_data_linha_e_frete(self):
        dados = processar_texto(NOTA_DANFE)

        self.assertEqual(dados["chave_acesso"], CHAVE_55)
        self.assertEqual(dados["numero_documento"], "39693")
        self.assertEqual(dados["serie_documento"], "2")
        self.assertEqual(dados["cnpj"], "11222333000181")
        self.assertEqual(dados["data_compra"], "2026-12-08")
        self.assertEqual(dados["valor_total"], "210.99")
        itens = [item for item in dados["itens"] if item.get("caso") != "despesa"]
        self.assertEqual(len(itens), 1)
        self.assertIn("FLOC GEL HIDROAZUL", itens[0]["descricao"])
        self.assertEqual(itens[0]["quantidade"], "5")
        self.assertEqual(itens[0]["valor_total"], "197.00")
        frete = [item for item in dados["itens"] if item.get("caso") == "despesa"]
        self.assertEqual(frete[0]["valor_total"], "13.99")
        self.assertTrue(dados["conferencia"]["bate"])
        self.assertEqual(dados["conferencia"]["soma"], "210.99")

    def test_a_conferencia_do_danfe_aparece_na_compra(self):
        _compra, documento = self._compra_com_documento(NOTA_DANFE)

        self.assertEqual(
            documento.dados_extraidos["conferencia_mensagem"],
            "itens conferidos com o total",
        )

    def test_cupom_com_conta_le_as_linhas(self):
        dados = processar_texto(self.CUPOM)

        self.assertEqual(len(dados["itens"]), 2)
        self.assertEqual(dados["valor_total"], "25.50")
        self.assertTrue(dados["conferencia"]["bate"])
        self.assertEqual(dados["itens"][0]["descricao"], "DETERGENTE NEUTRO")
        self.assertEqual(dados["itens"][0]["valor_total"], "20.00")

    def test_recibo_simples_vira_uma_despesa_com_a_data(self):
        _compra, documento = self._compra_com_documento(self.RECIBO)

        dados = documento.dados_extraidos
        self.assertEqual(dados["data_compra"], "2026-12-03")
        self.assertEqual(len(dados["itens"]), 1)
        self.assertEqual(dados["itens"][0]["caso"], "despesa")
        self.assertEqual(dados["itens"][0]["valor_total"], "350.00")

    def test_chave_com_digito_verificador_errado_e_ignorada(self):
        chave_errada = CHAVE_55[:-1] + ("1" if CHAVE_55[-1] == "0" else "0")

        dados = processar_texto("CHAVE DE ACESSO " + chave_errada)

        self.assertEqual(dados["chave_acesso"], "")

    def test_cpf_e_destinatario_nao_vazam_para_o_texto_nem_para_a_ia(self):
        texto = "\n".join(
            [
                "DESTINATARIO",
                "JOAO DA SILVA",
                "CPF 123.456.789-00",
                "DADOS DO PRODUTO",
                "VALOR TOTAL DA NOTA: R$ 100,00",
            ]
        )

        with patch("apps.core.llm.disponivel", return_value=True), patch(
            "apps.core.llm.pedir_json", return_value={}
        ) as ia:
            _status, dados, _erro = _propostas(
                texto, "Texto extraído localmente do PDF"
            )

        self.assertNotIn("123.456.789-00", dados["texto_mascarado"])
        self.assertNotIn("JOAO DA SILVA", dados["texto_mascarado"])
        pedido = ia.call_args.kwargs["pedido"]
        self.assertNotIn("123.456.789-00", pedido)
        self.assertNotIn("JOAO DA SILVA", pedido)

    def test_o_resumo_da_confirmacao_conta_os_casos(self):
        compra, _documento = self._compra_com_documento(NOTA_DANFE)

        resposta = self.client.get(reverse("compras:detalhe", args=[compra.pk]))

        self.assertEqual(
            resposta.context["sugestoes_compra"]["resumo"], "1 novo · 1 despesa"
        )
        self.assertContains(resposta, "1 novo · 1 despesa")


class AjustesDo48g(BaseDaCompraPelaNota):
    """Os ajustes do 48g: contato fora da IA, mínimo pendente e despesa em 1 toque."""

    RECIBO = (
        "RECIBO DE PAGAMENTO\n"
        "Recebi de Maria da Silva, CPF 123.456.789-09, tel (71) 99999-0000, "
        "maria@x.com a quantia de R$ 350,00"
    )
    NOTA_FLOCGEL = "\n".join(
        [
            "FORNECEDOR: Casa das Bombas Ltda",
            "CNPJ: 11.222.333/0001-81",
            "DATA DA EMISSAO 08/12/2026",
            "FLOCGEL 1KG HIDROALL 1 UN 60,00 60,00",
            "VALOR TOTAL DA NOTA: R$ 60,00",
        ]
    )

    # -- 1. privacidade antes da IA -----------------------------------------

    def test_mascara_contato_no_texto_guardado(self):
        texto = processar_texto(self.RECIBO)["texto_mascarado"]

        for proibido in ("Maria", "123.456.789-09", "99999", "maria@x.com"):
            self.assertNotIn(proibido, texto)
        self.assertIn("[nome]", texto)
        self.assertIn("[telefone]", texto)
        self.assertIn("[e-mail]", texto)

    def test_o_payload_da_ia_vai_sem_contato(self):
        """O texto que a IA recebe é o já mascarado: sem nome, telefone, e-mail nem CPF."""
        texto_mascarado = processar_texto(self.RECIBO)["texto_mascarado"]

        with patch("apps.core.llm.disponivel", return_value=True), patch(
            "apps.core.llm.pedir_json", return_value={}
        ) as ia:
            _linhas_por_ia(texto_mascarado, "350.00")

        self.assertTrue(ia.called)
        pedido = ia.call_args.kwargs["pedido"]
        for proibido in ("Maria", "99999", "maria@x.com", "123.456.789-09"):
            self.assertNotIn(proibido, pedido)
        self.assertIn("[nome]", pedido)
        self.assertIn("[telefone]", pedido)
        self.assertIn("[e-mail]", pedido)

    # -- 2. o mínimo pendente fica visível ----------------------------------

    def _confirmar_flocgel(self):
        compra, _documento = self._compra_com_documento(self.NOTA_FLOCGEL)
        confirmar_compra(compra=compra, usuario=self.gestao)
        return ItemEstoque.objects.get(nome="Flocgel 1 kg")

    def test_item_novo_sem_minimo_entra_no_filtro_e_sai_ao_definir(self):
        item = self._confirmar_flocgel()
        self.assertEqual(item.estoque_minimo, Decimal("0"))

        resposta = self.client.get(reverse("estoque:itens"), {"situacao": "sem_minimo"})
        self.assertContains(resposta, "Flocgel 1 kg")
        self.assertContains(resposta, "definir mínimo")

        item.estoque_minimo = Decimal("2")
        item.save(update_fields=["estoque_minimo"])

        resposta = self.client.get(reverse("estoque:itens"), {"situacao": "sem_minimo"})
        self.assertNotContains(resposta, "Flocgel 1 kg")

    def test_item_sem_minimo_aparece_primeiro_entre_os_criticos(self):
        comum = criar_item_estoque(self.condominio, self.gestao, nome="Vassoura")
        critico = criar_item_estoque(
            self.condominio,
            self.gestao,
            nome="Extintor",
            estoque_minimo=Decimal("0"),
            item_critico=True,
        )

        resposta = self.client.get(reverse("estoque:itens"), {"situacao": "sem_minimo"})
        html = resposta.content.decode()

        self.assertLess(html.index(critico.nome), html.index(comum.nome))

    # -- 3. trocar a linha para despesa em 1 toque --------------------------

    def test_trocar_para_despesa_nao_cria_item_nem_entrada(self):
        compra, documento = self._compra_com_documento(self.NOTA_FLOCGEL)
        self.assertEqual(documento.dados_extraidos["itens"][0]["caso"], "novo")

        resposta = self.client.post(
            reverse(
                "compras:escolher_caso_extraido",
                args=[compra.pk, documento.pk, 0],
            ),
            {"caso": "despesa"},
        )
        self.assertEqual(resposta.status_code, 302)

        documento.refresh_from_db()
        self.assertEqual(documento.dados_extraidos["itens"][0]["caso"], "despesa")

        confirmar_compra(compra=compra, usuario=self.gestao)

        self.assertEqual(ItemEstoque.objects.count(), 0)
        self.assertEqual(
            MovimentacaoEstoque.objects.filter(
                tipo=TipoMovimentacaoEstoque.ENTRADA_COMPRA
            ).count(),
            0,
        )
        linha = compra.itens.get()
        self.assertEqual(linha.valor_total, Decimal("60.00"))
        self.assertIsNone(linha.item_estoque_id)
        self.assertEqual(linha.destino, DestinoDoItem.USO_IMEDIATO)

    # -- 4. o título da compra não consulta por linha -----------------------

    def test_titulo_da_listagem_nao_consulta_por_compra(self):
        """Dez rascunhos custam o mesmo que dois: o título não consulta por linha.

        Mede a montagem das linhas sobre o queryset da listagem (já com o
        prefetch de documentos e itens). As permissões por linha ficam de fora
        porque dependem de quem olha — aqui o foco é o título.
        """
        condominios = Condominio.objects.filter(pk=self.condominio.pk)

        def _criar_rascunho():
            criar_compra_com_documento(
                condominio=self.condominio,
                criado_por=self.gestao,
                arquivo=pdf_textual(NOTA),
                tipo_documento=TipoDocumentoCompra.NOTA_FISCAL,
            )

        def _queries_das_linhas():
            compras = list(_compras_filtradas(condominios, FiltroDeComprasForm()))
            with CaptureQueriesContext(connection) as capturadas:
                for compra in compras:
                    _compra_para_linha(compra)
            return len(capturadas.captured_queries)

        for _ in range(2):
            _criar_rascunho()
        com_2 = _queries_das_linhas()

        for _ in range(8):
            _criar_rascunho()
        com_10 = _queries_das_linhas()

        self.assertEqual(com_2, com_10)
