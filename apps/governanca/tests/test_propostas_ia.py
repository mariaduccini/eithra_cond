"""Propostas de fornecedor: o escopo e as perguntas que a IA lê (§09).

A parte determinística já lê e confere; aqui entra a leitura por IA, opcional:
o que a proposta cobre, o que deixa de fora e as perguntas que faltam. A IA
nunca dá número — valor e quantidade continuam vindo da extração por regras.

Nenhum teste chama serviço pago nem sai para a rede: o cliente de leitura é
substituído por um dublê, e o texto da proposta é escrito à mão.
"""
from unittest.mock import patch

from django.test import TestCase, override_settings

from apps.cadastros.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.condominios.constants import Papel
from apps.governanca import propostas, services
from apps.governanca.constants import TipoItemProjeto
from apps.governanca.models import Projeto, ProjetoItem, PropostaFornecedor
from apps.governanca.propostas_tela import proposta_para_tela

CNPJ_VALIDO = "11.222.333/0001-81"

CONFIGURADO = {
    "EITHRA_LLM_API_KEY": "chave-de-teste",
    "EITHRA_LLM_BASE_URL": "https://llm.invalido/v1",
    "EITHRA_LLM_MODEL": "modelo-de-teste",
}

# Sem serviço configurado: usa-se quando o caso é justamente "não há IA".
SEM_IA = dict(EITHRA_LLM_API_KEY="", EITHRA_LLM_MODEL="")

TEXTO = (
    "Elevadores Silva Ltda\n"
    f"CNPJ {CNPJ_VALIDO}\n"
    "Troca do rolamento 2 UN R$ 1.000,00\n"
    "VALOR TOTAL R$ 1.000,00\n"
)


def leitor_falso(objeto):
    """Um leitor de IA de mentira: esquece o que recebeu e devolve o objeto."""

    def leitor(sistema, pedido):
        leitor.chamadas.append((sistema, pedido))
        return objeto

    leitor.chamadas = []
    return leitor


class EscopoComIaTests(TestCase):
    """A função que pede o escopo à IA — sem tocar o serviço."""

    @override_settings(**SEM_IA)
    def test_sem_servico_configurado_nao_ha_escopo(self):
        # Sem credencial não há leitura por IA: a resposta é None, sem erro.
        self.assertIsNone(propostas.escopo_com_ia(TEXTO, ["Troca do rolamento"]))

    @override_settings(**CONFIGURADO)
    def test_com_leitor_devolve_escopo_e_perguntas(self):
        objeto = {
            "itens": ["Troca do rolamento do elevador"],
            "cobre": ["Mão de obra", "Peça"],
            "nao_cobre": ["Pintura da casa de máquinas"],
            "perguntas": ["O rolamento está incluso?", "Há garantia da peça?"],
        }
        escopo = propostas.escopo_com_ia(TEXTO, leitor=leitor_falso(objeto))

        self.assertEqual(escopo["cobre"], ["Mão de obra", "Peça"])
        self.assertEqual(escopo["nao_cobre"], ["Pintura da casa de máquinas"])
        self.assertIn("O rolamento está incluso?", escopo["perguntas"])
        self.assertEqual(escopo["modelo"], "modelo-de-teste")

    @override_settings(**CONFIGURADO)
    def test_numero_da_ia_e_descartado(self):
        """Valor e quantidade nunca vêm da IA: o que for só número é jogado fora."""
        objeto = {
            "itens": ["R$ 1.000,00", "2", "Troca do rolamento"],
            "cobre": [],
            "nao_cobre": [],
            "perguntas": [],
        }
        escopo = propostas.escopo_com_ia(TEXTO, leitor=leitor_falso(objeto))

        self.assertEqual(escopo["itens"], ["Troca do rolamento"])

    @override_settings(**CONFIGURADO)
    def test_no_maximo_cinco_perguntas(self):
        objeto = {"perguntas": [f"Pergunta {numero}?" for numero in range(8)]}
        escopo = propostas.escopo_com_ia(TEXTO, leitor=leitor_falso(objeto))

        self.assertEqual(len(escopo["perguntas"]), 5)

    @override_settings(**CONFIGURADO)
    def test_resposta_fora_do_formato_nao_vira_escopo(self):
        self.assertIsNone(propostas.escopo_com_ia(TEXTO, leitor=leitor_falso(["x"])))

    @override_settings(**CONFIGURADO, EITHRA_LLM_TIMEOUT_DOCUMENTO=42.0)
    @patch("apps.core.llm.pedir_json_para")
    def test_leitor_padrao_usa_o_tempo_longo_de_documento(self, pedir_json_para):
        pedir_json_para.return_value = {"cobre": ["Peça"]}

        propostas.escopo_com_ia(TEXTO)

        self.assertEqual(pedir_json_para.call_args.kwargs["timeout"], 42.0)
        self.assertEqual(pedir_json_para.call_args.kwargs["modelo"], "modelo-de-teste")


