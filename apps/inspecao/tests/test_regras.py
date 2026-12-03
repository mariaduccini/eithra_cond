"""As regras do Inspetor: cada uma dispara e não dispara no caso certo.

Nada aqui chama IA nem grava achado — a conferência é pura e recebe o dia de
referência. O que se trava é a decisão de cada regra: o que é vencido, sem
documento, sem preventiva ou parado, com a gravidade que a regra define.
"""
from datetime import datetime, time, timedelta

from django.test import TestCase
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.demandas.constants import AreaDemanda, RiscoDemanda, TipoProblema
from apps.demandas.models import Demanda
from apps.inspecao import regras
from apps.inspecao.models import Ficha, Gravidade
from apps.inspecao.tests.apoio import (
    HOJE,
    BackupJaVerificadoMixin,
    criar_condominio,
    criar_contrato,
    criar_demanda,
    criar_documento,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_plano,
    criar_tipo_documento,
    criar_vinculo,
)


class BaseDasRegrasTests(BackupJaVerificadoMixin, TestCase):
    """Um condomínio e a gestão que responde por ele."""

    def setUp(self):
        self.registrar_backup_verificado()
        self.condominio = criar_condominio()
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)

    def conferir(self):
        return regras.conferir(self.condominio, hoje=HOJE)

    def por_regra(self, achados, regra):
        return [achado for achado in achados if achado["regra"] == regra]


class DocumentosTests(BaseDasRegrasTests):
    """a) Documentos obrigatórios: sem documento, vencido e vencendo."""

    def test_sem_documento_urgente(self):
        criar_tipo_documento(self.condominio, "AVCB")

        achados = self.por_regra(self.conferir(), "sem_documento")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["titulo"], "AVCB")
        self.assertEqual(achados[0]["motivo"], "Sem documento")
        self.assertEqual(achados[0]["gravidade"], Gravidade.URGENTE)

    def test_sem_documento_de_menor_peso_e_atencao(self):
        criar_tipo_documento(self.condominio, "Laudo de fachada")

        achados = self.por_regra(self.conferir(), "sem_documento")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.ATENCAO)

    def test_tipo_ausente_nao_vira_achado(self):
        # Nenhum tipo cadastrado: a regra não inventa cobrança.
        self.assertEqual(self.por_regra(self.conferir(), "sem_documento"), [])

    def test_documento_vencido_e_urgente(self):
        tipo = criar_tipo_documento(self.condominio, "AVCB")
        criar_documento(
            self.condominio, self.gestao, tipo, validade=HOJE - timedelta(days=10)
        )

        achados = self.por_regra(self.conferir(), "documento_vencido")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.URGENTE)
        self.assertIn("Vencido em", achados[0]["motivo"])

    def test_documento_vencendo_em_ate_30_dias_e_atencao(self):
        tipo = criar_tipo_documento(self.condominio, "AVCB")
        criar_documento(
            self.condominio, self.gestao, tipo, validade=HOJE + timedelta(days=10)
        )

        achados = self.por_regra(self.conferir(), "documento_vencendo")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.ATENCAO)

    def test_documento_em_ordem_nao_dispara(self):
        tipo = criar_tipo_documento(self.condominio, "AVCB")
        criar_documento(
            self.condominio, self.gestao, tipo, validade=HOJE + timedelta(days=200)
        )

        self.assertEqual(self.conferir(), [])

    def test_tipo_que_nao_vence_nao_dispara(self):
        tipo = criar_tipo_documento(
            self.condominio, "Habite-se", exige_validade=False
        )
        criar_documento(self.condominio, self.gestao, tipo)

        self.assertEqual(self.conferir(), [])


