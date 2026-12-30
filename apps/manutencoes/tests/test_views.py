"""Telas de manutenção: listagem, detalhe, ações e criação por demanda."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.core.constants import Prioridade
from apps.estoque.constants import TipoMovimentacaoEstoque
from apps.estoque.models import MovimentacaoEstoque
from apps.estoque.services import registrar_movimentacao
from apps.estoque.tests.apoio import criar_item_estoque
from apps.manutencoes.constants import StatusManutencao, TipoManutencao
from apps.manutencoes.models import Manutencao
from apps.manutencoes.services import (
    alterar_status,
    criar_manutencao,
    definir_ativo,
)
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_demanda,
    criar_equipamento,
    criar_fornecedor,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)

SENHA = "senha-forte-123"


class BaseDeTelas(TestCase):
    """Base com uma pessoa de gestão ligada a um condomínio."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _manutencao(self, **campos):
        # A manutenção nasce "Aberta"; quando o cenário pede outra situação, ela
        # é movida pelo mesmo caminho que a gestão usaria — nada escrito à mão.
        status = campos.pop("status", None)
        ativo = campos.pop("ativo", True)
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Manutenção de teste",
        }
        base.update(campos)
        manutencao = criar_manutencao(**base)
        if status and status != StatusManutencao.ABERTA:
            alterar_status(
                manutencao=manutencao, usuario=self.gestao, novo_status=status
            )
        if not ativo:
            definir_ativo(manutencao=manutencao, ativo=False)
        return manutencao


class AcessoAsTelasTests(BaseDeTelas):
    """A ficha exige vínculo que enxergue o módulo; a lista antiga só redireciona."""

    def test_listagem_exige_login(self):
        self.client.logout()
        resposta = self.client.get(reverse("manutencoes:listagem"))
        self.assertEqual(resposta.status_code, 302)

    def test_morador_e_redirecionado_da_listagem(self):
        # A lista deixou de existir: o endereço antigo devolve a porta de sempre.
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)
        resposta = self.client.get(reverse("manutencoes:listagem"))
        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(resposta.url, reverse("demandas:listagem"))

    def test_porteiro_e_redirecionado_da_listagem(self):
        porteiro = criar_pessoa("porteiro@exemplo.test", "Porteiro")
        criar_vinculo(porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(porteiro)
        resposta = self.client.get(reverse("manutencoes:listagem"))
        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(resposta.url, reverse("demandas:listagem"))

    def test_detalhe_de_outro_condominio_e_404(self):
        outro = criar_condominio("Beta")
        alheia = Manutencao.objects.create(
            condominio=outro, titulo="Alheia", criado_por=self.gestao
        )
        resposta = self.client.get(reverse("manutencoes:detalhe", args=[alheia.pk]))
        self.assertEqual(resposta.status_code, 404)

    def test_detalhe_autorizado_abre(self):
        manutencao = self._manutencao()
        resposta = self.client.get(reverse("manutencoes:detalhe", args=[manutencao.pk]))
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context["manutencao"]["pk"], manutencao.pk)


