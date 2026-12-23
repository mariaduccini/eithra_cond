"""As regras da convenção aplicadas dentro do sistema.

A convenção e o regimento deixam de ser texto num PDF e passam a valer: quem
aprova cada gasto, como a assembleia precisa ser convocada, quem pode votar,
quantas procurações alguém acumula e o que pesa uma infração. Cada teste aqui
confere uma dessas decisões, sempre pela porta do domínio ou pela tela que a
gestão usa.

Os dados são genéricos: Condomínio A, nomes e valores de teste. Nenhum dado real
entra aqui.
"""
from datetime import date, datetime, time
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.comunidade.models import Pessoa
from apps.condominios.constants import Papel
from apps.governanca import convencao
from apps.governanca.constants import (
    AlcadaDaDespesa,
    ClasseProjeto,
    GravidadeDaOcorrencia,
    ItemDoRegimento,
    MedidaDaOcorrencia,
    TipoItemProjeto,
)
from apps.governanca.models import (
    OcorrenciaRegimento,
    ProcuracaoAssembleia,
    Projeto,
    ProjetoItem,
    RegrasDaConvencao,
    UnidadeEmAtraso,
)

from .test_assembleia import criar_unidade, preencher

ARRECADACAO = Decimal("5000.00")
LIMITE_DO_CONSELHO = Decimal("1000.00")  # 20% de 5000


def criar_regras(condominio, **campos):
    """As regras da convenção de teste, com o padrão do Rio Vermelho Exclusive."""
    padrao = {"limite_conselho_percentual": Decimal("20")}
    return RegrasDaConvencao.objects.create(
        condominio=condominio, **{**padrao, **campos}
    )


def criar_projeto(condominio, autor, *, valor, classe=ClasseProjeto.MELHORIA, **campos):
    """Um projeto de teste com uma entrega que carrega o valor previsto."""
    projeto = Projeto.objects.create(
        condominio=condominio,
        nome="Regularização do AVCB",
        classe=classe,
        criado_por=autor,
        **campos,
    )
    ProjetoItem.objects.create(
        projeto=projeto,
        tipo=TipoItemProjeto.ENTREGA,
        nome="Serviço contratado",
        valor_previsto=valor,
    )
    return projeto


class AlcadaTests(TestCase):
    """Quem aprova cada gasto, a partir do limite da convenção."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.arrecadacao = ARRECADACAO
        cls.condominio.arrecadacao_ordinaria_mensal = cls.arrecadacao
        cls.condominio.save()
        cls.regras = criar_regras(cls.condominio)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_limite_e_vinte_por_cento_da_arrecadacao(self):
        self.assertEqual(convencao.limite_do_conselho(self.condominio), LIMITE_DO_CONSELHO)

    def test_abaixo_do_limite_e_do_conselho(self):
        self.assertEqual(
            convencao.alcada(self.condominio, Decimal("900")),
            AlcadaDaDespesa.CONSELHO,
        )

    def test_acima_do_limite_e_da_assembleia(self):
        self.assertEqual(
            convencao.alcada(self.condominio, Decimal("1100")),
            AlcadaDaDespesa.ASSEMBLEIA,
        )

    def test_gasto_necessario_abaixo_do_limite_e_da_sindica(self):
        self.assertEqual(
            convencao.alcada(self.condominio, Decimal("900"), necessario=True),
            AlcadaDaDespesa.SINDICA,
        )


class AprovacaoDoProjetoTests(TestCase):
    """O chip de alçada no projeto e o que entra em "Para ratificar"."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.condominio.arrecadacao_ordinaria_mensal = ARRECADACAO
        cls.condominio.save()
        cls.regras = criar_regras(cls.condominio)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_projeto_acima_do_limite_pede_assembleia(self):
        projeto = criar_projeto(self.condominio, self.gestao, valor=Decimal("2000"))
        aprovacao = convencao.aprovacao_do_projeto(projeto)
        self.assertEqual(aprovacao.chip, "Precisa de assembleia (Art. 6 §2º)")
        self.assertFalse(aprovacao.precisa_ratificar)

    def test_projeto_urgente_acima_do_limite_entra_para_ratificar(self):
        projeto = criar_projeto(
            self.condominio,
            self.gestao,
            valor=Decimal("2000"),
            classe=ClasseProjeto.CRITICA,
        )
        aprovacao = convencao.aprovacao_do_projeto(projeto)
        self.assertTrue(aprovacao.precisa_ratificar)
        self.assertEqual(
            aprovacao.chip, "Urgente: dar ciência e ratificar em assembleia"
        )
        itens = convencao.projetos_para_ratificar(self.condominio)
        self.assertEqual([item["projeto"].pk for item in itens], [projeto.pk])

    def test_chip_aparece_no_detalhe_do_projeto(self):
        projeto = criar_projeto(self.condominio, self.gestao, valor=Decimal("2000"))
        resposta = self.client.get(reverse("projetos:detalhe", args=[projeto.pk]))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Precisa de assembleia")


