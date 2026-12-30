"""O próximo passo da manutenção: o par passo + data que diz o atraso.

Antes a manutenção tinha uma data prevista só, e uma espera nova continuava
atrasada mesmo depois de atualizada. Agora o atraso vem do próximo passo — o
nome da espera e até quando ela vale —, e a data prevista é mantida igual à do
passo. Estes testes travam isso: a migração copia a data, o registro espelha, a
novidade com passo e data grava, e a leitura passa a mandar pelo par.
"""
from datetime import date, timedelta

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.manutencoes.constants import StatusManutencao, TipoEventoManutencao
from apps.manutencoes.models import HistoricoManutencao, Manutencao
from apps.manutencoes.services import criar_manutencao, definir_proximo_passo
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.manutencoes.views import _passo_na_tela


class MigracaoDaPrevisaoTests(TransactionTestCase):
    """A data prevista que já existia vira a data do próximo passo."""

    migrate_from = [
        ("manutencoes", "0011_manutencao_fora_de_uso_manutencao_fora_de_uso_desde")
    ]
    migrate_to = [("manutencoes", "0012_manutencao_proximo_passo_and_more")]

    def test_data_prevista_vira_proximo_passo_ate(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_from)
        antigos = executor.loader.project_state(self.migrate_from).apps
        ManutencaoAntiga = antigos.get_model("manutencoes", "Manutencao")

        condominio = criar_condominio("Condomínio antigo")
        pessoa = criar_pessoa("antigo@exemplo.test", "Antigo")
        prevista = date(2026, 1, 8)
        antiga = ManutencaoAntiga.objects.create(
            condominio_id=condominio.pk,
            criado_por_id=pessoa.pk,
            titulo="Serviço com previsão",
            data_prevista=prevista,
        )

        executor = MigrationExecutor(connection)
        executor.migrate(self.migrate_to)
        novos = executor.loader.project_state(self.migrate_to).apps
        migrada = novos.get_model("manutencoes", "Manutencao").objects.get(pk=antiga.pk)

        self.assertEqual(migrada.proximo_passo_ate, prevista)
        self.assertEqual(migrada.proximo_passo, "")


