"""Acionar o fornecedor no mesmo gesto do registro.

O sistema prepara os links; o ato só existe quando alguém toca. Estes testes
fixam as três leituras que sustentam esse gesto — quem responde pelo lugar ou
equipamento, o que sai na mensagem e o que fica no histórico — e a régua de quem
pode acionar: a gestão sempre, a portaria só na emergência.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import Fornecedor
from apps.condominios.constants import Papel
from apps.core.painel import precisa_de_voce
from apps.demandas import acionamento
from apps.demandas.constants import (
    AguardandoTipo,
    PrioridadeDemanda,
    TipoEventoDemanda,
)
from apps.demandas.services import criar_demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from apps.governanca.models import (
    ContratoEquipamento,
    ContratoFornecedor,
    ContratoLocal,
)

RELATO_COMUM = "Lâmpada queimada no corredor do bloco B"
RELATO_EMERGENCIA = "Elevador parou no 7º, pessoa presa"


class BaseDoAcionamento(TestCase):
    """Um condomínio com gestão, portaria, operação e um morador."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.sindica = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(cls.sindica, cls.condominio, papel=Papel.SINDICA)
        cls.porteiro = criar_pessoa("portaria@exemplo.test", "Portaria")
        criar_vinculo(cls.porteiro, cls.condominio, papel=Papel.PORTEIRO)
        cls.operacional = criar_pessoa("operacao@exemplo.test", "Operação")
        criar_vinculo(cls.operacional, cls.condominio, papel=Papel.OPERACIONAL)
        cls.morador = criar_pessoa("morador@exemplo.test", "Moradora")
        criar_vinculo(cls.morador, cls.condominio, papel=Papel.MORADOR)

    def setUp(self):
        self.client.force_login(self.sindica)

    def _fornecedor(self, nome_fantasia, **campos):
        return Fornecedor.objects.create(
            condominio=self.condominio,
            nome_razao_social=f"{nome_fantasia} Soluções",
            nome_fantasia=nome_fantasia,
            **campos,
        )

    def _contrato(self, fornecedor):
        return ContratoFornecedor.objects.create(
            condominio=self.condominio,
            fornecedor=fornecedor,
            objeto="Manutenção contratada",
            data_inicio=timezone.localdate() - timedelta(days=10),
        )

    def _demanda(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.sindica,
            "titulo": RELATO_COMUM,
        }
        base.update(campos)
        return criar_demanda(**base)

    def _titulos(self):
        return [
            linha["titulo"]
            for linha in precisa_de_voce(
                self.sindica, self.condominio, timezone.localdate()
            )
        ]


class FornecedorResponsavelTests(BaseDoAcionamento):
    """Quem responde pelo lugar vem do contrato vigente; sem nada, não há a quem acionar."""

    def test_contrato_do_equipamento_manda(self):
        atlas = self._fornecedor("Atlas")
        equipamento = criar_equipamento(self.condominio, nome="Elevador social")
        ContratoEquipamento.objects.create(
            contrato=self._contrato(atlas), equipamento=equipamento
        )
        demanda = self._demanda(equipamento=equipamento)
        self.assertEqual(
            acionamento.fornecedor_responsavel(demanda).pk, atlas.pk
        )

    def test_contrato_do_local_manda_quando_nao_ha_equipamento(self):
        beta = self._fornecedor("Beta")
        local = criar_local(self.condominio, nome="Garagem")
        ContratoLocal.objects.create(contrato=self._contrato(beta), local=local)
        demanda = self._demanda(local=local)
        self.assertEqual(
            acionamento.fornecedor_responsavel(demanda).pk, beta.pk
        )

    def test_sem_contrato_nao_ha_fornecedor(self):
        demanda = self._demanda()
        self.assertIsNone(acionamento.fornecedor_responsavel(demanda))


class EmergenciaTests(BaseDoAcionamento):
    """A emergência muda a natureza do chamado: prioridade, 193 e prazo."""

    def test_relato_de_emergencia_nasce_urgente(self):
        demanda = self._demanda(titulo=RELATO_EMERGENCIA)
        self.assertEqual(demanda.prioridade, PrioridadeDemanda.URGENTE)

    def test_relato_comum_nao_vira_urgente(self):
        demanda = self._demanda(titulo=RELATO_COMUM)
        self.assertEqual(demanda.prioridade, PrioridadeDemanda.NORMAL)

    def test_acoes_de_emergencia_oferecem_24h_e_193(self):
        atlas = self._fornecedor("Atlas", telefone_24h="11999998888")
        demanda = self._demanda(titulo=RELATO_EMERGENCIA)
        acoes = acionamento.acoes(demanda, atlas)
        self.assertEqual(acoes[0]["href"], "tel:11999998888")
        self.assertEqual(acoes[1]["href"], "tel:193")

    def test_mensagem_nao_leva_unidade_nem_nome_do_morador(self):
        demanda = self._demanda(titulo="Vazamento no apto 301 da Anastasia")
        mensagem = acionamento.mensagem_ao_fornecedor(demanda)
        self.assertNotIn("apto 301", mensagem)
        self.assertNotIn("Anastasia", mensagem)


