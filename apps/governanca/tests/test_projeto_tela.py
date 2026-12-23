"""A tela do projeto sem campo aberto: leitura primeiro, formulário só no ícone.

O que se lê não pode virar formulário por acidente. Valores, entrega nova,
etapa nova e demanda saem de um ícone; zero e vazio não aparecem; projeto
concluído ou cancelado é só leitura, e "Reabrir" devolve a edição.
"""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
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
        self.assertIn("R$ 1.200,00", html)
        # Etapa sem entregas mostra a própria situação.
        self.assertNotIn("Sem entregas", html)

    def test_mostra_os_numeros_do_topo(self):
        html = self._html()
        self.assertIn("Andamento", html)
        self.assertIn("0 de 1", html)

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


class ListaDeProjetosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("pessoa@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_abertos_primeiro_e_encerrados_apagados(self):
        Projeto.objects.create(condominio=self.condominio, nome="Velho", criado_por=self.gestao, status=StatusProjeto.CONCLUIDO)
        Projeto.objects.create(condominio=self.condominio, nome="Novo", criado_por=self.gestao, status=StatusProjeto.EM_ANDAMENTO)
        resposta = self.client.get(reverse("projetos:lista"))
        nomes = [linha["nome"] for linha in resposta.context["projetos"]]
        self.assertEqual(nomes, ["Novo", "Velho"])
        html = resposta.content.decode()
        self.assertIn("Encerrados", html)
        self.assertIn("eithra-linha-encerrada", html)
        self.assertNotIn("R$ 0,00", html)
        self.assertEqual(resposta.context["numeros"]["abertos"], 1)