class BaseDoPassoManutencaoTests(TestCase):
    """Um condomínio, a gestão que responde por ele e a data de hoje."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _manutencao(self, **campos):
        base = {"titulo": "Serviço de teste", "status": StatusManutencao.ABERTA}
        if "data_prevista" in campos:
            campos.setdefault("proximo_passo_ate", campos["data_prevista"])
        base.update(campos)
        return Manutencao.objects.create(
            condominio=self.condominio, criado_por=self.gestao, **base
        )


class EspelhamentoManutencaoTests(BaseDoPassoManutencaoTests):
    """Criar manutenção espelha a previsão na data do próximo passo."""

    def test_data_prevista_vira_proximo_passo_ate(self):
        prevista = self.hoje + timedelta(days=4)
        manutencao = criar_manutencao(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Com previsão",
            data_prevista=prevista,
        )
        self.assertEqual(manutencao.proximo_passo_ate, prevista)
        self.assertEqual(manutencao.data_prevista, prevista)
        self.assertEqual(manutencao.proximo_passo, "")


class DefinirProximoPassoTests(BaseDoPassoManutencaoTests):
    """Definir o próximo passo grava o par, espelha e registra só o que mudou."""

    def test_passo_e_data_gravam_e_espelham(self):
        manutencao = self._manutencao(data_prevista=self.hoje - timedelta(days=3))
        novo_ate = self.hoje + timedelta(days=7)
        evento = definir_proximo_passo(
            manutencao, self.gestao, passo="Orçamento", ate=novo_ate
        )
        manutencao.refresh_from_db()

        self.assertEqual(manutencao.proximo_passo, "Orçamento")
        self.assertEqual(manutencao.proximo_passo_ate, novo_ate)
        self.assertEqual(manutencao.data_prevista, novo_ate)
        self.assertEqual(evento.tipo_evento, TipoEventoManutencao.ACOMPANHAMENTO)
        self.assertIn("Agora esperando orçamento até", evento.descricao)
        self.assertEqual(evento.dados_novos["proximo_passo"], "Orçamento")

    def test_data_futura_repetida_nao_gera_evento(self):
        futuro = self.hoje + timedelta(days=5)
        manutencao = self._manutencao(
            proximo_passo="Peça",
            proximo_passo_ate=futuro,
            data_prevista=futuro,
        )
        evento = definir_proximo_passo(
            manutencao, self.gestao, passo="Peça", ate=futuro
        )
        self.assertIsNone(evento)
        self.assertEqual(
            HistoricoManutencao.objects.filter(
                manutencao=manutencao,
                tipo_evento=TipoEventoManutencao.ACOMPANHAMENTO,
            ).count(),
            0,
        )

    def test_data_vencida_mantida_registra_o_fato(self):
        vencido = self.hoje - timedelta(days=2)
        manutencao = self._manutencao(
            proximo_passo="Retirada",
            proximo_passo_ate=vencido,
            data_prevista=vencido,
        )
        evento = definir_proximo_passo(
            manutencao, self.gestao, passo="Retirada", ate=vencido
        )
        self.assertIsNotNone(evento)
        self.assertEqual(evento.descricao, "Data vencida mantida")


class ExibicaoTests(BaseDoPassoManutencaoTests):
    """A linha mostra o passo e a data; vencida, é o passo que atrasa."""

    def test_em_curso_diz_o_passo_e_a_data(self):
        ate = self.hoje + timedelta(days=7)
        manutencao = self._manutencao(proximo_passo="Orçamento", proximo_passo_ate=ate)
        previsao, situacao, tom = _passo_na_tela(manutencao, self.hoje)
        self.assertEqual(situacao, "")
        self.assertEqual(
            previsao, f"Esperando orçamento · até {ate.strftime('%d/%m')}"
        )

    def test_vencida_diz_que_o_passo_atrasou(self):
        manutencao = self._manutencao(
            proximo_passo="Retirada",
            proximo_passo_ate=self.hoje - timedelta(days=3),
        )
        _, situacao, tom = _passo_na_tela(manutencao, self.hoje)
        self.assertEqual(situacao, "Retirada atrasado 3 dias")
        self.assertEqual(tom, "danger")

    def test_sem_passo_a_data_fala_sozinha(self):
        manutencao = self._manutencao(
            proximo_passo_ate=self.hoje - timedelta(days=2)
        )
        _, situacao, tom = _passo_na_tela(manutencao, self.hoje)
        self.assertEqual(situacao, "Atrasada 2 dias")
        self.assertEqual(tom, "danger")


class ContarNovidadeTests(BaseDoPassoManutencaoTests):
    """Contar novidade com passo e data grava e tira o "Atrasada"."""

    def test_passo_e_data_gravam_e_tiram_o_atraso(self):
        manutencao = self._manutencao(data_prevista=self.hoje - timedelta(days=3))
        novo_ate = self.hoje + timedelta(days=7)
        resposta = self.client.post(
            reverse("manutencoes:contar_novidade", args=[manutencao.pk]),
            {
                "situacao": "fornecedor",
                "texto": "O fornecedor vai mandar o orçamento.",
                "proximo_passo": "Orçamento",
                "proximo_passo_ate": novo_ate.isoformat(),
            },
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.proximo_passo, "Orçamento")
        self.assertEqual(manutencao.proximo_passo_ate, novo_ate)
        self.assertEqual(manutencao.data_prevista, novo_ate)
        _, situacao, tom = _passo_na_tela(manutencao, self.hoje)
        self.assertEqual(situacao, "")
        self.assertNotEqual(tom, "danger")


class FraseDoModalManutencaoTests(BaseDoPassoManutencaoTests):
    """Data vencida abre o "Contar novidade" com a frase do passo."""

    def test_modal_abre_com_a_frase_do_passo_vencido(self):
        manutencao = self._manutencao(
            proximo_passo="Retirada",
            proximo_passo_ate=self.hoje - timedelta(days=2),
            data_prevista=self.hoje - timedelta(days=2),
        )
        resposta = self.client.get(reverse("manutencoes:detalhe", args=[manutencao.pk]))
        self.assertContains(resposta, "Retirada estava previsto para")
        self.assertContains(resposta, "Qual o próximo passo e até quando?")

    def test_sem_passo_a_frase_fala_da_data(self):
        manutencao = self._manutencao(
            proximo_passo_ate=self.hoje - timedelta(days=2),
            data_prevista=self.hoje - timedelta(days=2),
        )
        resposta = self.client.get(reverse("manutencoes:detalhe", args=[manutencao.pk]))
        self.assertContains(resposta, "A data prevista era")
        self.assertContains(resposta, "Até quando agora?")
