"""Garantia, contrato e reincidência ao abrir ou concluir um serviço.

O que se prende aqui é o comportamento combinado do item: a cobertura vigente
aparece no topo do detalhe, a vencida não; o contrato que cobre o equipamento
conta como cobertura; a pergunta da garantia aparece no concluir; e o mesmo
problema voltando ao mesmo equipamento vira aviso na tela e achado no Inspetor.

Nada de IA e nada de dado real: tudo casa por equipamento, local e classificação
de problema que já existem no cadastro. As datas são de teste.
"""
from datetime import date, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.demandas.constants import TipoProblema
from apps.demandas.models import Demanda
from apps.governanca.models import ContratoEquipamento, GarantiaEquipamento
from apps.governanca.tests.apoio import criar_contrato, criar_garantia, criar_manutencao
from apps.inspecao import regras
from apps.manutencoes.garantia_reincidencia import (
    OCORRENCIAS_PARA_ACHADO,
    reincidencia_da_manutencao,
)
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_demanda,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)


class BaseTests(TestCase):
    """Um condomínio com uma bomba e uma gestão que responde por ele."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.local = criar_local(self.condominio, nome="Casa de máquinas")
        self.equipamento = criar_equipamento(
            self.condominio, nome="Bomba de recalque", local=self.local
        )

    def manutencao(self, **campos):
        return criar_manutencao(
            self.condominio, self.gestao, equipamento=self.equipamento, **campos
        )

    def detalhe(self, manutencao):
        self.client.force_login(self.gestao)
        return self.client.get(reverse("manutencoes:detalhe", args=[manutencao.pk]))

    def por_regra(self, regra):
        return [
            achado
            for achado in regras.conferir(self.condominio)
            if achado["regra"] == regra
        ]


class CoberturaTests(BaseTests):
    """I1: a garantia e o contrato vigentes que cobrem o serviço."""

    def test_garantia_vigente_mostra_o_aviso(self):
        garantia = criar_garantia(self.condominio, self.gestao)
        GarantiaEquipamento.objects.create(
            garantia=garantia, equipamento=self.equipamento
        )

        resposta = self.detalhe(self.manutencao())

        self.assertIsNotNone(resposta.context["cobertura"]["garantia"])
        self.assertContains(resposta, "Em garantia")
        self.assertContains(resposta, "acione antes de pagar")

    def test_garantia_vencida_nao_mostra_o_aviso(self):
        garantia = criar_garantia(
            self.condominio,
            self.gestao,
            data_inicio=date(2019, 1, 1),
            data_fim=date(2019, 12, 31),
        )
        GarantiaEquipamento.objects.create(
            garantia=garantia, equipamento=self.equipamento
        )

        resposta = self.detalhe(self.manutencao())

        self.assertIsNone(resposta.context["cobertura"]["garantia"])
        self.assertNotContains(resposta, "acione antes de pagar")

    def test_contrato_do_tipo_cobre_o_servico(self):
        contrato = criar_contrato(
            self.condominio, self.gestao, objeto="Manutenção de bombas"
        )
        ContratoEquipamento.objects.create(
            contrato=contrato, equipamento=self.equipamento
        )

        resposta = self.detalhe(self.manutencao())

        self.assertIsNotNone(resposta.context["cobertura"]["contrato"])
        self.assertContains(resposta, "Coberto pelo contrato de manutenção")

    def test_concluir_com_custo_pergunta_da_garantia(self):
        garantia = criar_garantia(self.condominio, self.gestao)
        GarantiaEquipamento.objects.create(
            garantia=garantia, equipamento=self.equipamento
        )

        resposta = self.detalhe(self.manutencao())

        self.assertContains(resposta, "Foi coberto pela garantia?")

    def test_sem_garantia_nao_pergunta_da_garantia(self):
        resposta = self.detalhe(self.manutencao())

        self.assertNotContains(resposta, "Foi coberto pela garantia?")


class ReincidenciaTests(BaseTests):
    """I2: o mesmo problema voltando ao mesmo equipamento."""

    def test_tres_servicos_em_seis_meses_mostram_reincidencia_e_geram_achado(self):
        for _ in range(OCORRENCIAS_PARA_ACHADO):
            criar_demanda(
                self.condominio,
                self.gestao,
                equipamento=self.equipamento,
                tipo_problema=TipoProblema.VAZAMENTO,
            )

        manutencao = self.manutencao()
        repeticao = reincidencia_da_manutencao(manutencao)

        self.assertEqual(len(repeticao), 1)
        self.assertEqual(repeticao[0]["tema"], "Vazamento")
        self.assertEqual(repeticao[0]["quantidade"], OCORRENCIAS_PARA_ACHADO)

        resposta = self.detalhe(manutencao)
        self.assertContains(resposta, "vez em 6 meses")

        achados = self.por_regra("reincidencia_do_equipamento")
        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["titulo"], "Reincidência: Bomba de recalque")

    def test_dois_servicos_em_oito_meses_nao_contam(self):
        for _ in range(2):
            antiga = criar_demanda(
                self.condominio,
                self.gestao,
                equipamento=self.equipamento,
                tipo_problema=TipoProblema.VAZAMENTO,
            )
            Demanda.objects.filter(pk=antiga.pk).update(
                criado_em=timezone.now() - timedelta(days=240)
            )

        manutencao = self.manutencao()

        self.assertEqual(reincidencia_da_manutencao(manutencao), [])
        self.assertEqual(self.por_regra("reincidencia_do_equipamento"), [])
