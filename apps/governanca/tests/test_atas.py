"""As atas: o registro do que foi decidido, a conferência e o acompanhamento.

A ata é lida à mão do PDF e vira itens. Cada item diz o que a reunião decidiu,
quem ficou responsável e até quando. Uma aprovação financeira cruza com os
balanços: quanto foi aprovado, quanto já entrou e quanto já saiu.

Os testes usam os mesmos dados genéricos da assembleia — Condomínio A, Usuário
Gestão — e dividem os apoios de lá para não haver duas versões da mesma fixture.
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.condominios.constants import Papel
from apps.governanca import atas, services
from apps.governanca.constants import (
    OrigemDoPrazo,
    SituacaoAta,
    SituacaoItemAta,
    TipoAta,
    TipoItemAta,
)
from apps.governanca.models import Ata, ItemAta

from .test_assembleia import criar_balanco, lancamento, saldo


def criar_ata(condominio, autor, **campos) -> Ata:
    """Uma ata de teste, com o essencial preenchido."""
    padrao = {
        "tipo": TipoAta.AGO,
        "data": date(2026, 3, 10),
        "assunto": "Assunto de teste",
    }
    padrao.update(campos)
    return Ata.objects.create(condominio=condominio, criado_por=autor, **padrao)


def criar_item(ata, **campos) -> ItemAta:
    """Um item de teste, com resumo e ordem já prontos."""
    padrao = {
        "tipo": TipoItemAta.DECISAO,
        "resumo": "Resumo de teste",
        "numero": 1,
    }
    padrao.update(campos)
    return ItemAta.objects.create(ata=ata, **padrao)


class ItemDaAtaTests(TestCase):
    """O que o item guarda e as regras que valem ao gravar."""

    @classmethod
    def setUpTestData(cls):
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Usuário Gestão")
        cls.condominio = criar_condominio("Alpha")
        cls.ata = criar_ata(cls.condominio, cls.gestao)

    def test_cpf_nao_chega_ao_banco(self):
        item = criar_item(
            self.ata,
            resumo="Cobrar do morador 123.456.789-00 a taxa atrasada",
            trecho="Fulano, CPF 12345678900, pediu prazo",
            responsavel_ata="Falar com 123.456.789-00",
        )
        item.refresh_from_db()
        self.assertNotIn("123.456.789-00", item.resumo)
        self.assertNotIn("12345678900", item.trecho)
        self.assertNotIn("12345678900", item.responsavel_ata)
        self.assertIn("***", item.resumo)

    def test_regra_e_discutido_nascem_concluidos(self):
        regra = criar_item(self.ata, tipo=TipoItemAta.REGRA, numero=1)
        discutido = criar_item(
            self.ata, tipo=TipoItemAta.DISCUTIDO, numero=2
        )
        self.assertEqual(regra.situacao, SituacaoItemAta.CONCLUIDO)
        self.assertEqual(discutido.situacao, SituacaoItemAta.CONCLUIDO)

    def test_decisao_nasce_em_aberto(self):
        decisao = criar_item(self.ata, tipo=TipoItemAta.DECISAO, numero=1)
        self.assertEqual(decisao.situacao, SituacaoItemAta.ABERTO)
        self.assertTrue(decisao.em_acompanhamento)

    def test_substituir_marca_a_decisao_anterior(self):
        anterior = criar_item(self.ata, numero=1)
        criar_item(self.ata, numero=2, substitui=anterior)
        anterior.refresh_from_db()
        self.assertEqual(anterior.situacao, SituacaoItemAta.SUBSTITUIDO)
        self.assertFalse(anterior.em_acompanhamento)

    def test_vencido_so_com_prazo(self):
        sem_prazo = criar_item(self.ata, numero=1)
        atrasado = criar_item(self.ata, numero=2, prazo=date(2020, 1, 1))
        futuro = criar_item(self.ata, numero=3, prazo=date(2099, 1, 1))
        self.assertFalse(sem_prazo.vencido())
        self.assertTrue(atrasado.vencido())
        self.assertFalse(futuro.vencido())

    def test_prazo_nasce_da_gestao_e_pode_vir_da_ata(self):
        item = criar_item(self.ata, numero=1)
        self.assertEqual(item.prazo_origem, OrigemDoPrazo.GESTAO)
        item.prazo_origem = OrigemDoPrazo.ATA
        item.save()
        self.assertEqual(item.prazo_origem, OrigemDoPrazo.ATA)

    def test_a_ata_diz_as_linhas_da_pauta_sem_vazias(self):
        ata = criar_ata(
            self.condominio,
            self.gestao,
            assunto="Assembleia",
            pauta="Aprovar orçamento\n\n  Contratar portaria  \n",
        )
        self.assertEqual(ata.linhas_da_pauta, ["Aprovar orçamento", "Contratar portaria"])


class DinheiroTests(TestCase):
    """O cruzamento de uma aprovação financeira com os balanços."""

    @classmethod
    def setUpTestData(cls):
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Usuário Gestão")
        cls.condominio = criar_condominio("Alpha")
        cls.ata = criar_ata(cls.condominio, cls.gestao)

    def _financeira(self, **campos):
        padrao = {
            "tipo": TipoItemAta.FINANCEIRA,
            "resumo": "Aprovar taxa extra da fachada",
            "numero": 1,
            "valor_aprovado": Decimal("1500.00"),
            "parcelas": 3,
            "primeira_competencia": date(2026, 6, 1),
            "chave_receita": "TAXA EXTRA",
        }
        padrao.update(campos)
        return criar_item(self.ata, **padrao)

    def test_arrecadado_soma_so_a_receita_da_chave(self):
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 6, 1),
            receita=500,
            despesa=100,
            receitas=[
                lancamento(500, "Taxa extra - fachada"),
                lancamento(900, "Fundo de reserva"),
            ],
        )
        item = self._financeira()
        dados = atas.arrecadado_do_item(item)
        # Só a linha que casa com a chave entra; o fundo de reserva fica de fora.
        self.assertEqual(dados["total"], Decimal("500.00"))
        self.assertEqual(dados["ultimo_mes"], date(2026, 6, 1))

    def test_arrecadado_de_taxa_extra_cai_no_saldo_do_grupo(self):
        # Sem demonstrativo de receitas, a taxa extra do mês é o que o saldo do
        # grupo EXTRAORDINÁRIA cresceu.
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 6, 1),
            receita=500,
            despesa=100,
            saldos=[
                saldo("ORDINARIA", 1000, 1200),
                saldo("EXTRAORDINÁRIA", 3000, 3500),
            ],
        )
        item = self._financeira()
        dados = atas.arrecadado_do_item(item)
        self.assertEqual(dados["total"], Decimal("500.00"))
        self.assertTrue(dados["linhas"][0].get("estimado"))

    def test_arrecadado_de_taxa_extra_usa_a_receita_quando_existe(self):
        # Havendo linha de receita do grupo EXTRAORDINÁRIA, o saldo não é usado.
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 6, 1),
            receita=500,
            despesa=100,
            receitas=[lancamento(500, "Cota extra fachada")],
            saldos=[saldo("EXTRAORDINÁRIA", 3000, 3500)],
        )
        item = self._financeira()
        dados = atas.arrecadado_do_item(item)
        self.assertEqual(dados["total"], Decimal("500.00"))
        self.assertFalse(dados["linhas"][0].get("estimado"))

    def test_arrecadado_ignora_mes_fora_da_janela(self):
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 9, 1),
            receita=500,
            despesa=100,
            receitas=[lancamento(500, "Taxa extra - fachada")],
        )
        item = self._financeira()
        # A janela do item é jun/26 a ago/26; setembro fica de fora.
        self.assertEqual(atas.arrecadado_do_item(item)["total"], Decimal("0.00"))

    def test_as_diferencas_saem_do_aprovado_arrecadado_e_pago(self):
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 6, 1),
            receita=500,
            despesa=100,
            receitas=[lancamento(500, "Taxa extra - fachada")],
        )
        item = self._financeira()
        dados = atas.dinheiro_do_item(item)
        self.assertEqual(dados["aprovado"], Decimal("1500.00"))
        self.assertEqual(dados["arrecadado"], Decimal("500.00"))
        self.assertEqual(dados["pago"], Decimal("0.00"))
        self.assertEqual(dados["falta_arrecadar"], Decimal("1000.00"))
        self.assertEqual(dados["ainda_nao_usado"], Decimal("1500.00"))
        self.assertEqual(dados["arrecadado_nao_gasto"], Decimal("500.00"))


class LigacaoTests(TestCase):
    """Ligar um pagamento a um item e abrir uma demanda a partir dele."""

    @classmethod
    def setUpTestData(cls):
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Usuário Gestão")
        cls.condominio = criar_condominio("Alpha")
        cls.ata = criar_ata(cls.condominio, cls.gestao)
        criar_balanco(
            cls.condominio,
            cls.gestao,
            date(2026, 6, 1),
            receita=500,
            despesa=1200,
            despesas=[
                lancamento(1200, "Construtora Fachada Ltda"),
            ],
        )

    def _chave_da_despesa(self) -> str:
        linhas = atas.despesas_para_ligar(self.condominio)
        self.assertTrue(linhas)
        return f"{linhas[0]['balanco_id']}|{linhas[0]['linha_id']}"

    def test_uma_despesa_paga_um_item_so(self):
        primeiro = criar_item(self.ata, tipo=TipoItemAta.FINANCEIRA, numero=1)
        segundo = criar_item(self.ata, tipo=TipoItemAta.FINANCEIRA, numero=2)
        chave = self._chave_da_despesa()
        services.ligar_pagamentos(
            item=primeiro, selecionados=[chave], usuario=self.gestao
        )
        self.assertEqual(primeiro.vinculos_de_pagamento.count(), 1)
        with self.assertRaises(services.ErroDeGovernanca):
            services.ligar_pagamentos(
                item=segundo, selecionados=[chave], usuario=self.gestao
            )
        self.assertEqual(segundo.vinculos_de_pagamento.count(), 0)

    def test_criar_demanda_liga_as_duas_pontas_e_grava_historico(self):
        item = criar_item(self.ata, tipo=TipoItemAta.ENCAMINHAMENTO, numero=1)
        demanda = services.criar_demanda_do_item(item=item, criado_por=self.gestao)
        item.refresh_from_db()
        self.assertEqual(item.demanda_id, demanda.pk)
        self.assertEqual(demanda.titulo, item.resumo)
        self.assertTrue(
            item.historico.filter(texto__icontains="Demanda criada").exists()
        )


class AtasViewTests(TestCase):
    """Quem entra na tela de atas e o que ela mostra."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _url(self, nome, **kwargs):
        base = reverse(f"governanca:{nome}", kwargs=kwargs)
        return f"{base}?condominio={self.condominio.pk}"

    def test_a_tela_abre_para_quem_responde_pelo_condominio(self):
        resposta = self.client.get(self._url("atas"))
        self.assertEqual(resposta.status_code, 200)

    def test_a_conferencia_mostra_a_pauta_sem_deliberacao(self):
        ata = criar_ata(
            self.condominio,
            self.gestao,
            assunto="Assembleia",
            pauta="Aprovar orçamento\nContratar portaria",
        )
        criar_item(ata, numero=1, pauta_numero=1)
        resposta = self.client.get(self._url("conferir_ata", pk=ata.pk))
        self.assertEqual(resposta.status_code, 200)
        # A segunda linha da pauta não tem item: a tela avisa.
        self.assertContains(resposta, "Sem deliberação registrada")

    def test_referencia_sem_ata_conta_entre_as_citadas(self):
        ata = criar_ata(self.condominio, self.gestao)
        criar_item(
            ata,
            numero=1,
            tipo=TipoItemAta.REFERENCIA,
            ata_citada_texto="Ata de 2019 não localizada",
        )
        self.assertEqual(atas.contadores(self.condominio)["citadas_nao_localizadas"], 1)
        resposta = self.client.get(
            f"{self._url('decisoes')}&aba=citadas"
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Ata de 2019 não localizada")

    def test_a_supervisora_le_mas_nao_escreve(self):
        outro = criar_pessoa("super@exemplo.test", "Pessoa Supervisão")
        criar_vinculo(outro, self.condominio, papel=Papel.SUPERVISORA)
        self.client.force_login(outro)
        self.assertEqual(self.client.get(self._url("atas")).status_code, 200)
        resposta = self.client.post(
            self._url("criar_ata"),
            {"tipo": TipoAta.AGO, "data": "2026-03-10", "assunto": "Teste"},
        )
        self.assertEqual(resposta.status_code, 403)

    def test_o_morador_nao_ve_a_tela(self):
        self.client.logout()
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )
        self.assertEqual(self.client.get(self._url("atas")).status_code, 404)


