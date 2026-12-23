"""A assembleia: as contas, o plano e o aumento mínimo da taxa.

A tela da assembleia não guarda número nenhum — tudo sai do módulo
``assembleia`` na hora, a partir dos balanços confirmados, dos projetos em
aberto e da convenção do prédio. Por isso há dois grupos de teste aqui: os que
exercitam o cálculo puro, e os que exercitam a tela que a síndica mostra.

Todos os dados são genéricos: Condomínio A, Usuário Gestão, valores de teste.
Nunca se usa nome, e-mail ou valor real.
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.balancos.models import BalancoMensal
from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.comunidade.forms import UnidadeForm
from apps.comunidade.models import Pessoa, Unidade
from apps.condominios.constants import Papel
from apps.demandas.constants import OrigemDemanda
from apps.demandas.models import Demanda
from apps.governanca import assembleia
from apps.governanca.constants import ClasseProjeto, StatusProjeto
from apps.governanca.models import Projeto, ProjetoDemanda, ProjetoItem

CENTAVO = Decimal("0.01")


def _txt(valor) -> str:
    """Escreve um valor como texto decimal, do jeito que o contrato guarda."""
    return str(Decimal(valor).quantize(CENTAVO))


def _meses(quantidade: int) -> list:
    """As competências de ``quantidade`` meses, do mais antigo ao mais recente."""
    fim = date(2026, 12, 1)
    meses = []
    ano, mes = fim.year, fim.month
    for _ in range(quantidade):
        meses.append(date(ano, mes, 1))
        mes -= 1
        if mes == 0:
            mes = 12
            ano -= 1
    return list(reversed(meses))


def lancamento(valor, descricao, categoria=None) -> dict:
    """Uma linha de receita ou despesa como o contrato de balanço a guarda."""
    item = {
        "valor": _txt(valor),
        "descricao_original": descricao,
        "descricao_normalizada": descricao.lower(),
    }
    if categoria is not None:
        item["categoria_original"] = categoria
    return item


def saldo(identificacao, anterior, final) -> dict:
    """Um saldo por grupo do resumo financeiro, como o contrato o guarda."""
    return {
        "identificacao": identificacao,
        "saldo_anterior": _txt(anterior),
        "saldo_final": _txt(final),
    }


def dados_do_balanco(
    competencia,
    *,
    receita,
    despesa,
    saldo_anterior="0",
    saldo_final=None,
    receitas=(),
    despesas=(),
    saldos=(),
) -> dict:
    """O contrato validado de um mês, como o da leitura confirmada à mão."""
    dados = {
        "schema_versao": 1,
        "origem_schema_versao": 1,
        "competencia": competencia.isoformat(),
        "receitas_total": _txt(receita),
        "despesas_total": _txt(despesa),
        "saldo_anterior": _txt(saldo_anterior),
        "leitura": {
            "schema_versao": 1,
            "competencia": competencia.isoformat(),
            "receitas_total": _txt(receita),
            "despesas_total": _txt(despesa),
            "saldos": list(saldos),
            "categorias": [],
            "grupos": [],
            "provenance": {},
            "receitas": list(receitas),
            "despesas": list(despesas),
        },
    }
    if saldo_final is not None:
        dados["saldo_final"] = _txt(saldo_final)
    return dados


def criar_balanco(
    condominio,
    autor,
    competencia,
    *,
    receita,
    despesa,
    saldo_anterior="0",
    saldo_final=None,
    versao=1,
    receitas=(),
    despesas=(),
    saldos=(),
):
    """Grava um balanço já confirmado, com o contrato validado completo."""
    return BalancoMensal.objects.create(
        condominio=condominio,
        criado_por=autor,
        competencia=competencia,
        versao=versao,
        validado_por=autor,
        dados_validados=dados_do_balanco(
            competencia,
            receita=receita,
            despesa=despesa,
            saldo_anterior=saldo_anterior,
            saldo_final=saldo_final,
            receitas=receitas,
            despesas=despesas,
            saldos=saldos,
        ),
    )


def preencher(condominio, autor, quantidade, *, receita, despesa, saldo_anterior="0"):
    """Confirma ``quantidade`` meses iguais, para os testes de média."""
    for competencia in _meses(quantidade):
        criar_balanco(
            condominio,
            autor,
            competencia,
            receita=receita,
            despesa=despesa,
            saldo_anterior=saldo_anterior,
        )


def criar_unidade(condominio, identificador, fracao=None, ativa=True):
    """Uma unidade de teste, com ou sem fração ideal."""
    return Unidade.objects.create(
        condominio=condominio,
        identificador=identificador,
        fracao_ideal=fracao,
        ativa=ativa,
    )


class BaseFinanceiraTests(TestCase):
    """Como as contas do prédio são lidas dos últimos meses."""

    @classmethod
    def setUpTestData(cls):
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Usuário Gestão")
        cls.condominio = criar_condominio("Alpha")

    def test_usa_doze_meses_e_diz_quantos_usou(self):
        preencher(self.condominio, self.gestao, 12, receita=1000, despesa=800)
        base = assembleia.base_financeira(self.condominio)
        self.assertEqual(base.meses_usados, 12)
        self.assertEqual(base.receita_media, Decimal("1000.00"))
        self.assertEqual(base.despesa_media, Decimal("800.00"))
        self.assertEqual(base.resultado_medio, Decimal("200.00"))

    def test_com_cinco_meses_diz_cinco(self):
        preencher(self.condominio, self.gestao, 5, receita=1000, despesa=800)
        base = assembleia.base_financeira(self.condominio)
        self.assertEqual(base.meses_usados, 5)

    def test_movimentacao_interna_fica_fora_da_despesa_media(self):
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 12, 1),
            receita=1000,
            despesa=800,
            despesas=[lancamento(500, "Transferência entre contas")],
        )
        base = assembleia.base_financeira(self.condominio)
        self.assertEqual(base.despesa_media, Decimal("300.00"))

    def test_caixa_vem_da_conta_e_nao_do_saldo_gravado(self):
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 12, 1),
            receita=2000,
            despesa=1500,
            saldo_anterior=1000,
            saldo_final=9999,
        )
        base = assembleia.base_financeira(self.condominio)
        # saldo_anterior + receitas_total − despesas_total, nunca o saldo_final.
        self.assertEqual(base.caixa_atual, Decimal("1500.00"))
        self.assertNotEqual(base.caixa_atual, Decimal("9999.00"))

    def test_obra_sai_da_despesa_recorrente_e_mao_de_obra_fica(self):
        despesas = [
            lancamento(100, "Item A", categoria="AVCB"),
            lancamento(100, "Item B", categoria="IMOBILIZADO"),
            lancamento(100, "Item C", categoria="SERVIÇOS EMERGENCIAIS - HIDRÁULICA"),
            lancamento(100, "Item D", categoria="OBRA - REPARO"),
            lancamento(100, "Item E", categoria="LAUDOS"),
            lancamento(100, "Item F", categoria="MÃO-DE-OBRA TERCEIRIZADA"),
        ]
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 12, 1),
            receita=1000,
            despesa=600,
            despesas=despesas,
        )
        base = assembleia.base_financeira(self.condominio)
        self.assertEqual(base.despesa_extraordinaria_media, Decimal("500.00"))
        self.assertEqual(base.despesa_recorrente_media, Decimal("100.00"))

    def test_degrau_um_usa_o_pior_entre_doze_meses_e_os_tres_ultimos(self):
        # Nove meses que fecham no zero e três recentes que faltam 200 por mês.
        for competencia in _meses(12)[:9]:
            criar_balanco(
                self.condominio,
                self.gestao,
                competencia,
                receita=1000,
                despesa=1000,
            )
        for competencia in _meses(12)[9:]:
            criar_balanco(
                self.condominio,
                self.gestao,
                competencia,
                receita=1000,
                despesa=1200,
            )
        base = assembleia.base_financeira(self.condominio)
        self.assertEqual(base.resultado_recorrente, Decimal("-50.00"))
        self.assertEqual(base.resultado_recente, Decimal("-200.00"))
        degraus = assembleia.escada(
            base=base,
            criticas=Decimal("0"),
            necessarias=Decimal("0"),
            melhorias_e_pedidos=Decimal("0"),
        )
        # Vale o pior dos dois: 200, não 50.
        self.assertEqual(degraus[0].valor_mensal, Decimal("200.00"))

    def test_taxa_extra_fica_fora_do_degrau_um(self):
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 12, 1),
            receita=2000,
            despesa=1000,
            receitas=[lancamento(500, "Taxa extra - obra do telhado")],
        )
        base = assembleia.base_financeira(self.condominio)
        self.assertEqual(base.taxa_extra_media, Decimal("500.00"))
        self.assertEqual(base.resultado_recorrente, Decimal("500.00"))
        degraus = assembleia.escada(
            base=base,
            criticas=Decimal("0"),
            necessarias=Decimal("0"),
            melhorias_e_pedidos=Decimal("0"),
        )
        self.assertEqual(degraus[0].valor_mensal, Decimal("0"))

    def test_taxa_extra_recente_olha_os_tres_meses_que_a_tiveram(self):
        # Cinco meses; a taxa extra só aparece nos três mais recentes (out, nov,
        # dez) e cresce. A média de todos os meses dilui; a recente não.
        extras = {2: 300, 3: 600, 4: 900}
        for indice, competencia in enumerate(_meses(5)):
            linhas = (
                [lancamento(extras[indice], "Taxa extra - obra")]
                if indice in extras
                else []
            )
            criar_balanco(
                self.condominio,
                self.gestao,
                competencia,
                receita=1000,
                despesa=800,
                receitas=linhas,
            )
        base = assembleia.base_financeira(self.condominio)
        self.assertEqual(base.taxa_extra_media, Decimal("360.00"))
        self.assertEqual(base.taxa_extra_recente, Decimal("600.00"))

    def test_sem_tres_meses_com_taxa_extra_vale_a_media_de_sempre(self):
        criar_balanco(
            self.condominio,
            self.gestao,
            date(2026, 12, 1),
            receita=2000,
            despesa=1000,
            receitas=[lancamento(500, "Taxa extra - obra do telhado")],
        )
        base = assembleia.base_financeira(self.condominio)
        self.assertEqual(base.taxa_extra_media, Decimal("500.00"))
        self.assertEqual(base.taxa_extra_recente, Decimal("500.00"))


class EscadaTests(TestCase):
    """Os quatro degraus, cumulativos, com o caixa abatendo o que vem primeiro."""

    def test_caixa_abate_as_criticas_primeiro(self):
        base = assembleia.BaseFinanceira(
            resultado_recorrente=Decimal("-120"),
            resultado_recente=Decimal("-120"),
            caixa_utilizavel=Decimal("600"),
        )
        degraus = assembleia.escada(
            base=base,
            criticas=Decimal("600"),
            necessarias=Decimal("120"),
            melhorias_e_pedidos=Decimal("0"),
            prazo=12,
        )
        # O caixa cobre as críticas inteiras; ele não cobre as necessárias.
        self.assertEqual(degraus[1].valor_mensal, Decimal("120.00"))
        self.assertEqual(degraus[2].valor_mensal, Decimal("130.00"))

    def test_sobra_do_caixa_passa_para_o_degrau_seguinte(self):
        base = assembleia.BaseFinanceira(
            resultado_recorrente=Decimal("0"),
            resultado_recente=Decimal("0"),
            caixa_utilizavel=Decimal("1000"),
        )
        degraus = assembleia.escada(
            base=base,
            criticas=Decimal("400"),
            necessarias=Decimal("300"),
            melhorias_e_pedidos=Decimal("0"),
            prazo=12,
        )
        # 400 do caixa vão para as críticas, sobram 600 que cobrem as necessárias.
        self.assertEqual(degraus[1].valor_mensal, Decimal("0"))
        self.assertEqual(degraus[2].valor_mensal, Decimal("0"))

    def test_prazo_maior_divide_o_mesmo_plano_em_mais_meses(self):
        base = assembleia.BaseFinanceira(
            resultado_recorrente=Decimal("-120"),
            resultado_recente=Decimal("-120"),
            caixa_utilizavel=Decimal("0"),
        )
        comum = {
            "base": base,
            "criticas": Decimal("1200"),
            "necessarias": Decimal("0"),
            "melhorias_e_pedidos": Decimal("0"),
        }
        doze = assembleia.escada(**comum, prazo=12)
        dezoito = assembleia.escada(**comum, prazo=18)
        self.assertEqual(doze[1].valor_mensal, Decimal("220.00"))
        self.assertLess(dezoito[1].valor_mensal, doze[1].valor_mensal)


class AumentoPorTipoTests(TestCase):
    """Quanto cada apartamento paga a mais, por fração ideal."""

    def setUp(self):
        self.gestao = criar_pessoa("gestao@exemplo.test", "Usuário Gestão")
        self.condominio = criar_condominio("Alpha")

    def test_fracoes_completas_dao_o_aumento_por_grupo(self):
        for identificador, fracao in (
            ("Ap 1", "0.1"),
            ("Ap 2", "0.2"),
            ("Ap 3", "0.3"),
            ("Ap 4", "0.4"),
        ):
            criar_unidade(self.condominio, identificador, Decimal(fracao))
        self.assertTrue(assembleia.fracoes_conferidas(self.condominio).completa)
        tipos = assembleia.aumento_por_tipo(self.condominio, Decimal("333"))
        aumentos = [tipo.aumento_mensal for tipo in tipos]
        # Arredondado para cima: 33,3→34; 66,6→67; 99,9→100; 133,2→134.
        self.assertEqual(
            aumentos,
            [Decimal("34"), Decimal("67"), Decimal("100"), Decimal("134")],
        )
        # O mesmo valor por fração vale para todos: o percentual é o mesmo.
        for tipo in tipos:
            diferenca = abs(tipo.aumento_mensal - Decimal("333") * tipo.fracao)
            self.assertLess(diferenca, Decimal("1"))

    def test_fracoes_incompletas_caem_no_rateio_igual(self):
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.5"))
        criar_unidade(self.condominio, "Ap 3")  # sem fração
        self.assertFalse(assembleia.fracoes_conferidas(self.condominio).completa)
        tipos = assembleia.aumento_por_tipo(self.condominio, Decimal("300"))
        self.assertEqual(len(tipos), 1)
        self.assertIsNone(tipos[0].fracao)
        self.assertEqual(tipos[0].aumento_mensal, Decimal("100"))

    def test_fracoes_que_nao_fecham_em_um_caem_no_rateio_igual(self):
        criar_unidade(self.condominio, "Ap 1", Decimal("0.49"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.49"))
        conferidas = assembleia.fracoes_conferidas(self.condominio)
        self.assertFalse(conferidas.completa)
        self.assertEqual(conferidas.soma, Decimal("0.98"))
        tipos = assembleia.aumento_por_tipo(self.condominio, Decimal("300"))
        self.assertEqual(tipos[0].aumento_mensal, Decimal("150"))

    def test_boleto_de_hoje_desconta_a_taxa_extra_pela_fracao(self):
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.5"))
        tipos = assembleia.aumento_por_tipo(
            self.condominio, Decimal("1000"), taxa_extra_media=Decimal("200")
        )
        self.assertEqual(tipos[0].aumento_mensal, Decimal("500"))
        # 500 de aumento menos 200×0,5 = 100 de taxa extra que sai do boleto.
        self.assertEqual(tipos[0].boleto_hoje, Decimal("400.00"))

    def test_com_isencao_o_aumento_do_tipo_bate_com_o_percentual(self):
        # A menor fração é a da síndica; a isenção tira a taxa dela do
        # denominador do percentual, mas não a taxa que o apartamento paga.
        self.condominio.arrecadacao_ordinaria_mensal = Decimal("53234.10")
        self.condominio.isencao_sindica = True
        self.condominio.save(
            update_fields=["arrecadacao_ordinaria_mensal", "isencao_sindica"]
        )
        criar_unidade(self.condominio, "Ap 1", Decimal("0.0164968"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.9835032"))
        self.assertTrue(assembleia.fracoes_conferidas(self.condominio).completa)

        efetiva = assembleia.arrecadacao_efetiva(self.condominio)
        self.assertEqual(efetiva, Decimal("52355.91"))
        tipos = assembleia.aumento_por_tipo(
            self.condominio,
            Decimal("9006.28"),
            arrecadacao_efetiva=efetiva,
            arrecadacao=Decimal("53234.10"),
        )
        menor = tipos[0]
        self.assertEqual(menor.fracao, Decimal("0.0164968"))
        # 17,20% sobre a taxa do tipo (878,19) dá 152 — não os 149 do rateio direto.
        self.assertEqual(menor.aumento_mensal, Decimal("152"))
        percentual = assembleia.percentual_de_aumento(Decimal("9006.28"), efetiva)
        taxa_do_tipo = menor.fracao * Decimal("53234.10")
        diferenca = abs(menor.aumento_mensal - percentual / Decimal("100") * taxa_do_tipo)
        self.assertLess(diferenca, Decimal("1"))

    def test_sem_isencao_o_aumento_nao_muda(self):
        self.condominio.arrecadacao_ordinaria_mensal = Decimal("53234.10")
        self.condominio.save(update_fields=["arrecadacao_ordinaria_mensal"])
        criar_unidade(self.condominio, "Ap 1", Decimal("0.0164968"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.9835032"))
        efetiva = assembleia.arrecadacao_efetiva(self.condominio)
        # Sem isenção, efetiva e cheia são a mesma: o resultado é o rateio direto.
        self.assertEqual(efetiva, Decimal("53234.10"))
        tipos = assembleia.aumento_por_tipo(
            self.condominio,
            Decimal("9006.28"),
            arrecadacao_efetiva=efetiva,
            arrecadacao=Decimal("53234.10"),
        )
        self.assertEqual(tipos[0].aumento_mensal, Decimal("149"))

    def test_sem_arrecadacao_fica_no_rateio_direto(self):
        criar_unidade(self.condominio, "Ap 1", Decimal("0.0164968"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.9835032"))
        tipos = assembleia.aumento_por_tipo(self.condominio, Decimal("9006.28"))
        self.assertEqual(tipos[0].aumento_mensal, Decimal("149"))


class ProjetosDoPlanoTests(TestCase):
    """O que entra no plano, e quanto cada projeto pede."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("pessoa@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _criar_projeto(self, nome="Obra", classe=ClasseProjeto.CRITICA, status=None, **valores):
        projeto = Projeto.objects.create(
            condominio=self.condominio,
            nome=nome,
            classe=classe,
            criado_por=self.gestao,
        )
        if status:
            projeto.status = status
            projeto.save(update_fields=["status"])
        if valores:
            ProjetoItem.objects.create(projeto=projeto, nome="Etapa", **valores)
        return projeto

    def _total_da(self, classe):
        blocos = {bloco.classe: bloco for bloco in assembleia.projetos_do_plano(self.condominio)}
        return blocos[classe].total

    def test_em_andamento_entra_so_pelo_que_falta_contratar(self):
        self._criar_projeto(
            status=StatusProjeto.EM_ANDAMENTO,
            valor_previsto=Decimal("1000"),
            valor_contratado=Decimal("400"),
        )
        self.assertEqual(self._total_da(ClasseProjeto.CRITICA), Decimal("600"))

    def test_concluido_nao_entra_no_plano(self):
        self._criar_projeto(
            status=StatusProjeto.CONCLUIDO,
            valor_previsto=Decimal("1000"),
        )
        self.assertEqual(self._total_da(ClasseProjeto.CRITICA), Decimal("0"))

    def test_item_sem_valor_nao_soma_e_conta_como_sem_valor(self):
        self._criar_projeto(nome="Sem valor", classe=ClasseProjeto.NECESSARIA)
        blocos = {bloco.classe: bloco for bloco in assembleia.projetos_do_plano(self.condominio)}
        self.assertEqual(blocos[ClasseProjeto.NECESSARIA].total, Decimal("0"))
        self.assertEqual(blocos[ClasseProjeto.NECESSARIA].sem_valor, 1)