class ConvocacaoTests(TestCase):
    """O checklist da convocação e o quórum da primeira chamada."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.regras = criar_regras(cls.condominio)

    def test_edital_com_quatro_dias_fica_atrasado(self):
        reuniao = date(2026, 7, 10)
        passos = convencao.checklist_da_convocacao(
            self.regras, reuniao, {"edital": date(2026, 7, 6)}
        )
        edital = next(p for p in passos if p.chave == "edital")
        self.assertTrue(edital.atrasado)
        self.assertEqual(edital.data_minima, date(2026, 7, 5))

    def test_edital_no_prazo_nao_fica_atrasado(self):
        reuniao = date(2026, 7, 10)
        passos = convencao.checklist_da_convocacao(
            self.regras, reuniao, {"edital": date(2026, 7, 5)}
        )
        edital = next(p for p in passos if p.chave == "edital")
        self.assertFalse(edital.atrasado)

    def test_quorum_de_dois_tercos_com_quarenta_e_sete_unidades(self):
        self.assertEqual(convencao.minimo_para_quorum(self.regras, 47), 32)
        self.assertTrue(convencao.quorum_atingido(self.regras, 32, 47))
        self.assertFalse(convencao.quorum_atingido(self.regras, 31, 47))

    def test_segunda_convocacao_meia_hora_depois(self):
        reuniao = date(2026, 7, 10)
        momento = convencao.segunda_convocacao(reuniao, time(20, 0))
        self.assertEqual(momento, datetime(2026, 7, 10, 20, 30))


class AptosAVotarTests(TestCase):
    """Quem vota, quem não vota e o que a apresentação nunca mostra."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.regras = criar_regras(cls.condominio)
        preencher(cls.condominio, cls.gestao, 12, receita=5000, despesa=4000)

    def setUp(self):
        self.client.force_login(self.gestao)

    def test_unidade_em_atraso_nao_vota(self):
        unidade = criar_unidade(self.condominio, "Ap 302", Decimal("0.01"))
        UnidadeEmAtraso.objects.create(
            condominio=self.condominio, unidade=unidade, valor=Decimal("450.00")
        )
        aptos = convencao.unidades_aptas(self.condominio)
        linha = next(l for l in aptos if l.unidade.pk == unidade.pk)
        self.assertFalse(linha.vota)
        self.assertEqual(linha.motivo, "Em atraso")

    def test_valor_devido_nao_aparece_na_apresentacao(self):
        unidade = criar_unidade(self.condominio, "Ap 302", Decimal("0.01"))
        UnidadeEmAtraso.objects.create(
            condominio=self.condominio, unidade=unidade, valor=Decimal("450.00")
        )
        resposta = self.client.get(
            f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}"
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Não vota")
        self.assertNotContains(resposta, "450")


