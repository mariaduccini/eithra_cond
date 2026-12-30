"""A versão do prédio: o carimbo que faz a tela se atualizar sozinha.

O desenho pergunta ao servidor, a cada 30 segundos, só "mudou?". Quem responde
é ``versao_do_predio``: um hash curto de contagens e da última alteração de cada
tabela que pesa no desenho. Estes testes travam o essencial: o que faz a versão
mudar, o que não a faz mudar, e o acesso à visão JSON.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import LocalOperacional
from apps.condominios.constants import Papel
from apps.core.predio import versao_do_predio
from apps.demandas.constants import StatusDemanda
from apps.demandas.models import Demanda
from apps.demandas.services import alterar_status
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo


class VersaoDoPredioTests(TestCase):
    """O carimbo muda quando o desenho muda — e só então."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        self.local = LocalOperacional.objects.create(
            condominio=self.condominio, nome="3º andar"
        )

    def versao(self):
        return versao_do_predio(self.condominio, hoje=self.hoje)

    def demanda(self):
        return Demanda.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Ocorrência do nível",
            local=self.local,
        )

    def test_muda_quando_uma_demanda_e_criada(self):
        antes = self.versao()
        self.demanda()

        self.assertNotEqual(self.versao(), antes)

    def test_muda_quando_o_status_da_demanda_muda(self):
        demanda = self.demanda()
        antes = self.versao()

        alterar_status(
            demanda=demanda,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )

        self.assertNotEqual(self.versao(), antes)

    def test_muda_quando_a_demanda_e_inativada(self):
        demanda = self.demanda()
        antes = self.versao()

        demanda.ativo = False
        demanda.save()

        self.assertNotEqual(self.versao(), antes)

    def test_nao_muda_quando_nada_muda(self):
        self.demanda()

        self.assertEqual(self.versao(), self.versao())

    def test_muda_quando_o_dia_muda(self):
        antes = versao_do_predio(self.condominio, hoje=self.hoje)
        amanha = versao_do_predio(
            self.condominio, hoje=self.hoje + timedelta(days=1)
        )

        self.assertNotEqual(antes, amanha)


class VisaoDaVersaoTests(TestCase):
    """A visão JSON entrega o carimbo — e barra quem não vê o prédio."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)

    def get_versao(self, usuario):
        self.client.force_login(usuario)
        return self.client.get(
            reverse("core:predio"),
            {
                "formato": "json",
                "visao": "versao",
                "condominio": str(self.condominio.pk),
            },
        )

    def test_gestao_recebe_a_versao_sem_cache(self):
        resposta = self.get_versao(self.gestao)

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(set(resposta.json().keys()), {"versao"})
        self.assertEqual(resposta["Cache-Control"], "no-store")

    def test_morador_nao_ve_a_versao(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)

        resposta = self.get_versao(morador)

        self.assertEqual(resposta.status_code, 403)
