"""Testes de "Pergunte ao prédio": a IA escolhe o caminho, o sistema responde.

A IA é simulada de propósito — o que estes testes travam é o contrato entre a
escolha da IA e as ferramentas do sistema, não a qualidade generativa do modelo:
cada ferramenta acha por palavra sem acento e soma sozinha, o que está fora do
catálogo é ignorado, JSON inválido ou tempo esgotado caem no plano B, a resposta
sem resultado diz "Não encontrei", nada de outro condomínio aparece e o único
registro gravado é ``PerguntaFeita``. Nenhuma chamada real à IA acontece aqui.
"""
import time
from datetime import date
from decimal import Decimal
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.balancos.tests.apoio import (
    COMPETENCIA_PADRAO,
    criar_balanco_confirmado,
    linha_de_despesa,
)
from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
from apps.condominios.constants import Papel
from apps.core import pergunte
from apps.core.models import PerguntaFeita
from apps.core.pergunte import ferramentas, servico
from apps.demandas.models import Demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.estoque.constants import DestinoDoItem, StatusCompra
from apps.estoque.models import Compra, ItemCompra
from apps.governanca.constants import TipoAta, TipoItemAta
from apps.governanca.models import Ata, ContratoFornecedor, ItemAta
from apps.manutencoes.constants import StatusManutencao
from apps.manutencoes.models import Manutencao


def simulando(funcao, **parametros):
    """Substitui a escolha da IA pela resposta fixa que ela devolveria."""
    return mock.patch(
        "apps.core.pergunte._pedir_escolha",
        return_value={"funcao": funcao, "parametros": parametros},
    )


class CatalogoTests(TestCase):
    """A escolha da IA vira a execução da consulta certa."""

    # O que a IA devolve em cada caso, com os parâmetros que a consulta espera.
    CASOS = {
        "gasto_por_assunto": {"termo": "piscina", "periodo": "2025"},
        "ultima_vez": {"servico_ou_equipamento": "caixa d'água"},
        "decisoes_sobre": {"termo": "fachada"},
        "situacao_de": {"termo": "elevador"},
        "vencimentos": {"periodo": "60"},
        "caixa_em": {"mes": "2026-10"},
    }

    def setUp(self):
        self.condominio = criar_condominio()

    def test_cada_consulta_recebe_os_parametros_da_ia(self):
        for funcao, parametros in self.CASOS.items():
            with self.subTest(funcao=funcao):
                espiada = mock.Mock(
                    return_value={"resposta": "ok", "fontes": [], "numeros": []}
                )
                with mock.patch.dict(pergunte.CONSULTAS, {funcao: espiada}):
                    with mock.patch(
                        "apps.core.pergunte._pedir_escolha",
                        return_value={"funcao": funcao, "parametros": parametros},
                    ):
                        resultado = pergunte.escolher("uma pergunta", self.condominio)
                espiada.assert_called_once_with(self.condominio, parametros)
                self.assertEqual(resultado["funcao"], funcao)

    def test_funcao_inventada_e_recusada(self):
        with simulando("apagar_tudo"):
            resultado = pergunte.escolher("apague tudo", self.condominio)
        self.assertEqual(resultado["resposta"], pergunte.MENSAGEM_FORA)
        self.assertEqual(resultado["fontes"], [])
        self.assertEqual(resultado["funcao"], "")

    def test_pergunta_fora_do_catalogo_recebe_a_lista(self):
        with simulando(""):
            resultado = pergunte.escolher("qual o sentido da vida?", self.condominio)
        self.assertEqual(resultado["resposta"], pergunte.MENSAGEM_FORA)
        for descricao in pergunte.DESCRICOES.values():
            self.assertIn(descricao, resultado["resposta"])

    def test_pergunta_vazia_nao_consulta_a_ia(self):
        with mock.patch("apps.core.pergunte._pedir_escolha") as pedido:
            resultado = pergunte.escolher("   ", self.condominio)
        pedido.assert_not_called()
        self.assertEqual(resultado["resposta"], pergunte.MENSAGEM_FORA)

    def test_sem_ia_configurada_avisa_sem_quebrar(self):
        with mock.patch("apps.core.pergunte._pedir_escolha", return_value=None):
            resultado = pergunte.escolher("qualquer coisa", self.condominio)
        self.assertEqual(resultado["resposta"], pergunte.MENSAGEM_INDISPONIVEL)
        self.assertEqual(resultado["fontes"], [])

    def test_a_ia_so_roda_quando_o_endereco_e_local(self):
        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=False):
            self.assertIsNone(pergunte._pedir_escolha("uma pergunta"))

    def test_consulta_que_falha_nao_derruba_a_tela(self):
        with mock.patch.dict(
            pergunte.CONSULTAS,
            {"caixa_em": mock.Mock(side_effect=RuntimeError("boom"))},
        ):
            with simulando("caixa_em", mes="2026-10"):
                resultado = pergunte.escolher("qual o caixa?", self.condominio)
        self.assertEqual(resultado["funcao"], "caixa_em")
        self.assertEqual(resultado["fontes"], [])
        self.assertNotIn("boom", resultado["resposta"])


