"""85 — Obras marcadas no prédio ("[prédio] <local>"): a ficha abre pelo desenho."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import entrar_como
from apps.condominios.constants import Papel
from apps.governanca.assembleia_projeto import obras_no_predio
from apps.governanca.constants import ClasseProjeto, StatusProjeto, TipoItemProjeto
from apps.governanca.models import Projeto, ProjetoItem
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class ObrasNoPredioTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        preencher(self.condominio, self.gestao, 3, receita=1000, despesa=800)
        self.marcado = Projeto.objects.create(
            condominio=self.condominio, nome="Obra do 301", classe=ClasseProjeto.NECESSARIA,
            criado_por=self.gestao, status=StatusProjeto.CONCLUIDO,
            observacao="NOTA INTERNA SECRETA\n[prédio] Piscina",
        )
        etapa = ProjetoItem.objects.create(projeto=self.marcado, tipo=TipoItemProjeto.ETAPA, nome="Execução")
        ProjetoItem.objects.create(projeto=self.marcado, parent=etapa, tipo=TipoItemProjeto.ENTREGA,
                                   nome="Revestimento", valor_previsto=Decimal("1000"))
        self.outro = Projeto.objects.create(
            condominio=self.condominio, nome="Sem marca", classe=ClasseProjeto.NECESSARIA,
            criado_por=self.gestao, status=StatusProjeto.CONCLUIDO, observacao="nada",
        )

    def test_so_o_projeto_marcado_entra(self):
        obras = obras_no_predio(self.condominio)
        self.assertEqual(len(obras), 1)
        self.assertEqual(obras[0]["locais"], ["Piscina"])
        self.assertNotIn("301", obras[0]["nome"])
        self.assertEqual(obras[0]["previsto"], "R$ 1.000,00")
        self.assertNotIn("SECRETA", str(obras[0]))

    def test_tela_traz_a_ficha_no_painel_e_os_locais_no_json(self):
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, 'id="eithra-obras-no-predio"')
        self.assertContains(resposta, f'data-eithra-detalhe-bloco="obra-{self.marcado.pk}"')
        self.assertContains(resposta, "Revestimento")
        self.assertContains(resposta, "eithra-assembleia-obras.js")
        self.assertNotContains(resposta, "NOTA INTERNA SECRETA")
        self.assertNotContains(resposta, f'data-eithra-detalhe-bloco="obra-{self.outro.pk}"')