class ProcuracaoTests(TestCase):
    """As procurações que a convenção recusa."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.regras = criar_regras(cls.condominio)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _url(self):
        return reverse("governanca:registrar_procuracao")

    def _post(self, outorgante, procurador):
        return self.client.post(
            self._url(),
            {
                "condominio": self.condominio.pk,
                "outorgante": outorgante.pk,
                "procurador": procurador.pk,
            },
        )

    def test_quarta_procuracao_da_mesma_pessoa_e_recusada(self):
        procurador = Pessoa.objects.create(condominio=self.condominio, nome="Procurador")
        for numero in range(3):
            outorgante = Pessoa.objects.create(
                condominio=self.condominio, nome=f"Outorgante {numero}"
            )
            self._post(outorgante, procurador)
        self.assertEqual(
            ProcuracaoAssembleia.objects.filter(procurador=procurador).count(), 3
        )

        quarto = Pessoa.objects.create(condominio=self.condominio, nome="Quarto")
        self._post(quarto, procurador)
        self.assertEqual(
            ProcuracaoAssembleia.objects.filter(procurador=procurador).count(), 3
        )

    def test_procurador_que_responde_pela_gestao_e_recusado(self):
        conta = criar_pessoa("sindico@exemplo.test", "Síndico")
        criar_vinculo(conta, self.condominio, papel=Papel.SINDICA)
        procurador = Pessoa.objects.create(
            condominio=self.condominio, nome="Síndico", usuario=conta
        )
        outorgante = Pessoa.objects.create(
            condominio=self.condominio, nome="Outorgante"
        )
        self._post(outorgante, procurador)
        self.assertEqual(
            ProcuracaoAssembleia.objects.filter(procurador=procurador).count(), 0
        )


class EscalaDaOcorrenciaTests(TestCase):
    """A reincidência em doze meses e a cota sobre a qual a multa é calculada."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.condominio.arrecadacao_ordinaria_mensal = Decimal("1000.00")
        cls.condominio.save()
        cls.regras = criar_regras(cls.condominio)
        cls.unidade = criar_unidade(cls.condominio, "Ap 302", Decimal("0.01"))
        cls.item = ItemDoRegimento.BARULHO_FORA_DE_HORA

    def setUp(self):
        self.client.force_login(self.gestao)

    def _registrar(self, dia):
        OcorrenciaRegimento.objects.create(
            condominio=self.condominio,
            unidade=self.unidade,
            data=dia,
            item=self.item,
            gravidade=GravidadeDaOcorrencia.MEDIA,
        )

    def test_cota_da_unidade_sai_da_fracao_ideal(self):
        self.assertEqual(
            convencao.cota_da_unidade(self.condominio, self.unidade), Decimal("10.00")
        )

    def test_primeira_vez_e_advertencia(self):
        sugestao = convencao.sugerir_medida(
            self.condominio,
            self.unidade,
            self.item,
            GravidadeDaOcorrencia.MEDIA,
            data_ocorrencia=date(2026, 1, 10),
        )
        self.assertEqual(sugestao.medida, MedidaDaOcorrencia.ADVERTENCIA)
        self.assertEqual(sugestao.cotas, Decimal("0"))
        self.assertEqual(sugestao.valor, Decimal("0.00"))

    def test_segunda_vez_e_metade_da_multa(self):
        self._registrar(date(2026, 1, 10))
        sugestao = convencao.sugerir_medida(
            self.condominio,
            self.unidade,
            self.item,
            GravidadeDaOcorrencia.MEDIA,
            data_ocorrencia=date(2026, 2, 10),
        )
        self.assertEqual(sugestao.medida, MedidaDaOcorrencia.MULTA_PARCIAL)
        self.assertEqual(sugestao.valor, Decimal("5.00"))

    def test_terceira_vez_e_multa_integral(self):
        self._registrar(date(2026, 1, 10))
        self._registrar(date(2026, 2, 10))
        sugestao = convencao.sugerir_medida(
            self.condominio,
            self.unidade,
            self.item,
            GravidadeDaOcorrencia.MEDIA,
            data_ocorrencia=date(2026, 3, 10),
        )
        self.assertEqual(sugestao.medida, MedidaDaOcorrencia.MULTA_INTEGRAL)
        self.assertEqual(sugestao.cotas, Decimal("1"))
        self.assertEqual(sugestao.valor, Decimal("10.00"))


class OcorrenciaDoMoradorTests(TestCase):
    """O morador nunca vê a ocorrência de outra unidade."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.morador = criar_pessoa("morador@exemplo.test", Papel.MORADOR)
        criar_vinculo(cls.morador, cls.condominio, papel=Papel.MORADOR)
        unidade = criar_unidade(cls.condominio, "Ap 101", Decimal("0.01"))
        OcorrenciaRegimento.objects.create(
            condominio=cls.condominio,
            unidade=unidade,
            data=date(2026, 1, 10),
            item=ItemDoRegimento.BARULHO_FORA_DE_HORA,
            descricao="Festa fora de hora no 101",
            registrada_por=cls.morador,
        )

    def setUp(self):
        self.client.force_login(self.morador)

    def test_morador_nao_alcanca_a_tela_de_ocorrencias(self):
        resposta = self.client.get(
            f"{reverse('governanca:ocorrencias')}?condominio={self.condominio.pk}"
        )
        self.assertIn(resposta.status_code, (403, 404))
        self.assertNotIn(b"Festa fora de hora", resposta.content)


class PortariaOcorrenciaTests(TestCase):
    """A portaria sugere a ocorrência do regimento — e não registra sozinha."""

    @classmethod
    def setUpTestData(cls):
        from apps.portaria.views import _oferta_de_ocorrencia_regimento

        cls.oferta = _oferta_de_ocorrencia_regimento
        cls.condominio = criar_condominio("Alpha")
        cls.regras = criar_regras(cls.condominio)

    def test_mudanca_fora_do_horario_oferece_a_ocorrencia(self):
        sugestao = self.oferta(
            "Mudança no 302, subindo caixas",
            self.condominio,
            agora=datetime(2026, 1, 10, 20, 0),
        )
        self.assertIsNotNone(sugestao)
        self.assertEqual(sugestao["item"], ItemDoRegimento.MUDANCA_FORA_DE_HORARIO.value)
        self.assertEqual(OcorrenciaRegimento.objects.count(), 0)

    def test_barulho_de_madrugada_oferece_a_ocorrencia(self):
        sugestao = self.oferta(
            "Barulho de festa no 501",
            self.condominio,
            agora=datetime(2026, 1, 10, 23, 0),
        )
        self.assertIsNotNone(sugestao)
        self.assertEqual(sugestao["item"], ItemDoRegimento.BARULHO_FORA_DE_HORA.value)
        self.assertEqual(OcorrenciaRegimento.objects.count(), 0)

    def test_mudanca_dentro_do_horario_nao_oferece(self):
        sugestao = self.oferta(
            "Mudança no 302",
            self.condominio,
            agora=datetime(2026, 1, 10, 10, 0),
        )
        self.assertIsNone(sugestao)
