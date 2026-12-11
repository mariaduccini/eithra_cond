"""Perfil operacional enxuto: só Painel, Demandas e o acervo técnico no prédio.

A síndica decidiu (10/12/2026): o papel OPERACIONAL passa a ver no menu apenas
Painel, Demandas e o acervo técnico no prédio. Em Demandas ele vê, inclui
(registra nova demanda, com microfone) e atualiza (conta novidade, com foto e
voz, e move a situação entre Aberta, Em andamento e Aguardando). Não conclui —
nem a demanda de que é responsável —, não cancela, não edita o conteúdo, não
atribui responsável e não gera manutenção, compra ou comunicado.

Rotinas, Manutenções, Comunicação e Estoque saem do perfil dele por inteiro: o
menu some e a URL direta é recusada. O "Meu dia" passa a ter só demandas. Quem
fecha o ciclo continua sendo a supervisão, a síndica e a administradora.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.demandas.constants import StatusDemanda
from apps.demandas.models import Demanda
from apps.demandas.services import criar_demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.manutencoes.models import Manutencao
from apps.rotinas.models import ExecucaoRotina, RotinaRecorrente


class BaseDoPerfilOperacional(TestCase):
    """Um condomínio com a operação, a supervisão e a síndica."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.sindica = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.sindica, self.condominio, Papel.SINDICA)
        self.supervisora = criar_pessoa("super@exemplo.test", "Supervisora")
        criar_vinculo(self.supervisora, self.condominio, Papel.SUPERVISORA)
        self.operador = criar_pessoa("operador@exemplo.test", "Operador")
        criar_vinculo(self.operador, self.condominio, Papel.OPERACIONAL)

    def _demanda(self, titulo="Demanda de teste", **campos):
        return criar_demanda(
            condominio=self.condominio,
            criado_por=self.sindica,
            titulo=titulo,
            **campos,
        )

    def _rotulos_do_menu(self, usuario):
        self.client.force_login(usuario)
        resposta = self.client.get(reverse("core:home"))
        return [item["label"] for item in resposta.context["navigation"]]


class MenuDoOperacionalTests(BaseDoPerfilOperacional):
    """O menu do OPERACIONAL tem exatamente os itens que ele executa."""

    def test_menu_tem_exatamente_os_itens_do_perfil(self):
        self.assertEqual(
            self._rotulos_do_menu(self.operador),
            ["Painel", "Demandas", "Acervo técnico"],
        )

    def test_modulos_fora_do_perfil_nao_aparecem_no_menu(self):
        rotulos = self._rotulos_do_menu(self.operador)
        for fora in (
            "Atividades programadas",
            "Manutenções",
            "Comunicação",
            "Estoque",
            "Compras",
            "Cadastros",
        ):
            with self.subTest(item=fora):
                self.assertNotIn(fora, rotulos)


class DemandasDoOperacionalTests(BaseDoPerfilOperacional):
    """Em Demandas, a operação vê, inclui e atualiza — sem concluir nem gerir."""

    def test_cria_demanda(self):
        self.client.force_login(self.operador)
        resposta = self.client.post(
            reverse("demandas:criar"),
            {
                "condominio": str(self.condominio.pk),
                "relato": "A lâmpada do corredor do 2º andar queimou.",
                "titulo": "Lâmpada queimada no corredor",
            },
        )
        self.assertEqual(resposta.status_code, 302)
        demanda = Demanda.objects.get()
        self.assertEqual(demanda.criado_por, self.operador)

    def test_conta_novidade(self):
        demanda = self._demanda()
        antes = demanda.historico.count()
        self.client.force_login(self.operador)

        resposta = self.client.post(
            reverse("demandas:observar", args=[demanda.pk]),
            {"texto": "Passei no local e conferi o quadro."},
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(demanda.historico.count(), antes + 1)

    def test_muda_situacao_entre_as_tres_que_alcanca(self):
        demanda = self._demanda()
        self.client.force_login(self.operador)

        for situacao in (StatusDemanda.EM_ANDAMENTO, StatusDemanda.AGUARDANDO):
            with self.subTest(situacao=situacao):
                resposta = self.client.post(
                    reverse("demandas:mudar_status", args=[demanda.pk]),
                    {"acao": situacao},
                )
                self.assertEqual(resposta.status_code, 302)
                demanda.refresh_from_db()
                self.assertEqual(demanda.status, situacao)

    def test_nao_conclui_nem_sendo_responsavel(self):
        demanda = self._demanda(responsavel=self.operador)
        self.client.force_login(self.operador)

        resposta = self.client.post(
            reverse("demandas:concluir", args=[demanda.pk]), {}
        )

        self.assertEqual(resposta.status_code, 403)
        demanda.refresh_from_db()
        self.assertNotEqual(demanda.status, StatusDemanda.CONCLUIDA)

    def test_nao_edita_o_conteudo(self):
        demanda = self._demanda()
        self.client.force_login(self.operador)

        resposta = self.client.post(
            reverse("demandas:editar", args=[demanda.pk]),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "Título trocado pela operação",
            },
        )

        self.assertEqual(resposta.status_code, 403)
        demanda.refresh_from_db()
        self.assertNotEqual(demanda.titulo, "Título trocado pela operação")

    def test_nao_cancela(self):
        demanda = self._demanda()
        self.client.force_login(self.operador)

        # Cancelar está fora das três situações de quem opera: a ação não entra
        # no formulário, e o próprio formulário recusa o pedido.
        resposta = self.client.post(
            reverse("demandas:mudar_status", args=[demanda.pk]),
            {"acao": StatusDemanda.CANCELADA},
        )

        self.assertEqual(resposta.status_code, 400)
        demanda.refresh_from_db()
        self.assertEqual(demanda.status, StatusDemanda.ABERTA)

    def test_nao_atribui_responsavel(self):
        demanda = self._demanda()
        self.client.force_login(self.operador)

        resposta = self.client.post(
            reverse("demandas:mudar_responsavel", args=[demanda.pk]),
            {"alvo": "eu"},
        )

        self.assertEqual(resposta.status_code, 403)
        demanda.refresh_from_db()
        self.assertIsNone(demanda.responsavel)

    def test_detalhe_nao_oferece_as_acoes_de_gestao(self):
        demanda = self._demanda()
        self.client.force_login(self.operador)

        resposta = self.client.get(reverse("demandas:detalhe", args=[demanda.pk]))
        conteudo = resposta.content.decode()

        self.assertEqual(resposta.status_code, 200)
        # Sem editar, sem gerar manutenção, compra ou comunicado, sem concluir.
        self.assertNotIn("abrir=editar", conteudo)
        self.assertNotIn(
            f"{reverse('manutencoes:listagem')}?demanda={demanda.pk}", conteudo
        )
        self.assertNotIn(
            f"{reverse('compras:listagem')}?abrir=manual&demanda={demanda.pk}", conteudo
        )
        self.assertNotIn(
            f"{reverse('comunicacao:criar')}?demanda={demanda.pk}", conteudo
        )
        self.assertNotIn("Pronta para concluir", conteudo)


