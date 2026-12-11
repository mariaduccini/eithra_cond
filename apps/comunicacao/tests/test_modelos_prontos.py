"""Os comunicados prontos e a imagem direto no WhatsApp.

O que se verifica aqui é que a semeadura é idempotente e liga os pares nos dois
sentidos, que preencher troca as lacunas e recusa a que ficou em branco, que a
tela do pronto volta preenchida, que a normalização usa o par do modelo e que a
imagem sai deste domínio. Nada de rede: o armazenamento é o de mentira.
"""
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel

from .apoio import (
    StorageDeMentira,
    criar_condominio,
    criar_equipamento,
    criar_manutencao,
    criar_pessoa,
    criar_vinculo,
)
from .. import prontos
from ..constants import OrigemComunicado, TipoEventoComunicacao
from ..models import Comunicacao, HistoricoComunicacao, ModeloDeComunicado


class BaseDosProntosTests(TestCase):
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

    def _semear(self):
        call_command("semear_modelos_de_comunicado", condominio=str(self.condominio.pk))

    def _modelo(self, nome):
        return ModeloDeComunicado.objects.get(condominio=self.condominio, nome=nome)

    def _comunicacao(self, **campos):
        from .. import services

        dados = {"titulo": "Aviso aos moradores"}
        dados.update(campos)
        return services.criar_comunicacao(
            condominio=self.condominio, criado_por=self.gestao, **dados
        )


class SemeaduraTests(BaseDosProntosTests):
    def test_semear_cria_a_lista_e_e_idempotente(self):
        self._semear()
        total = ModeloDeComunicado.objects.filter(condominio=self.condominio).count()
        self.assertEqual(total, 17)

        self._semear()
        self.assertEqual(
            ModeloDeComunicado.objects.filter(condominio=self.condominio).count(), 17
        )

    def test_pares_apontam_um_para_o_outro(self):
        self._semear()
        parado = self._modelo("Elevador social parado")
        funcionando = self._modelo("Elevador social funcionando")

        self.assertEqual(parado.par, funcionando)
        self.assertEqual(funcionando.par, parado)


class PreencherTests(BaseDosProntosTests):
    def test_preencher_troca_as_lacunas_sem_deixar_chaves(self):
        self._semear()
        modelo = self._modelo("Falta de água programada")

        campos = prontos.preencher(
            modelo,
            {"data": "2026-12-20", "hora_inicio": "08:00", "hora_fim": "12:00"},
        )

        for chave in ("titulo", "selo", "mensagem", "bloco_apoio", "nota", "fechamento"):
            self.assertNotIn("{", campos[chave])
            self.assertNotIn("}", campos[chave])
        self.assertIn("20/12", campos["mensagem"])
        self.assertIn("08:00", campos["mensagem"])

    def test_lacuna_em_branco_recusa_com_o_rotulo(self):
        self._semear()
        modelo = self._modelo("Falta de água programada")

        with self.assertRaises(ValueError) as erro:
            prontos.preencher(modelo, {"hora_inicio": "08:00", "hora_fim": "12:00"})

        self.assertIn("Data", str(erro.exception))


class SugestaoTests(BaseDosProntosTests):
    def test_manutencao_de_elevador_social_sugere_o_modelo(self):
        self._semear()
        equipamento = criar_equipamento(self.condominio, nome="Elevador social")
        manutencao = criar_manutencao(
            self.condominio, self.gestao, titulo="Chamado no elevador", equipamento=equipamento
        )
        origem = {
            "origem_tipo": OrigemComunicado.MANUTENCAO,
            "origem_manutencao": manutencao,
            "condominio": self.condominio,
            "rotulo": "Manutenção · Chamado no elevador",
            "titulo_sugerido": manutencao.titulo,
            "aviso": False,
        }

        modelo = prontos.sugerir_para_origem(self.condominio, origem)

        self.assertIsNotNone(modelo)
        self.assertEqual(modelo.nome, "Elevador social parado")


class UsarProntoTests(BaseDosProntosTests):
    def test_post_usar_pronto_volta_com_o_formulario_preenchido(self):
        self._semear()
        modelo = self._modelo("Falta de água programada")
        self.client.force_login(self.gestao)

        resposta = self.client.post(
            reverse("comunicacao:criar"),
            {
                "acao": "usar-pronto",
                "pronto": str(modelo.pk),
                "data": "2026-12-20",
                "hora_inicio": "08:00",
                "hora_fim": "12:00",
            },
        )

        self.assertEqual(resposta.status_code, 200)
        formulario = resposta.context["formulario"]
        self.assertEqual(formulario["titulo"].value(), "Falta de água programada")
        self.assertIn("20/12", formulario["mensagem"].value())

    def test_morador_nao_alcanca_o_pronto(self):
        self._semear()
        modelo = self._modelo("Falta de água programada")
        self.client.force_login(self.operacao)

        resposta = self.client.get(
            reverse("comunicacao:criar") + f"?pronto={modelo.pk}"
        )

        self.assertEqual(resposta.status_code, 404)


class NormalizarPeloParTests(BaseDosProntosTests):
    def test_volta_ao_normal_usa_o_titulo_do_par(self):
        self._semear()
        comunicacao = self._comunicacao(titulo="Piscina interditada")
        comunicacao.modelo_pronto = self._modelo("Piscina interditada para manutenção")
        comunicacao.save(update_fields=["modelo_pronto"])
        self.client.force_login(self.gestao)

        resposta = self.client.post(
            reverse("comunicacao:normalizar", args=[comunicacao.pk])
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(
            Comunicacao.objects.filter(
                condominio=self.condominio, titulo="Piscina liberada"
            ).exists()
        )


class ImagemTests(BaseDosProntosTests):
    def _pronta(self):
        from .. import services

        comunicacao = self._comunicacao()
        services.gerar_card(comunicacao, usuario=self.gestao)
        comunicacao.refresh_from_db()
        return comunicacao

    def test_imagem_sai_daqui_como_png(self):
        comunicacao = self._pronta()
        self.client.force_login(self.gestao)

        with patch(
            "apps.comunicacao.views.desenhar_png", return_value=b"\x89PNG\r\n"
        ):
            resposta = self.client.get(
                reverse("comunicacao:imagem", args=[comunicacao.pk])
            )

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta["Content-Type"], "image/png")

    def test_registrar_coloca_o_compartilhamento_no_historico(self):
        comunicacao = self._pronta()
        self.client.force_login(self.gestao)

        with patch(
            "apps.comunicacao.views.desenhar_png", return_value=b"\x89PNG\r\n"
        ):
            self.client.get(
                reverse("comunicacao:imagem", args=[comunicacao.pk]) + "?registrar=1"
            )

        evento = HistoricoComunicacao.objects.get(
            comunicacao=comunicacao, tipo_evento=TipoEventoComunicacao.COMPARTILHADA
        )
        self.assertIn("Compartilhado", evento.descricao)

    def test_morador_nao_alcanca_a_imagem(self):
        comunicacao = self._pronta()
        self.client.force_login(self.operacao)

        resposta = self.client.get(reverse("comunicacao:imagem", args=[comunicacao.pk]))

        self.assertEqual(resposta.status_code, 404)

    def test_detalhe_traz_o_botao_apontando_para_a_imagem(self):
        comunicacao = self._pronta()
        self.client.force_login(self.gestao)

        resposta = self.client.get(reverse("comunicacao:detalhe", args=[comunicacao.pk]))

        self.assertContains(resposta, "data-eithra-compartilhar-imagem")
        self.assertContains(
            resposta, reverse("comunicacao:imagem", args=[comunicacao.pk])
        )
