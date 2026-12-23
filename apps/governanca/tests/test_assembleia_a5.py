"""A tela nova da assembleia: pedidos só quando marcados, sem dado pessoal.

A seção de sugestões saiu da Assembleia (o agrupamento continua em
``assembleia.pedidos_sem_plano``), então nada de demanda aparece na página —
nem o título, nem a descrição, nem a unidade. É o que estes testes vigiam, além
da grade do plano (projeto sem classe pede "+ classe") e do detalhe do item de
ata, que abre a ata na página certa.

Os dados são genéricos: Condomínio A, Usuário Gestão, nomes e valores de teste.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.balancos.tests.apoio import StorageDeMentira
from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.comunidade.models import Pessoa
from apps.condominios.constants import Papel
from apps.demandas.constants import OrigemDemanda
from apps.demandas.models import Demanda
from apps.governanca import assembleia
from apps.governanca.constants import (
    ClasseProjeto,
    SituacaoItemAta,
    TipoAta,
    TipoItemAta,
)
from apps.governanca.models import (
    ArquivoDocumento,
    Ata,
    ItemAta,
    Projeto,
    ProjetoDemanda,
    ProjetoItem,
)
from apps.governanca.tests.apoio import criar_documento

from .test_assembleia import criar_unidade, preencher


def criar_morador(condominio, nome="Fulana de Tal"):
    """Uma pessoa de teste que pediu algo, sem dado real."""
    return Pessoa.objects.create(condominio=condominio, nome=nome)


def criar_ata_com_pdf(condominio, autor, *, pagina=7):
    """Uma ata recente com um PDF anexo e um item em aberto, na página informada."""
    documento = criar_documento(condominio, autor, titulo="Ata da AGO")
    ArquivoDocumento.objects.create(
        documento=documento,
        nome_original="ata-ago.pdf",
        storage_provider="mentira",
        storage_bucket="bucket-documentos",
        storage_key="condominio/ata/ata-ago.pdf",
        mime_type="application/pdf",
        tamanho_bytes=2048,
        sha256="a" * 64,
        enviado_por=autor,
    )
    ata = Ata.objects.create(
        condominio=condominio,
        criado_por=autor,
        tipo=TipoAta.AGO,
        data=date.today(),
        assunto="Assunto de teste",
        documento=documento,
    )
    return ItemAta.objects.create(
        ata=ata,
        tipo=TipoItemAta.DECISAO,
        resumo="Aprovar o reparo da fachada",
        numero=1,
        pagina=pagina,
        situacao=SituacaoItemAta.ABERTO,
    )


class PedidosSemPlanoTests(TestCase):
    """O agrupamento de pedidos continua (pedidos_sem_plano), mas a seção saiu da tela."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        criar_unidade(cls.condominio, "Ap 1", None)
        preencher(cls.condominio, cls.gestao, 12, receita=1000, despesa=800)
        cls.morador = criar_morador(cls.condominio)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _url(self):
        return f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}"

    def test_secao_de_sugestoes_saiu_e_sem_dado_pessoal(self):
        # A seção "Sugestões para o plano" saiu da Assembleia. A demanda aberta
        # continua na seção 2 (por nível, sem unidade), mas o texto livre da
        # descrição nunca aparece.
        Demanda.objects.create(
            condominio=self.condominio,
            titulo="Consertar a torneira da área comum",
            descricao="A moradora do apto 104 avisou.",
            criado_por=self.gestao,
            origem=OrigemDemanda.MORADOR,
            solicitante=self.morador,
        )
        self.assertEqual(assembleia.pedidos_sem_plano(self.condominio), ())
        resposta = self.client.get(self._url())
        self.assertNotContains(resposta, 'id="assembleia-pedidos"')
        self.assertNotContains(resposta, "A moradora do apto 104 avisou.")
        self.assertNotContains(resposta, "apto")

    def test_demanda_marcada_e_agrupada_mas_nao_aparece_na_pagina(self):
        # A seção saiu da Assembleia: o agrupamento segue calculado em
        # pedidos_sem_plano, mas o assunto agrupado não é mais mostrado.
        for titulo in ("Pedido A", "Pedido B"):
            Demanda.objects.create(
                condominio=self.condominio,
                titulo=titulo,
                criado_por=self.gestao,
                origem=OrigemDemanda.MORADOR,
                solicitante=self.morador,
                sugestao_para_plano=True,
                assunto_do_plano="Academia",
            )
        grupos = assembleia.pedidos_sem_plano(self.condominio)
        self.assertEqual(len(grupos), 1)
        self.assertEqual(grupos[0].assunto, "Academia")
        self.assertEqual(grupos[0].quantidade, 2)
        resposta = self.client.get(self._url())
        self.assertNotContains(resposta, "Academia")
        self.assertNotContains(resposta, 'id="assembleia-pedidos"')

    def test_a_pagina_nao_mostra_o_texto_da_demanda(self):
        Demanda.objects.create(
            condominio=self.condominio,
            titulo="Trocar as lâmpadas da garagem",
            descricao="A moradora do apto 104 pediu pelo portão.",
            criado_por=self.gestao,
            origem=OrigemDemanda.MORADOR,
            solicitante=self.morador,
            sugestao_para_plano=True,
            assunto_do_plano="Iluminação da garagem",
        )
        resposta = self.client.get(self._url())
        self.assertNotContains(resposta, "Iluminação da garagem")
        self.assertNotContains(resposta, "A moradora do apto 104 pediu pelo portão.")
        self.assertNotContains(resposta, "apto")

    def test_levar_o_grupo_ao_plano_cria_um_projeto_e_vincula_todas(self):
        demandas = [
            Demanda.objects.create(
                condominio=self.condominio,
                titulo=f"Pedido {indice}",
                criado_por=self.gestao,
                origem=OrigemDemanda.MORADOR,
                solicitante=self.morador,
                sugestao_para_plano=True,
                assunto_do_plano="Academia",
            )
            for indice in range(2)
        ]
        resposta = self.client.post(
            reverse("governanca:levar_para_o_plano"),
            {
                "condominio": str(self.condominio.pk),
                "assunto": "Academia",
                "ids": [str(demanda.pk) for demanda in demandas],
            },
        )
        self.assertEqual(resposta.status_code, 302)
        projeto = Projeto.objects.get(nome="Academia")
        self.assertEqual(projeto.classe, ClasseProjeto.PEDIDO)
        vinculos = ProjetoDemanda.objects.filter(projeto=projeto)
        self.assertEqual(vinculos.count(), 2)
        self.assertEqual(
            set(str(vinculo.demanda_id) for vinculo in vinculos),
            set(str(demanda.pk) for demanda in demandas),
        )
        self.assertEqual(assembleia.pedidos_sem_plano(self.condominio), ())