class ArrecadacaoTests(TestCase):
    """O denominador do percentual: a arrecadação efetiva da taxa."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")

    def test_sem_arrecadacao_nao_ha_percentual(self):
        self.assertIsNone(assembleia.arrecadacao_efetiva(self.condominio))
        self.assertIsNone(
            assembleia.percentual_de_aumento(Decimal("9006.28"), None)
        )

    def test_com_arrecadacao_o_percentual_aparece(self):
        self.condominio.arrecadacao_ordinaria_mensal = Decimal("10000.00")
        self.condominio.save(update_fields=["arrecadacao_ordinaria_mensal"])
        efetiva = assembleia.arrecadacao_efetiva(self.condominio)
        self.assertEqual(efetiva, Decimal("10000.00"))
        self.assertEqual(
            assembleia.percentual_de_aumento(Decimal("1000.00"), efetiva),
            Decimal("10.00"),
        )

    def test_isencao_da_sindica_desconta_a_menor_taxa(self):
        # Uma unidade com a menor fração define a taxa isenta.
        self.condominio.arrecadacao_ordinaria_mensal = Decimal("53234.10")
        self.condominio.isencao_sindica = True
        self.condominio.save(
            update_fields=["arrecadacao_ordinaria_mensal", "isencao_sindica"]
        )
        criar_unidade(self.condominio, "Ap 1", Decimal("0.0164967"))
        efetiva = assembleia.arrecadacao_efetiva(self.condominio)
        self.assertEqual(efetiva, Decimal("52355.91"))
        self.assertEqual(
            assembleia.percentual_de_aumento(Decimal("9006.28"), efetiva),
            Decimal("17.20"),
        )


class FormularioDeFracaoTests(TestCase):
    """A fração ideal aceita pelas duas formas que a convenção escreve."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")

    def _form(self, fracao):
        return UnidadeForm(
            data={"identificador": "101", "fracao_ideal": fracao},
            condominio=self.condominio,
        )

    def test_aceita_fracao_em_decimal(self):
        form = self._form("0,0123456")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["fracao_ideal"], Decimal("0.0123456"))

    def test_aceita_fracao_em_porcentagem(self):
        form = self._form("1,23456%")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["fracao_ideal"], Decimal("0.0123456"))

    def test_recusa_zero_e_um(self):
        for invalida in ("0", "1"):
            with self.subTest(fracao=invalida):
                form = self._form(invalida)
                self.assertFalse(form.is_valid())
                self.assertIn("fracao_ideal", form.errors)


