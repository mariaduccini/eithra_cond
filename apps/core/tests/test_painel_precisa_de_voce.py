"""A lista única de "Precisa de você": a junção que o painel abre.

A junção não recalcula regra nenhuma. Ela lê o que cada domínio já responde — as
exceções que pedem decisão, as atenções das manutenções, os vencimentos já
vencidos e as ocorrências de rotina atrasadas — e devolve uma linha por item.
Estes testes travam o que a junção promete: o mesmo item nunca aparece duas
vezes, e quando chega por mais de uma origem vale a ação de maior prioridade; o
documento vencido pede renovação; as ocorrências da mesma rotina viram uma linha
só; e a decisão abre a lista, à frente dos atrasos.
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.core.painel import precisa_de_voce
from apps.demandas.constants import (
    PrioridadeDemanda,
    StatusDemanda,
)
from apps.demandas.models import Demanda
from apps.governanca.tests.apoio import criar_documento
from apps.manutencoes.constants import StatusManutencao, TipoManutencao
from apps.manutencoes.models import Manutencao
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
)
from apps.rotinas.models import ExecucaoRotina, RotinaRecorrente


class BaseDoPrecisaTests(TestCase):
    """Um condomínio, a gestão que responde por ele e um responsável."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        self.responsavel = criar_pessoa("responsavel@exemplo.test", "Responsável")
        criar_vinculo(self.responsavel, self.condominio, Papel.OPERACIONAL)

    def lista(self):
        return precisa_de_voce(self.gestao, self.condominio, self.hoje)

    def _demanda(self, **campos):
        base = {"titulo": "Demanda de teste", "status": StatusDemanda.ABERTA}
        base.update(campos)
        return Demanda.objects.create(
            condominio=self.condominio, criado_por=self.gestao, **base
        )

    def _manutencao(self, **campos):
        base = {
            "titulo": "Serviço de teste",
            "status": StatusManutencao.ABERTA,
            "tipo": TipoManutencao.CORRETIVA,
        }
        base.update(campos)
        return Manutencao.objects.create(
            condominio=self.condominio, criado_por=self.gestao, **base
        )

    def _rotina(self, titulo="Rotina de teste"):
        return RotinaRecorrente.objects.create(
            condominio=self.condominio,
            titulo=titulo,
            data_inicio=self.hoje - timedelta(days=30),
            criado_por=self.gestao,
        )


class SemCondominioTests(TestCase):
    """Sem condomínio resolvido não há lista — a dúvida nunca autoriza."""

    def test_sem_condominio_devolve_lista_vazia(self):
        hoje = timezone.localdate()
        gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        self.assertEqual(precisa_de_voce(gestao, None, hoje), [])


class DeduplicacaoTests(BaseDoPrecisaTests):
    """Cada item aparece uma vez só, com a ação de maior prioridade."""

    def test_mesma_demanda_nao_repete_e_vale_a_decisao(self):
        # A demanda é urgente (exceção → Decidir) e tem prazo hoje (entra também
        # pelo prazo). A mesma linha não pode sair duas vezes; vale Decidir.
        self._demanda(
            titulo="Fiação exposta",
            prioridade=PrioridadeDemanda.URGENTE,
            prazo=self.hoje,
        )
        linhas = [linha for linha in self.lista() if linha["tipo"] == "Demanda"]
        self.assertEqual(len(linhas), 1)
        self.assertEqual(linhas[0]["acao"], "Decidir")
        self.assertEqual(linhas[0]["titulo"], "Fiação exposta")


class VencimentoVencidoTests(BaseDoPrecisaTests):
    """O que já venceu entra na lista pedindo renovação."""

    def test_documento_vencido_pede_renovar(self):
        criar_documento(
            self.condominio,
            self.gestao,
            titulo="Laudo vencido",
            data_validade=self.hoje - timedelta(days=3),
        )
        linhas = self.lista()
        self.assertEqual(len(linhas), 1)
        self.assertEqual(linhas[0]["titulo"], "Laudo vencido")
        self.assertEqual(linhas[0]["acao"], "Renovar")
        self.assertTrue(linhas[0]["atrasado"])


class RotinaAgrupadaTests(BaseDoPrecisaTests):
    """As ocorrências pendentes da mesma rotina viram uma linha só."""

    def test_quatro_ocorrencias_da_mesma_rotina_viram_uma_linha(self):
        rotina = self._rotina("Limpeza do salão")
        for dias in (4, 3, 2, 1):
            ExecucaoRotina.objects.create(
                rotina=rotina,
                condominio=self.condominio,
                data_prevista=self.hoje - timedelta(days=dias),
            )
        linhas = [linha for linha in self.lista() if linha["tipo"] == "Rotina"]
        self.assertEqual(len(linhas), 1)
        self.assertEqual(linhas[0]["titulo"], "Limpeza do salão")
        self.assertIn("4 pendentes", linhas[0]["quando"])
        self.assertIn("a mais antiga há 4 dias", linhas[0]["quando"])


class OrdemTests(BaseDoPrecisaTests):
    """A decisão abre a lista; depois, o atraso mais antigo."""

    def test_a_decisao_vem_antes_do_resto(self):
        self._demanda(titulo="Decidir agora", prioridade=PrioridadeDemanda.URGENTE)
        self._manutencao(
            titulo="Manutenção atrasada",
            data_prevista=self.hoje - timedelta(days=3),
            responsavel=self.responsavel,
        )
        titulos = [linha["titulo"] for linha in self.lista()]
        self.assertLess(
            titulos.index("Decidir agora"), titulos.index("Manutenção atrasada")
        )

    def test_atraso_mais_antigo_vem_primeiro(self):
        self._manutencao(
            titulo="Atraso recente",
            data_prevista=self.hoje - timedelta(days=1),
            responsavel=self.responsavel,
        )
        self._manutencao(
            titulo="Atraso antigo",
            data_prevista=self.hoje - timedelta(days=9),
            responsavel=self.responsavel,
        )
        titulos = [linha["titulo"] for linha in self.lista()]
        self.assertLess(titulos.index("Atraso antigo"), titulos.index("Atraso recente"))