class CriacaoTests(BaseDeTelas):
    """Registrar manutenção pela tela."""

    def test_criar_redireciona_para_o_detalhe(self):
        resposta = self.client.post(
            reverse("manutencoes:criar"),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "Troca da bomba do reservatório",
                "tipo": TipoManutencao.CORRETIVA,
            },
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao = Manutencao.objects.get()
        self.assertEqual(manutencao.titulo, "Troca da bomba do reservatório")
        self.assertEqual(
            resposta.url, reverse("manutencoes:detalhe", args=[manutencao.pk])
        )

    def test_titulo_obrigatorio(self):
        resposta = self.client.post(
            reverse("manutencoes:criar"),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "",
                "tipo": TipoManutencao.CORRETIVA,
            },
        )
        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(Manutencao.objects.count(), 0)
        self.assertEqual(resposta.context["modal_aberto"], "criar")

    def test_morador_nao_cria(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)
        resposta = self.client.post(
            reverse("manutencoes:criar"),
            {"condominio": str(self.condominio.pk), "titulo": "Tentativa"},
        )
        self.assertEqual(resposta.status_code, 404)
        self.assertEqual(Manutencao.objects.count(), 0)

    def test_get_nao_cria(self):
        resposta = self.client.get(reverse("manutencoes:criar"))
        self.assertEqual(resposta.status_code, 302)

    def test_fornecedor_de_outro_condominio_e_recusado(self):
        outro = criar_condominio("Beta")
        alheio = criar_fornecedor(outro, "Fornecedor do Beta")
        resposta = self.client.post(
            reverse("manutencoes:criar"),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "Com fornecedor de fora",
                "tipo": TipoManutencao.CORRETIVA,
                "fornecedor": str(alheio.pk),
            },
        )
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("fornecedor", resposta.context["formulario_manutencao"].errors)

    def test_equipamento_com_local_preenche_o_local(self):
        local = criar_local(self.condominio, "Casa de máquinas")
        equipamento = criar_equipamento(self.condominio, "Bomba", local=local)
        self.client.post(
            reverse("manutencoes:criar"),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "Revisar bomba",
                "tipo": TipoManutencao.CORRETIVA,
                "equipamento": str(equipamento.pk),
            },
        )
        self.assertEqual(Manutencao.objects.get().local, local)

    def test_local_divergente_do_equipamento_e_recusado(self):
        local = criar_local(self.condominio, "Casa de máquinas")
        outro_local = criar_local(self.condominio, "Telhado")
        equipamento = criar_equipamento(self.condominio, "Bomba", local=local)
        resposta = self.client.post(
            reverse("manutencoes:criar"),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "Revisar bomba",
                "tipo": TipoManutencao.CORRETIVA,
                "equipamento": str(equipamento.pk),
                "local": str(outro_local.pk),
            },
        )
        self.assertEqual(resposta.status_code, 400)
        self.assertIn("local", resposta.context["formulario_manutencao"].errors)


