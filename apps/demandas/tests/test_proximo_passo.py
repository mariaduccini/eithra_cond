"""O próximo passo da demanda: o par passo + data que diz o atraso.

Antes a demanda tinha um prazo só, e uma espera nova continuava atrasada mesmo
depois de atualizada. Agora o atraso vem do próximo passo — o nome da espera e
até quando ela vale —, e o prazo antigo é mantido igual à data do passo. Estes
testes travam isso: a migração copia o prazo, o registro espelha, e a novidade
com passo e data passa a mandar na leitura.
"""
from datetime import date, timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.demandas.constants import StatusDemanda, TipoEventoDemanda
from apps.demandas.models import Demanda, HistoricoDemanda
from apps.demandas.services import atualizar_acompanhamento, criar_demanda
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.demandas.views import _situacao_humana


class MigracaoDoPrazoTests(TransactionTestCase):
    """O prazo que já existia vira a data do próximo passo, sem inventar passo."""

    migrate_from = [("demandas", "0030_demanda_fora_de_uso_demanda_fora_de_uso_desde")]
    migrate_to = [
        ("demandas", "0031_demanda_proximo_passo_demanda_proximo_passo_ate_and_more")
    ]

    def test_prazo_vira_proximo_passo_ate(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        antigos = executor.loader.project_state(self.migrate_from).apps
        DemandaAntiga = antigos.get_model("demandas", "Demanda")

        # Condomínio e pessoa vêm do estado atual: só a tabela de demandas volta.
        condominio = criar_condominio("Condomínio antigo")
        pessoa = criar_pessoa("antigo@exemplo.test", "Antigo")
        prazo = date(2026, 1, 5)
        antiga = DemandaAntiga.objects.create(
            condominio_id=condominio.pk,
            criado_por_id=pessoa.pk,
            titulo="Demanda com prazo",
            prazo=prazo,
        )

        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_to)
        novos = executor.loader.project_state(self.migrate_to).apps
        migrada = novos.get_model("demandas", "Demanda").objects.get(pk=antiga.pk)

        self.assertEqual(migrada.proximo_passo_ate, prazo)
        self.assertEqual(migrada.proximo_passo, "")


