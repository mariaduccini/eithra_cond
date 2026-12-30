"""As automações agendadas: o registro, o helper e as leituras.

O que se trava aqui: cada tarefa do registro é única e nomeada; o helper grava o
resultado certo da rodada — sucesso com os itens, falha com a mensagem curta — e
apaga o histórico com mais de 90 dias; a leitura do resumo marca como atrasada a
tarefa que passou de uma vez e meia a frequência (e nunca a desligada); e o
painel da síndica só recebe a tarefa ligada que parou ou falhou.

Nada aqui dispara comando de verdade nem toca a rede: o helper grava direto no
banco de teste, e as leituras só olham o que foi gravado.
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.core.automacoes import (
    TAREFAS_AGENDADAS,
    automacoes_com_problema,
    limpar_execucoes_antigas,
    registrar_execucao,
    resumo_das_automacoes,
)
from apps.core.models import ExecucaoAgendada


class RegistroDasTarefasTests(TestCase):
    """O registro fechado das tarefas agendáveis."""

    def test_registro_tem_as_doze_tarefas(self):
        self.assertEqual(len(TAREFAS_AGENDADAS), 12)

    def test_cada_tarefa_tem_rotulo_frequencia_e_situacao(self):
        for chave, dados in TAREFAS_AGENDADAS.items():
            self.assertIn("rotulo", dados, chave)
            self.assertGreater(dados["frequencia_minutos"], 0, chave)
            self.assertIn("ativo", dados, chave)

    def test_sincronizar_gmail_esta_desligada(self):
        self.assertFalse(TAREFAS_AGENDADAS["sincronizar_gmail"]["ativo"])

    def test_vision_checar_roda_a_cada_dez_minutos(self):
        self.assertEqual(TAREFAS_AGENDADAS["vision_checar"]["frequencia_minutos"], 10)


class ModeloExecucaoAgendadaTests(TestCase):
    """A linha que cada rodada deixa no banco."""

    def test_guarda_o_resultado_da_rodada(self):
        execucao = ExecucaoAgendada.objects.create(
            tarefa="vision_checar", sucesso=True, itens_processados=3
        )
        self.assertTrue(execucao.sucesso)
        self.assertEqual(execucao.itens_processados, 3)
        self.assertEqual(str(execucao), "vision_checar · ok")
        self.assertEqual(ExecucaoAgendada._meta.verbose_name, "Execução agendada")

    def test_ordena_da_mais_recente_para_a_mais_antiga(self):
        antiga = ExecucaoAgendada.objects.create(
            tarefa="a", inicio=timezone.now() - timedelta(hours=2)
        )
        nova = ExecucaoAgendada.objects.create(tarefa="b", inicio=timezone.now())
        self.assertEqual(list(ExecucaoAgendada.objects.all()), [nova, antiga])


class RegistrarExecucaoTests(TestCase):
    """O helper que os comandos usam para registrar a própria rodada."""

    def test_sucesso_grava_a_execucao_com_os_itens(self):
        with registrar_execucao("limpar_cache_ia") as situacao:
            situacao.itens = 7

        execucao = ExecucaoAgendada.objects.get(tarefa="limpar_cache_ia")
        self.assertTrue(execucao.sucesso)
        self.assertEqual(execucao.itens_processados, 7)
        self.assertIsNotNone(execucao.fim)

    def test_falha_grava_a_mensagem_e_relevanta_o_erro(self):
        with self.assertRaises(ValueError):
            with registrar_execucao("vision_checar"):
                raise ValueError("sem imagem")

        execucao = ExecucaoAgendada.objects.get(tarefa="vision_checar")
        self.assertFalse(execucao.sucesso)
        self.assertIn("sem imagem", execucao.mensagem)

    def test_mensagem_longa_cabe_no_limite_do_campo(self):
        with self.assertRaises(ValueError):
            with registrar_execucao("vision_checar"):
                raise ValueError("x" * 500)

        execucao = ExecucaoAgendada.objects.get(tarefa="vision_checar")
        self.assertLessEqual(len(execucao.mensagem), 200)

    def test_cada_rodada_apaga_execucoes_com_mais_de_noventa_dias(self):
        velha = ExecucaoAgendada.objects.create(
            tarefa="vision_checar", inicio=timezone.now() - timedelta(days=91)
        )
        with registrar_execucao("vision_checar"):
            pass
        self.assertFalse(ExecucaoAgendada.objects.filter(pk=velha.pk).exists())

    def test_limpar_execucoes_antigas_devolve_quantas_sairam(self):
        ExecucaoAgendada.objects.create(
            tarefa="x", inicio=timezone.now() - timedelta(days=100)
        )
        ExecucaoAgendada.objects.create(tarefa="x", inicio=timezone.now())
        self.assertEqual(limpar_execucoes_antigas(), 1)


class ResumoDasAutomacoesTests(TestCase):
    """A leitura que a tela e o painel consomem."""

    def _linha(self, tarefa, agora):
        for linha in resumo_das_automacoes(agora=agora):
            if linha["tarefa"] == tarefa:
                return linha
        self.fail(f"{tarefa} não está no resumo")

    def test_uma_linha_por_tarefa_do_registro(self):
        self.assertEqual(
            len(resumo_das_automacoes()), len(TAREFAS_AGENDADAS)
        )

    def test_tarefa_recente_nao_esta_atrasada(self):
        agora = timezone.now()
        ExecucaoAgendada.objects.create(tarefa="vision_checar", inicio=agora)
        linha = self._linha("vision_checar", agora)
        self.assertFalse(linha["atrasada"])
        self.assertFalse(linha["falhou"])

    def test_tarefa_alem_de_uma_vez_e_meia_a_frequencia_esta_atrasada(self):
        agora = timezone.now()
        # vision_checar roda a cada 10 min; 1,5x = 15 min. Vinte minutos atrás
        # já passou do tolerável.
        ExecucaoAgendada.objects.create(
            tarefa="vision_checar", inicio=agora - timedelta(minutes=20)
        )
        self.assertTrue(self._linha("vision_checar", agora)["atrasada"])

    def test_tarefa_desligada_nunca_esta_atrasada(self):
        agora = timezone.now()
        ExecucaoAgendada.objects.create(
            tarefa="sincronizar_gmail", inicio=agora - timedelta(days=30)
        )
        self.assertFalse(self._linha("sincronizar_gmail", agora)["atrasada"])

    def test_ultima_execucao_falhada_marca_falhou(self):
        agora = timezone.now()
        ExecucaoAgendada.objects.create(
            tarefa="verificar_backup",
            inicio=agora,
            sucesso=False,
            mensagem="sem pacote",
        )
        linha = self._linha("verificar_backup", agora)
        self.assertTrue(linha["falhou"])
        self.assertEqual(linha["mensagem"], "sem pacote")

    def test_tarefa_que_nunca_rodou_aparece_como_nunca(self):
        linha = self._linha("inspecionar_predio", timezone.now())
        self.assertIsNone(linha["ultima"])
        self.assertEqual(linha["ha_quanto"], "nunca")
        self.assertFalse(linha["atrasada"])


class AutomacoesComProblemaTests(TestCase):
    """O recorte que o painel da síndica mostra."""

    def test_tarefa_atrasada_vira_problema_com_a_data(self):
        agora = timezone.now()
        ExecucaoAgendada.objects.create(
            tarefa="inspecionar_predio", inicio=agora - timedelta(days=10)
        )
        problemas = automacoes_com_problema(agora=agora)
        self.assertEqual(len(problemas), 1)
        self.assertIn("Automação parada", problemas[0]["mensagem"])
        self.assertIn(
            TAREFAS_AGENDADAS["inspecionar_predio"]["rotulo"],
            problemas[0]["mensagem"],
        )

    def test_tarefa_com_falha_vira_problema_com_o_motivo(self):
        agora = timezone.now()
        ExecucaoAgendada.objects.create(
            tarefa="verificar_backup",
            inicio=agora,
            sucesso=False,
            mensagem="sem pacote",
        )
        problemas = automacoes_com_problema(agora=agora)
        self.assertEqual(len(problemas), 1)
        self.assertIn("Automação com falha", problemas[0]["mensagem"])
        self.assertIn("sem pacote", problemas[0]["mensagem"])

    def test_tudo_em_dia_nao_tem_problema(self):
        agora = timezone.now()
        ExecucaoAgendada.objects.create(tarefa="vision_checar", inicio=agora)
        ExecucaoAgendada.objects.create(tarefa="verificar_backup", inicio=agora)
        self.assertEqual(automacoes_com_problema(agora=agora), [])

    def test_tarefa_desligada_nao_vira_problema(self):
        agora = timezone.now()
        ExecucaoAgendada.objects.create(
            tarefa="sincronizar_gmail",
            inicio=agora - timedelta(days=30),
            sucesso=False,
            mensagem="desligada",
        )
        self.assertEqual(automacoes_com_problema(agora=agora), [])
