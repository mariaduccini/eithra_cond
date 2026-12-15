"""86 — A ficha da obra discrimina o valor de cada etapa e entrega."""
from decimal import Decimal

from django.test import TestCase

from apps.demandas.tests.apoio import criar_condominio, criar_pessoa
from apps.governanca.assembleia_projeto import ficha
from apps.governanca.constants import TipoItemProjeto
from apps.governanca.models import Projeto, ProjetoItem


class ValorPorLinhaTests(TestCase):
    def test_etapa_soma_as_entregas_e_cada_entrega_mostra_o_seu(self):
        condominio = criar_condominio("Ficha")
        autor = criar_pessoa("autor86@exemplo.test", "Usuário Gestão")
        projeto = Projeto.objects.create(condominio=condominio, nome="Obra", criado_por=autor)
        etapa = ProjetoItem.objects.create(projeto=projeto, tipo=TipoItemProjeto.ETAPA, nome="Contrato")
        ProjetoItem.objects.create(projeto=projeto, parent=etapa, tipo=TipoItemProjeto.ENTREGA, nome="Entrada",
                                   valor_previsto=Decimal("100"), valor_contratado=Decimal("120"))
        ProjetoItem.objects.create(projeto=projeto, parent=etapa, tipo=TipoItemProjeto.ENTREGA, nome="Final",
                                   valor_previsto=Decimal("80"))
        dados = ficha(projeto)
        self.assertEqual(dados["etapas"][0]["valor"], "R$ 200,00")
        valores = [e["valor"] for e in dados["etapas"][0]["entregas"]]
        self.assertEqual(sorted(valores), ["R$ 120,00", "R$ 80,00"])
