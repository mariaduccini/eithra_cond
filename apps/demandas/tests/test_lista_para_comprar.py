"""A lista "Para comprar": a leitura de compra dentro das demandas.

A marca ``e_compra`` nasce da linguagem da demanda — título ou natureza — e é
corrigível; a etapa da compra é calculada, nunca guardada; e o chip "Para
comprar" recorta exatamente o que ainda falta comprar. O pedido de orçamento sai
pronto, sem exigir fornecedor cadastrado.
"""
from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.demandas.constants import AguardandoTipo, StatusDemanda
from apps.demandas.models import (
    ETAPA_CANCELADA,
    ETAPA_COMPRADA,
    ETAPA_ENCERRADA_SEM_COMPRA,
    ETAPA_ORCANDO,
    ETAPA_PEDIDO,
    Demanda,
    parece_compra,
)
from apps.demandas.services import criar_demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from apps.estoque.services import criar_compra
from apps.governanca.constants import SituacaoProposta
from apps.governanca.models import (
    DocumentoOperacional,
    PropostaFornecedor,
    TipoDocumento,
    VinculoDocumentoTecnico,
)


class BaseDaListaParaComprar(TestCase):
    """Uma gestão ligada ao condomínio e demandas de teste."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _demanda(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Demanda de teste",
        }
        base.update(campos)
        return criar_demanda(**base)

    def _listar(self, chip=None):
        dados = {"chip": chip} if chip else {}
        return self.client.get(reverse("demandas:listagem"), dados)

    def _total_do_chip(self, resposta, chave):
        for chip in resposta.context["chips"]:
            if chip["chave"] == chave:
                return chip["total"]
        return None


class RegraDaCompraTests(BaseDaListaParaComprar):
    """A marca da compra sai da linguagem da demanda e é corrigível."""

    def test_parece_compra_reconhece_os_termos(self):
        self.assertTrue(parece_compra("Comprar lâmpadas para o corredor"))
        self.assertTrue(parece_compra("Troca de tinta", "Aquisição de material"))
        self.assertFalse(parece_compra("Vazamento no banheiro"))

    def test_criar_demanda_marca_e_compra_pela_linguagem(self):
        de_compra = self._demanda(titulo="Comprar lâmpadas para o corredor")
        comum = self._demanda(titulo="Vazamento no banheiro")

        self.assertTrue(de_compra.e_compra)
        self.assertFalse(comum.e_compra)

    def test_a_marca_e_corrigivel_nos_dois_sentidos(self):
        confirmada = self._demanda(titulo="Vazamento no banheiro", e_compra=True)
        desfeita = self._demanda(
            titulo="Comprar lâmpadas para o corredor", e_compra=False
        )

        self.assertTrue(confirmada.e_compra)
        self.assertFalse(desfeita.e_compra)


class ContagemDoChipTests(BaseDaListaParaComprar):
    """O chip "Para comprar" conta só o que ainda falta comprar."""

    def test_o_chip_conta_as_compra_abertas(self):
        aberta_a = self._demanda(titulo="Comprar papel A4")
        aberta_b = self._demanda(titulo="Comprar toner")
        self._demanda(titulo="Vazamento no banheiro")
        concluida = self._demanda(titulo="Comprar cadeiras")
        concluida.status = StatusDemanda.CONCLUIDA
        concluida.concluido_em = timezone.now()
        concluida.save()

        resposta = self._listar(chip="para_comprar")

        self.assertEqual(self._total_do_chip(resposta, "para_comprar"), 2)
        self.assertContains(resposta, aberta_a.titulo)
        self.assertContains(resposta, aberta_b.titulo)
        self.assertNotContains(resposta, concluida.titulo)

    def test_o_chip_nao_conta_demanda_comum(self):
        self._demanda(titulo="Vazamento no banheiro")

        resposta = self._listar()

        self.assertEqual(self._total_do_chip(resposta, "para_comprar"), 0)


class EtapaDaCompraTests(BaseDaListaParaComprar):
    """A etapa é calculada de cada fato ligado à demanda — nunca guardada."""

    def test_sem_nada_a_demanda_esta_no_pedido(self):
        demanda = self._demanda(titulo="Comprar lâmpadas")

        self.assertEqual(demanda.etapa_da_compra, ETAPA_PEDIDO)

    def test_esperar_o_fornecedor_poe_a_demanda_orcando(self):
        demanda = self._demanda(titulo="Comprar lâmpadas")
        Demanda.objects.filter(pk=demanda.pk).update(
            aguardando_tipo=AguardandoTipo.FORNECEDOR
        )
        demanda.refresh_from_db()

        self.assertEqual(demanda.etapa_da_compra, ETAPA_ORCANDO)

    def test_uma_proposta_recebida_poe_a_demanda_orcando(self):
        demanda = self._demanda(titulo="Comprar lâmpadas")
        PropostaFornecedor.objects.create(
            condominio=self.condominio,
            demanda=demanda,
            fornecedor_nome="Fornecedor de teste",
            situacao=SituacaoProposta.RECEBIDA,
            criado_por=self.gestao,
        )

        self.assertEqual(demanda.etapa_da_compra, ETAPA_ORCANDO)

    def test_um_documento_anexado_poe_a_demanda_orcando(self):
        demanda = self._demanda(titulo="Comprar lâmpadas")
        tipo = TipoDocumento.objects.create(
            condominio=self.condominio, nome="Orçamento"
        )
        documento = DocumentoOperacional.objects.create(
            condominio=self.condominio,
            tipo_documento=tipo,
            titulo="Orçamento do fornecedor",
            criado_por=self.gestao,
        )
        VinculoDocumentoTecnico.objects.create(
            documento=documento, demanda=demanda, criado_por=self.gestao
        )

        self.assertEqual(demanda.etapa_da_compra, ETAPA_ORCANDO)

    def test_uma_compra_ligada_poe_a_demanda_comprada(self):
        demanda = self._demanda(titulo="Comprar lâmpadas")
        criar_compra(
            condominio=self.condominio,
            criado_por=self.gestao,
            data_compra=date.today(),
            demanda_origem=demanda,
        )

        self.assertEqual(demanda.etapa_da_compra, ETAPA_COMPRADA)

    def test_demanda_cancelada_fica_cancelada(self):
        demanda = self._demanda(titulo="Comprar lâmpadas")
        demanda.status = StatusDemanda.CANCELADA
        demanda.cancelado_em = timezone.now()
        demanda.save()

        self.assertEqual(demanda.etapa_da_compra, ETAPA_CANCELADA)

    def test_concluida_sem_compra_e_encerrada_sem_compra(self):
        demanda = self._demanda(titulo="Comprar lâmpadas")
        demanda.status = StatusDemanda.CONCLUIDA
        demanda.concluido_em = timezone.now()
        demanda.save()

        self.assertEqual(demanda.etapa_da_compra, ETAPA_ENCERRADA_SEM_COMPRA)


class RegistrarCompraTests(BaseDaListaParaComprar):
    """Registrar a compra leva a demanda à etapa Comprada, na tela."""

    def test_a_lista_mostra_a_demanda_comprada(self):
        demanda = self._demanda(titulo="Comprar lâmpadas para o corredor")
        criar_compra(
            condominio=self.condominio,
            criado_por=self.gestao,
            data_compra=date.today(),
            demanda_origem=demanda,
        )

        resposta = self._listar(chip="para_comprar")

        self.assertEqual(demanda.etapa_da_compra, ETAPA_COMPRADA)
        self.assertContains(resposta, "Comprada")


class AcessoDaListaTests(BaseDaListaParaComprar):
    """A lista de compra é de quem responde pelo prédio, não do morador."""

    def test_morador_nao_ve_a_lista(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        # O módulo de demandas já fecha para o morador com 404 — não é a lista
        # de compra que decide isso, e sim a régua de acesso do próprio módulo.
        resposta = self._listar(chip="para_comprar")

        self.assertEqual(resposta.status_code, 404)


class TextoDoOrcamentoTests(BaseDaListaParaComprar):
    """O pedido de orçamento sai pronto, sem fornecedor cadastrado."""

    def test_a_lista_traz_o_texto_pronto_do_orcamento(self):
        local = criar_local(self.condominio, nome="Garagem")
        self._demanda(
            titulo="Comprar resmas de papel",
            e_compra=True,
            o_que_comprar="Papel A4",
            quantidade="10 resmas",
            local=local,
        )

        resposta = self._listar(chip="para_comprar")

        prazo = (date.today() + timedelta(days=5)).strftime("%d/%m/%Y")
        self.assertContains(
            resposta,
            "Bom dia! Somos o Condomínio Alpha. "
            "Precisamos de orçamento para: Papel A4, 10 resmas. "
            "Local: Garagem. Fotos em anexo. "
            f"Prazo para resposta: {prazo}.",
        )
        self.assertContains(resposta, "https://wa.me/?text=")
