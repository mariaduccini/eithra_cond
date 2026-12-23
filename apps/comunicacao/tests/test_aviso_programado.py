"""O aviso programado, do preenchimento à saída automática.

Verifica o que o C10 pede: o título montado sozinho, o fim antes do início
recusado, o selo do dia, a saída da lista de ativos depois do evento, o
compartilhamento da imagem sem número e o caminho de "Criar aviso programado" a
partir de uma manutenção. Nada de rede: o armazenamento é o de mentira.
"""
from datetime import date, timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.condominios.models import Condominio

from .apoio import (
    StorageDeMentira,
    criar_condominio,
    criar_local,
    criar_manutencao,
    criar_pessoa,
    criar_vinculo,
)
from .. import services
from ..constants import ModeloComunicado, TipoDeAvisoProgramado
from ..forms import ComunicacaoForm
from ..models import Comunicacao


class BaseDoAvisoProgramadoTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.operacao = criar_pessoa("operacao@exemplo.test", "Operação")
        criar_vinculo(self.operacao, self.condominio, papel=Papel.OPERACIONAL)

        self.provider = StorageDeMentira()
        patcher = patch(
            "apps.comunicacao.arquivos.obter_provider", return_value=self.provider
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _condominios(self):
        return Condominio.objects.filter(pk=self.condominio.pk)

    def _momento(self, *, dias=0, hora=8):
        """Um instante de teste, no fuso local, ancorado em hoje."""
        base = timezone.localtime(timezone.now()) + timedelta(days=dias)
        return base.replace(hour=hora, minute=0, second=0, microsecond=0)

    def _dados_do_formulario(self, **campos):
        dados = {
            "condominio": str(self.condominio.pk),
            "modelo": ModeloComunicado.AVISO_PROGRAMADO,
            "orientacao": "vertical",
            "titulo": "",
            "mensagem": "",
            "local": "",
            "periodo": "",
            "publico": "todos",
            "publico_descricao": "",
            "tipo_do_aviso": TipoDeAvisoProgramado.FALTA_DE_AGUA,
            "evento_inicio": "2030-12-05T08:00",
            "evento_fim": "2030-12-05T12:00",
            "areas_afetadas": "Torres A e B",
            "o_que_fazer": "Guarde água",
        }
        dados.update(campos)
        return dados

    def _aviso(self, **campos):
        dados = {
            "titulo": "Falta de água",
            "modelo": ModeloComunicado.AVISO_PROGRAMADO,
            "tipo_do_aviso": TipoDeAvisoProgramado.FALTA_DE_AGUA,
            "evento_inicio": self._momento(dias=1),
            "evento_fim": self._momento(dias=1, hora=12),
            "areas_afetadas": "Torres A e B",
            "o_que_fazer": "Guarde água",
        }
        dados.update(campos)
        return services.criar_comunicacao(
            condominio=self.condominio, criado_por=self.gestao, **dados
        )


class TituloDoAvisoTests(BaseDoAvisoProgramadoTests):
    def test_titulo_montado_com_tipo_e_horario(self):
        formulario = ComunicacaoForm(
            self._dados_do_formulario(), condominios=self._condominios()
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        titulo = formulario.cleaned_data["titulo"]
        self.assertTrue(titulo.startswith("Falta de água"), titulo)
        self.assertIn("8h às 12h", titulo)

    def test_fim_antes_do_inicio_e_recusado(self):
        formulario = ComunicacaoForm(
            self._dados_do_formulario(
                evento_inicio="2030-12-05T12:00", evento_fim="2030-12-05T08:00"
            ),
            condominios=self._condominios(),
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("evento_fim", formulario.errors)

    def test_aviso_sem_inicio_e_recusado(self):
        formulario = ComunicacaoForm(
            self._dados_do_formulario(evento_inicio=""), condominios=self._condominios()
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("evento_inicio", formulario.errors)

    def test_titulo_escrito_a_mao_e_respeitado(self):
        formulario = ComunicacaoForm(
            self._dados_do_formulario(titulo="Água volta ao meio-dia"),
            condominios=self._condominios(),
        )

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["titulo"], "Água volta ao meio-dia")


class SeloDoPeriodoTests(BaseDoAvisoProgramadoTests):
    def test_selo_e_amanha_na_vespera(self):
        aviso = self._aviso(
            evento_inicio=self._momento(dias=1),
            evento_fim=self._momento(dias=1, hora=12),
        )

        self.assertEqual(aviso.selo_do_periodo, "É amanhã")

    def test_selo_e_hoje_no_dia(self):
        aviso = self._aviso(
            evento_inicio=self._momento(dias=0),
            evento_fim=self._momento(dias=0, hora=23),
        )

        self.assertEqual(aviso.selo_do_periodo, "É hoje")

    def test_sem_selo_quando_o_evento_esta_longe(self):
        aviso = self._aviso(
            evento_inicio=self._momento(dias=10),
            evento_fim=self._momento(dias=10, hora=12),
        )

        self.assertEqual(aviso.selo_do_periodo, "")


class SaidaDosAtivosTests(BaseDoAvisoProgramadoTests):
    def test_aviso_sai_dos_ativos_depois_do_fim(self):
        aviso = self._aviso(
            evento_inicio=self._momento(dias=-2),
            evento_fim=self._momento(dias=-1),
        )

        vigentes = Comunicacao.objects.vigentes().values_list("pk", flat=True)
        self.assertNotIn(aviso.pk, vigentes)

    def test_aviso_em_curso_continua_ativo(self):
        aviso = self._aviso(
            evento_inicio=self._momento(dias=0),
            evento_fim=self._momento(dias=1, hora=12),
        )

        vigentes = Comunicacao.objects.vigentes().values_list("pk", flat=True)
        self.assertIn(aviso.pk, vigentes)

    def test_comunicado_comum_nunca_sai_por_data(self):
        comum = services.criar_comunicacao(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Aviso aos moradores",
        )

        vigentes = Comunicacao.objects.vigentes().values_list("pk", flat=True)
        self.assertIn(comum.pk, vigentes)


class CompartilhamentoTests(BaseDoAvisoProgramadoTests):
    def test_compartilhar_leva_a_imagem_e_o_texto_sem_numero(self):
        aviso = self._aviso(mensagem="A água para das 8h às 12h.")
        services.gerar_card(aviso, usuario=self.gestao)

        self.client.force_login(self.gestao)
        resposta = self.client.get(reverse("comunicacao:detalhe", args=[aviso.pk]))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "data-eithra-compartilhar-imagem")
        self.assertContains(resposta, "data-eithra-copiar-texto")
        self.assertContains(resposta, aviso.titulo)
        # "wa.me/" seguido de número é o que não se quer: o grupo é escolha dela.
        self.assertNotIn("wa.me/55", resposta.content.decode())


class AvisoAPartirDaManutencaoTests(BaseDoAvisoProgramadoTests):
    def test_criar_aviso_programado_vem_preenchido(self):
        local = criar_local(self.condominio, nome="Torre A")
        manutencao = criar_manutencao(
            self.condominio,
            self.gestao,
            titulo="Troca da bomba do reservatório",
            local=local,
            data_prevista=date(2030, 12, 5),
        )

        self.client.force_login(self.gestao)
        resposta = self.client.get(
            reverse("comunicacao:criar") + f"?aviso=1&manutencao={manutencao.pk}"
        )

        self.assertEqual(resposta.status_code, 200)
        inicial = resposta.context["formulario"].initial
        self.assertEqual(inicial["modelo"], ModeloComunicado.AVISO_PROGRAMADO)
        self.assertEqual(
            inicial["tipo_do_aviso"], TipoDeAvisoProgramado.FALTA_DE_AGUA
        )
        self.assertEqual(inicial["areas_afetadas"], "Torre A")
        self.assertEqual(inicial["o_que_fazer"], "Guarde água")
        self.assertEqual(timezone.localtime(inicial["evento_inicio"]).date(), date(2030, 12, 5))

    def test_atalho_do_aviso_aponta_para_o_mesmo_condominio(self):
        manutencao = criar_manutencao(
            self.condominio, self.gestao, titulo="Elevador parado para revisão"
        )

        self.client.force_login(self.gestao)
        resposta = self.client.get(
            reverse("comunicacao:criar") + f"?aviso=1&manutencao={manutencao.pk}"
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(
            resposta.context["formulario"].initial["tipo_do_aviso"],
            TipoDeAvisoProgramado.ELEVADOR,
        )


class PermissoesDoAvisoTests(BaseDoAvisoProgramadoTests):
    def test_gestao_abre_o_formulario_do_aviso(self):
        self.client.force_login(self.gestao)
        resposta = self.client.get(reverse("comunicacao:criar") + "?aviso=1")
        self.assertEqual(resposta.status_code, 200)

    def test_operacao_nao_abre_o_formulario_do_aviso(self):
        self.client.force_login(self.operacao)
        resposta = self.client.get(reverse("comunicacao:criar") + "?aviso=1")
        self.assertEqual(resposta.status_code, 404)

    def test_post_cria_o_aviso_programado(self):
        self.client.force_login(self.gestao)
        resposta = self.client.post(
            reverse("comunicacao:criar"), self._dados_do_formulario()
        )

        self.assertEqual(resposta.status_code, 302)
        aviso = Comunicacao.objects.get(modelo=ModeloComunicado.AVISO_PROGRAMADO)
        self.assertEqual(aviso.tipo_do_aviso, TipoDeAvisoProgramado.FALTA_DE_AGUA)
        self.assertIn("Falta de água", aviso.titulo)
