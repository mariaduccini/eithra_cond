"""A tela "Prédio › Automações" e a linha que ela põe no painel.

O que se trava aqui: só quem responde pelo condomínio — síndica e administradora
— abre a tela e vê o atalho no prédio; operacional, portaria e morador recebem
403. A tela mostra a falha da última execução e o "Nunca rodou" de quem ainda não
rodou. E o painel da síndica ganha uma linha só quando a tarefa parou ou falhou —
nada aparece quando está tudo em dia, e quem não responde pelo prédio nunca a vê.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.core.models import ExecucaoAgendada
from apps.core.painel import precisa_de_voce
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)


class BaseDasAutomacoesTests(TestCase):
    """Um condomínio e a gestão que responde por ele."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.sindica = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.sindica, self.condominio, Papel.SINDICA)
        self.administradora = criar_pessoa("admin@exemplo.test", "Administradora")
        criar_vinculo(self.administradora, self.condominio, Papel.ADMINISTRADORA)

    def automacao_parada(self):
        """Uma tarefa diária cuja última execução foi há dez dias."""
        return ExecucaoAgendada.objects.create(
            tarefa="inspecionar_predio",
            inicio=timezone.now() - timedelta(days=10),
        )


class TelaDasAutomacoesTests(BaseDasAutomacoesTests):
    """A tela que responde "o sistema está rodando?"."""

    def test_sindica_abre_a_tela(self):
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("core:automacoes"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Automações")
        self.assertContains(resposta, "Inspetor do prédio")

    def test_administradora_abre_a_tela(self):
        self.client.force_login(self.administradora)
        resposta = self.client.get(reverse("core:automacoes"))
        self.assertEqual(resposta.status_code, 200)

    def test_tarefa_que_nunca_rodou_mostra_o_aviso(self):
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("core:automacoes"))
        self.assertContains(resposta, "Nunca rodou")

    def test_falha_da_ultima_execucao_aparece(self):
        ExecucaoAgendada.objects.create(
            tarefa="verificar_backup", sucesso=False, mensagem="sem pacote"
        )
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("core:automacoes"))
        self.assertContains(resposta, "Falhou")
        self.assertContains(resposta, "sem pacote")

    def test_operacional_porteiro_e_morador_recebem_403(self):
        for papel in (Papel.OPERACIONAL, Papel.PORTEIRO, Papel.MORADOR):
            with self.subTest(papel=papel):
                pessoa = criar_pessoa(f"{papel}@exemplo.test", str(papel))
                criar_vinculo(pessoa, self.condominio, papel)
                self.client.force_login(pessoa)
                resposta = self.client.get(reverse("core:automacoes"))
                self.assertEqual(resposta.status_code, 403)

    def test_a_tela_do_predio_traz_o_atalho_para_a_gestao(self):
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("core:predio"))
        self.assertContains(resposta, reverse("core:automacoes"))


class LinhaDoPainelTests(BaseDasAutomacoesTests):
    """A linha única que o painel acrescenta quando algo para ou falha."""

    def _automacoes(self, usuario):
        return [
            linha
            for linha in precisa_de_voce(usuario, self.condominio, self.hoje)
            if linha["tipo"] == "Automação"
        ]

    def test_automacao_parada_entra_na_lista(self):
        self.automacao_parada()
        linhas = self._automacoes(self.sindica)
        self.assertEqual(len(linhas), 1)
        self.assertIn("Automação parada", linhas[0]["titulo"])
        self.assertEqual(linhas[0]["url"], reverse("core:automacoes"))

    def test_tudo_em_dia_nao_traz_linha_de_automacao(self):
        self.assertEqual(self._automacoes(self.sindica), [])

    def test_quem_nao_responde_pelo_predio_nao_ve_a_linha(self):
        supervisora = criar_pessoa("supervisora@exemplo.test", "Supervisão")
        criar_vinculo(supervisora, self.condominio, Papel.SUPERVISORA)
        self.automacao_parada()
        self.assertEqual(self._automacoes(supervisora), [])

    def test_a_home_mostra_a_automacao_parada(self):
        self.automacao_parada()
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("core:home"))
        self.assertContains(resposta, "Automação parada")

    def test_a_home_nao_fala_de_automacao_quando_esta_tudo_em_dia(self):
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("core:home"))
        self.assertNotContains(resposta, "Automação parada")
