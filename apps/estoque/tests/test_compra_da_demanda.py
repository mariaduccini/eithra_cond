"""A compra que nasce de uma demanda ou de uma manutenção.

Registrar a compra a partir do menu da demanda grava o vínculo (``demanda_origem``)
e deixa, no histórico da demanda, a lembrança de que ela foi registrada. Registrar
a compra a partir de uma manutenção grava ``manutencao_origem`` e, ao confirmar,
soma o total ao custo real do serviço e destrava a peça que se esperava. Estes
testes prendem esses contratos, os formulários que abrem preenchidos, o caminho de
volta no detalhe da compra e as permissões, iguais às de compra. Nenhum dado real
entra aqui.
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.constants import TipoEventoDemanda
from apps.demandas.models import HistoricoDemanda
from apps.demandas.services import criar_demanda
from apps.estoque.constants import DestinoDoItem
from apps.estoque.models import Compra
from apps.estoque.services import adicionar_item_compra, confirmar_compra, criar_compra
from apps.estoque.tests.apoio import (
    criar_condominio,
    criar_fornecedor,
    criar_manutencao_do_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.manutencoes.constants import StatusManutencao


class BaseDeCompraDaDemanda(TestCase):
    """Uma gestão ligada ao condomínio e uma demanda para citar."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _demanda(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Comprar lâmpadas para o corredor",
        }
        base.update(campos)
        return criar_demanda(**base)


class RegistrarCompraDaDemandaTests(BaseDeCompraDaDemanda):
    """A compra registrada a partir da demanda preserva de onde veio."""

    def test_registrar_compra_grava_o_vinculo_e_o_historico(self):
        demanda = self._demanda()
        fornecedor = criar_fornecedor(self.condominio, "Elétrica Central")

        resposta = self.client.post(
            reverse("compras:criar"),
            {
                "condominio": str(self.condominio.pk),
                "data_compra": date.today().isoformat(),
                "fornecedor": str(fornecedor.pk),
                "demanda_origem": str(demanda.pk),
                "observacao": demanda.titulo,
            },
        )

        self.assertEqual(resposta.status_code, 302)
        compra = Compra.objects.get()
        self.assertEqual(compra.demanda_origem_id, demanda.pk)

        evento = HistoricoDemanda.objects.get(
            demanda=demanda, tipo_evento=TipoEventoDemanda.COMPRA
        )
        self.assertIn("Compra registrada", evento.descricao)
        self.assertIn("Elétrica Central", evento.descricao)

    def test_o_formulario_abre_preenchido_pela_demanda(self):
        demanda = self._demanda()

        resposta = self.client.get(
            reverse("compras:listagem"),
            {"abrir": "manual", "demanda": str(demanda.pk)},
        )

        self.assertEqual(resposta.status_code, 200)
        formulario = resposta.context["formulario_compra"]
        self.assertEqual(formulario.initial["observacao"], demanda.titulo)
        self.assertEqual(
            str(formulario.initial["demanda_origem"]), str(demanda.pk)
        )

    def test_o_detalhe_da_compra_mostra_a_demanda_de_origem(self):
        demanda = self._demanda()
        compra = Compra.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            data_compra=date.today(),
            demanda_origem=demanda,
        )

        resposta = self.client.get(reverse("compras:detalhe", args=[compra.pk]))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Veio da demanda")
        self.assertContains(resposta, demanda.titulo)