class ProntaParaConcluirTests(BaseDoPerfilOperacional):
    """O que a operação dá por feito acende o sinal para quem pode concluir."""

    def _detalhe(self, usuario, demanda):
        self.client.force_login(usuario)
        return self.client.get(reverse("demandas:detalhe", args=[demanda.pk]))

    def test_aguardando_pela_operacao_acende_o_chip_para_a_supervisao(self):
        demanda = self._demanda()
        self.client.force_login(self.operador)
        self.client.post(
            reverse("demandas:mudar_status", args=[demanda.pk]),
            {"acao": StatusDemanda.AGUARDANDO},
        )

        # A operação não conclui, então não vê o sinal para concluir.
        self.assertNotContains(
            self._detalhe(self.operador, demanda), "Pronta para concluir"
        )
        # Quem pode fechar o ciclo vê.
        self.assertContains(
            self._detalhe(self.supervisora, demanda), "Pronta para concluir"
        )


class ModulosForaDoPerfilTests(BaseDoPerfilOperacional):
    """Rotinas, Manutenções, Comunicação e Estoque recusam a operação."""

    def test_modulos_recusam_o_acesso_direto(self):
        self.client.force_login(self.operador)
        for nome in (
            "rotinas:listagem",
            "manutencoes:listagem",
            "comunicacao:listagem",
            "estoque:itens",
        ):
            with self.subTest(url=nome):
                resposta = self.client.get(reverse(nome))
                # A convenção do sistema é não revelar o módulo: responde 404,
                # como já acontece com o morador e o porteiro. O que importa é
                # que o acesso é recusado.
                self.assertEqual(resposta.status_code, 404)


class MeuDiaDoOperacionalTests(BaseDoPerfilOperacional):
    """O "Meu dia" da operação só conduz demandas."""

    def test_meu_dia_so_tem_demandas(self):
        Manutencao.objects.create(
            condominio=self.condominio,
            criado_por=self.sindica,
            titulo="Manutenção do operador",
            responsavel=self.operador,
            data_prevista=self.hoje,
        )
        rotina = RotinaRecorrente.objects.create(
            condominio=self.condominio,
            titulo="Rotina do operador",
            data_inicio=self.hoje - timedelta(days=30),
            criado_por=self.sindica,
        )
        ExecucaoRotina.objects.create(
            rotina=rotina,
            condominio=self.condominio,
            data_prevista=self.hoje,
            responsavel=self.operador,
        )
        self._demanda("Demanda do operador", responsavel=self.operador, prazo=self.hoje)

        self.client.force_login(self.operador)
        resposta = self.client.get(reverse("core:meu_dia"))

        self.assertContains(resposta, "Demanda do operador")
        self.assertNotContains(resposta, "Manutenção do operador")
        self.assertNotContains(resposta, "Rotina do operador")


class OutrosPapeisTests(BaseDoPerfilOperacional):
    """A supervisão e a síndica continuam como estavam."""

    def test_supervisora_continua_com_rotinas_e_manutencoes(self):
        self.client.force_login(self.supervisora)
        self.assertContains(self.client.get(reverse("core:home")), "Atividades programadas")
        self.assertEqual(
            self.client.get(reverse("rotinas:listagem")).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("manutencoes:listagem")).status_code, 200
        )

    def test_sindica_continua_com_os_modulos_de_gestao(self):
        self.client.force_login(self.sindica)
        self.assertEqual(
            self.client.get(reverse("manutencoes:listagem")).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("comunicacao:listagem")).status_code, 200
        )
