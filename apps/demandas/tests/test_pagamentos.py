"""O "Pago" da demanda e o que fica na manutenção que ela gerou.

O balanço liga a linha à demanda ou à manutenção que nasceu dela — nunca aos
dois. O "Pago" da demanda é só o que se ligou a ela; o que se ligou à manutenção
aparece à parte, como "Pago na manutenção", para o dinheiro não contar duas
vezes. Estes testes travam essa régua.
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
from apps.condominios.constants import Papel
from apps.demandas.models import Demanda
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.manutencoes.services import criar_manutencao


class PagoDaDemandaTests(TestCase):
    """O quadrinho "Pago" e o "Pago na manutenção" do detalhe da demanda."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Fernanda")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.demanda = Demanda.objects.create(
            condominio=cls.condominio,
            criado_por=cls.gestao,
            titulo="Bomba de recalque com vazamento",
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _abrir(self):
        resposta = self.client.get(
            reverse("demandas:detalhe", args=[self.demanda.pk])
        )
        self.assertEqual(resposta.status_code, 200)
        return resposta.content.decode()

    def _ligar(self, descricao, valor, **alvo):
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
            usuario=self.gestao,
            **alvo,
        )

    def test_sem_vinculo_nao_ha_quadrinho_pago(self):
        html = self._abrir()

        self.assertNotIn('eithra-doc-fato-rotulo">Pago</div>', html)
        self.assertIn("Nenhum pagamento do balanço ligado ainda.", html)

    def test_pagamento_ligado_direto_a_demanda_e_o_pago(self):
        self._ligar("Peça da bomba", "300.00", demanda=self.demanda)

        html = self._abrir()

        self.assertIn('eithra-doc-fato-rotulo">Pago</div>', html)
        self.assertIn("R$ 300,00", html)
        self.assertIn("Peça da bomba", html)

    def test_pagamento_na_manutencao_nao_conta_na_demanda(self):
        manutencao = criar_manutencao(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Trocar a bomba",
            demanda_origem=self.demanda,
        )
        self._ligar("Serviço", "500.00", manutencao=manutencao)

        html = self._abrir()

        # A demanda não ganha quadrinho "Pago": o dinheiro está na manutenção.
        self.assertNotIn('eithra-doc-fato-rotulo">Pago</div>', html)
        # E o detalhe diz onde ele está, como linha à parte — sem somar de novo.
        self.assertIn("Pago na manutenção", html)
        self.assertIn("Trocar a bomba", html)
        self.assertIn("R$ 500,00", html)