class PlanoSemClasseTests(TestCase):
    """A seção 2 em cartões: projeto sem classe cobra a escolha, não cai em melhoria.

    No 70 o plano virou cartões por classe e o que está sem orçamento fica
    recolhido num chip. O "+ classe" vive nos cartões com valor, então o projeto
    deste teste precisa de um orçamento para aparecer como cartão.
    """

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        preencher(cls.condominio, cls.gestao, 12, receita=1000, despesa=800)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_projeto_sem_classe_mostra_o_chip_de_classe(self):
        projeto = Projeto.objects.create(
            condominio=self.condominio,
            nome="Regularizar o AVCB 2ª etapa",
            criado_por=self.gestao,
        )
        ProjetoItem.objects.create(
            projeto=projeto, nome="Etapa", valor_previsto=Decimal("1000")
        )
        resposta = self.client.get(
            f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}"
        )
        self.assertContains(resposta, "+ classe")
        self.assertContains(resposta, "AVCB")


class DetalheDoItemDeAtaTests(TestCase):
    """O detalhe ao clicar: o item de ata abre o PDF na página certa."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        preencher(cls.condominio, cls.gestao, 12, receita=1000, despesa=800)

    def setUp(self):
        self.client.force_login(self.gestao)
        self.provider = StorageDeMentira("bucket-documentos")
        patcher = patch(
            "apps.governanca.arquivos.obter_provider", return_value=self.provider
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_o_detalhe_traz_o_link_com_a_pagina(self):
        criar_ata_com_pdf(self.condominio, self.gestao, pagina=7)
        resposta = self.client.get(
            f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}"
        )
        self.assertContains(resposta, "#page=7")


class MoradorNaAssembleiaTests(TestCase):
    """A assembleia não abre para o morador: a decisão de gastar não é dele."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        criar_unidade(cls.condominio, "Ap 1", None)

    def test_morador_recebe_403(self):
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )
        resposta = self.client.get(
            f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}"
        )
        self.assertEqual(resposta.status_code, 403)
