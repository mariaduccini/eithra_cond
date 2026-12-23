"""O aviso ao morador — ou ao grupo — depois de registrar a atualização.

O texto que o morador lê é um campo separado do relato interno, e o relato
nunca atravessa para o aviso. O painel "Avisar" só abre sozinho quando a
situação muda; nas outras atualizações resta o "Avisar agora". Nada é enviado
sem clique: cada botão registra o ato no histórico e abre o WhatsApp ou cria o
card de comunicação. Nenhum dado real entra aqui — nomes e títulos são de teste.
"""
from urllib.parse import quote

from django.test import TestCase
from django.urls import reverse

from apps.comunicacao.constants import (
    OrigemComunicado,
    StatusComunicacao,
)
from apps.comunicacao.models import Comunicacao
from apps.comunidade.tests.apoio import criar_pessoa_da_comunidade
from apps.condominios.constants import Papel
from apps.demandas.constants import (
    AreaDemanda,
    ImpactoDemanda,
    StatusDemanda,
    TipoEventoDemanda,
)
from apps.demandas.models import HistoricoDemanda
from apps.demandas.services import alterar_status, criar_demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)

TITULO = "Elevador social parado"
RELATO_INTERNO = "Trocar o contator do quadro do elevador social"
TEXTO_AO_MORADOR = "O conserto do elevador social começou."


