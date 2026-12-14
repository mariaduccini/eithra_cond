"""66 — o desenho acende o andar e o nível com demanda; a lateral põe a demanda primeiro."""
from apps.core.predio import niveis_do_predio
from apps.core.predio_desenho import preparar_para_o_desenho
from apps.core.tests.test_predio import BaseDoPredioTests
from apps.demandas.constants import PrioridadeDemanda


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
        self.assertEqual(g4["selo"]["texto"], "1 urgente")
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

    def test_icones_do_desenho_tem_nome(self):
        resposta = self.get_predio(self.gestao)
        self.assertContains(resposta, 'class="icone-alvo" data-nivel="g3"')
        self.assertContains(resposta, "<title>Lavanderia</title>")
