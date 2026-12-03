"""O serviço do Inspetor: grava o achado, não duplica e resolve o que sumiu.

Quem decide o que é achado são as regras; aqui se trava o comportamento que faz
o Inspetor prestar: a mesma chave não vira duas linhas, a primeira vez do achado
é preservada, o que deixou de disparar vira ``resolvido`` e o "não se aplica"
não volta a abrir sozinho. Nada aqui chama IA.
"""
from django.test import TestCase
from django.utils import timezone
from datetime import timedelta

from apps.condominios.constants import Papel
from apps.demandas.constants import OrigemDemanda
from apps.inspecao import servicos
from apps.inspecao.models import (
    AchadoInspecao,
    Ficha,
    Gravidade,
    OrigemInspecao,
    SituacaoAchado,
)
from apps.inspecao.tests.apoio import (
    BackupJaVerificadoMixin,
    criar_condominio,
    criar_documento,
    criar_pessoa,
    criar_tipo_documento,
    criar_vinculo,
)


class BaseDoServicoTests(BackupJaVerificadoMixin, TestCase):
    """Um condomínio e a gestão que responde por ele."""

    def setUp(self):
        self.registrar_backup_verificado()
        self.condominio = criar_condominio()
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)

    def avcb_sem_documento(self):
        """Garante um achado: o tipo existe e não há documento dele."""
        return criar_tipo_documento(self.condominio, "AVCB")


class InspecionarTests(BaseDoServicoTests):
    """``inspecionar`` grava, não duplica e resolve o que deixou de disparar."""

    def test_grava_os_achados_das_regras(self):
        self.avcb_sem_documento()

        inspecao = servicos.inspecionar(self.condominio)

        self.assertIsNotNone(inspecao.concluida_em)
        self.assertEqual(inspecao.origem, OrigemInspecao.MANUAL)
        achados = AchadoInspecao.objects.filter(condominio=self.condominio)
        self.assertEqual(achados.count(), 1)
        self.assertEqual(achados.first().regra, "sem_documento")

    def test_rodar_duas_vezes_nao_duplica(self):
        self.avcb_sem_documento()

        servicos.inspecionar(self.condominio)
        primeiro = AchadoInspecao.objects.get(condominio=self.condominio)
        primeira_vez = primeiro.primeira_vez_em

        servicos.inspecionar(self.condominio)

        achados = AchadoInspecao.objects.filter(condominio=self.condominio)
        self.assertEqual(achados.count(), 1)
        achado = achados.first()
        self.assertEqual(achado.pk, primeiro.pk)
        self.assertEqual(achado.primeira_vez_em, primeira_vez)
        self.assertGreaterEqual(achado.ultima_vez_em, primeira_vez)

    def test_achado_que_parou_de_disparar_vira_resolvido(self):
        tipo = self.avcb_sem_documento()
        servicos.inspecionar(self.condominio)

        # O documento aparece, válido por muito tempo: a regra deixa de disparar.
        criar_documento(
            self.condominio,
            self.gestao,
            tipo,
            validade=timezone.localdate() + timedelta(days=365),
        )
        servicos.inspecionar(self.condominio)

        achado = AchadoInspecao.objects.get(condominio=self.condominio)
        self.assertEqual(achado.situacao, SituacaoAchado.RESOLVIDO)
        self.assertIsNotNone(achado.resolvido_em)

    def test_nao_se_aplica_nao_volta_a_abrir(self):
        self.avcb_sem_documento()
        servicos.inspecionar(self.condominio)
        achado = AchadoInspecao.objects.get(condominio=self.condominio)
        servicos.marcar_nao_se_aplica(
            achado=achado, justificativa="O condomínio é isento neste caso."
        )

        # A regra continua disparando, mas o achado não reabre sozinho.
        servicos.inspecionar(self.condominio)

        achado.refresh_from_db()
        self.assertEqual(achado.situacao, SituacaoAchado.NAO_SE_APLICA)
        self.assertEqual(achado.justificativa, "O condomínio é isento neste caso.")


class AbrirDemandaTests(BaseDoServicoTests):
    """``abrir_demanda`` nasce pelo serviço oficial e liga o achado à demanda."""

    def test_abre_demanda_e_liga_ao_achado(self):
        self.avcb_sem_documento()
        servicos.inspecionar(self.condominio)
        achado = AchadoInspecao.objects.get(condominio=self.condominio)

        demanda = servicos.abrir_demanda(achado=achado, usuario=self.gestao)

        achado.refresh_from_db()
        self.assertEqual(achado.demanda_id, demanda.pk)
        self.assertEqual(demanda.titulo, achado.titulo)
        self.assertEqual(demanda.origem, OrigemDemanda.SISTEMA)
        self.assertEqual(demanda.condominio_id, self.condominio.pk)


class OrdenacaoTests(TestCase):
    """A ordem da tela: gravidade manda; a ordem da IA vale dentro dela."""

    def _achado(self, condominio, chave, gravidade):
        return AchadoInspecao.objects.create(
            condominio=condominio,
            chave=chave,
            ficha=Ficha.INCENDIO,
            regra="sem_documento",
            gravidade=gravidade,
            titulo=chave,
            motivo="Sem documento",
            objeto_tipo="tipo_documento",
            objeto_id="1",
        )

    def test_urgente_vem_antes_de_atencao(self):
        condominio = criar_condominio()
        atencao = self._achado(condominio, "a", Gravidade.ATENCAO)
        urgente = self._achado(condominio, "b", Gravidade.URGENTE)

        ordenados = servicos.ordenar_achados([atencao, urgente])

        self.assertEqual(ordenados[0], urgente)

    def test_ordem_da_ia_nao_sobe_uma_gravidade(self):
        condominio = criar_condominio()
        urgente = self._achado(condominio, "a", Gravidade.URGENTE)
        atencao = self._achado(condominio, "b", Gravidade.ATENCAO)

        # A IA tenta pôr o "atenção" na frente; a gravidade não deixa.
        ordenados = servicos.ordenar_achados([urgente, atencao], ordem_ia=["b", "a"])

        self.assertEqual(ordenados[0], urgente)

    def test_ordem_da_ia_vale_dentro_da_mesma_gravidade(self):
        condominio = criar_condominio()
        primeiro = self._achado(condominio, "a", Gravidade.ATENCAO)
        segundo = self._achado(condominio, "b", Gravidade.ATENCAO)

        ordenados = servicos.ordenar_achados([primeiro, segundo], ordem_ia=["b", "a"])

        self.assertEqual(ordenados[0], segundo)


class ResumoDaHomeTests(BaseDoServicoTests):
    """O que a Home mostra: quantos urgentes e o topo da lista."""

    def test_conta_urgentes_e_limita_os_itens(self):
        for nome in ("AVCB", "Laudo de inspeção predial", "Apólice de seguro"):
            criar_tipo_documento(self.condominio, nome)
        servicos.inspecionar(self.condominio)

        resumo = servicos.resumo_para_home(self.condominio, limite=2)

        self.assertEqual(resumo["total_urgentes"], 3)
        self.assertEqual(len(resumo["itens"]), 2)
        self.assertTrue(resumo["tem_mais"])
