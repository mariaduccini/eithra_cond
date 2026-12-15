"""84 — Seção 2 mostra o prédio com as pendências de cada nível e a estrela de sinalizar."""
import uuid
from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import entrar_como
from apps.condominios.constants import Papel
from apps.core.predio import URGENTE
from apps.governanca.assembleia_tela import predio_para_assembleia
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class PendenciasDoNivelTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")

    def test_itens_saem_sem_unidade_e_com_urgencia(self):
        leitura = SimpleNamespace(niveis={}, lista=[{
            "chave": "g1",
            "titulo": "Garagem G1",
            "demandas": [],
            "agora": [
                {"pk": uuid.uuid4(), "titulo": "Vazamento no 301", "tom": URGENTE},
                {"pk": uuid.uuid4(), "titulo": "Lâmpada queimada", "tom": "aberta"},
            ],
        }])
        dados = predio_para_assembleia(self.condominio, leitura)
        itens = dados["linhas"][0]["itens"]
        self.assertEqual(len(itens), 2)
        self.assertNotIn("301", itens[0]["titulo"])
        self.assertTrue(itens[0]["urgente"])
        self.assertFalse(itens[1]["urgente"])
        self.assertIsInstance(itens[0]["pk"], str)


class SecaoDoisTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        gestao = entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        preencher(self.condominio, gestao, 3, receita=1000, despesa=800)

    def test_secao_dois_tem_o_predio_e_o_predio_hoje_saiu(self):
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "data-eithra-pendencias")
        self.assertContains(resposta, "eithra-assembleia-pendencias.js")
        self.assertContains(resposta, 'data-eithra-ocultavel="projetos-em-estudo"')
        self.assertNotContains(resposta, 'id="assembleia-predio"')
