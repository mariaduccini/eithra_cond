"""O comando do Agendador: roda as regras em cada condomínio ativo.

É a casca fina do que a tarefa da madrugada dispara. Com ``--sem-ia`` a rodada é
só de regras; sem a opção, cada inspeção recebe também o resumo da IA local. A
IA nunca é chamada de verdade aqui: o transporte é substituído.
"""
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase

from apps.condominios.constants import Papel
from apps.inspecao.models import InspecaoPredio, OrigemInspecao
from apps.inspecao.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_tipo_documento,
    criar_vinculo,
)

TRANSPORTE = "apps.inspecao.ia.llm.pedir_json_para"


class ComandoTests(TestCase):
    """O comando confere os condomínios ativos e respeita ``--sem-ia``."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        criar_tipo_documento(self.condominio, "AVCB")

    def test_roda_com_sem_ia_e_nao_chama_o_transporte(self):
        with patch(TRANSPORTE) as transporte:
            call_command("inspecionar_predio", "--sem-ia", stdout=StringIO())

        transporte.assert_not_called()
        inspecao = InspecaoPredio.objects.get(condominio=self.condominio)
        self.assertEqual(inspecao.origem, OrigemInspecao.AGENDADA)
        self.assertTrue(
            self.condominio.achados_do_inspetor.filter(situacao="aberto").exists()
        )

    def test_sem_a_opcao_pede_o_resumo_a_ia(self):
        resposta = {"resumo": "Há um documento em falta.", "ordem": [], "perguntas": []}

        with patch(TRANSPORTE, return_value=resposta):
            call_command("inspecionar_predio", stdout=StringIO())

        inspecao = InspecaoPredio.objects.get(condominio=self.condominio)
        self.assertEqual(inspecao.resumo_ia, "Há um documento em falta.")