class AssembleiaSecaoTests(TestCase):
    """A seção nova da assembleia mostra o que ficou pendente, sem nomes."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.responsavel = criar_pessoa(
            "responsavel@exemplo.test", "Pessoa Responsável Secreta"
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _url(self):
        return f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}"

    def test_a_secao_lista_a_decisao_sem_nomear_pessoas(self):
        ata = criar_ata(self.condominio, self.gestao, assunto="Assembleia")
        criar_item(
            ata,
            numero=1,
            resumo="Trocar o portão da garagem",
            responsavel=self.responsavel,
            responsavel_ata="Fulano de Tal",
        )
        resposta = self.client.get(self._url())
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "O que já foi decidido e ainda falta")
        self.assertContains(resposta, "Trocar o portão da garagem")
        self.assertNotContains(resposta, "Pessoa Responsável Secreta")
        self.assertNotContains(resposta, "Fulano de Tal")

    def test_a_secao_nao_mostra_item_ja_concluido(self):
        ata = criar_ata(self.condominio, self.gestao, assunto="Assembleia")
        criar_item(
            ata,
            numero=1,
            tipo=TipoItemAta.REGRA,
            resumo="Regra que já vale",
        )
        resposta = self.client.get(self._url())
        self.assertNotContains(resposta, "Regra que já vale")
