"""70 — assembleia para o telão: sem unidade, contas separadas dos grupos,
plano em cartões e o prédio hoje. Dados genéricos, nunca reais."""
from decimal import Decimal

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import entrar_como
from apps.condominios.constants import Papel
from apps.demandas.models import Demanda
from apps.governanca.assembleia_tela import plano_em_grupos, sem_unidade, separar_saldos
from apps.governanca.constants import ClasseProjeto
from apps.governanca.models import Projeto
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class SemUnidadeTests(SimpleTestCase):
    def test_tira_o_apartamento(self):
        self.assertEqual(sem_unidade("Vazamento 301"), "Vazamento em apartamento")
        self.assertEqual(sem_unidade("Vazamento no apto 1202"), "Vazamento em apartamento")
        self.assertEqual(sem_unidade("Infiltração unidade 803 e 903"), "Infiltração em apartamento")

    def test_nao_mexe_em_norma_ano_nem_quantidade(self):
        for texto in ("Inspeção predial (NBR 16747)", "Pintura 2025", "Troca 110 lâmpadas", "AVCB 2ª etapa"):
            self.assertEqual(sem_unidade(texto), texto)


class SepararSaldosTests(SimpleTestCase):
    def test_contas_e_grupos(self):
        dinheiro = {"caixa": "R$ 300,00", "saldos": [
            {"nome": "C Corrente Banco X", "valor": "R$ 100,00", "negativo": False},
            {"nome": "CDB Fácil", "valor": "R$ 200,00", "negativo": False},
            {"nome": "ORDINARIA", "valor": "−R$ 50,00", "negativo": True},
        ]}
        lido = separar_saldos(dinheiro)
        self.assertEqual([c["nome"] for c in lido["contas"]], ["C Corrente Banco X", "CDB Fácil"])
        self.assertEqual([g["nome"] for g in lido["grupos"]], ["ORDINARIA"])
        self.assertFalse(lido["contas_nao_fecham"])

    def test_sem_dinheiro_volta_none(self):
        self.assertIsNone(separar_saldos(None))


class PlanoEmGruposTests(SimpleTestCase):
    def test_sem_valor_recolhe_so_fora_de_critica_e_necessaria(self):
        linhas = [
            {"id": 1, "classe_titulo": "Crítica", "borda": "danger", "sem_valor": True},
            {"id": 2, "classe_titulo": "Melhoria", "borda": "", "sem_valor": True},
            {"id": 3, "classe_titulo": "Melhoria", "borda": "", "sem_valor": False},
        ]
        critica, melhoria = plano_em_grupos(linhas)
        self.assertEqual([i["id"] for i in critica["itens"]], [1])
        self.assertEqual([i["id"] for i in melhoria["itens"]], [3])
        self.assertEqual([i["id"] for i in melhoria["recolhidos"]], [2])


class TelaDaAssembleia70Tests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.5"))
        preencher(self.condominio, self.gestao, 12, receita=1000, despesa=800)

    def _get(self):
        return self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")

    def test_nome_do_projeto_sai_sem_unidade(self):
        Projeto.objects.create(condominio=self.condominio, nome="Vazamento 301",
                               classe=ClasseProjeto.PEDIDO, criado_por=self.gestao)
        resposta = self._get()
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Vazamento em apartamento")
        self.assertNotContains(resposta, "Vazamento 301")

    def test_predio_hoje_e_escolher_aparecem_para_a_gestao(self):
        resposta = self._get()
        self.assertContains(resposta, "data-eithra-pendencias")
        self.assertContains(resposta, "data-eithra-pode-escolher")
        self.assertContains(resposta, "Escolher o que mostrar")
        self.assertContains(resposta, 'id="assembleia-taxa"')

    def test_sugestao_da_gestao_entra_sem_o_selo_de_morador(self):
        # A seção 3 lista o que a gestão marcou para o plano, venha de morador
        # ou não. Aberta pela gestão (sem solicitante, origem não-morador), a
        # linha aparece — mas sem o selo "de morador".
        Demanda.objects.create(
            condominio=self.condominio,
            titulo="Revisar o contrato de portaria",
            criado_por=self.gestao,
            sugestao_para_plano=True,
            assunto_do_plano="Contrato de portaria",
        )
        conteudo = self._get().content.decode()
        secao = conteudo.split('id="assembleia-pedidos"', 1)[1].split(
            "assembleia-decidido", 1
        )[0]
        self.assertIn("Sugestões para o plano", secao)
        self.assertIn("Contrato de portaria", secao)
        self.assertIn("1 demanda", secao)
        self.assertNotIn("eithra-chip--teal", secao)
