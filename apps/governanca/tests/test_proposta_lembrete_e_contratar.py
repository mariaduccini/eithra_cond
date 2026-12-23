"""O lembrete da alçada, o contratar e várias propostas de uma vez.

A convenção não proíbe: lembra. O gasto acima do limite do conselho ganha uma
frase na tela e o botão de contratar continua ali — contratar vira serviço
ligado à demanda, registrando quem decidiu. Registrar a aprovação é opcional e
fica no histórico. E anexar lê vários arquivos de uma vez, um por conta própria.

Os dados são sintéticos: Condomínio Aurora, textos escritos à mão, sem PDF real.
Nenhum teste chama serviço pago nem sai para a rede.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_fornecedor,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.comunidade.models import Pessoa
from apps.condominios.constants import Papel
from apps.demandas.constants import StatusDemanda, TipoEventoDemanda
from apps.demandas.models import EvidenciaDemanda, HistoricoDemanda
from apps.demandas.services import criar_demanda
from apps.demandas.tests.apoio import StorageDeMentira, pdf, png
from apps.governanca import convencao, propostas_tela, services
from apps.governanca.constants import SituacaoProposta
from apps.governanca.models import RegrasDaConvencao
from apps.manutencoes.models import Manutencao

# Um CNPJ de teste com os dois verificadores corretos.
CNPJ_VALIDO = "11.222.333/0001-81"


def _regras(condominio, percentual=Decimal("20")):
    """As regras da convenção de teste, com o limite padrão do conselho."""
    return RegrasDaConvencao.objects.create(
        condominio=condominio, limite_conselho_percentual=percentual
    )


def _condominio_com(base):
    """Um condomínio com a arrecadação e a convenção já cadastradas."""
    condominio = criar_condominio(f"Alpha {base}")
    condominio.arrecadacao_ordinaria_mensal = base
    condominio.save()
    _regras(condominio)
    return condominio


class LembreteDeAlcadaTests(TestCase):
    """O lembrete diz quem a convenção pede que aprove — e não bloqueia nada."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = _condominio_com(Decimal("50000.00"))

    def test_dentro_da_alcada_da_sindica(self):
        lembrete = convencao.lembrete_de_alcada(
            self.condominio, Decimal("5000.00"), necessario=True
        )
        self.assertEqual(lembrete.nivel, "sindica")
        self.assertEqual(lembrete.tom, "secondary")
        self.assertIn("Dentro da sua alçada", lembrete.texto)

    def test_melhoria_abaixo_do_limite_pede_conselho(self):
        lembrete = convencao.lembrete_de_alcada(
            self.condominio, Decimal("5000.00"), necessario=False
        )
        self.assertEqual(lembrete.nivel, "conselho")
        self.assertEqual(lembrete.tom, "warning")
        self.assertIn("R$ 10.000,00", lembrete.texto)

    def test_acima_do_limite_pede_assembleia(self):
        lembrete = convencao.lembrete_de_alcada(
            self.condominio, Decimal("15000.00"), necessario=False
        )
        self.assertEqual(lembrete.nivel, "assembleia")
        self.assertEqual(lembrete.tom, "warning")
        self.assertIn("R$ 10.000,00", lembrete.texto)

    def test_o_limite_acompanha_a_arrecadacao(self):
        outro = _condominio_com(Decimal("100000.00"))
        lembrete = convencao.lembrete_de_alcada(
            outro, Decimal("15000.00"), necessario=False
        )
        self.assertIn("R$ 20.000,00", lembrete.texto)

    def test_despesa_necessaria_le_o_texto_da_demanda(self):
        demanda = SimpleNamespace(
            titulo="Troca da bomba do recalque",
            descricao="A bomba parou.",
            tipo_problema="",
        )
        self.assertTrue(convencao.despesa_necessaria(demanda))