class RegistrarCompraDaManutencaoTests(BaseDeCompraDaDemanda):
    """A compra registrada a partir da manutenção preserva de onde veio."""

    def _manutencao(self, **campos):
        titulo = campos.pop("titulo", "Trocar a bomba do reservatório")
        manutencao = criar_manutencao_do_condominio(
            self.condominio, self.gestao, titulo=titulo
        )
        for chave, valor in campos.items():
            setattr(manutencao, chave, valor)
        if campos:
            manutencao.save(update_fields=list(campos))
        return manutencao

    def test_registrar_compra_grava_o_vinculo(self):
        manutencao = self._manutencao()
        fornecedor = criar_fornecedor(self.condominio, "Hidráulica Central")

        resposta = self.client.post(
            reverse("compras:criar"),
            {
                "condominio": str(self.condominio.pk),
                "data_compra": date.today().isoformat(),
                "fornecedor": str(fornecedor.pk),
                "manutencao_origem": str(manutencao.pk),
                "observacao": manutencao.titulo,
            },
        )

        self.assertEqual(resposta.status_code, 302)
        compra = Compra.objects.get()
        self.assertEqual(compra.manutencao_origem_id, manutencao.pk)

    def test_o_formulario_abre_preenchido_pela_manutencao(self):
        manutencao = self._manutencao()

        resposta = self.client.get(
            reverse("compras:listagem"),
            {"abrir": "manual", "manutencao": str(manutencao.pk)},
        )

        self.assertEqual(resposta.status_code, 200)
        formulario = resposta.context["formulario_compra"]
        self.assertEqual(formulario.initial["observacao"], manutencao.titulo)
        self.assertEqual(
            str(formulario.initial["manutencao_origem"]), str(manutencao.pk)
        )

    def test_o_detalhe_da_compra_mostra_a_manutencao_de_origem(self):
        manutencao = self._manutencao()
        compra = Compra.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            data_compra=date.today(),
            manutencao_origem=manutencao,
        )

        resposta = self.client.get(reverse("compras:detalhe", args=[compra.pk]))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Manutenção de origem")
        self.assertContains(resposta, manutencao.titulo)


class CompraConfirmadaDaManutencaoTests(BaseDeCompraDaDemanda):
    """Confirmar a compra do serviço soma o custo e destrava a peça esperada."""

    def _manutencao(self, status=StatusManutencao.ABERTA):
        manutencao = criar_manutencao_do_condominio(
            self.condominio, self.gestao, titulo="Trocar a bomba do reservatório"
        )
        if status != manutencao.status:
            manutencao.status = status
            manutencao.save(update_fields=["status"])
        return manutencao

    def _compra_confirmada(self, manutencao, valor="100.00"):
        compra = criar_compra(
            condominio=self.condominio,
            criado_por=self.gestao,
            data_compra=date.today(),
            manutencao_origem=manutencao,
        )
        adicionar_item_compra(
            compra=compra,
            descricao="Material do serviço",
            quantidade=Decimal("1"),
            valor_unitario=Decimal(valor),
            destino=DestinoDoItem.USO_IMEDIATO,
        )
        confirmar_compra(compra=compra, usuario=self.gestao)
        return compra

    def test_confirmar_soma_o_total_ao_custo_real(self):
        manutencao = self._manutencao()

        self._compra_confirmada(manutencao, valor="250.00")

        manutencao.refresh_from_db()
        self.assertEqual(manutencao.custo_real, Decimal("250.00"))

    def test_a_peca_chegou_desfaz_a_espera(self):
        manutencao = self._manutencao(status=StatusManutencao.AGUARDANDO)
        self._compra_confirmada(manutencao)

        resposta = self.client.get(
            reverse("manutencoes:detalhe", args=[manutencao.pk])
        )
        self.assertContains(resposta, "A peça chegou")

        troca = self.client.post(
            reverse("manutencoes:mudar_status", args=[manutencao.pk]),
            {"acao": StatusManutencao.EM_ANDAMENTO},
        )
        self.assertEqual(troca.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.EM_ANDAMENTO)

    def test_a_acao_de_comprar_segue_a_permissao_da_compra(self):
        manutencao = self._manutencao(status=StatusManutencao.AGUARDANDO)

        resposta = self.client.get(
            reverse("manutencoes:detalhe", args=[manutencao.pk])
        )
        self.assertContains(resposta, "Comprar material")
        self.assertContains(resposta, f"manutencao={manutencao.pk}")

        # Quem opera o estoque mas não registra compra não vê a ação.
        operacional = criar_pessoa("operacional@exemplo.test", "Operacional")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        manutencao.responsavel = operacional
        manutencao.save(update_fields=["responsavel"])
        self.client.force_login(operacional)

        sem_acao = self.client.get(
            reverse("manutencoes:detalhe", args=[manutencao.pk])
        )
        self.assertEqual(sem_acao.status_code, 200)
        self.assertNotContains(sem_acao, "Comprar material")
