"""As demandas na Home da gestão não viram lista.

O painel deixou de ter o bloco "O que ainda depende de uma ação." — o que
sobrou do assunto é a contagem de atrasadas na faixa de números, coberta em
``test_painel_precisa_de_voce``. Aqui se trava o que continua valendo: a Home
não lista os títulos das demandas e nunca recebe demanda de condomínio fora do
escopo do usuário.
"""
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.demandas.constants import StatusDemanda
from apps.demandas.models import Demanda
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)


def _demanda(condominio, criado_por, **campos):
    """Uma demanda do condomínio, com o que o teste quiser trocar."""
    base = {"titulo": "Demanda de teste", "status": StatusDemanda.ABERTA}
    base.update(campos)
    return Demanda.objects.create(
        condominio=condominio, criado_por=criado_por, **base
    )


class BaseDaHomeComDemandasTests(TestCase):
    """Um condomínio e a gestão que entra."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        self.client.force_login(self.gestao)

    def home(self):
        return self.client.get(reverse("core:home"))


class SemBlocoDeDemandasTests(BaseDaHomeComDemandasTests):
    """A Home não lista as demandas; só a faixa conta as atrasadas."""

    def test_demanda_em_aberto_nao_vira_lista_na_home(self):
        _demanda(self.condominio, self.gestao, titulo="Infiltração na garagem")
        self.assertNotContains(self.home(), "Infiltração na garagem")

    def test_demanda_concluida_nao_aparece(self):
        _demanda(
            self.condominio,
            self.gestao,
            titulo="Vazamento resolvido",
            status=StatusDemanda.CONCLUIDA,
            concluido_em=timezone.now(),
        )
        self.assertNotContains(self.home(), "Vazamento resolvido")

    def test_demanda_cancelada_nao_aparece(self):
        _demanda(
            self.condominio,
            self.gestao,
            titulo="Demanda cancelada",
            status=StatusDemanda.CANCELADA,
            cancelado_em=timezone.now(),
        )
        self.assertNotContains(self.home(), "Demanda cancelada")

    def test_demanda_desativada_nao_aparece(self):
        _demanda(self.condominio, self.gestao, titulo="Demanda desativada", ativo=False)
        self.assertNotContains(self.home(), "Demanda desativada")

    def test_sem_demanda_nao_desenha_o_bloco(self):
        self.assertNotContains(self.home(), "O que ainda depende de uma ação.")


class IsolamentoDaHomeComDemandasTests(TestCase):
    """A Home nunca recebe demanda de condomínio fora do escopo do usuário."""

    def setUp(self):
        self.alpha = criar_condominio("Alpha")
        self.beta = criar_condominio("Beta")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.alpha, Papel.SINDICA)
        self.client.force_login(self.gestao)

    def test_nao_mostra_demanda_de_condominio_sem_acesso(self):
        _demanda(self.beta, self.gestao, titulo="Segredo de outro condomínio")
        resposta = self.client.get(reverse("core:home"))
        self.assertNotContains(resposta, "Segredo de outro condomínio")
