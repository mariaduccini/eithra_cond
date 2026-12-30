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
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.balancos.constants import StatusBalanco
from apps.balancos.tests.apoio import criar_balanco_confirmado
from apps.condominios.constants import Papel
from apps.core.painel import numeros_da_faixa, precisa_de_voce, vem_ai
from apps.demandas.constants import (
    PrioridadeDemanda,
    StatusDemanda,
)
from apps.demandas.models import Demanda
from apps.estoque.tests.apoio import criar_item_estoque
from apps.governanca.tests.apoio import criar_documento, criar_tipo_documento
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
        # O prazo e a data do próximo passo são a mesma data: a criação pergunta
        # só a primeira, e ela espelha a segunda.
        if "prazo" in campos:
            campos.setdefault("proximo_passo_ate", campos["prazo"])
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
        # A data prevista e a data do próximo passo são a mesma data: a criação
        # pergunta só a primeira, e ela espelha a segunda.
        if "data_prevista" in campos:
            campos.setdefault("proximo_passo_ate", campos["data_prevista"])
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


class ItemSemMinimoTests(BaseDoPrecisaTests):
    """O item que nasceu sem mínimo entra no painel pedindo a definição."""

    def _item(self, nome="Flocgel 1 kg"):
        return criar_item_estoque(self.condominio, self.gestao, nome=nome)

    def _linhas_do_estoque(self):
        return [linha for linha in self.lista() if linha["tipo"] == "Estoque"]

    def test_item_sem_minimo_vira_uma_linha_com_definir(self):
        self._item()
        self._item(nome="Cloro granulado")

        linhas = self._linhas_do_estoque()
        self.assertEqual(len(linhas), 1)
        self.assertEqual(linhas[0]["titulo"], "2 itens sem estoque mínimo")
        self.assertEqual(linhas[0]["acao"], "Definir")
        self.assertEqual(linhas[0]["tom"], "warning")
        self.assertIn("sem_minimo", linhas[0]["url"])

    def test_sem_minimo_pendente_nao_gera_linha(self):
        self.assertEqual(self._linhas_do_estoque(), [])

    def test_definir_o_minimo_tira_a_linha(self):
        item = self._item()
        item.estoque_minimo = Decimal("2")
        item.save(update_fields=["estoque_minimo"])

        self.assertEqual(self._linhas_do_estoque(), [])


def _numero_da_faixa(numeros, rotulo):
    """O número da faixa com este rótulo, ou ``None`` quando ele não entrou."""
    return next((numero for numero in numeros if numero["rotulo"] == rotulo), None)


class FaixaDeNumerosTests(BaseDoPrecisaTests):
    """A faixa do topo: cada número só entra se a pessoa enxerga o destino."""

    def test_demandas_atrasadas_batem_com_o_chip_da_listagem(self):
        self._demanda(titulo="Atrasada por prazo", prazo=self.hoje - timedelta(days=1))
        self._demanda(
            titulo="Atrasada por previsão", previsao=self.hoje - timedelta(days=2)
        )
        self._demanda(titulo="No prazo", prazo=self.hoje + timedelta(days=5))
        self._demanda(
            titulo="Concluída",
            status=StatusDemanda.CONCLUIDA,
            concluido_em=timezone.now(),
        )

        numero = _numero_da_faixa(
            numeros_da_faixa(self.gestao, self.condominio, self.hoje),
            "Demandas atrasadas",
        )
        self.assertIsNotNone(numero)
        self.assertEqual(numero["valor"], 2)

        self.client.force_login(self.gestao)
        resposta = self.client.get(reverse("demandas:listagem"))
        chip = next(
            item for item in resposta.context["chips"] if item["chave"] == "atrasadas"
        )
        self.assertEqual(numero["valor"], chip["total"])

    def test_operacional_nao_recebe_caixa(self):
        financeiro = {
            "disponivel": True,
            "morador": False,
            "saldo_periodo": "R$ 2.700,00",
        }
        numeros = numeros_da_faixa(
            self.responsavel, self.condominio, self.hoje, financeiro=financeiro
        )
        self.assertIsNone(_numero_da_faixa(numeros, "Caixa"))

    def test_gestao_com_balanco_recebe_caixa(self):
        financeiro = {
            "disponivel": True,
            "morador": False,
            "saldo_periodo": "R$ 2.700,00",
        }
        numero = _numero_da_faixa(
            numeros_da_faixa(
                self.gestao, self.condominio, self.hoje, financeiro=financeiro
            ),
            "Caixa",
        )
        self.assertIsNotNone(numero)
        self.assertEqual(numero["valor"], "R$ 2.700,00")
        self.assertEqual(numero["url"], reverse("balancos:importacoes"))


class VemAiTests(BaseDoPrecisaTests):
    """O "Vem aí": o que ainda não venceu, nos próximos 30 dias."""

    def test_documento_vencido_nao_entra_e_o_que_vence_em_dez_dias_entra(self):
        tipo = criar_tipo_documento(self.condominio)
        criar_documento(
            self.condominio,
            self.gestao,
            tipo_documento=tipo,
            titulo="Laudo vencido",
            data_validade=self.hoje - timedelta(days=3),
        )
        criar_documento(
            self.condominio,
            self.gestao,
            tipo_documento=tipo,
            titulo="Laudo a vencer",
            data_validade=self.hoje + timedelta(days=10),
        )

        titulos = [
            linha["titulo"] for linha in vem_ai(self.gestao, self.condominio, self.hoje)
        ]
        self.assertNotIn("Laudo vencido", titulos)
        self.assertIn("Laudo a vencer", titulos)


class BlocosDaHomeTests(BaseDoPrecisaTests):
    """A Home da gestão perdeu os blocos antigos; a do morador segue inteira."""

    def test_home_da_gestao_nao_tem_os_blocos_removidos(self):
        criar_balanco_confirmado(
            self.condominio, self.gestao, status=StatusBalanco.VALIDADO
        )
        self.client.force_login(self.gestao)

        resposta = self.client.get(reverse("core:home"))

        self.assertNotContains(resposta, "Finanças do condomínio")
        self.assertNotContains(resposta, "O que ainda depende de uma ação.")
        self.assertNotContains(resposta, "Vencimentos próximos")
        self.assertNotContains(resposta, "A conferência do prédio")

    def test_morador_continua_vendo_a_transparencia(self):
        criar_balanco_confirmado(
            self.condominio, self.gestao, status=StatusBalanco.PUBLICADO
        )
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, Papel.MORADOR)
        self.client.force_login(morador)

        resposta = self.client.get(reverse("core:home"))

        self.assertContains(resposta, "Transparência do condomínio")


class AtualizacaoDaHomeTests(BaseDoPrecisaTests):
    """A Home se atualiza sozinha e a tela "Meu dia" saiu de vez."""

    def test_get_parcial_devolve_so_o_miolo(self):
        self.client.force_login(self.gestao)

        resposta = self.client.get(reverse("core:home"), {"parcial": "1"})

        self.assertEqual(resposta.status_code, 200)
        # É só o fragmento dos blocos: sem a moldura da página.
        self.assertNotContains(resposta, "<html")
        self.assertContains(resposta, "Urgentes do inspetor")

    def test_meu_dia_redireciona_para_a_home(self):
        self.client.force_login(self.gestao)

        self.assertRedirects(
            self.client.get(reverse("core:meu_dia")), reverse("core:home")
        )

    def test_menu_nao_tem_meu_dia(self):
        self.client.force_login(self.gestao)

        self.assertNotContains(self.client.get(reverse("core:home")), "/meu-dia/")
