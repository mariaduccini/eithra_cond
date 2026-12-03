"""Propostas de fornecedor: ler, conferir, comparar e escolher — sem IA.

A proposta chega em arquivo para uma entrega de projeto ou uma demanda. A
leitura é por regras: itens com valor, quantidade e unidade, o total declarado e
o CNPJ. A conferência confronta o que a proposta diz com o que ela deveria
dizer, e cada atenção vira pergunta pronta. Escolher é um toque: grava o valor
contratado na entrega e descarta as demais.

Os dados são sintéticos: Condomínio Aurora, textos escritos à mão, sem PDF real.
Nenhum teste chama serviço pago nem sai para a rede.
"""
from decimal import Decimal

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_condominio, criar_fornecedor, entrar_como
from apps.condominios.constants import Papel
from apps.governanca import propostas, services
from apps.governanca.constants import (
    NivelDaVerificacao,
    SituacaoProposta,
    TipoItemProjeto,
)
from apps.governanca.models import Projeto, ProjetoItem, PropostaFornecedor

# Um CNPJ de teste com os dois verificadores corretos.
CNPJ_VALIDO = "11.222.333/0001-81"


def _por_chave(verificacao):
    """As conferências indexadas pela chave, para o teste perguntar por uma."""
    return {linha["chave"]: linha for linha in verificacao}


class LeituraEVerificacaoTests(TestCase):
    """A conferência automática do que a leitura tirou do texto."""

    def test_soma_que_nao_bate_gera_atencao(self):
        texto = (
            "Elevadores Silva Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Troca do rolamento 2 UN R$ 1.000,00\n"
            "VALOR TOTAL R$ 5.000,00\n"
        )
        leitura = propostas.ler_proposta(texto)
        linha = _por_chave(propostas.verificar(leitura, texto))["soma"]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.ATENCAO)
        self.assertIn("Soma", linha["rotulo"])

    def test_soma_que_bate_nao_vira_atencao(self):
        texto = (
            "Elevadores Silva Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Troca do rolamento 2 UN R$ 1.000,00\n"
            "VALOR TOTAL R$ 1.000,00\n"
        )
        leitura = propostas.ler_proposta(texto)
        linha = _por_chave(propostas.verificar(leitura, texto))["soma"]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.OK)

    def test_cnpj_invalido_gera_falta(self):
        texto = (
            "Elevadores Silva Ltda\n"
            "CNPJ 11.222.333/0001-99\n"
            "Troca do rolamento 2 UN R$ 1.000,00\n"
            "VALOR TOTAL R$ 1.000,00\n"
        )
        leitura = propostas.ler_proposta(texto)
        linha = _por_chave(propostas.verificar(leitura, texto))["cnpj"]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.FALTA)
        self.assertIn("CNPJ", linha["rotulo"])

    def test_proposta_complementar_gera_atencao_com_pergunta(self):
        texto = (
            "Elevadores Silva Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Troca do rolamento 2 UN R$ 1.000,00\n"
            "VALOR TOTAL R$ 1.000,00\n"
            "Esta é uma proposta complementar ao serviço já contratado.\n"
        )
        leitura = propostas.ler_proposta(texto)
        linhas = [
            linha
            for linha in propostas.verificar(leitura, texto)
            if linha["chave"] == "custo_em_aberto"
        ]
        self.assertTrue(linhas)
        linha = linhas[0]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.ATENCAO)
        self.assertTrue(linha["pergunta"].strip())

    def test_item_vb_sem_quantidade_gera_atencao(self):
        texto = (
            "Elevadores Silva Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Verba para pintura VB R$ 2.000,00\n"
            "VALOR TOTAL R$ 2.000,00\n"
        )
        leitura = propostas.ler_proposta(texto)
        item = leitura.itens[0]
        self.assertEqual(item.unidade, "VB")
        self.assertIsNone(item.quantidade)
        linha = _por_chave(propostas.verificar(leitura, texto))[
            "verba_sem_quantidade"
        ]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.ATENCAO)
        self.assertTrue(linha["pergunta"].strip())


