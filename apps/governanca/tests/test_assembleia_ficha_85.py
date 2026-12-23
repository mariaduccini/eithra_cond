"""85 — Obras marcadas no prédio ("[prédio] <local>"): a ficha abre pelo desenho."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_pessoa, criar_vinculo
from apps.condominios.constants import Papel
from apps.governanca.assembleia_projeto import obras_no_predio
from apps.governanca.constants import ClasseProjeto, StatusProjeto, TipoItemProjeto
from apps.governanca.models import Projeto, ProjetoItem
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class ObrasNoPredioTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        criar_unidade(cls.condominio, "Ap 1", Decimal("0.5"))
        preencher(cls.condominio, cls.gestao, 3, receita=1000, despesa=800)
        cls.marcado = Projeto.objects.create(
            condominio=cls.condominio, nome="Obra do 301", classe=ClasseProjeto.NECESSARIA,
            criado_por=cls.gestao, status=StatusProjeto.CONCLUIDO,
            observacao="NOTA INTERNA SECRETA\n[prédio] Piscina",
        )
        etapa = ProjetoItem.objects.create(projeto=cls.marcado, tipo=TipoItemProjeto.ETAPA, nome="Execução")
        ProjetoItem.objects.create(projeto=cls.marcado, parent=etapa, tipo=TipoItemProjeto.ENTREGA,
                                   nome="Revestimento", valor_previsto=Decimal("1000"))
        cls.outro = Projeto.objects.create(
            condominio=cls.condominio, nome="Sem marca", classe=ClasseProjeto.NECESSARIA,
            criado_por=cls.gestao, status=StatusProjeto.CONCLUIDO, observacao="nada",
        )

    def setUp(self):
        self.client.force_login(self.gestao)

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
