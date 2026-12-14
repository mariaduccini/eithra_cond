"""O serviço do Inspetor: grava o achado, não duplica e resolve o que sumiu.

Quem decide o que é achado são as regras; aqui se trava o comportamento que faz
o Inspetor prestar: a mesma chave não vira duas linhas, a primeira vez do achado
é preservada, o que deixou de disparar vira ``resolvido`` e o "não se aplica"
não volta a abrir sozinho. Nada aqui chama IA.
"""
from django.test import TestCase
from django.utils import timezone
from datetime import timedelta

from apps.cadastros.models import (
    Dependencia,
    TipoDeDependencia,
)
from apps.comunidade.models import Unidade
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
    criar_equipamento,
    criar_local,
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


class RedeDosAchadosTests(BaseDoServicoTests):
    """O que para na rede quando o equipamento de um achado falha.

    A bomba alimenta o reservatório, o reservatório alimenta o VRP e o VRP
    alimenta do 3º ao 10º andar. Um achado sobre a bomba alcança essa faixa —
    e a faixa é o mais longe que o texto pode chegar: nunca um apartamento.
    """

    def setUp(self):
        super().setUp()
        self.bomba = criar_equipamento(self.condominio, "Bomba de recalque")
        self.caixa = criar_local(self.condominio, "Reservatório superior")
        self.vrp = criar_local(self.condominio, "10º andar · VRP")
        for andar in range(3, 11):
            Unidade.objects.create(
                condominio=self.condominio, identificador=f"{andar}01", andar=str(andar)
            )
        Dependencia.objects.create(
            condominio=self.condominio,
            tipo=TipoDeDependencia.AGUA,
            origem_equipamento=self.bomba,
            destino_local=self.caixa,
        )
        Dependencia.objects.create(
            condominio=self.condominio,
            tipo=TipoDeDependencia.AGUA,
            origem_local=self.caixa,
            destino_local=self.vrp,
        )
        Dependencia.objects.create(
            condominio=self.condominio,
            tipo=TipoDeDependencia.AGUA,
            origem_local=self.vrp,
            andar_de=3,
            andar_ate=10,
        )

    def _achado(self, objeto_tipo, objeto_id):
        return AchadoInspecao.objects.create(
            condominio=self.condominio,
            chave=f"geral:preventiva_vencida:{objeto_tipo}:{objeto_id}",
            ficha=Ficha.GERAL,
            regra="preventiva_vencida",
            gravidade=Gravidade.ATENCAO,
            titulo="Bomba: preventiva vencida",
            motivo="Preventiva vencida",
            objeto_tipo=objeto_tipo,
            objeto_id=str(objeto_id),
        )

    def test_achado_que_aponta_o_equipamento_mostra_o_impacto(self):
        achado = self._achado("equipamento", self.bomba.pk)

        rede = servicos.rede_dos_achados(self.condominio, [achado])

        self.assertEqual(rede[achado.pk]["frase"], "Sem água: 3º ao 10º andar.")
        self.assertEqual(rede[achado.pk]["unidades"], 8)

    def test_achado_de_preventiva_casa_pelo_termo(self):
        achado = self._achado("equipamento", "bomba")

        rede = servicos.rede_dos_achados(self.condominio, [achado])

        self.assertIn(achado.pk, rede)
        self.assertEqual(rede[achado.pk]["frase"], "Sem água: 3º ao 10º andar.")

    def test_a_frase_nao_cita_apartamento(self):
        achado = self._achado("equipamento", self.bomba.pk)

        frase = servicos.rede_dos_achados(self.condominio, [achado])[achado.pk]["frase"]

        self.assertNotIn("01", frase)

    def test_achado_de_documento_fica_de_fora(self):
        achado = self._achado("tipo_documento", "1")

        rede = servicos.rede_dos_achados(self.condominio, [achado])

        self.assertEqual(rede, {})

    def test_equipamento_sem_ligacao_nao_aparece(self):
        solto = criar_equipamento(self.condominio, "Bomba solta")
        achado = self._achado("equipamento", solto.pk)

        rede = servicos.rede_dos_achados(self.condominio, [achado])

        self.assertEqual(rede, {})

    def test_achado_sobre_destino_mostra_as_causas(self):
        destino = criar_equipamento(self.condominio, "Elevador de serviço")
        Dependencia.objects.create(
            condominio=self.condominio,
            tipo=TipoDeDependencia.ENERGIA,
            origem_equipamento=self.bomba,
            destino_equipamento=destino,
        )
        achado = self._achado("equipamento", destino.pk)

        rede = servicos.rede_dos_achados(self.condominio, [achado])

        self.assertEqual(rede[achado.pk]["causas"], ["Bomba de recalque"])
        self.assertNotIn("frase", rede[achado.pk])

    def test_as_causas_sao_limitadas(self):
        destino = criar_equipamento(self.condominio, "Elevador de serviço")
        anterior = self.bomba
        for indice in range(1, 5):
            atual = criar_equipamento(self.condominio, f"Bomba {indice}")
            Dependencia.objects.create(
                condominio=self.condominio,
                tipo=TipoDeDependencia.AGUA,
                origem_equipamento=anterior,
                destino_equipamento=atual,
            )
            anterior = atual
        Dependencia.objects.create(
            condominio=self.condominio,
            tipo=TipoDeDependencia.AGUA,
            origem_equipamento=anterior,
            destino_equipamento=destino,
        )
        achado = self._achado("equipamento", destino.pk)

        rede = servicos.rede_dos_achados(self.condominio, [achado])

        self.assertEqual(len(rede[achado.pk]["causas"]), servicos.LIMITE_DE_CAUSAS)
        self.assertEqual(rede[achado.pk]["mais_causas"], 2)
