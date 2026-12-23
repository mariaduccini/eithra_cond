"""Juntar reclamações sobre a mesma coisa numa demanda só.

Quando mais de um morador reclama do mesmo problema — o mesmo lugar, a mesma
natureza —, o relato novo não abre outra demanda: vira um pedido da que já está
aberta. Todos recebem o retorno, e o nome de um morador nunca aparece para o
outro. O casamento é por lugar e categoria, com o título só desempatando: nada
de IA. Nenhum dado real entra aqui — nomes e títulos são de teste.
"""
from django.test import TestCase
from django.urls import reverse

from apps.comunidade.tests.apoio import criar_pessoa_da_comunidade
from apps.condominios.constants import Papel
from apps.demandas.constants import StatusDemanda, TipoProblema
from apps.demandas.models import AcompanhamentoMorador, Demanda, PedidoAgrupado
from apps.demandas.services import agrupar_pedido, criar_demanda, demandas_parecidas
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)


class BaseDoAgrupamento(TestCase):
    """Uma gestão, um lugar e dois moradores no mesmo condomínio."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.local = criar_local(cls.condominio, "Garagem")
        cls.morador = criar_pessoa_da_comunidade(
            cls.condominio,
            nome="Joana Moradora",
            whatsapp="11999990000",
            aceita_avisos_whatsapp=True,
        )
        cls.outro = criar_pessoa_da_comunidade(
            cls.condominio,
            nome="Carlos Vizinho",
            whatsapp="11888880000",
            aceita_avisos_whatsapp=True,
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _demanda(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Vazamento na garagem",
            "local": self.local,
            "tipo_problema": TipoProblema.VAZAMENTO,
        }
        base.update(campos)
        return criar_demanda(**base)


class CasamentoTests(BaseDoAgrupamento):
    """O casamento é por lugar e categoria — determinístico, sem IA."""

    def test_mesma_categoria_e_local_sugerem(self):
        existente = self._demanda()

        parecidas = demandas_parecidas(
            condominio=self.condominio,
            local=self.local,
            tipo_problema=TipoProblema.VAZAMENTO,
            titulo="Água escorrendo na garagem",
        )

        self.assertEqual(parecidas, [existente])

    def test_local_diferente_nao_sugere(self):
        cobertura = criar_local(self.condominio, "Cobertura")
        self._demanda()  # na garagem

        parecidas = demandas_parecidas(
            condominio=self.condominio,
            local=cobertura,
            tipo_problema=TipoProblema.VAZAMENTO,
            titulo="Água na cobertura",
        )

        self.assertEqual(parecidas, [])

    def test_categoria_diferente_nao_sugere(self):
        self._demanda()

        parecidas = demandas_parecidas(
            condominio=self.condominio,
            local=self.local,
            tipo_problema=TipoProblema.ELETRICA,
            titulo="Luz piscando na garagem",
        )

        self.assertEqual(parecidas, [])

    def test_sem_local_ou_sem_categoria_nao_sugere(self):
        self._demanda()

        self.assertEqual(
            demandas_parecidas(
                condominio=self.condominio,
                local=None,
                tipo_problema=TipoProblema.VAZAMENTO,
            ),
            [],
        )
        self.assertEqual(
            demandas_parecidas(
                condominio=self.condominio,
                local=self.local,
                tipo_problema="",
            ),
            [],
        )


class JuntarPelaRevisaoTests(BaseDoAgrupamento):
    """A revisão oferece juntar, e "É a mesma" não cria demanda nova."""

    def _dados_da_revisao(self, **extra):
        dados = {
            "condominio": str(self.condominio.pk),
            "relato": "Está vazando água de novo na garagem.",
            "titulo": "Vazamento na garagem",
            "local": str(self.local.pk),
            "tipo_problema": TipoProblema.VAZAMENTO,
            "wizard": "informacoes",
        }
        dados.update(extra)
        return dados

    def test_a_revisao_mostra_a_demanda_parecida(self):
        existente = self._demanda()

        resposta = self.client.post(reverse("demandas:criar"), self._dados_da_revisao())

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(
            [item["id"] for item in resposta.context["parecidas"]],
            [str(existente.pk)],
        )

    def test_e_a_mesma_nao_cria_demanda_e_liga_o_pedido(self):
        existente = self._demanda()

        resposta = self.client.post(
            reverse("demandas:criar"),
            self._dados_da_revisao(wizard="revisao", agrupar=str(existente.pk)),
        )

        self.assertEqual(resposta.status_code, 302)
        # Só a demanda original: o relato novo virou pedido dela.
        self.assertEqual(Demanda.objects.count(), 1)
        pedido = PedidoAgrupado.objects.get()
        self.assertEqual(pedido.demanda, existente)
        self.assertIn("vazando água", pedido.relato)

    def test_registrar_demanda_abre_uma_nova(self):
        self._demanda()

        resposta = self.client.post(
            reverse("demandas:criar"), self._dados_da_revisao(wizard="revisao")
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(Demanda.objects.count(), 2)
        self.assertFalse(PedidoAgrupado.objects.exists())


class ContagemEDetalheTests(BaseDoAgrupamento):
    """O detalhe conta para a gestão quem pediu — e só para ela."""

    def _com_dois_pedidos(self):
        existente = self._demanda(solicitante=self.morador)
        agrupar_pedido(
            demanda=existente,
            usuario=self.gestao,
            relato="Também está vazando aqui.",
            solicitante=self.outro,
        )
        return existente

    def test_o_detalhe_mostra_pedido_por_n_moradores(self):
        existente = self._com_dois_pedidos()

        resposta = self.client.get(reverse("demandas:detalhe", args=[existente.pk]))

        self.assertContains(resposta, "Pedido por 2 moradores")
        self.assertContains(resposta, "Joana Moradora")
        self.assertContains(resposta, "Carlos Vizinho")

    def test_o_aviso_oferece_todos_os_solicitantes(self):
        existente = self._com_dois_pedidos()

        resposta = self.client.get(
            reverse("demandas:detalhe", args=[existente.pk]) + "?aba=historico&aviso=1"
        )

        nomes = {item["nome"] for item in resposta.context["painel_do_aviso"]["moradores"]}
        self.assertEqual(nomes, {"Joana Moradora", "Carlos Vizinho"})

    def test_o_morador_nunca_ve_o_nome_dos_outros(self):
        existente = self._com_dois_pedidos()
        acompanhamento = AcompanhamentoMorador.objects.create(
            demanda=existente, pessoa=self.morador, criado_por=self.gestao
        )

        resposta = self.client.get(
            reverse("demandas:acompanhar_publico", args=[acompanhamento.token])
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertNotContains(resposta, "Carlos Vizinho")


class DemandaEncerradaNaoSugereTests(BaseDoAgrupamento):
    """Demanda concluída é passado: o relato novo pede registro próprio."""

    def test_demanda_concluida_nao_aparece_como_parecida(self):
        existente = self._demanda()
        existente.status = StatusDemanda.CONCLUIDA
        existente.concluido_em = existente.criado_em
        existente.save()

        parecidas = demandas_parecidas(
            condominio=self.condominio,
            local=self.local,
            tipo_problema=TipoProblema.VAZAMENTO,
            titulo="Vazamento na garagem",
        )

        self.assertEqual(parecidas, [])
