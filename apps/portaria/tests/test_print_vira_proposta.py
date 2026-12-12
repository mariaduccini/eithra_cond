"""O print do WhatsApp ou o e-mail do morador vira uma proposta.

O que estes testes travam: a leitura só usa a IA local — sem ela, nada é lido e
a IA externa nunca é chamada; a proposta volta preenchida e nada é gravado antes
do toque em confirmar; a liberação pedida pela portaria vira pendência para a
gestão, e só a gestão cadastra a liberação permanente; e o código de entrega
lido vai para o cadastro da pessoa da unidade.
"""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.demandas.constants import AreaDemanda
from apps.demandas.models import Demanda
from apps.portaria import leitura_print
from apps.portaria.models import AutorizacaoPortaria, LiberacaoPermanente
from apps.portaria.tests import apoio

# A IA local ligada: um endereço da própria máquina com um modelo escolhido.
IA_LOCAL = {
    "EITHRA_INSPETOR_BASE_URL": "http://localhost:11434",
    "EITHRA_INSPETOR_MODEL": "llama3",
}


class PrintViraPropostaTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.porteiro = apoio.criar_pessoa("porteiro.print@teste.com", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.sindica = apoio.criar_pessoa("sindica.print@teste.com", "Síndica")
        apoio.criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)
        self.unidade = comunidade_apoio.criar_unidade(
            self.condominio, identificador="301"
        )

    def _print(self):
        return SimpleUploadedFile(
            "print.jpg", b"\xff\xd8\xff\xe0conversa", content_type="image/jpeg"
        )

    # -- A leitura só com IA local ------------------------------------------

    @override_settings(**IA_LOCAL)
    @patch("apps.core.llm.pedir_json_para")
    def test_ia_local_visita_vira_proposta_sem_gravar(self, pedir):
        pedir.return_value = {
            "tipo": "visita",
            "unidade": "301",
            "nome": "Ricardo Visita",
            "instrucao": "sobe",
        }
        self.client.force_login(self.porteiro)
        resposta = self.client.post(
            reverse("portaria:ler_print_portaria"),
            {"condominio": str(self.condominio.pk), "print": self._print()},
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Ricardo Visita")
        self.assertContains(resposta, "301")
        self.assertTrue(pedir.called)
        # A proposta é proposta: nada nasce no banco antes de confirmar.
        self.assertFalse(AutorizacaoPortaria.objects.exists())
        self.assertFalse(LiberacaoPermanente.objects.exists())

    @override_settings(
        EITHRA_INSPETOR_BASE_URL="https://api.openai.com/v1",
        EITHRA_INSPETOR_MODEL="gpt-4o",
        EITHRA_LLM_BASE_URL="https://api.openai.com/v1",
        EITHRA_LLM_MODEL="gpt-4o",
    )
    @patch("apps.core.llm.pedir_json")
    @patch("apps.core.llm.pedir_json_para")
    def test_sem_ia_local_nao_chama_ia_externa(self, pedir_para, pedir):
        self.assertIsNone(
            leitura_print.ler(b"\xff\xd8\xff", "image/jpeg", "e-mail do morador")
        )
        pedir.assert_not_called()
        pedir_para.assert_not_called()

    # -- Quem cadastra a liberação ------------------------------------------

    def test_porteiro_libera_vira_pendencia_para_gestao(self):
        self.client.force_login(self.porteiro)
        resposta = self.client.post(
            reverse("portaria:confirmar_print_portaria"),
            {
                "condominio": str(self.condominio.pk),
                "tipo": "liberacao",
                "unidade": str(self.unidade.pk),
                "nome": "Maria Diarista",
                "quem_autorizou": "Joana Moradora",
                "meio": "whatsapp",
                "instrucao": "interfonar",
            },
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertFalse(LiberacaoPermanente.objects.exists())
        self.assertTrue(
            Demanda.objects.filter(
                condominio=self.condominio, area=AreaDemanda.ADMINISTRATIVA
            ).exists()
        )

    def test_sindica_libera_cria_liberacao(self):
        self.client.force_login(self.sindica)
        resposta = self.client.post(
            reverse("portaria:confirmar_print_portaria"),
            {
                "condominio": str(self.condominio.pk),
                "tipo": "liberacao",
                "unidade": str(self.unidade.pk),
                "nome": "Maria Diarista",
                "meio": "email",
                "instrucao": "interfonar",
            },
        )
        self.assertEqual(resposta.status_code, 302)
        liberacao = LiberacaoPermanente.objects.get(nome="Maria Diarista")
        self.assertEqual(liberacao.unidade, self.unidade)
        self.assertEqual(liberacao.meio, "email")

    # -- O código de entrega ------------------------------------------------

    def test_codigo_grava_no_cadastro_da_pessoa(self):
        morador = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio, nome="Joana Moradora"
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, morador, self.unidade
        )
        self.client.force_login(self.porteiro)
        resposta = self.client.post(
            reverse("portaria:confirmar_print_portaria"),
            {
                "condominio": str(self.condominio.pk),
                "tipo": "codigo",
                "unidade": str(self.unidade.pk),
                "codigo": "4567",
            },
        )
        self.assertEqual(resposta.status_code, 302)
        morador.refresh_from_db()
        self.assertEqual(morador.codigo_entrega, "4567")
