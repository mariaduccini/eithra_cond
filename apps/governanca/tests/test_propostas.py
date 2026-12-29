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
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_fornecedor,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.condominios.constants import Papel
from apps.governanca import propostas, services
from apps.governanca.constants import (
    CategoriaDoAchado,
    NivelDaVerificacao,
    SituacaoProposta,
    TipoItemProjeto,
    papel_do_achado,
    peso_da_categoria,
)
from apps.governanca.models import (
    Projeto,
    ProjetoDemanda,
    ProjetoItem,
    PropostaFornecedor,
)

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

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Aurora")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        projeto = Projeto.objects.create(
            condominio=cls.condominio, nome="Reforma", criado_por=cls.gestao
        )
        cls.destino = ProjetoItem.objects.create(
            projeto=projeto, tipo=TipoItemProjeto.ETAPA, nome="Projeto executivo"
        )

    def setUp(self):
        self.client.force_login(self.gestao)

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
        # A descartada pela escolha guarda a data e o motivo da queda.
        self.assertIsNotNone(outra.descartada_em)
        self.assertEqual(outra.motivo_descarte, services.MOTIVO_ESCOLHA_DE_OUTRA)

    def test_descartar_registra_data_e_motivo(self):
        proposta = self._registrar("Pinturas Alfa Ltda.", "", "1.200,00")

        services.descartar_proposta(
            proposta=proposta, motivo="Preço acima do orçado."
        )

        proposta.refresh_from_db()
        self.assertEqual(proposta.situacao, SituacaoProposta.DESCARTADA)
        self.assertIsNotNone(proposta.descartada_em)
        self.assertEqual(proposta.motivo_descarte, "Preço acima do orçado.")

    def test_descartar_sem_motivo_guarda_so_a_data(self):
        proposta = self._registrar("Pinturas Alfa Ltda.", "", "1.200,00")

        services.descartar_proposta(proposta=proposta)

        proposta.refresh_from_db()
        self.assertIsNotNone(proposta.descartada_em)
        self.assertEqual(proposta.motivo_descarte, "")

    def test_descartar_pela_tela_grava_o_motivo(self):
        proposta = self._registrar("Pinturas Alfa Ltda.", "", "1.200,00")
        self.client.post(
            reverse(
                "projetos:descartar_proposta",
                args=[self.projeto.pk, self.item.pk, proposta.pk],
            ),
            {"motivo": "Fora do prazo."},
        )

        proposta.refresh_from_db()
        self.assertEqual(proposta.situacao, SituacaoProposta.DESCARTADA)
        self.assertEqual(proposta.motivo_descarte, "Fora do prazo.")
        self.assertIsNotNone(proposta.descartada_em)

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

    def test_escolher_leva_itens_lidos_para_as_entregas(self):
        texto = (
            "Elevadores Silva Ltda.\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Troca do rolamento 2 UN R$ 600,00\n"
            "Mão de obra 1 VB R$ 400,00\n"
            "VALOR TOTAL R$ 1.000,00\n"
        )
        proposta = services.registrar_proposta(
            condominio=self.condominio,
            criado_por=self.gestao,
            texto=texto,
            projeto_item=self.item,
        )

        services.escolher_proposta(proposta=proposta, usuario=self.gestao)

        entregas = list(
            self.projeto.itens.filter(tipo=TipoItemProjeto.ENTREGA).order_by("ordem")
        )
        self.assertEqual(
            [entrega.nome for entrega in entregas],
            ["Troca do rolamento", "Mão de obra"],
        )
        self.assertEqual(entregas[0].valor_previsto, Decimal("600.00"))
        self.assertTrue(all(e.parent_id == self.item.pk for e in entregas))

    def test_escolher_nao_sobrescreve_entregas_ja_planejadas(self):
        ProjetoItem.objects.create(
            projeto=self.projeto,
            parent=self.item,
            tipo=TipoItemProjeto.ENTREGA,
            nome="Entrega planejada",
        )
        escolhida = self._registrar("Elevadores Silva Ltda.", CNPJ_VALIDO, "1.000,00")

        services.escolher_proposta(proposta=escolhida, usuario=self.gestao)

        entregas = self.projeto.itens.filter(tipo=TipoItemProjeto.ENTREGA)
        self.assertEqual(entregas.count(), 1)
        self.assertEqual(entregas.get().nome, "Entrega planejada")


