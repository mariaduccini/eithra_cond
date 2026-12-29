"""P1 — A leitura lista todos os serviços da proposta, com ou sem preço,
e separa as condições (pagamento, prazo, validade, garantia), que nunca viram
serviço nem entrega. Dados sintéticos; nenhum teste chama a IA de verdade.
"""
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from apps.cadastros.tests.apoio import criar_condominio, entrar_como
from apps.condominios.constants import Papel
from apps.governanca import propostas, services
from apps.governanca.constants import TipoItemProjeto
from apps.governanca.models import Projeto, ProjetoItem

ELETRICA = """LN ELETRICA LTDA CNPJ 12.345.678/0001-95
PROPOSTA COMERCIAL
ESCOPO DOS SERVIÇOS
1. Etiquetar os quadros elétricos com nome e local
2. Trocar tampas cegas das garagens G1 a G4
3. Organizar a fiação da entrada da garagem
- Fixar tomada de sobrepor na área da piscina
Entrada de energia: revisão das conexões
VALOR TOTAL: R$ 31.541,88
Forma de pagamento: Entrada de 30% e saldo em 2 parcelas
Validade da proposta: 15 dias
Garantia de 90 dias
CONDIÇÕES GERAIS
Material por conta da contratada
Atenciosamente,
Fulano de Tal
"""


class LeituraDosServicosTests(TestCase):
    def test_lista_os_servicos_sem_preco_e_o_total(self):
        leitura = propostas.ler_proposta(ELETRICA)
        nomes = [item.descricao for item in leitura.itens]
        self.assertEqual(len(nomes), 5)
        self.assertIn("Etiquetar os quadros elétricos com nome e local", nomes)
        self.assertIn("Entrada de energia: revisão das conexões", nomes)
        self.assertTrue(all(item.valor is None for item in leitura.itens))
        self.assertEqual(leitura.valor_total_declarado, Decimal("31541.88"))

    def test_condicoes_nunca_viram_servico(self):
        leitura = propostas.ler_proposta(ELETRICA)
        texto_dos_itens = " ".join(item.descricao for item in leitura.itens).lower()
        for palavra in ("pagamento", "validade", "garantia", "parcelas", "fulano", "material por conta"):
            self.assertNotIn(palavra, texto_dos_itens)
        self.assertTrue(any("Forma de pagamento" in c for c in leitura.condicoes))
        self.assertTrue(any("Material por conta" in c for c in leitura.condicoes))

    def test_linhas_com_preco_continuam_com_valor(self):
        leitura = propostas.ler_proposta(
            "Troca de disjuntor 2 UN R$ 150,00\nRevisão do quadro R$ 800,00\nTOTAL R$ 950,00\n15 dias úteis para execução"
        )
        self.assertEqual([item.valor for item in leitura.itens], [Decimal("150.00"), Decimal("800.00")])
        self.assertEqual(len(leitura.itens), 2)

    def test_ia_completa_so_quando_as_regras_acham_pouco(self):
        escopo = {"itens": ["Lavar a fachada", "Aplicar hidrofugante"]}
        corrido = propostas.servicos_completos(propostas.ler_proposta("Proposta em texto corrido."), escopo)
        self.assertEqual([s["descricao"] for s in corrido], ["Lavar a fachada", "Aplicar hidrofugante"])
        self.assertTrue(all(s["origem"] == "ia" and s["valor"] == "" for s in corrido))
        lista = propostas.servicos_completos(propostas.ler_proposta(ELETRICA), escopo)
        self.assertFalse(any(s.get("origem") == "ia" for s in lista))


class RegistroDosServicosTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Aurora")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        projeto = Projeto.objects.create(condominio=self.condominio, nome="Elétrica", criado_por=self.gestao)
        self.etapa = ProjetoItem.objects.create(projeto=projeto, tipo=TipoItemProjeto.ETAPA, nome="Execução")

    @patch("apps.governanca.propostas.escopo_com_ia", return_value=None)
    def test_registro_guarda_servicos_e_condicoes(self, _sem_ia):
        proposta = services.registrar_proposta(
            condominio=self.condominio, criado_por=self.gestao, texto=ELETRICA, projeto_item=self.etapa
        )
        self.assertEqual(len(proposta.itens), 5)
        self.assertEqual(len(proposta.servicos()), 5)
        self.assertTrue(any("Forma de pagamento" in c for c in proposta.condicoes_lidas()))

    @patch("apps.governanca.propostas.escopo_com_ia", return_value=None)
    def test_escolher_leva_cada_servico_para_uma_entrega(self, _sem_ia):
        proposta = services.registrar_proposta(
            condominio=self.condominio, criado_por=self.gestao, texto=ELETRICA, projeto_item=self.etapa
        )
        services.escolher_proposta(proposta=proposta, usuario=self.gestao)
        entregas = list(self.etapa.filhos.values_list("nome", flat=True))
        self.assertEqual(len(entregas), 5)
        self.assertFalse(any("pagamento" in nome.lower() for nome in entregas))
