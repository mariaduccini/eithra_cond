"""84 — Seção 2 mostra o prédio com as pendências de cada nível e a estrela de sinalizar."""
import uuid
from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_pessoa, criar_vinculo
from apps.condominios.constants import Papel
from apps.core.predio import URGENTE
from apps.governanca.assembleia_tela import predio_para_assembleia
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class PendenciasDoNivelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")

    def test_itens_saem_sem_unidade_e_sem_criticidade(self):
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
        self.assertNotIn("urgente", itens[0])
        self.assertIsInstance(itens[0]["pk"], str)
        self.assertEqual(dados["linhas"][0]["tom"], "atencao")
        self.assertEqual(dados["linhas"][0]["urgentes"], 0)

    def test_desenho_perde_o_vermelho(self):
        nivel = {
            "chave": "g1", "titulo": "Garagem G1", "demandas": [], "status": URGENTE,
            "andares_tom": {}, "selo": {"tom": URGENTE, "texto": "2 urgentes", "y": 40},
            "agora": [{"pk": uuid.uuid4(), "titulo": "A", "tom": URGENTE},
                      {"pk": uuid.uuid4(), "titulo": "B", "tom": URGENTE}],
        }
        leitura = SimpleNamespace(niveis={"g1": nivel}, lista=[nivel])
        predio_para_assembleia(self.condominio, leitura)
        self.assertNotEqual(nivel["status"], URGENTE)
        self.assertNotEqual(nivel["selo"]["tom"], URGENTE)
        self.assertNotIn("urgente", nivel["selo"]["texto"])
        self.assertEqual(nivel["selo"]["y"], 40)

    def test_itens_agrupados_pelo_local(self):
        leitura = SimpleNamespace(niveis={}, lista=[{
            "chave": "playground",
            "titulo": "Playground",
            "demandas": [],
            "agora": [
                {"pk": uuid.uuid4(), "titulo": "Trocar torneira", "tom": "aberta", "onde": "Piscina"},
                {"pk": uuid.uuid4(), "titulo": "Caixa sem espelho", "tom": "aberta", "onde": "Portaria"},
                {"pk": uuid.uuid4(), "titulo": "Sem lugar", "tom": "aberta", "onde": ""},
                {"pk": uuid.uuid4(), "titulo": "Anti derrapante", "tom": "aberta", "onde": "Piscina"},
            ],
        }])
        linha = predio_para_assembleia(self.condominio, leitura)["linhas"][0]
        self.assertEqual([i["onde"] for i in linha["itens"]], ["Piscina", "Piscina", "Portaria", "Outros locais"])
        self.assertEqual(linha["itens"][0]["titulo"], "Anti derrapante")
        self.assertEqual(linha["locais"], "Piscina · Portaria · Outros locais")


class SecaoDoisTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        criar_unidade(cls.condominio, "Ap 1", Decimal("0.5"))
        preencher(cls.condominio, cls.gestao, 3, receita=1000, despesa=800)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_secao_dois_tem_o_predio_e_o_predio_hoje_saiu(self):
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "data-eithra-pendencias")
        self.assertContains(resposta, "eithra-assembleia-pendencias.js")
        self.assertContains(resposta, 'data-eithra-ocultavel="projetos-em-estudo"')
        self.assertNotContains(resposta, 'id="assembleia-predio"')