class BaseDaProposta(TestCase):
    """Uma demanda de teste com convenção e um storage em memória."""

    def setUp(self):
        self.condominio = criar_condominio("Aurora")
        self.condominio.arrecadacao_ordinaria_mensal = Decimal("50000.00")
        self.condominio.save()
        _regras(self.condominio)
        self.gestao = entrar_como(
            self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test"
        )
        self.fornecedor = criar_fornecedor(
            self.condominio,
            nome_razao_social="LN Engenharia Ltda.",
            documento="11222333000181",
        )
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Inspeção de fachadas",
        )

        self.provider = StorageDeMentira()
        patcher = patch(
            "apps.demandas.evidencias.obter_provider", return_value=self.provider
        )
        self.patch_do_storage = patcher.start()
        self.addCleanup(patcher.stop)

    def _proposta(self, *, valor="5.000,00", demanda=None):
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

    def _ultimo_evento(self, tipo):
        return (
            HistoricoDemanda.objects.filter(demanda=self.demanda, tipo_evento=tipo)
            .order_by("-data_hora")
            .first()
        )


class ContratarPropostaTests(BaseDaProposta):
    """Contratar a proposta vira um serviço ligado à demanda, sem bloquear."""

    def test_contratar_cria_servico_com_valor_e_fornecedor(self):
        proposta = self._proposta(valor="5.000,00")

        servico = services.contratar_proposta(
            proposta=proposta, usuario=self.gestao, necessario=False
        )

        self.assertIsInstance(servico, Manutencao)
        self.assertEqual(servico.demanda_origem_id, self.demanda.pk)
        self.assertEqual(servico.fornecedor_id, self.fornecedor.pk)
        self.assertEqual(servico.custo_previsto, Decimal("5000.00"))

        proposta.refresh_from_db()
        self.assertEqual(proposta.situacao, SituacaoProposta.ESCOLHIDA)

        self.demanda.refresh_from_db()
        self.assertEqual(self.demanda.status, StatusDemanda.EM_ANDAMENTO)

        evento = self._ultimo_evento(TipoEventoDemanda.EDICAO)
        self.assertIn("Contratado", evento.descricao)
        self.assertIn("alçada: conselho", evento.descricao)

    def test_contratar_acima_da_assembleia_apenas_lembra(self):
        proposta = self._proposta(valor="15.000,00")

        servico = services.contratar_proposta(
            proposta=proposta, usuario=self.gestao, necessario=False
        )

        self.assertIsNotNone(servico)
        evento = self._ultimo_evento(TipoEventoDemanda.EDICAO)
        self.assertIn("alçada: assembleia", evento.descricao)

    def test_contratar_pela_view_cria_o_servico(self):
        proposta = self._proposta(valor="5.000,00")

        resposta = self.client.post(
            reverse(
                "governanca:contratar_proposta_demanda",
                args=[self.demanda.pk, proposta.pk],
            ),
            {"necessario": "0"},
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(
            Manutencao.objects.filter(demanda_origem=self.demanda).exists()
        )

    def test_texto_ao_conselho_nao_traz_o_solicitante(self):
        morador = Pessoa.objects.create(
            condominio=self.condominio, nome="Maria Moradora"
        )
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Troca da bomba",
            solicitante=morador,
        )
        proposta = self._proposta(valor="5.000,00", demanda=demanda)

        texto = services.texto_pedido_ao_conselho(demanda, [proposta])

        self.assertIn("Troca da bomba", texto)
        self.assertIn("LN Engenharia Ltda", texto)
        self.assertNotIn("Maria Moradora", texto)


