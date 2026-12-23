"""A janela de registrar atualização: mais larga, mais baixa, o mesmo fluxo.

A atualização é o relato do que aconteceu com a demanda, e a janela que o
recolhe é só composição sobre o que já existia: os mesmos campos, o mesmo
endereço, as mesmas duas etapas — relato e conclusão —, o mesmo envio único que
grava situação, histórico e provas na mesma transação. Estes testes travam esse
contrato: a janela abre larga e baixa, com o relato como campo principal, o
corpo rolando em vez da página, e nada do que a operação faz hoje foi perdido.
"""
from pathlib import Path

from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.constants import AguardandoTipo, StatusDemanda
from apps.demandas.services import LIMITE_DA_OBSERVACAO, criar_demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.demandas.tests.test_audio import CONFIGURADO

RELATO = "O elevador voltou a operar depois da troca do cabo de tração."


class ModalDeAtualizacaoTests(TestCase):
    """A janela de atualização de uma demanda comum, aberta pela gestão."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Fernanda")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Elevador parado no oitavo andar",
        )

    # -- atalhos ---------------------------------------------------------------

    def _abrir(self):
        resposta = self.client.get(
            reverse("demandas:detalhe", args=[self.demanda.pk]),
            {"abrir": "atualizar"},
        )
        self.assertEqual(resposta.status_code, 200)
        return resposta

    def _janela(self, resposta=None):
        """O trecho da janela, recortado do resto da página."""
        html = (resposta or self._abrir()).content.decode()
        inicio = html.index('id="atualizar-demanda"')
        return html[inicio : html.index("</form>", inicio)]

    def _relato(self, **dados):
        """O primeiro passo do fluxo, como o botão Continuar o envia."""
        return self.client.post(
            reverse("demandas:atualizar", args=[self.demanda.pk]),
            {"etapa_atualizacao": "informacoes", **dados},
        )

    # -- a janela continua sendo a mesma porta ---------------------------------

    def test_a_janela_abre_pela_mesma_acao(self):
        """`?abrir=atualizar` devolve a tela com a janela já aberta."""
        resposta = self._abrir()
        self.assertEqual(resposta.context["modal_aberto"], "atualizar")
        self.assertContains(resposta, 'id="atualizar-demanda"')
        self.assertContains(resposta, "eithra-modal-reaberto")

    def test_o_formulario_posta_no_mesmo_endereco(self):
        """Um envio só: arquivos e relato viajam juntos, como antes."""
        janela = self._janela()
        destino = reverse("demandas:atualizar", args=[self.demanda.pk])
        self.assertIn(f'action="{destino}?aba=visao_geral"', janela)
        self.assertIn('method="post"', janela)
        self.assertIn('enctype="multipart/form-data"', janela)

    # -- composição: larga, baixa e rolável ------------------------------------

    def test_a_janela_e_larga_e_o_corpo_e_que_rola(self):
        janela = self._janela()
        self.assertIn("modal-xl", janela)
        self.assertIn("modal-dialog-scrollable", janela)
        self.assertIn("eithra-modal-operacional", janela)

    def test_o_cabecalho_identifica_a_demanda_em_uma_linha(self):
        resposta = self._abrir()
        janela = self._janela(resposta)
        self.assertIn("Registrar atualização", janela)
        self.assertIn(resposta.context["demanda"]["referencia"], janela)
        self.assertIn("eithra-modal-hero-subtitulo", janela)
        # As duas etapas do fluxo continuam anunciadas no cabeçalho.
        self.assertIn("Informações", janela)
        self.assertIn("Conclusão", janela)

    def test_o_relato_e_o_campo_principal(self):
        """Ele abre a leitura, ocupa a linha inteira e vem antes do resto."""
        janela = self._janela()
        self.assertIn('name="texto"', janela)
        self.assertIn("<textarea", janela)
        self.assertLess(janela.index('name="texto"'), janela.index('name="acao"'))
        self.assertIn('<div class="col-12">', janela)

    def test_os_complementos_se_leem_em_grade_e_campos_opcionais_se_expandem(self):
        """Situação, evidências e acompanhamento mantêm hierarquia responsiva."""
        janela = self._janela()
        self.assertIn("row g-3", janela)
        self.assertIn('name="acao"', janela)
        # A prova é escolhida já nesta etapa: o campo real ocupa a linha inteira,
        # no mesmo lugar em que a pessoa conta o que aconteceu.
        self.assertIn('id="id_evidencias_etapa1"', janela)
        self.assertIn("ou arraste o arquivo aqui", janela)
        self.assertLess(janela.index('name="proxima_acao"'), janela.index("<details"))
        self.assertGreaterEqual(janela.count("col-12 col-lg-6"), 2)
        self.assertNotIn("mb-6", janela)

    def test_o_rodape_tem_uma_acao_principal(self):
        janela = self._janela()
        self.assertIn(">Cancelar<", janela)
        self.assertIn(">Continuar<", janela)
        self.assertEqual(janela.count("eithra-btn-primario"), 1)

    # -- nada do que a operação faz hoje foi perdido ---------------------------

    def test_os_campos_do_fluxo_continuam_na_janela(self):
        janela = self._janela()
        for campo in ("acao", "texto", "etapa_atualizacao"):
            self.assertIn(f'name="{campo}"', janela)
        self.assertIn("csrfmiddlewaretoken", janela)

    def test_o_acompanhamento_faz_parte_da_mesma_janela(self):
        janela = self._janela()
        for campo in (
            "proxima_acao",
            "aguardando_tipo",
            "aguardando_descricao",
            "prazo_proxima_acao",
            "previsao",
            "impedimento",
            "responsavel_acompanhamento",
        ):
            self.assertIn(f'name="{campo}"', janela)
        self.assertIn("<details", janela)
        self.assertIn("Mais informações de acompanhamento", janela)
        self.assertNotIn("Atualizar acompanhamento", janela)

    def test_a_etapa_de_conclusao_continua_igual(self):
        """O segundo passo mostra a leitura, a consequência e as provas."""
        resposta = self._relato(texto=RELATO)
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.context["etapa_atualizacao"], "conclusao")

        janela = self._janela(resposta)
        self.assertIn("O EITHRA identificou", janela)
        self.assertIn('name="confirmacao"', janela)
        self.assertIn('name="evidencias"', janela)
        self.assertIn('value="corrigir"', janela)
        self.assertIn('value="conclusao"', janela)
        self.assertIn('name="proxima_acao"', janela)
        # No segundo passo a ação principal é Confirmar; Cancelar e Corrigir
        # continuam secundárias.
        self.assertEqual(janela.count("eithra-btn-primario"), 1)

    def test_acompanhamento_e_confirmado_no_mesmo_fluxo_movendo_a_demanda(self):
        dados = {
            "etapa_atualizacao": "informacoes",
            "texto": RELATO,
            "proxima_acao": "Confirmar a visita técnica",
            "aguardando_tipo": "",
            "aguardando_descricao": "",
            "prazo_proxima_acao": "",
            "previsao": "",
            "impedimento": "",
            "responsavel_acompanhamento": "",
        }
        revisao = self.client.post(
            reverse("demandas:atualizar", args=[self.demanda.pk]), dados
        )
        self.assertEqual(revisao.status_code, 200)
        self.assertContains(revisao, "Confirmar a visita técnica")
        self.assertContains(revisao, 'name="proxima_acao"')

        dados.update(
            etapa_atualizacao="conclusao",
            confirmacao=revisao.context["confirmacao"],
        )
        resposta = self.client.post(
            reverse("demandas:atualizar", args=[self.demanda.pk]), dados
        )

        self.assertEqual(resposta.status_code, 302)
        self.demanda.refresh_from_db()
        self.assertEqual(self.demanda.proxima_acao, "Confirmar a visita técnica")
        # Contar uma novidade numa demanda que ainda não andava a põe em
        # andamento: operar a demanda é justamente registrar o que aconteceu.
        self.assertEqual(self.demanda.status, StatusDemanda.EM_ANDAMENTO)

    def test_novidade_em_demanda_aberta_leva_a_em_andamento(self):
        etapa = self._relato(texto=RELATO)
        self.client.post(
            reverse("demandas:atualizar", args=[self.demanda.pk]),
            {
                "etapa_atualizacao": "conclusao",
                "texto": RELATO,
                "confirmacao": etapa.context["confirmacao"],
            },
        )

        self.demanda.refresh_from_db()
        self.assertEqual(self.demanda.status, StatusDemanda.EM_ANDAMENTO)

    def test_esperando_fornecedor_grava_a_espera(self):
        escolha = f"{StatusDemanda.AGUARDANDO}:{AguardandoTipo.FORNECEDOR}"
        etapa = self._relato(texto=RELATO, situacao=escolha)
        resposta = self.client.post(
            reverse("demandas:atualizar", args=[self.demanda.pk]),
            {
                "etapa_atualizacao": "conclusao",
                "texto": RELATO,
                "situacao": escolha,
                "confirmacao": etapa.context["confirmacao"],
            },
        )

        self.assertEqual(resposta.status_code, 302)
        self.demanda.refresh_from_db()
        self.assertEqual(self.demanda.status, StatusDemanda.AGUARDANDO)
        self.assertEqual(self.demanda.aguardando_tipo, AguardandoTipo.FORNECEDOR)

    @override_settings(**CONFIGURADO)
    def test_o_relato_continua_podendo_ser_ditado(self):
        """Falar é o mesmo campo escrito de outro jeito — nada mudou nesse fluxo."""
        janela = self._janela()
        self.assertIn("data-eithra-ditar", janela)
        self.assertIn('data-eithra-ditar-campo="#id_texto"', janela)
        self.assertIn("data-eithra-ditar-recado", janela)

    # -- erros continuam onde estavam ------------------------------------------

    def test_o_erro_mantem_a_janela_aberta_e_o_relato_escrito(self):
        resposta = self._relato(texto="A" * (LIMITE_DA_OBSERVACAO + 1))

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(resposta.context["modal_aberto"], "atualizar")
        self.assertEqual(resposta.context["etapa_atualizacao"], "informacoes")

        janela = self._janela(resposta)
        self.assertIn("data-eithra-erro-de-campo", janela)

    # -- responsividade --------------------------------------------------------

    def test_a_composicao_usa_a_regra_das_janelas_operacionais(self):
        css = Path(settings.BASE_DIR, "static", "css", "eithra.css").read_text(
            encoding="utf-8"
        )
        self.assertIn(".eithra-modal-operacional .modal-body", css)
        self.assertIn(".eithra-modal-operacional .modal-footer", css)


class AtualizacaoVaziaTests(TestCase):
    """Nada para registrar não passa da primeira etapa — e o aviso fica no modal.

    Sem relato, prova, mudança de situação ou de acompanhamento, o Continuar e o
    Confirmar recusam. O aviso aparece dentro da própria janela: a mensagem da
    página fica atrás do modal, e quem registra não a veria.
    """

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Fernanda")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.demanda = criar_demanda(
            condominio=cls.condominio,
            criado_por=cls.gestao,
            titulo="Elevador parado no oitavo andar",
        )
        cls.destino = reverse("demandas:atualizar", args=[cls.demanda.pk])
        cls.aviso = "Conte o que aconteceu, anexe uma prova ou mude a situação."

    def setUp(self):
        self.client.force_login(self.gestao)

    def _janela(self, resposta):
        html = resposta.content.decode()
        inicio = html.index('id="atualizar-demanda"')
        return html[inicio : html.index("</form>", inicio)]

    def test_continuar_vazio_fica_na_etapa_um_com_aviso_no_modal(self):
        resposta = self.client.post(
            self.destino, {"etapa_atualizacao": "informacoes"}
        )

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(resposta.context["modal_aberto"], "atualizar")
        self.assertEqual(resposta.context["etapa_atualizacao"], "informacoes")
        self.assertIn(self.aviso, self._janela(resposta))

    def test_confirmar_vazio_devolve_o_aviso_no_modal(self):
        resposta = self.client.post(
            self.destino, {"etapa_atualizacao": "conclusao"}
        )

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(resposta.context["modal_aberto"], "atualizar")
        self.assertIn(self.aviso, self._janela(resposta))

    def test_confirmar_com_texto_volta_para_o_historico_com_o_aviso_curto(self):
        etapa = self.client.post(
            self.destino,
            {"etapa_atualizacao": "informacoes", "texto": RELATO},
        )
        resposta = self.client.post(
            self.destino,
            {
                "etapa_atualizacao": "conclusao",
                "texto": RELATO,
                "confirmacao": etapa.context["confirmacao"],
            },
            follow=True,
        )

        # O relato sozinho numa demanda aberta move a situação para em
        # andamento, e a mudança de situação abre o painel de aviso.
        esperado = (
            f"{reverse('demandas:detalhe', args=[self.demanda.pk])}"
            "?aba=historico&aviso=1"
        )
        self.assertEqual(resposta.redirect_chain[-1][0], esperado)
        self.assertContains(resposta, "Atualização registrada")
