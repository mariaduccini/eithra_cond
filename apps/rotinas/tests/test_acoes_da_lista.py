"""A lista de atividades programadas resolve o dia a dia sem trocar de tela.

A linha do plano deixou de ter só "Editar" levando para outra tela: ela
registra o serviço feito, mostra as ocorrências do plano, avisa os moradores e
edita a regra no próprio lugar. Estes testes vigiam essas ações e o caminho de
volta depois de editar.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.manutencoes.constants import FrequenciaUnidade
from apps.manutencoes.models import Manutencao
from apps.manutencoes.services import (
    criar_plano_preventivo,
    gerar_ocorrencia_preventiva,
)
from apps.rotinas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)


class AcoesDaListaDeAtividadesTests(TestCase):
    """Um condomínio com quem responde por ele e uma pessoa de gestão."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Condomínio Ações")

        cls.administradora = criar_pessoa(
            "administradora@acoes.test", "Administradora"
        )
        criar_vinculo(
            cls.administradora, cls.condominio, papel=Papel.ADMINISTRADORA
        )

        cls.gestao = criar_pessoa("gestao@acoes.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _plano_vencido(self, **campos):
        """Um plano com a próxima data já passada: a linha que chama atenção."""
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Dedetização das áreas comuns",
            "frequencia_unidade": FrequenciaUnidade.DIAS,
            "frequencia_intervalo": 1,
            "proxima_data_prevista": timezone.localdate() - timedelta(days=5),
        }
        base.update(campos)
        return criar_plano_preventivo(**base)

    def _linha_do_plano(self, plano):
        resposta = self.client.get(reverse("rotinas:listagem"))
        self.assertEqual(resposta.status_code, 200)
        for linha in resposta.context["rotinas"]:
            if linha["tipo_chave"] == "plano" and linha["pk"] == plano.pk:
                return linha
        self.fail("O plano não apareceu na lista de atividades programadas.")

    def _acao(self, linha, label):
        return next(acao for acao in linha["acoes"] if acao["label"] == label)

    def test_registrar_feito_aponta_para_a_ocorrencia_mais_antiga(self):
        plano = self._plano_vencido()
        mais_antiga = gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)
        gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)

        acao = self._acao(self._linha_do_plano(plano), "Registrar feito")

        self.assertEqual(
            acao["url"],
            reverse("manutencoes:detalhe", args=[mais_antiga.pk]) + "?abrir=execucao",
        )
        self.assertTrue(acao["principal"])

    def test_ver_ocorrencias_abre_os_planos_com_o_plano_em_edicao(self):
        plano = self._plano_vencido()
        gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)
        outro = self._plano_vencido(titulo="Climatizar a academia")
        gerar_ocorrencia_preventiva(plano=outro, usuario=self.gestao)

        linha = self._linha_do_plano(plano)
        self.assertEqual(
            self._acao(linha, "Ver ocorrências")["url"],
            f"{reverse('manutencoes:planos')}?abrir=editar&item={plano.pk}",
        )

        # A lista de manutenções deixou de existir: as ocorrências do plano
        # abrem na própria tela dos planos, com o plano já em edição.
        resposta = self.client.get(
            reverse("manutencoes:planos"), {"abrir": "editar", "item": plano.pk}
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context["plano_em_edicao"].pk, plano.pk)

    def test_abrir_a_edicao_do_plano_nao_sai_da_lista(self):
        plano = self._plano_vencido()

        resposta = self.client.get(
            reverse("rotinas:listagem"),
            {"abrir": "editar_plano", "item": plano.pk},
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context["plano_em_edicao"].pk, plano.pk)
        self.assertIsNotNone(resposta.context["formulario_plano"])
        self.assertContains(
            resposta, reverse("manutencoes:editar_plano", args=[plano.pk])
        )

    def test_salvar_a_edicao_vinda_da_lista_volta_para_ela(self):
        plano = self._plano_vencido()
        volta = "/rotinas/?situacao=vencidas"

        resposta = self.client.post(
            reverse("manutencoes:editar_plano", args=[plano.pk]),
            {
                "condominio": self.condominio.pk,
                "titulo": "Dedetização das áreas comuns",
                "frequencia": "todo_mes",
                "proxima_data_prevista": (
                    timezone.localdate() + timedelta(days=30)
                ).isoformat(),
                "volta": volta,
            },
        )

        self.assertRedirects(resposta, volta)

    def test_erro_de_validacao_volta_com_a_edicao_aberta(self):
        plano = self._plano_vencido()
        volta = "/rotinas/?situacao=vencidas"

        resposta = self.client.post(
            reverse("manutencoes:editar_plano", args=[plano.pk]),
            {
                "condominio": self.condominio.pk,
                "titulo": "",
                "frequencia": "todo_mes",
                "proxima_data_prevista": "",
                "volta": volta,
            },
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(resposta.url.startswith(volta))
        self.assertIn("abrir=editar_plano", resposta.url)
        self.assertIn(f"item={plano.pk}", resposta.url)

    def test_avisar_moradores_leva_a_ocorrencia_para_o_comunicado(self):
        plano = self._plano_vencido()
        ocorrencia = gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)

        resposta = self.client.post(
            reverse("manutencoes:avisar_moradores_do_plano", args=[plano.pk])
        )

        self.assertEqual(
            resposta.url,
            reverse("comunicacao:criar") + f"?manutencao={ocorrencia.pk}",
        )

    def test_avisar_moradores_sem_ocorrencia_aberta_gera_a_proxima(self):
        plano = self._plano_vencido()
        self.assertFalse(Manutencao.objects.filter(plano_preventivo=plano).exists())

        resposta = self.client.post(
            reverse("manutencoes:avisar_moradores_do_plano", args=[plano.pk])
        )

        ocorrencia = Manutencao.objects.get(plano_preventivo=plano)
        self.assertEqual(
            resposta.url,
            reverse("comunicacao:criar") + f"?manutencao={ocorrencia.pk}",
        )

    def test_operacional_nao_avisa_moradores(self):
        plano = self._plano_vencido()
        operacional = criar_pessoa("operacional@acoes.test", "Operação")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        self.client.force_login(operacional)

        resposta = self.client.post(
            reverse("manutencoes:avisar_moradores_do_plano", args=[plano.pk])
        )

        self.assertEqual(resposta.status_code, 403)
