"""A ficha do serviço: os detalhes recolhidos e o concluir num só passo.

A lista de manutenções deixou de existir — cada serviço abre na sua casa —, e o
que resta prender aqui é a própria ficha: o bloco de "mais detalhes" e o
concluir que grava serviço, custo real e foto de uma vez.
"""
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.manutencoes.constants import StatusManutencao, TipoManutencao
from apps.manutencoes.models import EvidenciaManutencao
from apps.manutencoes.services import criar_manutencao
from apps.manutencoes.tests.apoio import (
    StorageDeMentira,
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    jpg,
)


class BaseDaListagemObjetiva(TestCase):
    """Um condomínio com a gestão dentro, para a ficha do serviço."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _manutencao(self, titulo, **campos):
        return criar_manutencao(
            condominio=self.condominio, criado_por=self.gestao, titulo=titulo, **campos
        )

    def _ficha(self, manutencao):
        resposta = self.client.get(reverse("manutencoes:detalhe", args=[manutencao.pk]))
        self.assertEqual(resposta.status_code, 200)
        return resposta


class MaisDetalhesERevisaoTests(BaseDaListagemObjetiva):
    """Só o essencial à vista; o resto mora no bloco recolhido e volta ao editar."""

    def test_campos_de_mais_detalhes_ficam_no_bloco_recolhido(self):
        manutencao = self._manutencao("Antiga")
        resposta = self._ficha(manutencao)
        html = resposta.content.decode()
        inicio = html.index('id="mais-detalhes-manutencao-detalhe"')
        bloco = html[inicio:]

        for campo in (
            "responsavel",
            "equipamento",
            "fornecedor",
            "proximo_passo",
            "data_prevista",
            "custo_previsto",
        ):
            self.assertIn(f'name="{campo}"', bloco)

    def test_editar_salva_sem_servico_realizado(self):
        manutencao = self._manutencao("Antiga", descricao_problema="Vazando.")
        # O serviço realizado já guardado não pode ser apagado ao editar.
        manutencao.descricao_servico = "Serviço anterior."
        manutencao.save(update_fields=["descricao_servico"])

        resposta = self.client.post(
            reverse("manutencoes:editar", args=[manutencao.pk]),
            {
                "condominio": str(self.condominio.pk),
                "tipo": TipoManutencao.CORRETIVA,
                "titulo": "Nova",
                "descricao_problema": "Ainda vazando.",
                "local": "",
                "responsavel": "",
            },
        )

        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.titulo, "Nova")
        self.assertEqual(manutencao.descricao_servico, "Serviço anterior.")

    def test_modal_de_editar_leva_o_condominio_escondido(self):
        """O modal edita dentro do condomínio certo: o campo vai junto, escondido."""
        manutencao = self._manutencao("Antiga")
        resposta = self.client.get(reverse("manutencoes:detalhe", args=[manutencao.pk]))
        html = resposta.content.decode()
        inicio = html.index('id="editar-manutencao"')
        modal = html[inicio : html.index("</form>", inicio)]
        self.assertIn('name="condominio"', modal)


class ConcluirPelaFichaTests(BaseDaListagemObjetiva):
    """Concluir pela ficha grava serviço, custo real e foto num só passo."""

    def setUp(self):
        super().setUp()
        self.provider = StorageDeMentira()
        patcher = patch(
            "apps.manutencoes.evidencias.obter_provider", return_value=self.provider
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_concluir_grava_servico_custo_e_foto(self):
        manutencao = self._manutencao("Bomba")

        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {
                "descricao_servico": "Trocado o selo mecânico.",
                "custo_real": "350.00",
                "evidencias": [jpg()],
            },
        )

        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.CONCLUIDA)
        self.assertEqual(manutencao.descricao_servico, "Trocado o selo mecânico.")
        self.assertEqual(manutencao.custo_real, Decimal("350.00"))
        self.assertEqual(
            EvidenciaManutencao.objects.filter(manutencao=manutencao).count(), 1
        )