class EquipamentosTests(BaseDasRegrasTests):
    """b) Equipamentos que exigem preventiva, agrupados por tipo."""

    def test_equipamento_de_incendio_sem_preventiva_e_urgente(self):
        criar_equipamento(self.condominio, nome="Extintor do hall")

        achados = self.por_regra(self.conferir(), "sem_preventiva")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.URGENTE)
        self.assertEqual(achados[0]["ficha"], Ficha.INCENDIO)

    def test_equipamento_comum_sem_preventiva_e_atencao(self):
        criar_equipamento(self.condominio, nome="Elevador social")

        achados = self.por_regra(self.conferir(), "sem_preventiva")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.ATENCAO)

    def test_equipamento_com_preventiva_em_dia_nao_dispara(self):
        equipamento = criar_equipamento(self.condominio, nome="Extintor do hall")
        criar_plano(
            self.condominio,
            self.gestao,
            proxima=HOJE + timedelta(days=30),
            equipamento=equipamento,
        )

        self.assertEqual(self.conferir(), [])

    def test_preventiva_vencida_dispara(self):
        equipamento = criar_equipamento(self.condominio, nome="Extintor do hall")
        criar_plano(
            self.condominio,
            self.gestao,
            proxima=HOJE - timedelta(days=5),
            equipamento=equipamento,
        )

        achados = self.por_regra(self.conferir(), "preventiva_vencida")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.URGENTE)
        self.assertIn("desde", achados[0]["motivo"])

    def test_equipamentos_iguais_viram_um_achado_so(self):
        for numero in (1, 2, 3):
            local = criar_local(self.condominio, nome=f"{numero}º andar")
            criar_equipamento(self.condominio, nome="Extintor", local=local)

        achados = self.por_regra(self.conferir(), "sem_preventiva")

        self.assertEqual(len(achados), 1)
        self.assertIn("1º ao 3º andar", achados[0]["titulo"])

    def test_equipamento_sem_palavra_conhecida_nao_dispara(self):
        criar_equipamento(self.condominio, nome="Portão da garagem")

        self.assertEqual(self.conferir(), [])


class FotoTests(BaseDasRegrasTests):
    """c) Foto de referência: a regra não dispara enquanto o campo não existir."""

    def test_sem_o_campo_a_regra_nao_quebra(self):
        criar_equipamento(self.condominio, nome="Bomba de recalque")

        achados = regras.conferir(self.condominio, hoje=HOJE)

        self.assertEqual(self.por_regra(achados, "foto_vencida"), [])


class ContratosTests(BaseDasRegrasTests):
    """d) Contrato de fornecedor ativo com fim vencido."""

    def test_contrato_vencido_e_atencao(self):
        criar_contrato(
            self.condominio, self.gestao, data_fim=HOJE - timedelta(days=1), objeto="Portaria"
        )

        achados = self.por_regra(self.conferir(), "contrato_vencido")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.ATENCAO)
        self.assertEqual(achados[0]["titulo"], "Contrato vencido: Portaria")

    def test_contrato_vigente_nao_dispara(self):
        criar_contrato(
            self.condominio, self.gestao, data_fim=HOJE + timedelta(days=30)
        )

        self.assertEqual(self.por_regra(self.conferir(), "contrato_vencido"), [])


class DemandasTests(BaseDasRegrasTests):
    """e) Demandas críticas paradas — e a administrativa, que nunca entra."""

    def demanda_parada(self, **campos):
        """Uma demanda cuja última atualização foi há dez dias de ``HOJE``."""
        demanda = criar_demanda(self.condominio, self.gestao, **campos)
        momento = timezone.make_aware(
            datetime.combine(HOJE - timedelta(days=10), time(hour=9))
        )
        Demanda.objects.filter(pk=demanda.pk).update(atualizado_em=momento)
        return demanda

    def test_demanda_com_risco_de_incendio_parada_e_urgente(self):
        self.demanda_parada(titulo="Cheiro forte no 3º andar", risco=RiscoDemanda.INCENDIO)

        achados = self.por_regra(self.conferir(), "demanda_parada")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.URGENTE)
        self.assertEqual(achados[0]["ficha"], Ficha.INCENDIO)

    def test_demanda_com_titulo_de_gas_parada_e_urgente(self):
        self.demanda_parada(titulo="Cheiro de gás perto da central")

        achados = self.por_regra(self.conferir(), "demanda_parada")

        self.assertEqual(len(achados), 1)
        self.assertEqual(achados[0]["gravidade"], Gravidade.URGENTE)

    def test_demanda_administrativa_nao_vira_achado(self):
        self.demanda_parada(
            titulo="Cobrar a taxa de gás do bloco B",
            area=AreaDemanda.ADMINISTRATIVA,
            risco=RiscoDemanda.INCENDIO,
        )

        self.assertEqual(self.por_regra(self.conferir(), "demanda_parada"), [])

    def test_demanda_comum_parada_nao_dispara(self):
        self.demanda_parada(titulo="Trocar a lâmpada do corredor")

        self.assertEqual(self.por_regra(self.conferir(), "demanda_parada"), [])

    def test_demanda_critica_recente_nao_dispara(self):
        criar_demanda(
            self.condominio,
            self.gestao,
            titulo="Cheiro de gás perto da central",
            tipo_problema=TipoProblema.INCENDIO,
        )

        self.assertEqual(self.por_regra(self.conferir(), "demanda_parada"), [])
