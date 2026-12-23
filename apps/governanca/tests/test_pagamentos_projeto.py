"""O "Pago" da etapa e da entrega do projeto.

A coluna "Pago" da grade é a soma dos vínculos do balanço com aquele item — e o
pago da etapa soma também as suas entregas. A seção "Pagamentos" mostra as
linhas ligadas, no lugar, sem uma tela a mais. Sem vínculo, a coluna fica com o
traço discreto. Estes testes travam essa régua.
"""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.balancos import vinculos
from apps.balancos.tests.apoio import (
    criar_balanco_confirmado,
    id_da_linha,
    linha_de_despesa,
)
from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.condominios.constants import Papel
from apps.governanca.constants import TipoItemProjeto
from apps.governanca.models import Projeto, ProjetoItem


class PagoDoProjetoTests(TestCase):
    """A coluna e a seção "Pagamentos" da etapa e da entrega."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("pessoa@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.projeto = Projeto.objects.create(
            condominio=cls.condominio, nome="AVCB", criado_por=cls.gestao
        )
        cls.etapa = ProjetoItem.objects.create(
            projeto=cls.projeto,
            tipo=TipoItemProjeto.ETAPA,
            nome="Escada pressurizada",
        )
        cls.entrega = ProjetoItem.objects.create(
            projeto=cls.projeto,
            parent=cls.etapa,
            tipo=TipoItemProjeto.ENTREGA,
            nome="Laudo da pressurização",
            valor_previsto=Decimal("1200.00"),
        )
        cls.url = reverse("projetos:detalhe", args=[cls.projeto.pk])

    def setUp(self):
        self.client.force_login(self.gestao)

    def _abrir(self):
        resposta = self.client.get(self.url)
        self.assertEqual(resposta.status_code, 200)
        return resposta

    def _ligar(self, item, descricao, valor):
        balanco = criar_balanco_confirmado(
            self.condominio,
            self.gestao,
            linha_de_despesa(descricao, valor),
        )
        return vinculos.criar_vinculo(
            balanco=balanco,
            linha_id=id_da_linha(balanco, descricao),
            descricao=descricao,
            valor=Decimal(valor),
            competencia=balanco.competencia,
            projeto_item=item,
            usuario=self.gestao,
        )

    def _pago_da_etapa(self, resposta):
        return resposta.context["etapas"][0]["pago_texto"]

    def _pago_da_entrega(self, resposta):
        return resposta.context["etapas"][0]["entregas"][0]["pago_texto"]

    def test_sem_vinculo_o_pago_fica_em_branco(self):
        resposta = self._abrir()

        self.assertEqual(self._pago_da_entrega(resposta), "")
        self.assertEqual(self._pago_da_etapa(resposta), "")

    def test_pago_da_entrega_vem_dos_vinculos(self):
        self._ligar(self.entrega, "Serviço de pressurização", "1200.00")

        resposta = self._abrir()

        self.assertEqual(self._pago_da_entrega(resposta), "R$ 1.200,00")

    def test_pago_da_etapa_soma_as_entregas(self):
        self._ligar(self.entrega, "Serviço de pressurização", "1200.00")

        resposta = self._abrir()

        # A etapa não tem vínculo próprio, mas soma o que a entrega recebeu.
        self.assertEqual(self._pago_da_etapa(resposta), "R$ 1.200,00")

    def test_a_secao_lista_a_linha_ligada(self):
        self._ligar(self.entrega, "Serviço de pressurização", "1200.00")

        html = self._abrir().content.decode()

        self.assertIn(f'id="pagamentos-{self.entrega.pk}"', html)
        self.assertIn("eithra-pagamentos", html)
        self.assertIn("Serviço de pressurização", html)
        self.assertIn("10/2026", html)