class PermissaoDaPropostaTests(TestCase):
    """Quem não acompanha os projetos não vê as propostas."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Aurora")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.projeto = Projeto.objects.create(
            condominio=cls.condominio, nome="Reforma", criado_por=cls.gestao
        )
        cls.item = ProjetoItem.objects.create(
            projeto=cls.projeto, tipo=TipoItemProjeto.ETAPA, nome="Projeto executivo"
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_morador_recebe_403(self):
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )
        resposta = self.client.get(
            reverse("projetos:propostas_item", args=[self.projeto.pk, self.item.pk])
        )
        self.assertEqual(resposta.status_code, 403)


# Uma proposta de inspeção técnica, de preço global, com escopo detalhado. A
# estrutura imita casos reais (vistoria de fachada com alpinistas e drone), mas
# o texto é sintético: o que se testa é a leitura entender o documento — e não
# um fornecedor ou um valor específico.
PRECO_GLOBAL = (
    "LN Engenharia de Inspeções Ltda\n"
    f"CNPJ {CNPJ_VALIDO}\n"
    "\n"
    "1. OBJETO\n"
    "Inspeção das fachadas das torres do condomínio, com alpinistas e drone termográfico.\n"
    "\n"
    "2. ESCOPO\n"
    "2.1 Cobertura de 100% das fachadas, com registro fotográfico de cada trecho.\n"
    "2.2 Limite de até 20 visitas técnicas ao condomínio.\n"
    "3.4 A termografia cobre somente as áreas pintadas das fachadas.\n"
    "\n"
    "9.1 Preço global dos serviços: R$ 49.449,00.\n"
    "Pagamento: 90% antes da entrega do laudo e 10% na aprovação.\n"
    "Prazo de até 60 dias úteis após a última vistoria para entrega do laudo.\n"
    "Validade da proposta: 30 dias.\n"
    "Impostos não inclusos no preço.\n"
)


class AnaliseAdaptativaTests(TestCase):
    """A conferência se adapta ao documento: preço global, natureza e divergências.

    O mesmo motor lê uma inspeção de preço global, um fornecimento de material e
    uma proposta com valor solto — sem checklist fixo e sem regra por fornecedor.
    """

    def _analisar(self, texto):
        leitura = propostas.ler_proposta(texto)
        return leitura, _por_chave(propostas.verificar(leitura, texto))

    def test_preco_global_e_reconhecido_pelo_rotulo(self):
        leitura, linhas = self._analisar(PRECO_GLOBAL)
        self.assertEqual(leitura.valor_total_declarado, Decimal("49449.00"))
        self.assertEqual(linhas["soma"]["nivel"], NivelDaVerificacao.OK)
        self.assertIn("global", linhas["soma"]["rotulo"].lower())

    def test_escopo_tecnico_nao_vira_sem_itens(self):
        _, linhas = self._analisar(PRECO_GLOBAL)
        rotulos = [linha["rotulo"] for linha in linhas.values()]
        self.assertNotIn("Sem itens detalhados", rotulos)
        # sem itens a somar, não há divergência aritmética a inventar.
        self.assertNotIn("valores_soltos", linhas)

    def test_prazo_so_condicionado_nao_vira_prazo_informado(self):
        _, linhas = self._analisar(PRECO_GLOBAL)
        self.assertEqual(linhas["prazo"]["nivel"], NivelDaVerificacao.ATENCAO)
        self.assertIn("global", linhas["prazo"]["rotulo"].lower())

    def test_inspecao_tecnica_nao_cobra_garantia(self):
        _, linhas = self._analisar(PRECO_GLOBAL)
        self.assertNotIn("garantia", linhas)

    def test_compromissos_quantitativos_em_destaque(self):
        _, linhas = self._analisar(PRECO_GLOBAL)
        rotulo = linhas["compromissos"]["rotulo"]
        self.assertIn("20 visitas", rotulo)
        self.assertIn("100%", rotulo)

    def test_percentuais_de_pagamento_que_somam_100(self):
        _, linhas = self._analisar(PRECO_GLOBAL)
        self.assertEqual(
            linhas["pagamento_percentuais"]["nivel"], NivelDaVerificacao.OK
        )
        self.assertEqual(linhas["risco_pagamento"]["nivel"], NivelDaVerificacao.ATENCAO)

    def test_exclusao_condicao_e_limitacao_nao_se_misturam(self):
        texto = PRECO_GLOBAL + (
            "A pintura interna fica a parte do valor.\n"
            "Poderá haver acréscimo se houver retrabalho.\n"
            "Algumas áreas inacessíveis não serão vistoriadas.\n"
        )
        _, linhas = self._analisar(texto)
        self.assertEqual(linhas["exclusao_de_escopo"]["categoria"], "exclusao")
        self.assertEqual(linhas["condicao_de_execucao"]["categoria"], "condicao")
        self.assertEqual(linhas["limitacao_tecnica"]["categoria"], "limitacao")

    def test_valores_divergentes_sao_nomeados(self):
        texto = (
            "Serviços Beta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Instalação de portão 1 UN R$ 5.000,00\n"
            "VALOR TOTAL R$ 5.000,00\n"
            "- R$ 300,00 (taxa de urgência)\n"
        )
        _, linhas = self._analisar(texto)
        self.assertEqual(linhas["valores_soltos"]["nivel"], NivelDaVerificacao.ATENCAO)
        self.assertIn("300,00", linhas["valores_soltos"]["pergunta"])

    def test_fornecimento_nao_cobra_art(self):
        texto = (
            "Materiais Gama Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Fornecimento de 20 UN de pastilha cerâmica R$ 900,00\n"
            "VALOR TOTAL R$ 900,00\n"
            "Garantia do fabricante: 12 meses.\n"
            "Prazo de entrega: 15 dias.\n"
        )
        _, linhas = self._analisar(texto)
        self.assertNotIn("art", linhas)
        self.assertEqual(linhas["garantia"]["nivel"], NivelDaVerificacao.OK)

    def test_total_por_extenso_e_lido(self):
        texto = (
            "Consultoria Delta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Honorários pelos serviços prestados: quarenta e nove mil, "
            "quatrocentos e quarenta e nove reais.\n"
            "Diagnóstico técnico das instalações do condomínio, com relatório final.\n"
            "Prazo de execução: 45 dias.\n"
        )
        leitura, linhas = self._analisar(texto)
        self.assertEqual(leitura.valor_total_declarado, Decimal("49449"))
        self.assertEqual(linhas["soma"]["nivel"], NivelDaVerificacao.OK)

    def test_documento_incompleto_ainda_aponta_sem_itens(self):
        texto = "Fornecedor Sem Detalhe Ltda\n"
        _, linhas = self._analisar(texto)
        self.assertEqual(linhas["soma"]["nivel"], NivelDaVerificacao.FALTA)
        self.assertEqual(linhas["soma"]["rotulo"], "Sem itens detalhados")

    def test_rotulo_das_atencoes_no_plural_certo(self):
        # O plural de "atenção" é "atenções" — o filtro pluralize escrevia "atençãos".
        from apps.governanca import propostas_tela

        self.assertEqual(propostas_tela._texto_das_atencoes(1), "1 atenção")
        self.assertEqual(propostas_tela._texto_das_atencoes(5), "5 atenções")


class TaxonomiaDosAchadosTests(TestCase):
    """Cada achado recebe a sua natureza — e a natureza decide o peso na decisão.

    A conferência não pode tratar um cadastro pendente como um risco comercial: o
    peso vem da natureza do achado, não só do nível (confere/atenção/falta).
    """

    def _analisar(self, texto):
        leitura = propostas.ler_proposta(texto)
        return _por_chave(propostas.verificar(leitura, texto))

    def test_toda_conferencia_tem_natureza(self):
        linhas = self._analisar(PRECO_GLOBAL)
        self.assertTrue(linhas)
        for linha in linhas.values():
            self.assertIn(linha["categoria"], CategoriaDoAchado.values, msg=linha["chave"])

    def test_cnpj_ausente_e_achado_cadastral(self):
        linhas = self._analisar("Fornecedor Sem Cadastro Ltda\nSem CNPJ aqui.\n")
        linha = linhas["cnpj"]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.FALTA)
        self.assertEqual(linha["categoria"], CategoriaDoAchado.CADASTRO)
        self.assertEqual(papel_do_achado(linha["nivel"], linha["categoria"]), "cadastral")

    def test_pagamento_adiantado_e_achado_critico(self):
        linhas = self._analisar(PRECO_GLOBAL)
        linha = linhas["risco_pagamento"]
        self.assertEqual(linha["categoria"], CategoriaDoAchado.RISCO_COMERCIAL)
        self.assertEqual(papel_do_achado(linha["nivel"], linha["categoria"]), "critico")

    def test_exclusao_de_escopo_e_achado_critico(self):
        texto = PRECO_GLOBAL + "A pintura interna fica a parte do valor.\n"
        linha = self._analisar(texto)["exclusao_de_escopo"]
        self.assertEqual(linha["categoria"], CategoriaDoAchado.EXCLUSAO)
        self.assertEqual(papel_do_achado(linha["nivel"], linha["categoria"]), "critico")

    def test_o_que_confere_nao_e_critico(self):
        linha = self._analisar(PRECO_GLOBAL)["soma"]
        self.assertEqual(papel_do_achado(linha["nivel"], linha["categoria"]), "confere")

    def test_peso_de_natureza_desconhecida_vai_ao_fim(self):
        self.assertEqual(peso_da_categoria("nao_existe"), 99)

    def test_tela_ordena_por_relevancia(self):
        # O risco vem antes do cadastro; o que já confere vem por último.
        from apps.governanca import propostas_tela

        class PropostaFalsa:
            def conferencias(self):
                return [
                    {
                        "chave": "cnpj",
                        "nivel": "falta",
                        "rotulo": "CNPJ não encontrado",
                        "categoria": "cadastro",
                    },
                    {
                        "chave": "risco_pagamento",
                        "nivel": "atencao",
                        "rotulo": "Pagamento concentrado",
                        "categoria": "risco_comercial",
                    },
                    {
                        "chave": "soma",
                        "nivel": "ok",
                        "rotulo": "Soma confere",
                        "categoria": "preco",
                    },
                ]

        linhas = propostas_tela._verificacao_para_tela(PropostaFalsa())
        self.assertEqual(
            [linha["chave"] for linha in linhas], ["risco_pagamento", "cnpj", "soma"]
        )


class RastreabilidadeTests(TestCase):
    """Cada achado mostra de onde veio: o trecho e a seção do documento.

    A conferência só afirma o que o texto sustenta — e aponta a parte do documento
    que sustenta. O achado de ausência não tem trecho: é a própria ausência que
    ele afirma, e a busca cobriu o documento inteiro.
    """

    def _analisar(self, texto):
        leitura = propostas.ler_proposta(texto)
        return _por_chave(propostas.verificar(leitura, texto))

    def test_achado_com_evidencia_traz_trecho_e_secao(self):
        linha = self._analisar(PRECO_GLOBAL)["soma"]
        self.assertEqual(linha["secao"], "9.1")
        self.assertIn("49.449,00", linha["trecho"])

    def test_prazo_condicionado_aponta_o_trecho_do_marco(self):
        linha = self._analisar(PRECO_GLOBAL)["prazo"]
        self.assertIn("última vistoria", linha["trecho"])

    def test_achado_de_ausencia_nao_tem_trecho(self):
        linha = self._analisar("Fornecedor Sem Detalhe Ltda\n")["cnpj"]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.FALTA)
        self.assertEqual(linha["trecho"], "")
        self.assertEqual(linha["secao"], "")

    def test_prazo_sem_a_palavra_prazo_e_encontrado(self):
        # A informação não se perde por estar escrita como "entrega em 45 dias",
        # sem a palavra "prazo": a busca vale para o documento inteiro.
        texto = (
            "Serviços Epsilon Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Instalação elétrica 1 VB R$ 2.000,00\n"
            "VALOR TOTAL R$ 2.000,00\n"
            "Entrega em até 45 dias após a aprovação.\n"
            "Pagamento: 50% na aprovação e 50% na entrega.\n"
        )
        linha = self._analisar(texto)["prazo"]
        self.assertIn("45 dias", linha["trecho"])
        # Depende da aprovação: é prazo condicionado, não global.
        self.assertEqual(linha["nivel"], NivelDaVerificacao.ATENCAO)

    def test_valor_solto_aponta_a_linha_do_valor(self):
        texto = (
            "Serviços Beta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Instalação de portão 1 UN R$ 5.000,00\n"
            "VALOR TOTAL R$ 5.000,00\n"
            "- R$ 300,00 (taxa de urgência)\n"
        )
        linha = self._analisar(texto)["valores_soltos"]
        self.assertIn("300,00", linha["trecho"])

    def test_onde_devolve_a_secao_vigente(self):
        texto = "1. OBJETO\nInspeção geral.\n3.4 Cobre só as áreas pintadas.\n"
        trecho, secao = propostas._onde(texto, r"areas pintadas")
        self.assertEqual(secao, "3.4")
        self.assertIn("pintadas", trecho)

    def test_tela_expoe_trecho_e_documento(self):
        from apps.governanca import propostas_tela

        class DocumentoFalso:
            titulo = "Proposta LN.pdf"

        class PropostaFalsa:
            pk = "1"
            fornecedor_nome = "LN"
            fornecedor_id = None
            cnpj = ""
            valor_total_declarado = None
            situacao = SituacaoProposta.RECEBIDA
            documento_id = "x"
            documento = DocumentoFalso()
            itens = []

            def conferencias(self):
                return [
                    {
                        "chave": "prazo",
                        "nivel": "atencao",
                        "rotulo": "Prazo global não definido",
                        "categoria": "prazo",
                        "trecho": "Prazo de 60 dias após a última vistoria.",
                        "secao": "9.1",
                    }
                ]

            def resumo_dos_itens(self):
                return 0

            def escopo_da_ia(self):
                return None

            def servicos(self):
                return []

            def condicoes_lidas(self):
                return []

            def atencoes(self):
                return 1

        tela = propostas_tela.proposta_para_tela(
            PropostaFalsa(),
            escolher_url=lambda proposta: "",
            descartar_url=lambda proposta: "",
        )
        self.assertEqual(tela["documento"], "Proposta LN.pdf")
        self.assertEqual(tela["verificacao"][0]["secao"], "9.1")
        self.assertIn("última vistoria", tela["verificacao"][0]["trecho"])


class PerguntasFundamentadasTests(TestCase):
    """As perguntas nascem do dado concreto e não se repetem.

    Perguntar de novo o que já foi dito é ruído, e uma pergunta genérica não
    ajuda quem vai cobrar o fornecedor. Cada pergunta cita o que a originou — o
    CNPJ lido, as frases do documento — e o mesmo assunto vira uma pergunta só.
    """

    def _conferencias(self, texto):
        leitura = propostas.ler_proposta(texto)
        return propostas.verificar(leitura, texto)

    def test_frases_do_mesmo_assunto_viram_uma_pergunta(self):
        texto = (
            "Serviços Beta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Instalação 1 UN R$ 5.000,00\n"
            "VALOR TOTAL R$ 5.000,00\n"
            "O hidrante não incluso no escopo.\n"
            "A pintura fica a parte.\n"
        )
        exclusoes = [
            linha
            for linha in self._conferencias(texto)
            if linha["chave"] == "exclusao_de_escopo"
        ]
        # Duas frases de exclusão: uma pergunta só, citando as duas.
        self.assertEqual(len(exclusoes), 1)
        self.assertIn("nao incluso", exclusoes[0]["pergunta"])
        self.assertIn("a parte", exclusoes[0]["pergunta"])

    def test_pergunta_de_cnpj_invalido_cita_o_cnpj_lido(self):
        texto = (
            "Serviços Beta Ltda\n"
            "CNPJ 11.222.333/0001-99\n"
            "Instalação 1 UN R$ 5.000,00\n"
            "VALOR TOTAL R$ 5.000,00\n"
        )
        linha = _por_chave(self._conferencias(texto))["cnpj"]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.FALTA)
        self.assertIn("11.222.333/0001-99", linha["pergunta"])

    def test_perguntas_nao_se_repetem_e_vem_por_relevancia(self):
        from apps.governanca import propostas_tela

        class PropostaFalsa:
            def conferencias(self):
                return [
                    {
                        "chave": "cnpj",
                        "nivel": "falta",
                        "rotulo": "CNPJ não encontrado",
                        "pergunta": "Pode enviar o CNPJ?",
                        "categoria": "cadastro",
                    },
                    {
                        "chave": "risco_pagamento",
                        "nivel": "atencao",
                        "rotulo": "Pagamento concentrado",
                        "pergunta": "Pode vincular as parcelas?",
                        "categoria": "risco_comercial",
                    },
                    {
                        "chave": "prazo",
                        "nivel": "atencao",
                        "rotulo": "Prazo global",
                        "pergunta": "Pode enviar o CNPJ?",
                        "categoria": "prazo",
                    },
                ]

            def escopo_da_ia(self):
                return {"perguntas": ["Pode vincular as parcelas?"]}

        linhas = propostas_tela._perguntas(PropostaFalsa()).split("\n")
        # O risco comercial vem antes do prazo e do cadastro.
        self.assertEqual(linhas[0], "Pode vincular as parcelas?")
        # A mesma pergunta entra uma vez só, mesmo repetida pela IA.
        self.assertEqual(linhas.count("Pode enviar o CNPJ?"), 1)
        self.assertEqual(linhas.count("Pode vincular as parcelas?"), 1)


class ContextoInstitucionalTests(TestCase):
    """A conferência confronta a proposta com o que a instituição pediu.

    O sistema já sabe qual é o objeto daquele destino — o nome da entrega, o
    título da demanda. Essa é a régua institucional: quando nada do pedido
    aparece na proposta, a gestão precisa saber que talvez ela responda a outro
    objeto. Sem pedido conhecido, a conferência não inventa um objeto.
    """

    def _conferencias(self, texto, objeto=""):
        leitura = propostas.ler_proposta(texto)
        return propostas.verificar(leitura, texto, objeto=objeto)

    def test_proposta_que_nao_menciona_o_objeto_gera_atencao(self):
        texto = (
            "Serviços Beta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Instalação de portão 1 UN R$ 5.000,00\n"
            "VALOR TOTAL R$ 5.000,00\n"
        )
        linha = _por_chave(self._conferencias(texto, objeto="Inspeção de fachadas"))[
            "cobertura"
        ]
        self.assertEqual(linha["nivel"], NivelDaVerificacao.ATENCAO)
        self.assertEqual(linha["categoria"], CategoriaDoAchado.COBERTURA)
        self.assertIn("Inspeção de fachadas", linha["pergunta"])

    def test_proposta_que_cobre_o_objeto_nao_gera_ruido(self):
        texto = (
            "Serviços Beta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Instalação de portão 1 UN R$ 5.000,00\n"
            "VALOR TOTAL R$ 5.000,00\n"
        )
        linhas = _por_chave(self._conferencias(texto, objeto="Instalação de portão"))
        self.assertNotIn("cobertura", linhas)

    def test_sem_objeto_conhecido_nao_ha_cobertura(self):
        texto = (
            "Serviços Beta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Instalação de portão 1 UN R$ 5.000,00\n"
            "VALOR TOTAL R$ 5.000,00\n"
        )
        self.assertNotIn("cobertura", _por_chave(self._conferencias(texto)))

    def test_objeto_pedido_vem_da_entrega_ou_da_demanda(self):
        class FilhosFalsos:
            def __init__(self, nomes):
                self._nomes = nomes

            def all(self):
                return [type("Filho", (), {"nome": nome})() for nome in self._nomes]

        class ItemFalso:
            nome = "Inspeção predial"

            def __init__(self, nomes=None):
                self.filhos = FilhosFalsos(nomes or [])

        class DemandaFalsa:
            titulo = "Troca do elevador da torre A"

        self.assertEqual(
            services._objeto_pedido(ItemFalso(), None), "Inspeção predial"
        )
        self.assertEqual(
            services._objeto_pedido(ItemFalso(["Laudo", "Art"]), None), "Laudo Art"
        )
        self.assertEqual(
            services._objeto_pedido(None, DemandaFalsa()),
            "Troca do elevador da torre A",
        )
        self.assertEqual(services._objeto_pedido(None, None), "")


class MensagemAoFornecedorTests(TestCase):
    """A comunicação proativa: o sistema redige a cobrança, não só lista dúvidas.

    A mensagem tem começo, meio e fim e cita o fornecedor. É montada só com o que
    a conferência achou — nada é inventado — e não sai quando não há o que cobrar.
    """

    class PropostaFalsa:
        fornecedor_nome = "Serviços Beta Ltda"

        def __init__(self, conferencias, ia=None):
            self._conferencias = conferencias
            self._ia = ia or {}

        def conferencias(self):
            return self._conferencias

        def escopo_da_ia(self):
            return self._ia

    def test_mensagem_tem_assunto_corpo_e_fornecedor(self):
        from apps.governanca import propostas_tela

        proposta = self.PropostaFalsa(
            [
                {
                    "chave": "risco_pagamento",
                    "nivel": "atencao",
                    "rotulo": "Pagamento concentrado",
                    "pergunta": "Pode vincular as parcelas à entrega?",
                    "categoria": "risco_comercial",
                    "trecho": "50% na assinatura",
                }
            ]
        )
        mensagem = propostas_tela._mensagem(proposta)
        self.assertIn("Serviços Beta Ltda", mensagem["assunto"])
        self.assertIn("1. Pode vincular as parcelas à entrega?", mensagem["corpo"])
        self.assertIn("50% na assinatura", mensagem["corpo"])
        self.assertIn("Assunto:", mensagem["texto"])

    def test_sem_pendencia_nao_ha_mensagem(self):
        from apps.governanca import propostas_tela

        proposta = self.PropostaFalsa(
            [
                {
                    "chave": "soma",
                    "nivel": "ok",
                    "rotulo": "Soma confere",
                    "pergunta": "",
                    "categoria": "preco",
                }
            ]
        )
        self.assertEqual(propostas_tela._mensagem(proposta), {})

    def test_pergunta_da_ia_entra_e_nao_se_repete(self):
        from apps.governanca import propostas_tela

        proposta = self.PropostaFalsa(
            [
                {
                    "chave": "cnpj",
                    "nivel": "falta",
                    "rotulo": "CNPJ não encontrado",
                    "pergunta": "Pode enviar o CNPJ?",
                    "categoria": "cadastro",
                }
            ],
            ia={"perguntas": ["Pode enviar o CNPJ?", "O laudo tem ART?"]},
        )
        corpo = propostas_tela._mensagem(proposta)["corpo"]
        self.assertEqual(corpo.count("Pode enviar o CNPJ?"), 1)
        self.assertIn("O laudo tem ART?", corpo)

    def test_pendencia_de_maior_peso_vem_primeiro(self):
        from apps.governanca import propostas_tela

        proposta = self.PropostaFalsa(
            [
                {
                    "chave": "cnpj",
                    "nivel": "falta",
                    "rotulo": "CNPJ não encontrado",
                    "pergunta": "Pode enviar o CNPJ?",
                    "categoria": "cadastro",
                },
                {
                    "chave": "risco_pagamento",
                    "nivel": "atencao",
                    "rotulo": "Pagamento concentrado",
                    "pergunta": "Pode vincular as parcelas?",
                    "categoria": "risco_comercial",
                },
            ]
        )
        corpo = propostas_tela._mensagem(proposta)["corpo"]
        self.assertLess(
            corpo.index("Pode vincular as parcelas?"),
            corpo.index("Pode enviar o CNPJ?"),
        )


class GeneralizacaoTests(TestCase):
    """O mesmo motor lê naturezas diferentes sem código feito para um caso.

    Uma obra, um serviço continuado, um fornecimento e uma inspeção técnica
    passam pelo mesmo motor: o que muda são as palavras do documento, nunca uma
    regra escrita para um fornecedor, um valor ou um objeto específico.
    """

    # (rótulo, documento, natureza esperada, total esperado)
    PROPOSTAS = (
        (
            "obra",
            "Construtora Alfa Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "1. OBJETO\n"
            "Reforma completa do salão de festas, com troca de piso e pintura.\n"
            "2. ITENS\n"
            "2.1 Demolição do piso existente 40 M2 R$ 3.200,00\n"
            "2.2 Assentamento de porcelanato 40 M2 R$ 6.800,00\n"
            "9.1 Preço global da obra: R$ 10.000,00\n"
            "Prazo de execução: 90 dias.\n",
            "obra",
            Decimal("10000.00"),
        ),
        (
            "servico continuado",
            "Limpeza Beta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "1. OBJETO\n"
            "Limpeza mensal das áreas comuns, com equipe fixa e materiais.\n"
            "2. COBERTURA\n"
            "Cobertura de 100% das áreas comuns, todos os dias úteis.\n"
            "9.1 Valor global mensal: R$ 8.500,00\n"
            "Vigência do contrato: 12 meses.\n",
            "servico_continuado",
            Decimal("8500.00"),
        ),
        (
            "fornecimento",
            "Materiais Gama Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "1. OBJETO\n"
            "Fornecimento e aquisição de material elétrico para os quadros.\n"
            "2. ITENS\n"
            "2.1 Disjuntor 20 UN R$ 35,00\n"
            "2.2 Cabo flexível 100 M R$ 12,00\n"
            "9.1 Valor total: R$ 1.900,00\n"
            "Garantia do fabricante: 12 meses.\n"
            "Prazo de entrega: 15 dias.\n",
            "fornecimento",
            Decimal("1900.00"),
        ),
        (
            "inspecao tecnica",
            "Vistoria Delta Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "1. OBJETO\n"
            "Inspeção predial com laudo técnico e diagnóstico das instalações.\n"
            "2. ESCOPO\n"
            "2.1 Limite de até 30 unidades vistoriadas por visita.\n"
            "9.1 Preço global dos serviços: R$ 4.500,00\n"
            "Prazo de execução: 45 dias.\n",
            "inspecao_tecnica",
            Decimal("4500.00"),
        ),
    )

    def test_o_total_e_lido_em_toda_natureza(self):
        for rotulo, texto, _, total in self.PROPOSTAS:
            with self.subTest(rotulo):
                leitura = propostas.ler_proposta(texto)
                self.assertEqual(leitura.valor_total_declarado, total)

    def test_a_natureza_e_deduzida_do_documento(self):
        for rotulo, texto, natureza, _ in self.PROPOSTAS:
            with self.subTest(rotulo):
                leitura = propostas.ler_proposta(texto)
                self.assertEqual(
                    propostas._natureza_do_documento(propostas._sem_acento(texto)),
                    natureza,
                )
                self.assertTrue(leitura.itens or leitura.valor_total_declarado)

    def test_compromisso_com_qualquer_objeto_e_reconhecido(self):
        # "unidades" e "áreas comuns" não estão em lista alguma: o que reconhece
        # o compromisso é a forma ("até N X", "N% de X"), não o substantivo.
        leitura = propostas.ler_proposta(self.PROPOSTAS[3][1])
        linhas = _por_chave(propostas.verificar(leitura, self.PROPOSTAS[3][1]))
        self.assertIn("30 unidades", linhas["compromissos"]["rotulo"])
        leitura = propostas.ler_proposta(self.PROPOSTAS[1][1])
        linhas = _por_chave(propostas.verificar(leitura, self.PROPOSTAS[1][1]))
        self.assertIn("100% das áreas", linhas["compromissos"]["rotulo"])

    def test_pagamento_em_percentual_nao_vira_compromisso(self):
        texto = self.PROPOSTAS[0][1] + (
            "Pagamento: 50% antes do início e 50% na entrega.\n"
        )
        linhas = _por_chave(propostas.verificar(propostas.ler_proposta(texto), texto))
        self.assertNotIn("50%", linhas.get("compromissos", {}).get("rotulo", ""))

    def test_documento_de_natureza_desconhecida_nao_quebra(self):
        texto = "Fornecedor Genérico Ltda\nCNPJ 11.222.333/0001-99\nSem objeto claro.\n"
        leitura = propostas.ler_proposta(texto)
        linhas = _por_chave(propostas.verificar(leitura, texto))
        self.assertTrue(linhas)
        for linha in linhas.values():
            self.assertIn(linha["categoria"], CategoriaDoAchado.values)


class _PropostaFalsa:
    """Uma proposta só com o que a tela lê, para provar a ordem e o resumo."""

    def __init__(self, *, situacao, nome, trecho=""):
        self.pk = nome
        self.fornecedor_nome = nome
        self.fornecedor_id = "f"
        self.cnpj = ""
        self.valor_total_declarado = None
        self.situacao = situacao
        self.documento_id = None
        self.documento = None
        self.itens = []
        self._trecho = trecho

    def conferencias(self):
        if not self._trecho:
            return []
        return [
            {
                "chave": "prazo",
                "nivel": "atencao",
                "rotulo": "Prazo global não definido",
                "categoria": "prazo",
                "trecho": self._trecho,
                "secao": "9.1",
            }
        ]

    def resumo_dos_itens(self):
        return 0

    def escopo_da_ia(self):
        return None

    def servicos(self):
        return []

    def condicoes_lidas(self):
        return []

    def atencoes(self):
        return len(self.conferencias())


class ListaDePropostasTests(TestCase):
    """A lista se lê na ordem da decisão, e a descartada vira uma linha só.

    A escolhida decide; a recebida aguarda; a descartada é histórico. Mostrar o
    corpo inteiro de uma descartada é ruído: ela volta a competir por atenção com
    a que vale.
    """

    def _bloco(self, propostas_baixadas):
        from apps.governanca import propostas_tela

        return propostas_tela.bloco_de_propostas(
            propostas_baixadas,
            condominio_pk="c",
            pode_operar=True,
            anexar_url="/anexar",
            comparar_url="/comparar",
            escolher_url=lambda proposta: "",
            descartar_url=lambda proposta: "",
        )

    def test_bloco_ordena_escolhida_recebida_descartada(self):
        recebida = _PropostaFalsa(situacao=SituacaoProposta.RECEBIDA, nome="B")
        escolhida = _PropostaFalsa(situacao=SituacaoProposta.ESCOLHIDA, nome="A")
        descartada = _PropostaFalsa(situacao=SituacaoProposta.DESCARTADA, nome="C")
        bloco = self._bloco([recebida, descartada, escolhida])
        self.assertEqual(
            [item["fornecedor"] for item in bloco["itens"]], ["A", "B", "C"]
        )

    def test_descartada_nao_mostra_o_corpo_na_tela(self):
        from django.template.loader import render_to_string

        escolhida = _PropostaFalsa(
            situacao=SituacaoProposta.ESCOLHIDA, nome="A", trecho="Prazo de 60 dias."
        )
        descartada = _PropostaFalsa(
            situacao=SituacaoProposta.DESCARTADA, nome="C", trecho="Prazo de 60 dias."
        )
        bloco = self._bloco([escolhida, descartada])
        html = render_to_string(
            "pages/governanca/_propostas_bloco.html", {"bloco": bloco}
        )
        self.assertIn("Descartada", html)
        # O trecho do achado aparece uma vez só — o da escolhida. O corpo da
        # descartada não vai para a tela.
        self.assertEqual(html.count("Prazo de 60 dias."), 1)


class ProjetoDaPropostaTests(TestCase):
    """A proposta escolhida numa demanda pode virar projeto para ser acompanhada.

    O projeto nasce ligado à demanda, com uma etapa de abertura já com o valor
    contratado e o fornecedor da proposta. O que não faz sentido — proposta ainda
    não escolhida, proposta que já responde a uma entrega, demanda que já tem
    projeto — é recusado, em vez de duplicar a obra.
    """

    @classmethod
    def setUpTestData(cls):
        from apps.demandas.services import criar_demanda

        cls.condominio = criar_condominio("Aurora")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.fornecedor = criar_fornecedor(
            cls.condominio,
            nome_razao_social="LN Engenharia Ltda.",
            documento="11222333000181",
        )
        cls.demanda = criar_demanda(
            condominio=cls.condominio,
            criado_por=cls.gestao,
            titulo="Inspeção de fachadas",
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _proposta(self, *, valor="49.449,00", demanda=None):
        texto = (
            "LN Engenharia Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            f"Inspeção das fachadas VB R$ {valor}\n"
            f"VALOR TOTAL R$ {valor}\n"
        )
        return services.registrar_proposta(
            condominio=self.condominio,
            criado_por=self.gestao,
            texto=texto,
            demanda=demanda or self.demanda,
        )

    @patch("apps.governanca.propostas.escopo_com_ia", return_value=None)
    def test_escolhida_vira_projeto_com_valor_e_fornecedor(self, _sem_ia):
        proposta = self._proposta()
        services.escolher_proposta(proposta=proposta, usuario=self.gestao)

        projeto = services.abrir_projeto_da_proposta(
            proposta=proposta, usuario=self.gestao
        )

        self.assertEqual(projeto.nome, "Inspeção de fachadas")
        self.assertTrue(
            ProjetoDemanda.objects.filter(
                projeto=projeto, demanda=self.demanda
            ).exists()
        )
        etapa = projeto.itens.get(tipo=TipoItemProjeto.ETAPA)
        self.assertEqual(etapa.valor_contratado, Decimal("49449.00"))
        self.assertEqual(etapa.fornecedor_id, self.fornecedor.pk)
        # O que a proposta detalhou vira entrega da etapa de abertura.
        entrega = projeto.itens.get(tipo=TipoItemProjeto.ENTREGA)
        self.assertEqual(entrega.nome, "Inspeção das fachadas VB")
        self.assertEqual(entrega.parent_id, etapa.pk)

    def test_proposta_ainda_nao_escolhida_recusa(self):
        proposta = self._proposta()
        with self.assertRaises(services.ErroDeGovernanca):
            services.abrir_projeto_da_proposta(proposta=proposta, usuario=self.gestao)

    def test_proposta_de_entrega_recusa(self):
        projeto = Projeto.objects.create(
            condominio=self.condominio, nome="Reforma", criado_por=self.gestao
        )
        item = ProjetoItem.objects.create(
            projeto=projeto, tipo=TipoItemProjeto.ETAPA, nome="Execução"
        )
        texto = (
            "LN Engenharia Ltda\n"
            f"CNPJ {CNPJ_VALIDO}\n"
            "Inspeção das fachadas VB R$ 1.000,00\n"
            "VALOR TOTAL R$ 1.000,00\n"
        )
        proposta = services.registrar_proposta(
            condominio=self.condominio,
            criado_por=self.gestao,
            texto=texto,
            projeto_item=item,
        )
        services.escolher_proposta(proposta=proposta, usuario=self.gestao)
        with self.assertRaises(services.ErroDeGovernanca):
            services.abrir_projeto_da_proposta(proposta=proposta, usuario=self.gestao)

    def test_demanda_que_ja_tem_projeto_recusa(self):
        proposta = self._proposta()
        services.escolher_proposta(proposta=proposta, usuario=self.gestao)
        services.abrir_projeto_da_proposta(proposta=proposta, usuario=self.gestao)
        with self.assertRaises(services.ErroDeGovernanca):
            services.abrir_projeto_da_proposta(proposta=proposta, usuario=self.gestao)

    def test_pela_tela_redireciona_para_o_projeto(self):
        proposta = self._proposta()
        services.escolher_proposta(proposta=proposta, usuario=self.gestao)
        resposta = self.client.post(
            reverse(
                "governanca:projeto_da_proposta", args=[self.demanda.pk, proposta.pk]
            )
        )
        self.assertEqual(resposta.status_code, 302)
        projeto = Projeto.objects.get(condominio=self.condominio)
        self.assertEqual(
            resposta["Location"], reverse("projetos:detalhe", args=[projeto.pk])
        )

    def test_bloco_expoe_a_acao_so_enquanto_nao_ha_projeto(self):
        from apps.governanca import propostas_tela

        proposta = self._proposta()
        services.escolher_proposta(proposta=proposta, usuario=self.gestao)
        pedido = SimpleNamespace(user=self.gestao, GET={})

        antes = propostas_tela.bloco_da_demanda(pedido, self.demanda)
        self.assertTrue(antes["itens"][0]["url_projeto"])

        services.abrir_projeto_da_proposta(proposta=proposta, usuario=self.gestao)
        depois = propostas_tela.bloco_da_demanda(pedido, self.demanda)
        self.assertFalse(depois["itens"][0]["url_projeto"])