class CriacaoPorDemandaTests(BaseDeTelas):
    """Criar manutenção a partir da demanda: a procedência fica gravada.

    A tela que servia de porta (a lista com ``?demanda=``) deixou de existir; a
    demanda passa a ser a casa do serviço. O que se prende aqui é que gravar não
    altera a demanda de origem.
    """

    def setUp(self):
        super().setUp()
        self.demanda = criar_demanda(
            self.condominio,
            self.gestao,
            titulo="Vazamento no subsolo",
            descricao="Água acumulando perto do quadro elétrico.",
            prioridade=Prioridade.ALTA,
            prazo=timezone.localdate() + timedelta(days=5),
        )

    def test_confirmar_grava_com_a_procedencia(self):
        resposta = self.client.post(
            reverse("manutencoes:criar"),
            {
                "condominio": str(self.condominio.pk),
                "titulo": self.demanda.titulo,
                "descricao_problema": self.demanda.descricao,
                "tipo": TipoManutencao.CORRETIVA,
                "demanda_origem": str(self.demanda.pk),
            },
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao = Manutencao.objects.get()
        self.assertEqual(manutencao.demanda_origem, self.demanda)

        # A demanda permanece como estava.
        self.demanda.refresh_from_db()
        self.assertEqual(self.demanda.prioridade, Prioridade.ALTA)


class AcoesTests(BaseDeTelas):
    """Editar, mover situação, concluir e cancelar pela tela."""

    def test_editar_atualiza_o_conteudo(self):
        manutencao = self._manutencao(titulo="Original")
        resposta = self.client.post(
            reverse("manutencoes:editar", args=[manutencao.pk]),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "Atualizada",
                "tipo": TipoManutencao.CORRETIVA,
            },
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.titulo, "Atualizada")
        # O peso não vem do navegador: segue o que o problema relatado sustenta.
        self.assertEqual(manutencao.prioridade, Prioridade.NORMAL)

    def test_mudar_status(self):
        manutencao = self._manutencao()
        resposta = self.client.post(
            reverse("manutencoes:mudar_status", args=[manutencao.pk]),
            {"acao": StatusManutencao.EM_ANDAMENTO},
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.EM_ANDAMENTO)
        self.assertIsNotNone(manutencao.data_inicio)

    def test_mudar_status_exige_post(self):
        manutencao = self._manutencao()
        resposta = self.client.get(
            reverse("manutencoes:mudar_status", args=[manutencao.pk])
        )
        self.assertEqual(resposta.status_code, 405)

    def test_concluir_exige_descricao_e_registra_quando(self):
        manutencao = self._manutencao()
        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {"descricao_servico": "Bomba substituída."},
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.CONCLUIDA)
        self.assertIsNotNone(manutencao.data_conclusao)

    def test_concluir_sem_descricao_e_recusado(self):
        manutencao = self._manutencao()
        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {"descricao_servico": ""},
        )
        self.assertEqual(resposta.status_code, 400)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.ABERTA)

    def test_supervisora_nao_cancela(self):
        supervisora = criar_pessoa("sup@exemplo.test", "Supervisora")
        criar_vinculo(supervisora, self.condominio, papel=Papel.SUPERVISORA)
        manutencao = self._manutencao()
        self.client.force_login(supervisora)
        resposta = self.client.post(
            reverse("manutencoes:cancelar", args=[manutencao.pk]), {"motivo": "Não"}
        )
        self.assertEqual(resposta.status_code, 403)
        manutencao.refresh_from_db()
        self.assertNotEqual(manutencao.status, StatusManutencao.CANCELADA)

    def test_gestao_cancela(self):
        manutencao = self._manutencao()
        resposta = self.client.post(
            reverse("manutencoes:cancelar", args=[manutencao.pk]),
            {"motivo": "Serviço deixou de ser necessário"},
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.CANCELADA)

    def test_operacional_sem_responsabilidade_nao_muda_status(self):
        operacional = criar_pessoa("op@exemplo.test", "Operacional")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        manutencao = self._manutencao()
        self.client.force_login(operacional)
        resposta = self.client.post(
            reverse("manutencoes:mudar_status", args=[manutencao.pk]),
            {"acao": StatusManutencao.EM_ANDAMENTO},
        )
        self.assertEqual(resposta.status_code, 404)

    def test_operacional_nao_conclui_nem_sendo_responsavel(self):
        operacional = criar_pessoa("op@exemplo.test", "Operacional")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        manutencao = self._manutencao(responsavel=operacional)
        self.client.force_login(operacional)
        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {"descricao_servico": "Serviço feito pelo operacional."},
        )
        self.assertEqual(resposta.status_code, 404)
        manutencao.refresh_from_db()
        self.assertNotEqual(manutencao.status, StatusManutencao.CONCLUIDA)

    def test_alternar_ativo_retira_da_operacao(self):
        manutencao = self._manutencao()
        resposta = self.client.post(
            reverse("manutencoes:alternar_ativo", args=[manutencao.pk])
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertFalse(manutencao.ativo)

    def test_concluir_com_data_retroativa_pela_tela(self):
        manutencao = self._manutencao()
        servico_em = timezone.localdate() - timedelta(days=37)
        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {
                "descricao_servico": "Bomba substituída.",
                "data_conclusao": servico_em.strftime("%Y-%m-%d"),
            },
        )
        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(
            timezone.localtime(manutencao.data_conclusao).date(), servico_em
        )

    def test_concluir_com_data_futura_e_recusado(self):
        manutencao = self._manutencao()
        amanha = timezone.localdate() + timedelta(days=1)
        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {
                "descricao_servico": "Feito.",
                "data_conclusao": amanha.strftime("%Y-%m-%d"),
            },
        )
        self.assertEqual(resposta.status_code, 400)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.ABERTA)

    def test_concluir_com_data_invalida_e_recusado(self):
        manutencao = self._manutencao()
        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {"descricao_servico": "Feito.", "data_conclusao": "31/02/2026"},
        )
        self.assertEqual(resposta.status_code, 400)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.ABERTA)

    def test_concluir_de_outro_condominio_e_404(self):
        outro = criar_condominio("Beta")
        alheia = Manutencao.objects.create(
            condominio=outro, titulo="Alheia", criado_por=self.gestao
        )
        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[alheia.pk]),
            {"descricao_servico": "Feito.", "data_conclusao": ""},
        )
        self.assertEqual(resposta.status_code, 404)

    def test_morador_nao_conclui(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        manutencao = self._manutencao()
        self.client.force_login(morador)
        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {"descricao_servico": "Feito.", "data_conclusao": ""},
        )
        self.assertEqual(resposta.status_code, 404)


