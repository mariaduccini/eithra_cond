"""O serviço dentro da demanda: a lista limpa e um concluir só.

Estes testes prendem o fluxo novo. A manutenção saiu do menu — o serviço mora
dentro da demanda que o pediu —, e a lista de demandas mostra só o que é
demanda, com as três portas ao lado: a obra, o escritório e o serviço avulso.
Concluir a demanda conclui o serviço corretivo que ela abriu; a única coisa que
trava é a conferência devida e ainda não aprovada. Nenhum teste fala com a rede.
"""
from types import SimpleNamespace

from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.cadastros.models import Fornecedor
from apps.condominios.constants import Papel
from apps.core.context_processors import navigation
from apps.demandas.constants import AreaDemanda, StatusDemanda
from apps.demandas.services import criar_demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.governanca.models import Projeto, ProjetoDemanda
from apps.manutencoes.constants import StatusConferencia, StatusManutencao
from apps.manutencoes.services import criar_manutencao


class BaseDoServico(TestCase):
    """Uma síndica à frente de um condomínio, com a tela de demandas à mão."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _demanda(self, titulo="Demanda de teste", **campos):
        return criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo=titulo,
            **campos,
        )

    def _servico(self, demanda=None, titulo="Trocar o rolamento", **campos):
        return criar_manutencao(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo=titulo,
            demanda_origem=demanda,
            **campos,
        )

    def _abrir_lista(self, **parametros):
        resposta = self.client.get(reverse("demandas:listagem"), parametros)
        self.assertEqual(resposta.status_code, 200)
        return resposta


class MenuTests(BaseDoServico):
    """A manutenção saiu do menu; a obra entrou no lugar do nome antigo."""

    def test_nao_ha_item_manutencoes_e_ha_obras(self):
        pedido = RequestFactory().get("/")
        pedido.user = self.gestao
        pedido.resolver_match = SimpleNamespace(view_name="core:home")

        labels = [item["label"] for item in navigation(pedido)["navigation"]]

        self.assertNotIn("Manutenções", labels)
        self.assertIn("Obras", labels)


class ServicoNoDetalheTests(BaseDoServico):
    """A demanda mostra, no próprio corpo, o serviço que ela abriu."""

    def test_demanda_com_servico_mostra_a_secao(self):
        fornecedor = Fornecedor.objects.create(
            condominio=self.condominio, nome_razao_social="Elevadores Alfa"
        )
        demanda = self._demanda()
        self._servico(
            demanda=demanda, titulo="Trocar o rolamento", fornecedor=fornecedor
        )

        resposta = self.client.get(reverse("demandas:detalhe", args=[demanda.pk]))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Serviço")
        self.assertContains(resposta, "Elevadores Alfa")
        self.assertContains(resposta, "abrir o serviço")

    def test_demanda_sem_servico_nao_mostra_a_secao(self):
        demanda = self._demanda()

        resposta = self.client.get(reverse("demandas:detalhe", args=[demanda.pk]))

        self.assertEqual(resposta.status_code, 200)
        self.assertNotContains(resposta, "abrir o serviço")


class UmConcluirSoTests(BaseDoServico):
    """Concluir a demanda conclui o serviço corretivo que ela abriu."""

    def _concluir(self, demanda, **dados):
        return self.client.post(reverse("demandas:concluir", args=[demanda.pk]), dados)

    def test_concluir_a_demanda_conclui_o_servico_aberto(self):
        demanda = self._demanda()
        servico = self._servico(demanda=demanda)

        resposta = self._concluir(demanda, texto="Rolamento trocado e testado.")

        self.assertEqual(resposta.status_code, 302)
        demanda.refresh_from_db()
        servico.refresh_from_db()
        self.assertEqual(demanda.status, StatusDemanda.CONCLUIDA)
        self.assertEqual(servico.status, StatusManutencao.CONCLUIDA)

    def test_conferencia_devida_trava_a_conclusao(self):
        demanda = self._demanda()
        servico = self._servico(demanda=demanda)
        servico.exige_conferencia = True
        servico.status_conferencia = StatusConferencia.PENDENTE
        servico.save(update_fields=["exige_conferencia", "status_conferencia"])

        resposta = self._concluir(demanda, texto="Rolamento trocado.")

        self.assertEqual(resposta.status_code, 400)
        demanda.refresh_from_db()
        servico.refresh_from_db()
        self.assertEqual(demanda.status, StatusDemanda.ABERTA)
        self.assertEqual(servico.status, StatusManutencao.ABERTA)
        self.assertContains(
            resposta,
            "Falta aprovar a conferência do serviço antes de concluir.",
            status_code=400,
        )


class ListaSoComDemandaTests(BaseDoServico):
    """A lista mostra demanda; a obra, o escritório e o avulso ficam nas portas."""

    def test_demanda_de_obra_sai_da_lista_padrao_e_entra_em_obras(self):
        projeto = Projeto.objects.create(
            condominio=self.condominio,
            nome="Regularização do AVCB",
            criado_por=self.gestao,
        )
        ligada = self._demanda("Reunir pranchas do AVCB")
        ProjetoDemanda.objects.create(projeto=projeto, demanda=ligada)
        self._demanda("Trocar lâmpada do corredor")

        padrao = self._abrir_lista()
        self.assertNotContains(padrao, "Reunir pranchas do AVCB")
        self.assertContains(padrao, "Trocar lâmpada do corredor")

        obras = self._abrir_lista(grupo="obras")
        self.assertContains(obras, "Reunir pranchas do AVCB")
        self.assertNotContains(obras, "Trocar lâmpada do corredor")

    def test_administrativa_aparece_so_em_gestao(self):
        self._demanda("Cobrança do bloco B", area=AreaDemanda.ADMINISTRATIVA)
        self._demanda("Trocar lâmpada do corredor")

        padrao = self._abrir_lista()
        self.assertNotContains(padrao, "Cobrança do bloco B")

        gestao = self._abrir_lista(grupo="gestao")
        self.assertContains(gestao, "Cobrança do bloco B")
        self.assertNotContains(gestao, "Trocar lâmpada do corredor")

    def test_contagem_avulsos_conta_corretiva_sem_demanda(self):
        self._servico(demanda=None, titulo="Reparo avulso")

        resposta = self._abrir_lista()

        self.assertEqual(resposta.context["contagem_avulsos"], 1)


class RotaDaManutencaoTests(BaseDoServico):
    """A lista de manutenções continua alcançável pelo endereço."""

    def test_o_detalhe_da_manutencao_abre_para_a_sindica(self):
        servico = self._servico()

        resposta = self.client.get(reverse("manutencoes:detalhe", args=[servico.pk]))

        self.assertEqual(resposta.status_code, 200)
