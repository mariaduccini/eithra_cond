"""O custo real da manutenção calculado dos balanços.

Quando os balanços já pagaram algo por esta manutenção, o custo real deixa de
ser o número digitado e passa a ser a soma dos vínculos, dita com a nota
"calculado dos balanços". Sem vínculo, vale o que se digitou. A seção
"Pagamentos" mostra as linhas ligadas. Estes testes travam essa régua.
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
from apps.manutencoes.services import criar_manutencao
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)


class CustoRealCalculadoTests(TestCase):
    """O "Custo real" da manutenção: digitado, ou calculado dos balanços."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _manutencao(self, **campos):
        manutencao = criar_manutencao(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Troca da bomba",
            **campos,
        )
        return manutencao

    def _detalhe(self, manutencao):
        resposta = self.client.get(
            reverse("manutencoes:detalhe", args=[manutencao.pk])
        )
        self.assertEqual(resposta.status_code, 200)
        return resposta.content.decode()

    def _ligar(self, manutencao, *linhas):
        """Liga as linhas dadas — (descrição, valor) — num só balanço do mês."""
        balanco = criar_balanco_confirmado(
            self.condominio,
            self.gestao,
            *(linha_de_despesa(descricao, valor) for descricao, valor in linhas),
        )
        for descricao, valor in linhas:
            vinculos.criar_vinculo(
                balanco=balanco,
                linha_id=id_da_linha(balanco, descricao),
                descricao=descricao,
                valor=Decimal(valor),
                competencia=balanco.competencia,
                manutencao=manutencao,
                usuario=self.gestao,
            )
        return balanco

    def test_sem_vinculo_vale_o_custo_digitado(self):
        manutencao = self._manutencao()
        manutencao.custo_real = Decimal("250.00")
        manutencao.save(update_fields=["custo_real"])

        html = self._detalhe(manutencao)

        self.assertIn("R$ 250,00", html)
        self.assertNotIn("calculado dos balanços", html)

    def test_com_vinculo_o_custo_e_a_soma_dos_balancos(self):
        manutencao = self._manutencao()
        manutencao.custo_real = Decimal("999.00")
        manutencao.save(update_fields=["custo_real"])
        self._ligar(
            manutencao,
            ("Peça da bomba", "800.00"),
            ("Mão de obra hidráulica", "200.00"),
        )

        html = self._detalhe(manutencao)

        # O número digitado deixa de mandar: vale a soma dos vínculos.
        self.assertIn("R$ 1.000,00", html)
        self.assertIn("calculado dos balanços", html)
        self.assertNotIn("R$ 999,00", html)

    def test_a_secao_lista_as_linhas_ligadas(self):
        manutencao = self._manutencao()
        self._ligar(manutencao, ("Peça da bomba", "800.00"))

        html = self._detalhe(manutencao)

        self.assertIn("Peça da bomba", html)
        self.assertIn("10/2026", html)

    def test_sem_vinculo_a_secao_avisa_que_esta_vazia(self):
        manutencao = self._manutencao()

        html = self._detalhe(manutencao)

        self.assertIn("Nenhum pagamento do balanço ligado ainda.", html)
