"""Testes de "Pergunte ao prédio": a IA escolhe a consulta, o sistema responde.

A IA é simulada de propósito — o que estes testes travam é o contrato entre a
escolha da IA e o catálogo do sistema, não a qualidade generativa do modelo:
cada consulta recebe os parâmetros certos, o que está fora do catálogo é
recusado, a resposta só cita números que a consulta encontrou e quem não
responde pelo condomínio não entra. Nenhuma chamada real à IA acontece aqui.
"""
from datetime import date
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.balancos.tests.apoio import (
    COMPETENCIA_PADRAO,
    criar_balanco_confirmado,
    linha_de_despesa,
)
from apps.condominios.constants import Papel
from apps.core import pergunte
from apps.demandas.models import Demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.governanca.constants import TipoAta, TipoItemAta
from apps.governanca.models import Ata, ItemAta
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

    def test_pergunta_entra_no_historico_da_sessao(self):
        self.client.force_login(self.sindica)
        with simulando("caixa_em", mes="2026-10"):
            resposta = self.client.get(
                reverse("core:pergunte"), {"q": "qual o caixa de outubro?"}
            )
        self.assertEqual(
            resposta.context["historico"][0]["pergunta"], "qual o caixa de outubro?"
        )
        self.assertEqual(resposta.context["historico"][0]["funcao"], "caixa_em")

    def test_o_icone_do_topo_so_aparece_para_quem_responde(self):
        self.client.force_login(self.sindica)
        com_acesso = self.client.get(reverse("core:home"))
        self.assertContains(com_acesso, reverse("core:pergunte"))

        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)
        sem_acesso = self.client.get(reverse("core:home"))
        self.assertNotContains(sem_acesso, reverse("core:pergunte"))