class VozNaExecucaoTests(BaseDeTelas):
    """O microfone aparece para quem escreve o texto livre desta manutenção.

    Ditar é escrever: o microfone segue a permissão de escrever o texto livre.
    Quem a registra no condomínio o vê; quem não pode nada com ela — inclusive a
    operação, que saiu do módulo — não o vê, nem com o serviço de voz
    configurado.
    """

    def _operacional(self, email="op@exemplo.test"):
        operacional = criar_pessoa(email, "Operacional")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        return operacional

    def _detalhe(self, manutencao):
        return self.client.get(reverse("manutencoes:detalhe", args=[manutencao.pk]))

    @patch("apps.manutencoes.views.audio.disponivel", return_value=True)
    def test_operacao_nao_abre_o_detalhe_nem_sendo_responsavel(self, _disponivel):
        operacional = self._operacional()
        manutencao = self._manutencao(responsavel=operacional)
        self.client.force_login(operacional)

        self.assertEqual(self._detalhe(manutencao).status_code, 404)

    @patch("apps.manutencoes.views.audio.disponivel", return_value=True)
    def test_operacao_sem_responsabilidade_nao_abre_o_detalhe(self, _disponivel):
        operacional = self._operacional()
        manutencao = self._manutencao()
        self.client.force_login(operacional)

        self.assertEqual(self._detalhe(manutencao).status_code, 404)

    @patch("apps.manutencoes.views.audio.disponivel", return_value=True)
    def test_quem_cria_continua_vendo_o_microfone(self, _disponivel):
        manutencao = self._manutencao()

        resposta = self._detalhe(manutencao)

        self.assertContains(resposta, "js/eithra-ditar.js")

    @patch("apps.manutencoes.views.audio.disponivel", return_value=False)
    def test_sem_servico_de_voz_nao_ha_microfone(self, _disponivel):
        manutencao = self._manutencao()

        resposta = self._detalhe(manutencao)

        self.assertNotContains(resposta, "js/eithra-ditar.js")


class MaterialNaConclusaoTests(BaseDeTelas):
    """Concluir com material: a baixa sai junto, com o local e quem concluiu."""

    def _com_saldo(self, item, quantidade):
        return registrar_movimentacao(
            condominio=self.condominio,
            item=item,
            usuario=self.gestao,
            tipo=TipoMovimentacaoEstoque.AJUSTE_ENTRADA,
            quantidade=Decimal(quantidade),
            motivo="Saldo inicial",
        )

    def test_concluir_com_material_gera_saida_com_local_e_usuario(self):
        local = criar_local(self.condominio, "Casa de máquinas")
        manutencao = self._manutencao(local=local)
        item = criar_item_estoque(self.condominio, self.gestao)
        self._com_saldo(item, 5)

        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {"descricao_servico": "Bomba substituída.", "material": f"{item.pk}:2"},
        )
        self.assertEqual(resposta.status_code, 302)

        saida = MovimentacaoEstoque.objects.get(
            tipo=TipoMovimentacaoEstoque.SAIDA_MANUTENCAO
        )
        self.assertEqual(saida.manutencao, manutencao)
        self.assertEqual(saida.quantidade, Decimal("2"))
        self.assertEqual(saida.local, local)
        self.assertEqual(saida.usuario, self.gestao)

    def test_sem_saldo_conclui_e_avisa(self):
        manutencao = self._manutencao()
        item = criar_item_estoque(self.condominio, self.gestao)

        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {"descricao_servico": "Feito.", "material": f"{item.pk}:3"},
            follow=True,
        )

        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.CONCLUIDA)
        self.assertContains(resposta, "Estoque ficou negativo, confira na contagem.")