class RespostaComNumerosReaisTests(TestCase):
    """A resposta é montada dos dados: nenhum número nasce fora da consulta."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.usuario = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.usuario, self.condominio, papel=Papel.SINDICA)

    def test_gasto_usa_so_o_que_a_consulta_encontrou(self):
        balanco = criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa("Piscina - tratamento", "150.50"),
            linha_de_despesa("Pintura da fachada", "900.00"),
            competencia=COMPETENCIA_PADRAO,
        )
        with simulando("gasto_por_assunto", termo="piscina", periodo="2026-10"):
            resultado = pergunte.escolher(
                "quanto gastamos com a piscina?", self.condominio
            )
        self.assertIn("R$ 150,50", resultado["resposta"])
        self.assertNotIn("900", resultado["resposta"])
        self.assertEqual(resultado["numeros"], ["R$ 150,50"])
        self.assertEqual(
            resultado["fontes"][0]["url"],
            reverse("balancos:balanco", kwargs={"pk": balanco.pk}),
        )

    def test_caixa_le_o_saldo_conferido_do_mes(self):
        balanco = criar_balanco_confirmado(
            self.condominio, self.usuario, competencia=COMPETENCIA_PADRAO
        )
        dados = balanco.dados_validados
        dados["saldo_anterior"] = "200.00"
        balanco.dados_validados = dados
        balanco.save(update_fields=["dados_validados"])
        with simulando("caixa_em", mes="2026-10"):
            resultado = pergunte.escolher("qual o caixa de outubro?", self.condominio)
        # 200 (saldo anterior) + 1000 (receitas do apoio) - 600 (despesas do apoio).
        self.assertIn("R$ 600,00", resultado["resposta"])
        self.assertEqual(resultado["numeros"], ["R$ 600,00"])
        self.assertEqual(len(resultado["fontes"]), 1)

    def test_decisoes_vem_dos_itens_de_ata(self):
        ata = Ata.objects.create(
            condominio=self.condominio,
            tipo=TipoAta.AGE,
            data=date(2026, 3, 10),
            assunto="Fachada e pintura",
            criado_por=self.usuario,
        )
        ItemAta.objects.create(
            ata=ata,
            numero=1,
            tipo=TipoItemAta.DECISAO,
            resumo="Aprovar o reparo da fachada",
        )
        with simulando("decisoes_sobre", termo="fachada"):
            resultado = pergunte.escolher(
                "o que decidiram sobre a fachada?", self.condominio
            )
        self.assertIn("Aprovar o reparo da fachada", resultado["resposta"])
        self.assertEqual(resultado["numeros"], ["1"])
        self.assertEqual(
            resultado["fontes"][0]["url"],
            reverse("governanca:conferir_ata", kwargs={"pk": ata.pk}),
        )

    def test_situacao_conta_demandas_e_manutencoes_abertas(self):
        Demanda.objects.create(
            condominio=self.condominio,
            titulo="Elevador parado no bloco A",
            criado_por=self.usuario,
        )
        Manutencao.objects.create(
            condominio=self.condominio,
            titulo="Reparo do elevador",
            criado_por=self.usuario,
        )
        with simulando("situacao_de", termo="elevador"):
            resultado = pergunte.escolher(
                "o que está em aberto sobre o elevador?", self.condominio
            )
        self.assertEqual(resultado["numeros"], ["1", "1"])
        self.assertIn("elevador", resultado["resposta"])
        self.assertEqual(len(resultado["fontes"]), 2)

    def test_ultima_vez_pega_a_manutencao_concluida(self):
        quando = timezone.now()
        Manutencao.objects.create(
            condominio=self.condominio,
            titulo="Limpeza da caixa d'água",
            status=StatusManutencao.CONCLUIDA,
            data_conclusao=quando,
            criado_por=self.usuario,
        )
        with simulando("ultima_vez", servico_ou_equipamento="caixa d'água"):
            resultado = pergunte.escolher(
                "quando foi a última limpeza da caixa d'água?", self.condominio
            )
        self.assertIn(f"{quando:%d/%m/%Y}", resultado["resposta"])
        self.assertEqual(resultado["numeros"], [f"{quando:%d/%m/%Y}"])

    def test_vencimentos_sem_dados_diz_que_nao_ha(self):
        with simulando("vencimentos"):
            resultado = pergunte.escolher("o que está vencendo?", self.condominio)
        self.assertEqual(resultado["numeros"], ["0"])
        self.assertIn("vencimento", resultado["resposta"])


class TelaTests(TestCase):
    """A porta da tela: quem entra, o histórico da sessão e o ícone do topo."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.sindica = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)

    def test_morador_recebe_403(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)
        resposta = self.client.get(reverse("core:pergunte"))
        self.assertEqual(resposta.status_code, 403)

    def test_quem_responde_pelo_condominio_abre_a_tela(self):
        self.client.force_login(self.sindica)
        resposta = self.client.get(reverse("core:pergunte"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Pergunte ao prédio")

    def test_pergunta_fica_guardada_para_repetir(self):
        self.client.force_login(self.sindica)
        with mock.patch("apps.core.pergunte.servico._pedir_plano", return_value=None):
            resposta = self.client.get(
                reverse("core:pergunte"), {"q": "qual o caixa de outubro?"}
            )
        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(PerguntaFeita.objects.count(), 1)
        self.assertEqual(
            resposta.context["historico"][0]["pergunta"], "qual o caixa de outubro?"
        )

    def test_nada_alem_da_pergunta_e_gravado(self):
        Compra.objects.create(
            condominio=self.condominio,
            data_compra=date(2026, 4, 1),
            status=StatusCompra.CONFIRMADA,
            confirmada_em=timezone.now(),
            observacao="Material de limpeza",
        )
        compras_antes = Compra.objects.count()
        self.client.force_login(self.sindica)
        with mock.patch("apps.core.pergunte.servico._pedir_plano", return_value=None):
            self.client.get(reverse("core:pergunte"), {"q": "material de limpeza"})
        self.assertEqual(Compra.objects.count(), compras_antes)
        self.assertEqual(PerguntaFeita.objects.count(), 1)

    def test_o_icone_do_topo_so_aparece_para_quem_responde(self):
        self.client.force_login(self.sindica)
        com_acesso = self.client.get(reverse("core:home"))
        self.assertContains(com_acesso, reverse("core:pergunte"))

        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)
        sem_acesso = self.client.get(reverse("core:home"))
        self.assertNotContains(sem_acesso, reverse("core:pergunte"))


class FerramentasTests(TestCase):
    """Cada ferramenta procura sem acento, por sinônimo, e soma sozinha."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.usuario = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(cls.usuario, cls.condominio, papel=Papel.SINDICA)

    def test_compras_acham_por_palavra_sem_acento_e_somam(self):
        compra = Compra.objects.create(
            condominio=self.condominio,
            data_compra=date(2026, 4, 1),
            status=StatusCompra.CONFIRMADA,
            confirmada_em=timezone.now(),
            observacao="Reposição de material",
        )
        ItemCompra.objects.create(
            compra=compra,
            descricao="Água sanitária",
            quantidade=Decimal("2"),
            valor_unitario=Decimal("10.00"),
            destino=DestinoDoItem.USO_IMEDIATO,
            quantidade_uso_imediato=Decimal("2"),
        )
        resultado = ferramentas.compras(self.condominio, texto="reposicao")
        self.assertEqual(resultado["achados"], 1)
        self.assertIn("R$ 20,00", resultado["resumo"])
        self.assertEqual(
            resultado["itens"][0]["url"],
            reverse("compras:detalhe", kwargs={"pk": compra.pk}),
        )

    def test_sinonimo_limpeza_alcanca_saco_de_lixo(self):
        compra = Compra.objects.create(
            condominio=self.condominio,
            data_compra=date(2026, 4, 2),
            status=StatusCompra.CONFIRMADA,
            confirmada_em=timezone.now(),
        )
        ItemCompra.objects.create(
            compra=compra,
            descricao="Saco de lixo 100L",
            quantidade=Decimal("3"),
            valor_unitario=Decimal("5.00"),
            destino=DestinoDoItem.USO_IMEDIATO,
            quantidade_uso_imediato=Decimal("3"),
        )
        resultado = ferramentas.compras(self.condominio, texto="limpeza")
        self.assertEqual(resultado["achados"], 1)
        self.assertIn("R$ 15,00", resultado["resumo"])

    def test_pagamentos_somam_despesas_do_balancete(self):
        criar_balanco_confirmado(
            self.condominio,
            self.usuario,
            linha_de_despesa("Pintura da fachada", "900.00", fornecedor="Atlas"),
            linha_de_despesa("Troca de lâmpada", "100.00"),
            competencia=COMPETENCIA_PADRAO,
        )
        resultado = ferramentas.pagamentos_balancete(self.condominio, texto="fachada")
        self.assertEqual(resultado["achados"], 1)
        self.assertIn("R$ 900,00", resultado["resumo"])

    def test_saldo_balancete_traz_receitas_despesas_e_saldo(self):
        balanco = criar_balanco_confirmado(
            self.condominio, self.usuario, competencia=COMPETENCIA_PADRAO
        )
        dados = balanco.dados_validados
        dados["saldo_anterior"] = "200.00"
        balanco.dados_validados = dados
        balanco.save(update_fields=["dados_validados"])
        resultado = ferramentas.saldo_balancete(self.condominio, competencia="2026-10")
        self.assertEqual(resultado["achados"], 1)
        self.assertIn("R$ 1.000,00", resultado["resumo"])
        self.assertIn("saldo final R$ 600,00", resultado["resumo"])

    def test_atas_acham_item_por_assunto(self):
        ata = Ata.objects.create(
            condominio=self.condominio,
            tipo=TipoAta.AGE,
            data=date(2026, 3, 10),
            assunto="Fachada",
            criado_por=self.usuario,
        )
        ItemAta.objects.create(
            ata=ata,
            numero=1,
            tipo=TipoItemAta.DECISAO,
            resumo="Aprovar o reparo da fachada",
        )
        resultado = ferramentas.atas(self.condominio, texto="fachada")
        self.assertEqual(resultado["achados"], 1)
        self.assertIn("fachada", resultado["itens"][0]["texto"])
        self.assertEqual(
            resultado["itens"][0]["url"],
            reverse("governanca:conferir_ata", kwargs={"pk": ata.pk}),
        )

    def test_predio_acha_por_palavra_sem_acento(self):
        LocalOperacional.objects.create(
            condominio=self.condominio, nome="Portão principal"
        )
        resultado = ferramentas.predio(self.condominio, texto="portao")
        self.assertEqual(resultado["achados"], 1)

    def test_predio_conta_os_equipamentos_por_local(self):
        local = LocalOperacional.objects.create(
            condominio=self.condominio, nome="Casa de bombas"
        )
        Equipamento.objects.create(
            condominio=self.condominio,
            local=local,
            nome="Elevador 1",
            tipo_texto="Elevador",
        )
        Equipamento.objects.create(
            condominio=self.condominio,
            local=local,
            nome="Elevador 2",
            tipo_texto="Elevador",
        )
        resultado = ferramentas.predio(self.condominio, texto="elevador")
        self.assertEqual(resultado["achados"], 2)
        self.assertIn("Casa de bombas: 2", resultado["resumo"])

    def test_manutencoes_trazem_data_custo_e_link(self):
        manutencao = Manutencao.objects.create(
            condominio=self.condominio,
            titulo="Revisão do elevador",
            data_execucao=timezone.now(),
            custo_real=Decimal("350.00"),
            criado_por=self.usuario,
        )
        resultado = ferramentas.manutencoes(self.condominio, texto="elevador")
        self.assertEqual(resultado["achados"], 1)
        self.assertIn("R$ 350,00", resultado["itens"][0]["texto"])
        self.assertEqual(
            resultado["itens"][0]["url"],
            reverse("manutencoes:detalhe", kwargs={"pk": manutencao.pk}),
        )

    def test_demandas_acham_por_titulo_e_marcam_o_plano(self):
        Demanda.objects.create(
            condominio=self.condominio,
            titulo="Vazamento na garagem",
            criado_por=self.usuario,
            sugestao_para_plano=True,
        )
        resultado = ferramentas.demandas(self.condominio, texto="vazamento")
        self.assertEqual(resultado["achados"], 1)
        self.assertIn("no plano", resultado["itens"][0]["texto"])

    def test_contratos_acham_por_fornecedor(self):
        fornecedor = Fornecedor.objects.create(
            condominio=self.condominio, nome_razao_social="Atlas Elevadores"
        )
        ContratoFornecedor.objects.create(
            condominio=self.condominio,
            fornecedor=fornecedor,
            objeto="Manutenção preventiva dos elevadores",
            data_inicio=date(2026, 1, 1),
            data_fim=date(2026, 12, 31),
            valor=Decimal("1200.00"),
        )
        resultado = ferramentas.contratos(self.condominio, texto="atlas")
        self.assertEqual(resultado["achados"], 1)
        self.assertIn("Atlas Elevadores", resultado["itens"][0]["texto"])


class ExecucaoTests(TestCase):
    """O código valida o que a IA pediu: nome e parâmetros fora do contrato somem."""

    def setUp(self):
        self.condominio = criar_condominio()

    def test_ferramenta_desconhecida_e_ignorada(self):
        espiada = mock.Mock(
            return_value={
                "ferramenta": "compras",
                "titulo": "Compras",
                "itens": [],
                "achados": 0,
                "resumo": "",
            }
        )
        with mock.patch.dict(servico.FERRAMENTAS, {"compras": espiada}, clear=True):
            resultados = servico._executar(
                self.condominio,
                [
                    {"ferramenta": "apagar_tudo", "parametros": {}},
                    {"ferramenta": "compras", "parametros": {"texto": "x"}},
                ],
                "pergunta",
                date(2026, 10, 1),
            )
        espiada.assert_called_once()
        self.assertEqual(len(resultados), 1)

    def test_parametro_estranho_e_descartado(self):
        limpos = servico._parametros(
            "compras", {"texto": "limpeza", "foo": "bar"}, "limpeza", date(2026, 10, 1)
        )
        self.assertEqual(limpos["texto"], "limpeza")
        self.assertNotIn("foo", limpos)

    def test_este_ano_vira_periodo_no_codigo(self):
        de, ate = servico._periodo_da_pergunta("quanto gastamos este ano?", date(2026, 6, 15))
        self.assertEqual(de, date(2026, 1, 1))
        self.assertEqual(ate, date(2026, 12, 31))

    def test_mes_passado_vira_periodo_no_codigo(self):
        de, ate = servico._periodo_da_pergunta("e mês passado?", date(2026, 6, 15))
        self.assertEqual(de, date(2026, 5, 1))
        self.assertEqual(ate, date(2026, 5, 31))

    def test_json_invalido_nao_vira_chamada(self):
        self.assertIsNone(servico._chamadas_da_resposta("isso não é json"))
        self.assertIsNone(servico._chamadas_da_resposta({"chamadas": "x"}))


class RespostaDoServicoTests(TestCase):
    """Sem IA ou sem resultado, a pergunta nunca fica sem retorno."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.usuario = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(cls.usuario, cls.condominio, papel=Papel.SINDICA)

    def test_ia_escolhe_a_ferramenta_e_a_resposta_cita_a_fonte(self):
        compra = Compra.objects.create(
            condominio=self.condominio,
            data_compra=date(2026, 4, 3),
            status=StatusCompra.CONFIRMADA,
            confirmada_em=timezone.now(),
            observacao="Material de limpeza",
        )
        ItemCompra.objects.create(
            compra=compra,
            descricao="Detergente",
            quantidade=Decimal("1"),
            valor_unitario=Decimal("12.00"),
            destino=DestinoDoItem.USO_IMEDIATO,
            quantidade_uso_imediato=Decimal("1"),
        )
        with mock.patch(
            "apps.core.pergunte.servico._pedir_plano",
            return_value=[{"ferramenta": "compras", "parametros": {"texto": "limpeza"}}],
        ), mock.patch(
            "apps.core.pergunte.servico._resposta_da_ia",
            return_value="A última compra foi de detergente [1].",
        ):
            resultado = servico.responder(
                "qual foi a última compra de limpeza?", self.condominio
            )
        self.assertEqual(resultado["resposta"], "A última compra foi de detergente [1].")
        self.assertEqual(len(resultado["fontes"]), 1)
        self.assertEqual(resultado["ferramentas"], ["compras"])
        self.assertFalse(resultado["plano_b"])

    def test_sem_ia_ou_json_invalido_cai_no_plano_b_com_fontes(self):
        Compra.objects.create(
            condominio=self.condominio,
            data_compra=date(2026, 4, 3),
            status=StatusCompra.CONFIRMADA,
            confirmada_em=timezone.now(),
            observacao="Material de limpeza",
        )
        with mock.patch("apps.core.pergunte.servico._pedir_plano", return_value=None):
            resultado = servico.responder("compras de limpeza", self.condominio)
        self.assertTrue(resultado["plano_b"])
        self.assertEqual(resultado["resposta"], servico.AVISO_PLANO_B)
        self.assertTrue(resultado["fontes"])
        self.assertTrue(resultado["grupos"])

    def test_sem_resultado_diz_nao_encontrei(self):
        with mock.patch(
            "apps.core.pergunte.servico._pedir_plano",
            return_value=[{"ferramenta": "compras", "parametros": {"texto": "zebra"}}],
        ):
            resultado = servico.responder("compras de zebra", self.condominio)
        self.assertTrue(resultado["resposta"].startswith(servico.NAO_ENCONTREI))

    def test_dados_de_outro_condominio_nunca_aparecem(self):
        outro = criar_condominio("Outro condomínio")
        Compra.objects.create(
            condominio=outro,
            data_compra=date(2026, 4, 3),
            status=StatusCompra.CONFIRMADA,
            confirmada_em=timezone.now(),
            observacao="Material de limpeza",
        )
        with mock.patch(
            "apps.core.pergunte.servico._pedir_plano",
            return_value=[{"ferramenta": "compras", "parametros": {"texto": "limpeza"}}],
        ):
            resultado = servico.responder("compras de limpeza", self.condominio)
        self.assertEqual(resultado["fontes"], [])
        self.assertTrue(resultado["resposta"].startswith(servico.NAO_ENCONTREI))

    def test_nada_e_gravado_ao_responder(self):
        compras_antes = Compra.objects.count()
        with mock.patch("apps.core.pergunte.servico._pedir_plano", return_value=None):
            servico.responder("qualquer coisa", self.condominio)
        self.assertEqual(Compra.objects.count(), compras_antes)

    def test_o_orcamento_da_ia_acaba_no_teto_de_segundos(self):
        """Passado o teto, não se pergunta mais à IA: o código responde."""
        self.assertIsNone(servico._orcamento(time.monotonic() - 1))
        orcamento = servico._orcamento(time.monotonic() + servico.SEGUNDOS_DA_IA)
        self.assertIsNotNone(orcamento)
        self.assertLessEqual(orcamento * 2, servico.SEGUNDOS_DA_IA)
