"""66 — o desenho acende o andar e o nível com demanda; a lateral põe a demanda primeiro."""
from apps.core.predio import niveis_do_predio
from apps.core.predio_desenho import preparar_para_o_desenho
from apps.core.tests.test_predio import BaseDoPredioTests
from apps.demandas.constants import PrioridadeDemanda, StatusDemanda
from apps.demandas.services import alterar_status


class DesenhoDasDemandasTests(BaseDoPredioTests):
    def leitura(self):
        leitura = niveis_do_predio(self.condominio, hoje=self.hoje)
        preparar_para_o_desenho(leitura, self.condominio, hoje=self.hoje)
        return leitura

    def test_andar_com_demanda_acende_so_o_andar(self):
        self.demanda(self.local("2º andar"))
        baixos = self.leitura().niveis["baixos"]
        self.assertEqual(baixos["andares_tom"], {"2": "aberta"})
        self.assertEqual(baixos["selo"]["texto"], "1 aberta")

    def test_urgente_vence_aberta_no_selo(self):
        self.demanda(self.local("G4 · Bombas"), prioridade=PrioridadeDemanda.URGENTE)
        self.demanda(self.local("G4 · Reservatório"))
        g4 = self.leitura().niveis["g4"]
        self.assertEqual(g4["selo"]["tom"], "urgente")
        self.assertEqual(g4["selo"]["texto"], "1 urgente · 1")
        self.assertEqual(g4["agora"][0]["tom"], "urgente")

    def test_preventiva_vencida_nao_vira_selo(self):
        self.plano(self.local("G2 · Gerador"), dias=-5)
        g2 = self.leitura().niveis["g2"]
        self.assertIsNone(g2["selo"])
        self.assertEqual(g2["vencidas"], 1)

    def test_tela_mostra_selo_contorno_e_demanda_no_alto(self):
        self.demanda(self.local("2º andar"))
        resposta = self.get_predio(self.gestao)
        self.assertContains(resposta, 'class="destaque destaque-aberta"')
        self.assertContains(resposta, 'class="selo selo-aberta"')
        self.assertContains(resposta, "eithra-predio-demanda--aberta")

    def test_meio_do_selo_e_inteiro(self):
        from apps.core.predio_desenho import selo
        self.assertIsInstance(selo(1, 0)["meio"], int)

    def test_selo_conta_urgentes_e_abertas(self):
        local = self.local("1º andar")
        for _ in range(2):
            self.demanda(local, prioridade=PrioridadeDemanda.URGENTE)
        for _ in range(3):
            self.demanda(local)
        baixos = self.leitura().niveis["baixos"]
        self.assertEqual(baixos["selo"]["texto"], "2 urgentes · 3")
        self.assertEqual(baixos["selo"]["tom"], "urgente")

    def test_selo_de_um_tipo_so(self):
        for andar in ("2º andar", "3º andar", "4º andar"):
            self.demanda(self.local(andar))
        self.demanda(self.local("G4 · Bombas"), prioridade=PrioridadeDemanda.URGENTE)
        leitura = self.leitura()
        self.assertEqual(leitura.niveis["baixos"]["selo"]["texto"], "3 abertas")
        self.assertEqual(leitura.niveis["g4"]["selo"]["texto"], "1 urgente")

    def test_nivel_so_com_compra_nao_tem_selo(self):
        compra = self.demanda(self.local("G2 · Gerador"), compra=True)
        g2 = self.leitura().niveis["g2"]
        self.assertIsNone(g2["selo"])
        self.assertEqual(g2["status"], "ok")
        self.assertEqual(g2["agora"], [])
        self.assertEqual([d["pk"] for d in g2["para_comprar"]], [compra.pk])

    def test_compra_urgente_nao_pinta_o_nivel(self):
        self.demanda(
            self.local("G3 · Lavanderia"),
            prioridade=PrioridadeDemanda.URGENTE,
            compra=True,
        )
        g3 = self.leitura().niveis["g3"]
        self.assertEqual(g3["status"], "ok")
        self.assertIsNone(g3["selo"])
        self.assertEqual(len(g3["para_comprar"]), 1)

    def test_concluir_uma_aberta_muda_o_texto_do_selo(self):
        playground = self.local("Playground")
        self.demanda(playground, prioridade=PrioridadeDemanda.URGENTE)
        aberta = self.demanda(playground)
        self.assertEqual(
            self.leitura().niveis["playground"]["selo"]["texto"], "1 urgente · 1"
        )
        alterar_status(
            demanda=aberta,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )
        self.assertEqual(
            self.leitura().niveis["playground"]["selo"]["texto"], "1 urgente"
        )

    def test_contagem_do_local_nao_conta_compra(self):
        local = self.local("1º andar")
        self.demanda(local)
        self.demanda(local, compra=True)
        baixos = self.leitura().niveis["baixos"]
        registro = next(r for r in baixos["locais"] if r["pk"] == local.pk)
        self.assertEqual(registro["qtd_demandas"], 1)
        self.assertEqual(len(baixos["agora"]), 1)

    def test_icones_do_desenho_tem_nome(self):
        resposta = self.get_predio(self.gestao)
        self.assertContains(resposta, 'class="icone-alvo" data-nivel="g3"')
        self.assertContains(resposta, "<title>Lavanderia</title>")