class AssembleiaViewTests(TestCase):
    """A tela que a síndica mostra: quem entra, o que aparece e o que não."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = entrar_como(
            self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test"
        )
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        criar_unidade(self.condominio, "Ap 2", Decimal("0.5"))
        preencher(self.condominio, self.gestao, 12, receita=1000, despesa=800)

    def _url(self, **params):
        base = reverse("governanca:assembleia")
        return f"{base}?condominio={self.condominio.pk}&" + "&".join(
            f"{c}={v}" for c, v in params.items()
        )

    def test_a_tela_abre_para_quem_responde_pelo_condominio(self):
        resposta = self.client.get(self._url())
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Como estão as contas")
        self.assertContains(resposta, "Quanto a taxa precisa subir")

    def test_a_supervisora_le_a_tela(self):
        outro = criar_pessoa("super@exemplo.test", "Pessoa Supervisão")
        criar_vinculo(outro, self.condominio, papel=Papel.SUPERVISORA)
        self.client.force_login(outro)
        resposta = self.client.get(self._url())
        self.assertEqual(resposta.status_code, 200)

    def test_morador_recebe_403(self):
        self.client.logout()
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )
        resposta = self.client.get(self._url())
        self.assertEqual(resposta.status_code, 403)

    def test_a_taxa_extra_aparece_na_frase_da_secao_um(self):
        # Reescreve o balanço mais recente com a taxa extra em vigor.
        dezembro = BalancoMensal.objects.get(
            condominio=self.condominio, competencia=date(2026, 12, 1)
        )
        dezembro.dados_validados = dados_do_balanco(
            date(2026, 12, 1),
            receita=1000,
            despesa=800,
            receitas=[lancamento(400, "Taxa extra - telhado")],
        )
        dezembro.save(update_fields=["dados_validados"])
        resposta = self.client.get(self._url())
        frases = " ".join(resposta.context["frases_das_contas"]).lower()
        self.assertIn("taxa extra", frases)

    def test_prazo_dezoito_muda_os_valores(self):
        Projeto.objects.create(
            condominio=self.condominio,
            nome="Regularizar o AVCB",
            classe=ClasseProjeto.CRITICA,
            criado_por=self.gestao,
        )
        com_doze = self.client.get(self._url(prazo=12))
        com_dezoito = self.client.get(self._url(prazo=18))
        self.assertEqual(com_doze.context["prazo"], 12)
        self.assertEqual(com_dezoito.context["prazo"], 18)

    def test_item_sem_valor_gera_o_aviso(self):
        Projeto.objects.create(
            condominio=self.condominio,
            nome="Pintura das fachadas",
            classe=ClasseProjeto.MELHORIA,
            criado_por=self.gestao,
        )
        resposta = self.client.get(self._url())
        self.assertIn("ainda sem valor", resposta.context["aviso_sem_valor"])
        self.assertContains(resposta, "ainda sem valor")

    def test_levar_para_o_plano_cria_projeto_e_vinculo(self):
        # A seção 3 mudou: só entra a demanda que a gestão marcou para o plano, e
        # o assunto curto é o nome do grupo — nunca o título da demanda. O POST
        # leva o grupo inteiro, por assunto e ids.
        morador = Pessoa.objects.create(
            condominio=self.condominio, nome="Fulana de Tal"
        )
        demanda = Demanda.objects.create(
            condominio=self.condominio,
            titulo="Trocar as lâmpadas da garagem",
            criado_por=self.gestao,
            origem=OrigemDemanda.MORADOR,
            solicitante=morador,
            sugestao_para_plano=True,
            assunto_do_plano="Iluminação da garagem",
        )
        self.assertEqual(len(assembleia.pedidos_sem_plano(self.condominio)), 1)

        resposta = self.client.post(
            reverse("governanca:levar_para_o_plano"),
            {
                "condominio": str(self.condominio.pk),
                "assunto": "Iluminação da garagem",
                "ids": str(demanda.pk),
            },
        )
        self.assertEqual(resposta.status_code, 302)
        projeto = Projeto.objects.get(nome="Iluminação da garagem")
        self.assertEqual(projeto.classe, ClasseProjeto.PEDIDO)
        self.assertTrue(
            ProjetoDemanda.objects.filter(projeto=projeto, demanda=demanda).exists()
        )
        self.assertEqual(len(assembleia.pedidos_sem_plano(self.condominio)), 0)

    def test_a_tela_nao_mostra_o_texto_livre_do_pedido(self):
        """O pedido entra pelo assunto; o texto livre da demanda não sobe.

        A seção de convocação, que o G2 acrescentou, lista as unidades aptas a
        votar e as procurações por nome — são listas de gestão. O que esta tela
        continua a vigiar é a seção de pedidos: a demanda aparece pelo assunto
        curto, nunca pelo texto que o morador escreveu.
        """
        morador = Pessoa.objects.create(
            condominio=self.condominio, nome="Fulana de Tal"
        )
        Demanda.objects.create(
            condominio=self.condominio,
            titulo="Revisar o portão da garagem",
            criado_por=self.gestao,
            origem=OrigemDemanda.MORADOR,
            solicitante=morador,
        )
        resposta = self.client.get(self._url())
        self.assertNotContains(resposta, "Revisar o portão da garagem")


class FolhaDaSindicaTests(TestCase):
    """O que entra na assembleia de 15/12: onde está o dinheiro, o que mudou e
    o roteiro privado. O roteiro é de quem opera; a convocação (nomes de
    procuração) fica fora do palco."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        criar_unidade(cls.condominio, "Ap 1", Decimal("0.5"))
        criar_unidade(cls.condominio, "Ap 2", Decimal("0.5"))
        preencher(cls.condominio, cls.gestao, 12, receita=1000, despesa=800)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _url(self):
        return f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}"

    def test_a_gestao_ve_o_dinheiro_o_que_mudou_e_o_roteiro(self):
        resposta = self.client.get(self._url())
        self.assertContains(resposta, "Onde está o dinheiro")
        self.assertContains(resposta, "O que mudou")
        self.assertContains(resposta, "Roteiro da síndica")

    def test_a_convocacao_fica_fora_do_modo_apresentar(self):
        resposta = self.client.get(self._url())
        self.assertContains(
            resposta,
            'id="assembleia-convocacao" data-eithra-secao data-eithra-privado '
            'data-eithra-ocultavel="assembleia-convocacao" data-eithra-oculto-padrao',
        )
