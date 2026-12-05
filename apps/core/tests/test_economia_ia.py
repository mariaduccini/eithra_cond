"""Economia de IA paga: provedor próprio do áudio, cache, filtro e contador.

O que se prova aqui é que a conta da IA fica sob controle sem guardar conteúdo
de ninguém: o áudio tem endereço e credencial próprios quando configurado; o
mesmo pedido não é cobrado duas vezes; a correspondência de massa do Gmail é
descartada antes de qualquer chamada; o contador anota a chamada — e só a
chamada —; e o bloco do mês aparece apenas para quem responde pelo condomínio.

O limite da gravação é do controlador de voz, que roda no navegador e não tem
executor de JavaScript no projeto: a garantia vive no próprio arquivo servido e
é conferida lendo-o, como já se faz com os demais compromissos do controlador.
"""
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.core import audio, economia, email_interpretacao, llm
from apps.core.email_interpretacao import Consequencia
from apps.core.models import CacheDeLeitura, UsoDeIA
from apps.manutencoes.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo

MODELO = "modelo-de-teste"
CONFIGURADO = {
    "EITHRA_LLM_API_KEY": "chave-de-teste",
    "EITHRA_LLM_BASE_URL": "https://provedor.invalido/v1",
    "EITHRA_LLM_MODEL": MODELO,
}


class RespostaFalsa:
    """Resposta mínima, usada como gerenciador de contexto."""

    def __init__(self, corpo=b"{}"):
        if isinstance(corpo, bytes):
            self._corpo = corpo
        elif isinstance(corpo, str):
            self._corpo = corpo.encode("utf-8")
        else:
            self._corpo = json.dumps(corpo).encode("utf-8")

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


# ---------------------------------------------------------------------------
# Provedor próprio do áudio
# ---------------------------------------------------------------------------


class ProvedorProprioDoAudioTests(SimpleTestCase):
    """O áudio pode ter endereço e credencial próprios, separados do texto."""

    @override_settings(
        EITHRA_AUDIO_BASE_URL="https://audio.invalido/v1",
        EITHRA_AUDIO_API_KEY="chave-do-audio",
        EITHRA_LLM_BASE_URL="https://texto.invalido/v1",
        EITHRA_LLM_API_KEY="chave-do-texto",
    )
    def test_o_audio_usa_o_endereco_e_a_credencial_proprios(self):
        self.assertEqual(audio._base(), "https://audio.invalido/v1")
        self.assertEqual(audio._credencial(), "chave-do-audio")
        self.assertTrue(audio._endereco().startswith("https://audio.invalido/v1/"))

    @override_settings(
        EITHRA_AUDIO_BASE_URL="",
        EITHRA_AUDIO_API_KEY="",
        EITHRA_LLM_BASE_URL="https://texto.invalido/v1",
        EITHRA_LLM_API_KEY="chave-do-texto",
    )
    def test_sem_endereco_proprio_o_audio_usa_o_da_leitura(self):
        self.assertEqual(audio._base(), "https://texto.invalido/v1")
        self.assertEqual(audio._credencial(), "chave-do-texto")


# ---------------------------------------------------------------------------
# Cache da leitura
# ---------------------------------------------------------------------------


class CacheDaLeituraTests(TestCase):
    """O mesmo pedido não volta ao provedor — a resposta paga é reaproveitada."""

    @override_settings(**CONFIGURADO)
    @patch("apps.core.llm.urllib.request.urlopen")
    def test_o_mesmo_pedido_nao_e_cobrado_de_novo(self, urlopen):
        urlopen.return_value = RespostaFalsa(
            {"choices": [{"message": {"content": json.dumps({"ok": True})}}]}
        )

        primeira = llm.pedir_json(sistema="s", pedido="o mesmo texto", modulo="demandas")
        segunda = llm.pedir_json(sistema="s", pedido="o mesmo texto", modulo="demandas")

        self.assertEqual(primeira, {"ok": True})
        self.assertEqual(segunda, {"ok": True})
        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(CacheDeLeitura.objects.count(), 1)

    @override_settings(**CONFIGURADO)
    @patch("apps.core.llm.urllib.request.urlopen")
    def test_pedido_diferente_e_lido_de_novo(self, urlopen):
        urlopen.return_value = RespostaFalsa(
            {"choices": [{"message": {"content": json.dumps({"ok": True})}}]}
        )

        llm.pedir_json(sistema="s", pedido="primeiro texto")
        llm.pedir_json(sistema="s", pedido="outro texto")

        self.assertEqual(urlopen.call_count, 2)

    def test_a_limpeza_apaga_so_o_cache_velho(self):
        velha = CacheDeLeitura.objects.create(chave="velha", modelo=MODELO, resposta={})
        CacheDeLeitura.objects.filter(pk=velha.pk).update(
            criado_em=timezone.now() - timedelta(days=economia.DIAS_DE_CACHE + 1)
        )
        nova = CacheDeLeitura.objects.create(chave="nova", modelo=MODELO, resposta={})

        apagadas = economia.limpar_cache_antigo()

        self.assertEqual(apagadas, 1)
        self.assertTrue(CacheDeLeitura.objects.filter(pk=nova.pk).exists())
        self.assertFalse(CacheDeLeitura.objects.filter(pk=velha.pk).exists())


# ---------------------------------------------------------------------------
# Contador de uso
# ---------------------------------------------------------------------------