class AcionarNaTelaTests(BaseDoAcionamento):
    """O clique grava o acionamento; o prazo da cobrança é por data."""

    def test_acionar_por_whatsapp_registra_espera_e_prazo_de_amanha(self):
        atlas = self._fornecedor("Atlas", whatsapp_chamado="11988887777")
        equipamento = criar_equipamento(self.condominio, nome="Elevador social")
        ContratoEquipamento.objects.create(
            contrato=self._contrato(atlas), equipamento=equipamento
        )
        demanda = self._demanda(equipamento=equipamento)

        resposta = self.client.post(
            reverse("demandas:acionar", args=[demanda.pk]), {"meio": "whatsapp"}
        )

        self.assertEqual(resposta.status_code, 200)
        demanda.refresh_from_db()
        self.assertEqual(demanda.aguardando_tipo, AguardandoTipo.FORNECEDOR)
        self.assertEqual(
            demanda.prazo_proxima_acao, timezone.localdate() + timedelta(days=1)
        )
        evento = demanda.historico.first()
        self.assertEqual(evento.tipo_evento, TipoEventoDemanda.OBSERVACAO)
        self.assertIn("Acionado Atlas", evento.descricao)
        self.assertIn("por WhatsApp", evento.descricao)

    def test_emergencia_cobra_para_hoje(self):
        demanda = self._demanda(titulo=RELATO_EMERGENCIA)

        self.client.post(
            reverse("demandas:acionar", args=[demanda.pk]), {"meio": "193"}
        )

        demanda.refresh_from_db()
        self.assertEqual(demanda.prazo_proxima_acao, timezone.localdate())


class QuemPodeAcionarTests(BaseDoAcionamento):
    """A gestão aciona sempre; a portaria só na emergência."""

    def test_portaria_nao_aciona_demanda_comum(self):
        demanda = self._demanda()
        self.client.force_login(self.porteiro)

        resposta = self.client.post(
            reverse("demandas:acionar", args=[demanda.pk]), {"meio": "ligacao"}
        )

        self.assertEqual(resposta.status_code, 403)
        self.assertFalse(
            demanda.historico.filter(descricao__startswith="Acionado").exists()
        )

    def test_portaria_aciona_na_emergencia_e_fica_registrado(self):
        demanda = self._demanda(titulo=RELATO_EMERGENCIA)
        self.client.force_login(self.porteiro)

        resposta = self.client.post(
            reverse("demandas:acionar", args=[demanda.pk]), {"meio": "193"}
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertTrue(
            demanda.historico.first().descricao.startswith("Portaria acionou")
        )

    def test_operacao_nao_aciona(self):
        demanda = self._demanda()
        self.client.force_login(self.operacional)

        resposta = self.client.post(
            reverse("demandas:acionar", args=[demanda.pk]), {"meio": "ligacao"}
        )

        self.assertEqual(resposta.status_code, 403)

    def test_morador_nao_descobre_a_demanda(self):
        demanda = self._demanda(titulo=RELATO_EMERGENCIA)
        self.client.force_login(self.morador)

        resposta = self.client.post(
            reverse("demandas:acionar", args=[demanda.pk]), {"meio": "193"}
        )

        self.assertEqual(resposta.status_code, 404)


class AcionamentoDaPortariaNoPainelTests(BaseDoAcionamento):
    """O acionamento da portaria sobe para a gestão até alguém andar com a demanda."""

    def test_acionamento_da_portaria_aparece_e_some_com_a_novidade(self):
        demanda = self._demanda(titulo=RELATO_EMERGENCIA)
        self.client.force_login(self.porteiro)
        self.client.post(
            reverse("demandas:acionar", args=[demanda.pk]), {"meio": "193"}
        )

        self.assertTrue(any("Portaria acionou" in t for t in self._titulos()))

        self.client.force_login(self.sindica)
        self.client.post(
            reverse("demandas:observar", args=[demanda.pk]),
            {"texto": "Equipe a caminho."},
        )

        self.assertFalse(any("Portaria acionou" in t for t in self._titulos()))


class ProtocoloDoFornecedorTests(BaseDoAcionamento):
    """O protocolo é dado da demanda: grava no campo e entra no histórico."""

    def test_protocolo_preenchido_grava_e_registra(self):
        demanda = self._demanda()

        resposta = self.client.post(
            reverse("demandas:observar", args=[demanda.pk]),
            {"texto": "Falei com o fornecedor.", "protocolo_fornecedor": "CH-12345"},
        )

        self.assertEqual(resposta.status_code, 302)
        demanda.refresh_from_db()
        self.assertEqual(demanda.protocolo_fornecedor, "CH-12345")
        self.assertTrue(
            demanda.historico.filter(
                descricao="Protocolo do fornecedor: CH-12345"
            ).exists()
        )

    def test_sem_protocolo_nada_muda(self):
        demanda = self._demanda()

        self.client.post(
            reverse("demandas:observar", args=[demanda.pk]),
            {"texto": "Falei com o fornecedor."},
        )

        demanda.refresh_from_db()
        self.assertEqual(demanda.protocolo_fornecedor, "")