class AprovacaoDaDemandaTests(BaseDaProposta):
    """Registrar a aprovação é opcional: grava o evento e, se houver, o print."""

    def test_registrar_aprovacao_grava_observacao(self):
        resposta = self.client.post(
            reverse("governanca:registrar_aprovacao_demanda", args=[self.demanda.pk]),
            {"quem": "conselho", "data": "2026-01-10", "conselheiros": "Ana, Beto"},
        )

        self.assertEqual(resposta.status_code, 302)
        evento = self._ultimo_evento(TipoEventoDemanda.OBSERVACAO)
        self.assertIn("Aprovado pelo conselho", evento.descricao)
        self.assertIn("10/01/2026", evento.descricao)
        self.assertIn("Ana, Beto", evento.descricao)

    def test_registrar_aprovacao_com_comprovante_anexa_evidencia(self):
        resposta = self.client.post(
            reverse("governanca:registrar_aprovacao_demanda", args=[self.demanda.pk]),
            {"quem": "assembleia", "data": "2026-02-01", "comprovante": png()},
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(EvidenciaDemanda.objects.filter(demanda=self.demanda).exists())

    def test_supervisora_nao_registra(self):
        supervisora = criar_pessoa("sup@exemplo.test", "Supervisão")
        criar_vinculo(supervisora, self.condominio, papel=Papel.SUPERVISORA)
        self.client.force_login(supervisora)

        resposta = self.client.post(
            reverse("governanca:registrar_aprovacao_demanda", args=[self.demanda.pk]),
            {"quem": "conselho"},
        )

        self.assertEqual(resposta.status_code, 403)

    def test_morador_nao_enxerga(self):
        morador = criar_pessoa("morador2@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        resposta = self.client.post(
            reverse("governanca:registrar_aprovacao_demanda", args=[self.demanda.pk]),
            {"quem": "conselho"},
        )

        self.assertEqual(resposta.status_code, 404)


class BlocoDaDemandaTests(BaseDaProposta):
    """O bloco da tela: uma proposta oferece contratar; duas marcam a mais barata."""

    def _bloco(self):
        request = RequestFactory().get("/")
        request.user = self.gestao
        return propostas_tela.bloco_da_demanda(request, self.demanda)

    def _html(self, bloco):
        return render_to_string(
            "pages/governanca/_propostas_bloco.html", {"bloco": bloco}
        )

    def test_uma_proposta_lembra_e_oferece_contratar(self):
        self._proposta(valor="5.000,00")

        bloco = self._bloco()

        self.assertTrue(bloco["uma_so"])
        self.assertTrue(bloco["pode_contratar"])
        self.assertFalse(bloco["ja_contratado"])
        self.assertIsNotNone(bloco["lembrete"])
        self.assertEqual(bloco["lembrete"].nivel, "conselho")

        html = self._html(bloco)
        self.assertIn("Contratar", html)
        self.assertIn("Registrar aprovação", html)
        # Com uma proposta só, não há o que escolher.
        self.assertNotIn("Escolher esta", html)

    def test_um_orcamento_acima_do_limite_avisa(self):
        self._proposta(valor="15.000,00")

        bloco = self._bloco()

        self.assertEqual(bloco["lembrete"].nivel, "assembleia")
        self.assertTrue(bloco["so_um_orcamento"])
        self.assertIn("Só 1 orçamento", self._html(bloco))

    def test_duas_propostas_marcam_a_mais_barata(self):
        self._proposta(valor="9.000,00")
        self._proposta(valor="4.000,00")

        bloco = self._bloco()

        self.assertEqual(bloco["quantidade"], 2)
        self.assertFalse(bloco["uma_so"])
        menores = [item for item in bloco["itens"] if item["menor_preco"]]
        self.assertEqual(len(menores), 1)
        self.assertIn("4.000,00", menores[0]["total"])

        html = self._html(bloco)
        self.assertIn("Menor preço", html)
        self.assertEqual(html.count('aria-label="Escolher esta proposta"'), 2)


class AnexarVariasPropostasTests(BaseDaProposta):
    """Anexar lê vários arquivos de uma vez, um por conta própria."""

    def test_anexar_le_todos_os_arquivos(self):
        with patch.object(services, "importar_proposta_do_arquivo") as importar:
            resposta = self.client.post(
                reverse(
                    "governanca:anexar_proposta_demanda", args=[self.demanda.pk]
                ),
                {"arquivo": [pdf(nome="a.pdf"), pdf(nome="b.pdf")]},
            )

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(importar.call_count, 2)