class ContadorSemConteudoTests(TestCase):
    """A chamada paga vira uma linha — e a linha não guarda o que foi dito."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")

    def _pedido(self, **campos):
        base = {
            "conteudo": b"RIFF....WEBM",
            "nome_do_arquivo": "recado.webm",
            "content_type": "audio/webm",
            "condominio": self.condominio,
            "usuario": SimpleNamespace(pk=1, is_authenticated=True),
            "contexto": "demandas",
        }
        base.update(campos)
        return audio.PedidoDeAudio(**base)

    @override_settings(
        EITHRA_LLM_API_KEY="chave",
        EITHRA_LLM_BASE_URL="https://provedor.invalido/v1",
        EITHRA_AUDIO_MODEL="modelo-transcricao",
    )
    @patch("apps.core.audio.urllib.request.urlopen")
    def test_o_audio_transcrito_entra_no_contador(self, urlopen):
        urlopen.return_value = RespostaFalsa(
            {"text": "O elevador de serviço parou no oitavo andar.", "duration": 3.2}
        )

        resultado = audio.transcrever(self._pedido())

        self.assertTrue(resultado.obtida)
        uso = UsoDeIA.objects.get()
        self.assertEqual(uso.tipo, "audio")
        self.assertEqual(uso.modulo, "demandas")
        self.assertEqual(uso.condominio, self.condominio)
        self.assertEqual(uso.segundos, 3.2)

    def test_o_contador_nao_tem_campo_de_conteudo(self):
        campos = {campo.name for campo in UsoDeIA._meta.concrete_fields}
        self.assertEqual(
            campos,
            {"id", "tipo", "modulo", "condominio", "segundos", "caracteres", "criado_em"},
        )


# ---------------------------------------------------------------------------
# Filtro do Gmail antes da IA
# ---------------------------------------------------------------------------


def _mensagem(**campos):
    base = {
        "remetente": "contato@exemplo.com",
        "assunto": "Assunto",
        "texto": "Corpo da mensagem.",
        "lista_de_cancelamento": False,
        "precedencia": "",
    }
    base.update(campos)
    return SimpleNamespace(**base)


class FiltroDoGmailTests(SimpleTestCase):
    """Correspondência de massa é descartada antes de qualquer leitura paga."""

    def _leitura(self, mensagem, chamadas):
        def pedir_json(**kwargs):
            chamadas.append(kwargs)
            return {"consequencia": "sem_acao"}

        return email_interpretacao.interpretar(mensagem, pedir_json=pedir_json)

    def test_newsletter_com_lista_de_cancelamento_nao_chama_a_ia(self):
        chamadas = []
        mensagem = _mensagem(
            remetente="ofertas@loja.com",
            assunto="Promoção da semana",
            texto="Confira as ofertas imperdíveis.",
            lista_de_cancelamento=True,
        )

        resultado = self._leitura(mensagem, chamadas)

        self.assertEqual(chamadas, [])
        self.assertEqual(resultado.tipo_de_consequencia, Consequencia.SEM_ACAO)

    def test_remetente_que_nao_aceita_resposta_nao_chama_a_ia(self):
        chamadas = []
        mensagem = _mensagem(
            remetente="no-reply@plataforma.com",
            assunto="Aviso automático",
            texto="Sua conta foi atualizada.",
        )

        resultado = self._leitura(mensagem, chamadas)

        self.assertEqual(chamadas, [])
        self.assertEqual(resultado.tipo_de_consequencia, Consequencia.SEM_ACAO)


# ---------------------------------------------------------------------------
# Limite da gravação (controlador de voz)
# ---------------------------------------------------------------------------


class LimiteDaGravacaoTests(SimpleTestCase):
    """O controlador se encerra sozinho no limite que o template informa."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fonte = (
            Path(settings.BASE_DIR) / "static" / "js" / "eithra-ditar.js"
        ).read_text(encoding="utf-8")

    def test_o_limite_vem_do_documento(self):
        self.assertIn("data-eithra-audio-max-segundos", self.fonte)
        self.assertIn("LIMITE_PADRAO_SEGUNDOS", self.fonte)

    def test_ha_contador_visivel_e_aviso_perto_do_fim(self):
        self.assertIn("AVISO_AOS_SEGUNDOS", self.fonte)
        self.assertIn("formatarTempo", self.fonte)

    def test_o_relogio_e_desligado_ao_encerrar(self):
        self.assertIn("clearInterval", self.fonte)
        self.assertIn("pararRelogio", self.fonte)


# ---------------------------------------------------------------------------
# Bloco do mês na Home
# ---------------------------------------------------------------------------


class BlocoDeUsoNaHomeTests(TestCase):
    """O uso do mês aparece para a gestão — e só para ela."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.sindica = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.sindica, self.condominio, Papel.SINDICA)
        self.administradora = criar_pessoa("adm@exemplo.test", "Administradora")
        criar_vinculo(self.administradora, self.condominio, Papel.ADMINISTRADORA)
        self.operacional = criar_pessoa("oper@exemplo.test", "Operação")
        criar_vinculo(self.operacional, self.condominio, Papel.OPERACIONAL)

        economia.registrar_uso(
            tipo="audio",
            modulo="demandas",
            condominio=self.condominio,
            segundos=12.5,
        )
        economia.registrar_uso(
            tipo="texto",
            modulo="email",
            condominio=self.condominio,
            caracteres=120,
        )

    def test_a_sindica_ve_o_uso_do_mes(self):
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("core:home"))
        self.assertContains(resposta, "Uso de IA este mês")
        self.assertContains(resposta, "Áudio")
        self.assertContains(resposta, "Texto")

    def test_a_administradora_ve_o_uso_do_mes(self):
        self.client.force_login(self.administradora)
        resposta = self.client.get(reverse("core:home"))
        self.assertContains(resposta, "Uso de IA este mês")

    def test_a_operacao_nao_ve_o_bloco(self):
        self.client.force_login(self.operacional)
        resposta = self.client.get(reverse("core:home"))
        self.assertNotContains(resposta, "Uso de IA este mês")