class ComparacaoTests(TestCase):
    """As propostas lado a lado: o item parecido cai na mesma linha."""

    def setUp(self):
        self.condominio = criar_condominio("Aurora")
        self.gestao = entrar_como(
            self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test"
        )
        projeto = Projeto.objects.create(
            condominio=self.condominio, nome="Reforma", criado_por=self.gestao
        )
        self.destino = ProjetoItem.objects.create(
            projeto=projeto, tipo=TipoItemProjeto.ETAPA, nome="Projeto executivo"
        )

    def _proposta(self, nome, itens):
        return PropostaFornecedor.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            projeto_item=self.destino,
            fornecedor_nome=nome,
            itens=itens,
        )

    def test_comparar_alija_itens_parecidos(self):
        rolamento = {"descricao": "Troca do rolamento do elevador"}
        um = self._proposta(
            "Primeira",
            [
                {**rolamento, "quantidade": "2.00", "unidade": "UN", "valor": "1000.00"},
                {
                    "descricao": "Pintura da casa de maquinas",
                    "quantidade": "1.00",
                    "unidade": "VB",
                    "valor": "500.00",
                },
            ],
        )
        dois = self._proposta(
            "Segunda",
            [
                {**rolamento, "quantidade": "2.00", "unidade": "UN", "valor": "900.00"},
                {
                    "descricao": "Limpeza das calhas",
                    "quantidade": "1.00",
                    "unidade": "VB",
                    "valor": "300.00",
                },
            ],
        )

        comparacao = propostas.comparar([um, dois])
        self.assertEqual(len(comparacao["colunas"]), 2)
        linhas = {linha["descricao"]: linha for linha in comparacao["linhas"]}

        rolamento_na_tela = linhas["Troca do rolamento do elevador"]
        self.assertTrue(all(celula["presente"] for celula in rolamento_na_tela["celulas"]))
        self.assertEqual(rolamento_na_tela["celulas"][0]["unitario"], "500.00")
        self.assertEqual(rolamento_na_tela["celulas"][1]["unitario"], "450.00")

        self.assertEqual(linhas["Limpeza das calhas"]["so_em"], [1])
        self.assertEqual(linhas["Pintura da casa de maquinas"]["so_em"], [0])


# Sem serviço de leitura configurado, o registro da proposta fica exatamente
# como na parte 1 — e nenhum teste sai para a rede por causa do ambiente local.
SEM_IA = dict(EITHRA_LLM_API_KEY="", EITHRA_LLM_MODEL="")


@override_settings(**SEM_IA)
class EscolherPropostaTests(TestCase):
    """Escolher escreve o valor contratado e descarta as demais do destino."""

    def setUp(self):
        self.condominio = criar_condominio("Aurora")
        self.gestao = entrar_como(
            self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test"
        )
        self.projeto = Projeto.objects.create(
            condominio=self.condominio, nome="Reforma", criado_por=self.gestao
        )
        self.item = ProjetoItem.objects.create(
            projeto=self.projeto, tipo=TipoItemProjeto.ETAPA, nome="Projeto executivo"
        )
        self.fornecedor = criar_fornecedor(
            self.condominio,
            nome_razao_social="Elevadores Silva Ltda.",
            documento="11222333000181",
        )

    def _registrar(self, nome, cnpj, valor):
        texto = (
            f"{nome}\n"
            + (f"CNPJ {cnpj}\n" if cnpj else "")
            + f"Troca do rolamento 2 UN R$ {valor}\n"
            f"VALOR TOTAL R$ {valor}\n"
        )
        return services.registrar_proposta(
            condominio=self.condominio,
            criado_por=self.gestao,
            texto=texto,
            projeto_item=self.item,
        )

    def test_escolher_grava_valor_e_descarta_as_outras(self):
        escolhida = self._registrar("Elevadores Silva Ltda.", CNPJ_VALIDO, "1.000,00")
        outra = self._registrar("Pinturas Alfa Ltda.", "", "1.200,00")

        services.escolher_proposta(proposta=escolhida, usuario=self.gestao)

        escolhida.refresh_from_db()
        outra.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(escolhida.situacao, SituacaoProposta.ESCOLHIDA)
        self.assertEqual(outra.situacao, SituacaoProposta.DESCARTADA)
        self.assertEqual(self.item.valor_contratado, Decimal("1000.00"))
        self.assertEqual(self.item.fornecedor_id, self.fornecedor.pk)
        self.assertIn("Escolhida em", self.item.observacao)
        self.assertIn("2 propostas comparadas", self.item.observacao)

    def test_escolher_pela_tela_redireciona(self):
        escolhida = self._registrar("Elevadores Silva Ltda.", CNPJ_VALIDO, "1.000,00")
        resposta = self.client.post(
            reverse(
                "projetos:escolher_proposta",
                args=[self.projeto.pk, self.item.pk, escolhida.pk],
            )
        )
        self.assertEqual(resposta.status_code, 302)
        escolhida.refresh_from_db()
        self.assertEqual(escolhida.situacao, SituacaoProposta.ESCOLHIDA)


class PermissaoDaPropostaTests(TestCase):
    """Quem não acompanha os projetos não vê as propostas."""

    def setUp(self):
        self.condominio = criar_condominio("Aurora")
        self.gestao = entrar_como(
            self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test"
        )
        self.projeto = Projeto.objects.create(
            condominio=self.condominio, nome="Reforma", criado_por=self.gestao
        )
        self.item = ProjetoItem.objects.create(
            projeto=self.projeto, tipo=TipoItemProjeto.ETAPA, nome="Projeto executivo"
        )

    def test_morador_recebe_403(self):
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )
        resposta = self.client.get(
            reverse("projetos:propostas_item", args=[self.projeto.pk, self.item.pk])
        )
        self.assertEqual(resposta.status_code, 403)
