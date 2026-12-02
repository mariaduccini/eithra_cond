"""A tela do projeto sem campo aberto: leitura primeiro, formulário só no ícone.

O que se lê não pode virar formulário por acidente. Valores, entrega nova,
etapa nova e demanda saem de um ícone; zero e vazio não aparecem; projeto
concluído ou cancelado é só leitura, e "Reabrir" devolve a edição.
"""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_condominio, entrar_como
from apps.condominios.constants import Papel
from apps.governanca.constants import StatusProjeto, TipoItemProjeto
from apps.governanca.models import Projeto, ProjetoItem


class ProjetoTelaTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio)
        self.projeto = Projeto.objects.create(
            condominio=self.condominio, nome="AVCB 1ª etapa", criado_por=self.gestao
        )
        self.etapa = ProjetoItem.objects.create(
            projeto=self.projeto, tipo=TipoItemProjeto.ETAPA, nome="Escada pressurizada"
        )
        self.vazia = ProjetoItem.objects.create(
            projeto=self.projeto, tipo=TipoItemProjeto.ETAPA, nome="Mobilização da obra"
        )
        self.entrega = ProjetoItem.objects.create(
            projeto=self.projeto,
            parent=self.etapa,
            tipo=TipoItemProjeto.ENTREGA,
            nome="Laudo da pressurização",
            valor_previsto=Decimal("1200.00"),
        )
        self.url = reverse("projetos:detalhe", args=[self.projeto.pk])

    def _html(self):
        return self.client.get(self.url).content.decode()

    def test_formularios_nascem_escondidos(self):
        html = self._html()
        self.assertNotIn("Assunto (opcional)", html)
        self.assertIn(f'id="valores-{self.entrega.pk}"', html)
        for alvo in (f'id="valores-{self.entrega.pk}"', f'id="nova-entrega-{self.etapa.pk}"', 'id="nova-etapa"'):
            trecho = html[html.index(alvo):html.index(alvo) + 400]
            self.assertIn("hidden", trecho, alvo)

    def test_zero_e_vazio_nao_aparecem(self):
        html = self._html()
        self.assertNotIn("R$ 0,00", html)
        self.assertNotIn("0 de 0", html)
        self.assertNotIn("Nenhuma entrega nesta etapa", html)
        self.assertIn("Previsto R$ 1.200,00", html)

    def test_concluido_e_so_leitura(self):
        self.projeto.status = StatusProjeto.CONCLUIDO
        self.projeto.save()
        html = self._html()
        self.assertNotIn('id="nova-etapa"', html)
        self.assertNotIn(f'id="valores-{self.entrega.pk}"', html)
        self.assertNotIn(reverse("projetos:avancar_item", args=[self.projeto.pk, self.entrega.pk]), html)
        self.assertNotIn("Abrir demanda nesta etapa", html)
        self.assertIn(reverse("projetos:reabrir", args=[self.projeto.pk]), html)

    def test_reabrir_devolve_a_edicao(self):
        self.projeto.status = StatusProjeto.CONCLUIDO
        self.projeto.save()
        resposta = self.client.post(reverse("projetos:reabrir", args=[self.projeto.pk]))
        self.assertRedirects(resposta, self.url)
        self.projeto.refresh_from_db()
        self.assertEqual(self.projeto.status, StatusProjeto.EM_ANDAMENTO)
        self.assertIn('id="nova-etapa"', self._html())

    def test_acoes_continuam_funcionando(self):
        resposta = self.client.post(
            reverse("projetos:criar_entrega", args=[self.projeto.pk, self.vazia.pk]),
            {"nome": "Canteiro montado", "valor_previsto": "500"},
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(ProjetoItem.objects.filter(nome="Canteiro montado", parent=self.vazia).exists())
        resposta = self.client.post(
            reverse("projetos:abrir_demanda", args=[self.projeto.pk, self.etapa.pk])
        )
        self.assertEqual(resposta.status_code, 302)