class BaseDoPassoTests(TestCase):
    """Um condomínio, quem responde por ele e a data de hoje."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _demanda(self, **campos):
        base = {"titulo": "Demanda de teste", "status": StatusDemanda.ABERTA}
        # A leitura usa o próximo passo. Quando o teste fala só do prazo antigo,
        # a data do passo recebe a mesma — no domínio elas andam espelhadas.
        if "prazo" in campos:
            campos.setdefault("proximo_passo_ate", campos["prazo"])
        base.update(campos)
        return Demanda.objects.create(
            condominio=self.condominio, criado_por=self.gestao, **base
        )


class EspelhamentoTests(BaseDoPassoTests):
    """Registrar demanda continua igual: a data informada vira o próximo passo."""

    def test_prazo_do_registro_vira_proximo_passo_ate(self):
        prazo = self.hoje + timedelta(days=5)
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Com prazo",
            prazo=prazo,
        )
        self.assertEqual(demanda.proximo_passo_ate, prazo)
        self.assertEqual(demanda.prazo, prazo)
        self.assertEqual(demanda.proximo_passo, "")


class NovidadeComPassoTests(BaseDoPassoTests):
    """Contar novidade com passo e data grava e tira o "Atrasada"."""

    def test_passo_e_data_gravam_e_tiram_o_atraso(self):
        demanda = self._demanda(prazo=self.hoje - timedelta(days=3))
        antes, _ = _situacao_humana(demanda, self.hoje)
        self.assertEqual(antes, "Atrasada 3 dias")

        novo_ate = self.hoje + timedelta(days=7)
        evento = atualizar_acompanhamento(
            demanda=demanda,
            usuario=self.gestao,
            proximo_passo="Orçamento",
            proximo_passo_ate=novo_ate,
        )
        demanda.refresh_from_db()

        self.assertEqual(demanda.proximo_passo, "Orçamento")
        self.assertEqual(demanda.proximo_passo_ate, novo_ate)
        self.assertEqual(demanda.prazo, novo_ate)
        self.assertEqual(evento.tipo_evento, TipoEventoDemanda.ACOMPANHAMENTO)
        self.assertIn("Agora esperando orçamento até", evento.descricao)

        depois, tom = _situacao_humana(demanda, self.hoje)
        self.assertEqual(depois, f"Esperando orçamento · até {novo_ate.strftime('%d/%m')}")
        self.assertNotEqual(tom, "danger")


class HistoricoSoOMudouTests(BaseDoPassoTests):
    """O histórico só registra o que mudou — reafirmar o vencido também é decisão."""

    def test_data_futura_repetida_nao_gera_evento(self):
        futuro = self.hoje + timedelta(days=5)
        demanda = self._demanda(
            proximo_passo="Peça", proximo_passo_ate=futuro, prazo=futuro
        )
        evento = atualizar_acompanhamento(
            demanda=demanda,
            usuario=self.gestao,
            proximo_passo="Peça",
            proximo_passo_ate=futuro,
        )
        self.assertIsNone(evento)
        self.assertEqual(
            HistoricoDemanda.objects.filter(
                demanda=demanda, tipo_evento=TipoEventoDemanda.ACOMPANHAMENTO
            ).count(),
            0,
        )

    def test_data_vencida_mantida_registra_o_fato(self):
        vencido = self.hoje - timedelta(days=2)
        demanda = self._demanda(
            proximo_passo="Retirada", proximo_passo_ate=vencido, prazo=vencido
        )
        evento = atualizar_acompanhamento(
            demanda=demanda,
            usuario=self.gestao,
            proximo_passo="Retirada",
            proximo_passo_ate=vencido,
        )
        self.assertIsNotNone(evento)
        self.assertEqual(evento.descricao, "Data vencida mantida")


class FraseDoModalTests(BaseDoPassoTests):
    """Data vencida abre o "Contar novidade" com a frase do passo."""

    def test_modal_abre_com_a_frase_do_passo_vencido(self):
        vencido = self.hoje - timedelta(days=2)
        demanda = self._demanda(
            proximo_passo="Retirada", proximo_passo_ate=vencido, prazo=vencido
        )
        resposta = self.client.get(reverse("demandas:detalhe", args=[demanda.pk]))
        self.assertContains(resposta, "Retirada estava previsto para")
        self.assertContains(resposta, "Qual o próximo passo e até quando?")

    def test_sem_passo_a_frase_fala_da_data(self):
        vencido = self.hoje - timedelta(days=2)
        demanda = self._demanda(proximo_passo_ate=vencido, prazo=vencido)
        resposta = self.client.get(reverse("demandas:detalhe", args=[demanda.pk]))
        self.assertContains(resposta, "A data prevista era")
        self.assertContains(resposta, "Até quando agora?")


class ChipEEExibicaoTests(BaseDoPassoTests):
    """O chip Atrasadas e a lista passam a ler o próximo passo."""

    def test_chip_atrasadas_le_o_proximo_passo(self):
        atrasada = self._demanda(
            titulo="Atrasada pelo passo",
            proximo_passo="Entrega",
            proximo_passo_ate=self.hoje - timedelta(days=1),
            # O prazo antigo está longe: o atraso só existe pelo próximo passo.
            prazo=self.hoje + timedelta(days=30),
        )
        self._demanda(
            titulo="Em dia",
            proximo_passo_ate=self.hoje + timedelta(days=3),
            prazo=self.hoje + timedelta(days=3),
        )
        resposta = self.client.get(reverse("demandas:listagem"), {"chip": "atrasadas"})
        conteudo = resposta.content.decode()
        self.assertIn("Atrasada pelo passo", conteudo)
        self.assertNotIn("Em dia", conteudo)
        self.assertEqual(atrasada.proximo_passo, "Entrega")