class PropostaComEscopoTests(TestCase):
    """O que a IA lê fica guardado na proposta e chega à tela."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Aurora")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        projeto = Projeto.objects.create(
            condominio=cls.condominio, nome="Reforma", criado_por=cls.gestao
        )
        cls.etapa = ProjetoItem.objects.create(
            projeto=projeto, tipo=TipoItemProjeto.ETAPA, nome="Troca do elevador"
        )
        ProjetoItem.objects.create(
            projeto=projeto,
            parent=cls.etapa,
            tipo=TipoItemProjeto.ENTREGA,
            nome="Troca do rolamento",
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _registrar(self):
        return services.registrar_proposta(
            condominio=self.condominio,
            criado_por=self.gestao,
            texto=TEXTO,
            projeto_item=self.etapa,
        )

    @override_settings(**CONFIGURADO)
    @patch("apps.core.llm.pedir_json_para")
    def test_servico_guarda_o_escopo_da_ia(self, pedir_json_para):
        pedir_json_para.return_value = {
            "itens": ["Troca do rolamento"],
            "cobre": ["Peça"],
            "nao_cobre": ["Pintura"],
            "perguntas": ["Há garantia?"],
        }

        proposta = self._registrar()

        proposta.refresh_from_db()
        self.assertEqual(proposta.escopo_da_ia()["cobre"], ["Peça"])
        self.assertEqual(proposta.escopo_da_ia()["modelo"], "modelo-de-teste")
        # A conferência por regras continua sendo lida normalmente.
        self.assertTrue(proposta.conferencias())
        self.assertGreaterEqual(proposta.atencoes(), 0)
        # O pedido leva as entregas da etapa como contexto.
        pedido = pedir_json_para.call_args.kwargs["pedido"]
        self.assertIn("Troca do rolamento", pedido)

    @override_settings(**CONFIGURADO)
    @patch("apps.core.llm.pedir_json_para")
    def test_tela_mostra_escopo_e_marca_pergunta_como_sugestao(self, pedir_json_para):
        pedir_json_para.return_value = {
            "cobre": ["Peça"],
            "nao_cobre": ["Pintura"],
            "perguntas": ["Há garantia?"],
        }
        proposta = self._registrar()

        tela = proposta_para_tela(
            proposta,
            escolher_url=lambda p: "#",
            descartar_url=lambda p: "#",
        )

        self.assertEqual(tela["escopo"]["cobre"], ["Peça"])
        self.assertEqual(tela["escopo"]["nao_cobre"], ["Pintura"])
        self.assertIn("Há garantia?", tela["perguntas"])

    @override_settings(**SEM_IA)
    def test_sem_ia_a_tela_fica_igual_a_parte_um(self):
        proposta = self._registrar()

        tela = proposta_para_tela(
            proposta,
            escolher_url=lambda p: "#",
            descartar_url=lambda p: "#",
        )

        self.assertEqual(tela["escopo"], {})
        self.assertTrue(tela["verificacao"])

    def test_verificacao_antiga_em_lista_continua_sendo_lida(self):
        """Proposta gravada antes da IA tem só a lista: o acesso não quebra."""
        proposta = PropostaFornecedor.objects.create(
            condominio=self.condominio,
            projeto_item=self.etapa,
            criado_por=self.gestao,
            verificacao=[{"chave": "soma", "nivel": "atencao", "rotulo": "Soma não bate"}],
        )

        self.assertEqual(len(proposta.conferencias()), 1)
        self.assertEqual(proposta.atencoes(), 1)
        self.assertIsNone(proposta.escopo_da_ia())


class FonteDaPropostaTests(TestCase):
    """A IA nunca é consultada quando não há serviço — nada de rede nos testes."""

    @override_settings(EITHRA_LLM_API_KEY="", EITHRA_LLM_MODEL="")
    @patch("apps.core.llm.pedir_json_para")
    def test_sem_servico_nao_chama_a_rede(self, pedir_json_para):
        propostas.escopo_com_ia(TEXTO, entregas=[])

        pedir_json_para.assert_not_called()

    def test_texto_vazio_nao_vira_escopo(self):
        self.assertIsNone(propostas.escopo_com_ia(""))
