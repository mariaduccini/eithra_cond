"""A tela de "processando" existe e é carregada nas páginas logadas.

O script é o que escurece a página e mostra o predinho enquanto algo demora.
Estes testes travam duas coisas que podem se perder sem barulho: o arquivo
estático publicado e a tag que o inclui no layout base.
"""
from pathlib import Path

from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo


class TelaDeProcessandoTests(TestCase):
    """O layout base carrega o script; o arquivo existe e é o esperado."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        self.client.force_login(self.gestao)

    def test_pagina_logada_carrega_o_script(self):
        resposta = self.client.get(reverse("core:home"))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "js/eithra-processando.js")

    def test_arquivo_estatico_existe(self):
        caminho = finders.find("js/eithra-processando.js")

        self.assertIsNotNone(
            caminho, "O arquivo js/eithra-processando.js não foi encontrado."
        )
        conteudo = Path(caminho).read_text(encoding="utf-8")
        self.assertIn("EithraProcessando", conteudo)