class AvisoAposAtualizacaoTests(TestCase):
    """O painel é oferecido quando a situação muda — e só então."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Fernanda Gestora")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.local = criar_local(cls.condominio, "Hall social")

    def setUp(self):
        self.client.force_login(self.gestao)
        self.morador = criar_pessoa_da_comunidade(
            self.condominio, nome="Joana Moradora"
        )
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo=TITULO,
            descricao="O elevador social parou entre o térreo e o primeiro andar.",
            local=self.local,
            solicitante=self.morador,
            responsavel=self.gestao,
        )

    # -- Apoio -----------------------------------------------------------------

    def _url_atualizar(self):
        return reverse("demandas:atualizar", args=[self.demanda.pk])

    def _continuar(self, **dados):
        """A primeira etapa da atualização, que devolve a revisão."""
        return self.client.post(
            self._url_atualizar(),
            {"etapa_atualizacao": "informacoes", **dados},
        )

    def _confirmar(self, confirmacao, **dados):
        """A confirmação, que registra de verdade."""
        return self.client.post(
            self._url_atualizar(),
            {"etapa_atualizacao": "conclusao", "confirmacao": confirmacao, **dados},
        )

    def _painel(self):
        return self.client.get(
            reverse("demandas:detalhe", args=[self.demanda.pk])
            + "?aba=historico&aviso=1"
        )

    def _mudar_situacao_com_texto(self, demanda=None):
        """Registra a mudança para em andamento levando o texto ao morador."""
        demanda = demanda or self.demanda
        url = reverse("demandas:atualizar", args=[demanda.pk])
        revisao = self.client.post(
            url,
            {
                "etapa_atualizacao": "informacoes",
                "situacao": StatusDemanda.EM_ANDAMENTO,
                "texto": RELATO_INTERNO,
            },
        )
        return self.client.post(
            url,
            {
                "etapa_atualizacao": "conclusao",
                "confirmacao": revisao.context["confirmacao"],
                "situacao": StatusDemanda.EM_ANDAMENTO,
                "texto": RELATO_INTERNO,
                "texto_para_morador": TEXTO_AO_MORADOR,
            },
        )

    # -- Quando o painel é oferecido ------------------------------------------

    def test_mudanca_de_situacao_oferece_o_texto_e_abre_o_painel(self):
        revisao = self._continuar(
            situacao=StatusDemanda.EM_ANDAMENTO, texto=RELATO_INTERNO
        )
        self.assertEqual(revisao.status_code, 200)
        self.assertTrue(revisao.context["resumo_atualizacao"]["mudou_status"])
        # O campo do texto ao morador é oferecido, pré-preenchido pela regra.
        self.assertContains(revisao, "O que o morador vai ler")
        self.assertContains(revisao, 'name="texto_para_morador"')

        resposta = self._confirmar(
            revisao.context["confirmacao"],
            situacao=StatusDemanda.EM_ANDAMENTO,
            texto=RELATO_INTERNO,
            texto_para_morador=TEXTO_AO_MORADOR,
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertIn("aviso=1", resposta["Location"])

        painel = self.client.get(resposta["Location"])
        self.assertEqual(painel.status_code, 200)
        self.assertContains(painel, 'data-eithra-aviso')
        self.assertContains(painel, TEXTO_AO_MORADOR)

    def test_anotacao_sem_mudanca_nao_oferece_o_painel(self):
        # Em andamento: registrar só uma anotação não muda a situação.
        alterar_status(
            demanda=self.demanda,
            usuario=self.gestao,
            novo_status=StatusDemanda.EM_ANDAMENTO,
        )
        self.demanda.refresh_from_db()

        revisao = self._continuar(texto="Conferido hoje pela manhã.")
        self.assertFalse(revisao.context["resumo_atualizacao"]["mudou_status"])
        self.assertNotContains(revisao, "O que o morador vai ler")

        resposta = self._confirmar(
            revisao.context["confirmacao"], texto="Conferido hoje pela manhã."
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertNotIn("aviso=1", resposta["Location"])

        detalhe = self.client.get(reverse("demandas:detalhe", args=[self.demanda.pk]))
        self.assertContains(detalhe, "Avisar agora")
        self.assertNotContains(detalhe, "data-eithra-aviso")

    # -- Quem recebe -----------------------------------------------------------

    def test_morador_sem_autorizacao_so_tem_copiar(self):
        # Unidade: o grupo não entra, para isolar o morador.
        self.demanda.impacto = ImpactoDemanda.UNIDADE
        self.demanda.save(update_fields=["impacto"])
        self._mudar_situacao_com_texto()

        painel = self._painel()
        self.assertContains(painel, "Copiar texto")
        self.assertNotContains(painel, "WhatsApp para")
        self.assertNotContains(painel, "wa.me/?text=")

    def test_morador_com_autorizacao_tem_o_whatsapp_dele(self):
        self.morador.whatsapp = "11999998888"
        self.morador.aceita_avisos_whatsapp = True
        self.morador.save()
        self._mudar_situacao_com_texto()

        painel = self._painel()
        self.assertContains(painel, "WhatsApp para Joana Moradora")
        self.assertNotContains(painel, "Copiar texto")

    def test_demanda_operacional_de_area_comum_oferece_o_grupo(self):
        painel = self._painel()
        self.assertContains(painel, "escolher o grupo")
        self.assertContains(painel, "Gerar card")

    def test_demanda_de_unidade_nao_vai_ao_grupo(self):
        self.demanda.impacto = ImpactoDemanda.UNIDADE
        self.demanda.save(update_fields=["impacto"])
        self._mudar_situacao_com_texto()

        painel = self._painel()
        self.assertNotContains(painel, "escolher o grupo")
        self.assertNotContains(painel, "Gerar card")

    def test_demanda_administrativa_nao_vai_ao_grupo(self):
        self.demanda.area = AreaDemanda.ADMINISTRATIVA
        self.demanda.visivel_para_morador = False
        self.demanda.save(update_fields=["area", "visivel_para_morador"])
        self._mudar_situacao_com_texto()

        painel = self._painel()
        self.assertNotContains(painel, "escolher o grupo")
        self.assertNotContains(painel, "Gerar card")

    def test_sem_morador_e_sem_grupo_o_painel_explica(self):
        self.demanda.solicitante = None
        self.demanda.impacto = ImpactoDemanda.UNIDADE
        self.demanda.save(update_fields=["solicitante", "impacto"])
        self._mudar_situacao_com_texto()

        painel = self._painel()
        self.assertContains(painel, "não pode ir ao grupo")
        self.assertNotContains(painel, "WhatsApp para")
        self.assertNotContains(painel, "Gerar card")

    # -- O que atravessa e o que não atravessa ---------------------------------

    def test_o_relato_interno_nunca_aparece_no_link(self):
        self.morador.whatsapp = "11999998888"
        self.morador.aceita_avisos_whatsapp = True
        self.morador.save()
        self._mudar_situacao_com_texto()

        resposta = self.client.post(
            reverse("demandas:avisar_morador", args=[self.demanda.pk]),
            {"pessoa": str(self.morador.pk)},
        )
        self.assertEqual(resposta.status_code, 302)
        endereco = resposta["Location"]
        self.assertTrue(endereco.startswith("https://wa.me/5511999998888?text="))
        self.assertIn(quote(TEXTO_AO_MORADOR, safe=""), endereco)
        # O relato interno não vai no aviso: só o texto ao morador e o link.
        self.assertNotIn(quote(RELATO_INTERNO, safe=""), endereco)

    def test_cpf_ou_valor_bloqueia_o_texto_ao_morador(self):
        revisao = self._continuar(
            situacao=StatusDemanda.EM_ANDAMENTO, texto=RELATO_INTERNO
        )
        resposta = self._confirmar(
            revisao.context["confirmacao"],
            situacao=StatusDemanda.EM_ANDAMENTO,
            texto=RELATO_INTERNO,
            texto_para_morador="Pague R$ 200 e ligue no 123.456.789-00.",
        )
        self.assertEqual(resposta.status_code, 400)
        self.assertContains(resposta, "não pode trazer CPF", status_code=400)

        # A situação não mudou: a recusa não registrou nada.
        self.demanda.refresh_from_db()
        self.assertEqual(self.demanda.status, StatusDemanda.ABERTA)

    # -- O histórico registra o clique -----------------------------------------

    def test_o_clique_no_whatsapp_registra_o_aviso_no_historico(self):
        self.morador.whatsapp = "11999998888"
        self.morador.aceita_avisos_whatsapp = True
        self.morador.save()
        self._mudar_situacao_com_texto()

        self.client.post(
            reverse("demandas:avisar_morador", args=[self.demanda.pk]),
            {"pessoa": str(self.morador.pk)},
        )
        evento = (
            HistoricoDemanda.objects.filter(
                demanda=self.demanda, tipo_evento=TipoEventoDemanda.COMUNICADO
            )
            .order_by("-data_hora")
            .first()
        )
        self.assertIsNotNone(evento)
        self.assertIn(
            "Aviso aberto no WhatsApp para morador Joana Moradora", evento.descricao
        )
        # O histórico diz que o aviso foi aberto — nunca que foi enviado.
        self.assertNotIn("enviado", evento.descricao.lower())

    def test_o_aviso_ao_grupo_registra_o_clique(self):
        self._mudar_situacao_com_texto()
        resposta = self.client.post(
            reverse("demandas:avisar_grupo", args=[self.demanda.pk])
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(resposta["Location"].startswith("https://wa.me/?text="))

        evento = (
            HistoricoDemanda.objects.filter(
                demanda=self.demanda, tipo_evento=TipoEventoDemanda.COMUNICADO
            )
            .order_by("-data_hora")
            .first()
        )
        self.assertIn("para o grupo do condomínio", evento.descricao)

    def test_gerar_card_cria_o_comunicado_rascunho_e_registra(self):
        self._mudar_situacao_com_texto()
        resposta = self.client.post(
            reverse("demandas:gerar_card_do_aviso", args=[self.demanda.pk])
        )
        self.assertEqual(resposta.status_code, 302)

        comunicacao = Comunicacao.objects.get()
        self.assertEqual(comunicacao.status, StatusComunicacao.RASCUNHO)
        self.assertEqual(comunicacao.origem_tipo, OrigemComunicado.DEMANDA)
        self.assertEqual(comunicacao.origem_demanda_id, self.demanda.pk)
        self.assertIn(TEXTO_AO_MORADOR, comunicacao.mensagem)

        self.assertTrue(
            HistoricoDemanda.objects.filter(
                demanda=self.demanda,
                tipo_evento=TipoEventoDemanda.COMUNICADO,
                descricao="Card de comunicação criado",
            ).exists()
        )
