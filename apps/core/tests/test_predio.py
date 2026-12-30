"""O prédio vivo: o estado de cada nível e o painel que abre o que há ali.

A tela mostra o desenho do prédio com uma bolinha por nível e, no toque, o que
existe dentro dele. Estes testes travam o essencial: o status que cada caso
produz, o equipamento do nível aparecendo no painel e o morador barrado.
"""
from datetime import timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import Equipamento, LocalOperacional
from apps.condominios.constants import Papel
from apps.core.predio import ATENCAO, OK, URGENTE, niveis_do_predio
from apps.demandas.constants import PrioridadeDemanda, StatusAlvo
from apps.demandas.models import Demanda
from apps.demandas.services import alterar_status_alvo, criar_demanda
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.manutencoes.constants import StatusManutencao
from apps.manutencoes.models import Manutencao, PlanoPreventivo
from apps.rotinas.models import RotinaRecorrente


class BaseDoPredioTests(TestCase):
    """Um condomínio, a gestão que responde por ele e o desenho já montado."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)

    def local(self, nome):
        return LocalOperacional.objects.create(condominio=self.condominio, nome=nome)

    def demanda(self, local, prioridade=PrioridadeDemanda.NORMAL, compra=False):
        return Demanda.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Ocorrência do nível",
            prioridade=prioridade,
            local=local,
            e_compra=compra,
        )

    def plano(self, local, dias):
        """Uma preventiva que vence em ``dias`` — negativo é o que já passou."""
        return PlanoPreventivo.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Revisar gerador",
            local=local,
            proxima_data_prevista=self.hoje + timedelta(days=dias),
        )

    def rotina(self, local, dias):
        """Uma ronda cuja próxima execução cai em ``dias``."""
        return RotinaRecorrente.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Ronda do hall",
            data_inicio=self.hoje - timedelta(days=30),
            local=local,
            proxima_execucao=self.hoje + timedelta(days=dias),
        )

    def status(self, chave):
        return niveis_do_predio(self.condominio, hoje=self.hoje).niveis[chave]["status"]

    def get_predio(self, usuario):
        self.client.force_login(usuario)
        return self.client.get(reverse("core:predio"))


class StatusDoNivelTests(BaseDoPredioTests):
    """O que acende a bolinha de um nível — e o que a deixa em dia."""

    def test_nivel_sem_pendencia_fica_em_dia(self):
        self.local("3º andar")

        self.assertEqual(self.status("baixos"), OK)

    def test_demanda_urgente_acende_o_nivel(self):
        self.demanda(self.local("3º andar"), prioridade=PrioridadeDemanda.URGENTE)

        self.assertEqual(self.status("baixos"), URGENTE)

    def test_demanda_normal_pede_atencao(self):
        self.demanda(self.local("10º andar"))

        self.assertEqual(self.status("duplex"), ATENCAO)

    def test_manutencao_atrasada_acende_o_nivel(self):
        local = self.local("G4 · Casa de bombas de recalque")
        Manutencao.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Trocar bomba",
            responsavel=self.gestao,
            data_prevista=self.hoje - timedelta(days=3),
            proximo_passo_ate=self.hoje - timedelta(days=3),
            status=StatusManutencao.ABERTA,
            local=local,
        )

        self.assertEqual(self.status("g4"), URGENTE)

    def test_preventiva_proxima_pede_atencao(self):
        PlanoPreventivo.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Revisar gerador",
            local=self.local("1º andar"),
            proxima_data_prevista=self.hoje + timedelta(days=5),
        )

        self.assertEqual(self.status("baixos"), ATENCAO)


class AtrasoDoPredioTests(BaseDoPredioTests):
    """O atraso pinta vermelho: o vencido é urgente, o que vem é atenção."""

    def test_preventiva_vencida_deixa_o_nivel_urgente(self):
        self.plano(self.local("3º andar"), dias=-1)

        self.assertEqual(self.status("baixos"), URGENTE)

    def test_preventiva_que_vence_em_dez_dias_fica_em_atencao(self):
        self.plano(self.local("3º andar"), dias=10)

        self.assertEqual(self.status("baixos"), ATENCAO)

    def test_rotina_atrasada_deixa_o_nivel_urgente(self):
        self.rotina(self.local("3º andar"), dias=-2)

        self.assertEqual(self.status("baixos"), URGENTE)

    def test_rotina_que_vence_em_dez_dias_fica_em_atencao(self):
        self.rotina(self.local("3º andar"), dias=10)

        self.assertEqual(self.status("baixos"), ATENCAO)

    def test_painel_mostra_a_preventiva_vencida(self):
        self.plano(self.local("3º andar"), dias=-1)

        resposta = self.get_predio(self.gestao)

        self.assertContains(resposta, "Preventiva vencida")

    def test_painel_mostra_a_ronda_atrasada(self):
        self.rotina(self.local("3º andar"), dias=-2)

        resposta = self.get_predio(self.gestao)

        self.assertContains(resposta, "Ronda atrasada desde")


class AlvosPendentesTests(BaseDoPredioTests):
    """A demanda que alcança vários lugares conta o que falta em cada nível."""

    def demanda_com_alvos(self, locais):
        return criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar",
            alvos=locais,
        )

    def test_alvo_pendente_conta_no_nivel_dele(self):
        self.demanda_com_alvos([self.local("3º andar"), self.local("10º andar")])

        leitura = niveis_do_predio(self.condominio, hoje=self.hoje)

        self.assertEqual(leitura.niveis["baixos"]["alvos_pendentes"], 1)
        self.assertEqual(leitura.niveis["duplex"]["alvos_pendentes"], 1)

    def test_alvo_feito_deixa_de_contar(self):
        decimo = self.local("10º andar")
        demanda = self.demanda_com_alvos([self.local("3º andar"), decimo])
        alterar_status_alvo(
            alvo=demanda.alvos.get(local=decimo),
            usuario=self.gestao,
            novo_status=StatusAlvo.FEITO,
        )

        leitura = niveis_do_predio(self.condominio, hoje=self.hoje)

        self.assertEqual(leitura.niveis["duplex"]["alvos_pendentes"], 0)
        self.assertEqual(leitura.niveis["baixos"]["alvos_pendentes"], 1)


class AndaresDoPredioTests(BaseDoPredioTests):
    """Nos níveis de andar, cada andar abre com o próprio estado."""

    def test_baixos_lista_os_andares_em_ordem(self):
        for numero in (5, 2, 8, 1):
            self.local(f"{numero}º andar")

        leitura = niveis_do_predio(self.condominio, hoje=self.hoje)

        self.assertTrue(leitura.niveis["baixos"]["por_andar"])
        self.assertEqual(
            [registro["nome"] for registro in leitura.niveis["baixos"]["locais"]],
            ["1º andar", "2º andar", "5º andar", "8º andar"],
        )

    def test_cada_andar_tem_o_proprio_status(self):
        self.local("3º andar")
        self.demanda(self.local("5º andar"), prioridade=PrioridadeDemanda.URGENTE)

        leitura = niveis_do_predio(self.condominio, hoje=self.hoje)
        por_nome = {
            registro["nome"]: registro["status"]
            for registro in leitura.niveis["baixos"]["locais"]
        }

        self.assertEqual(por_nome["5º andar"], URGENTE)
        self.assertEqual(por_nome["3º andar"], OK)
        self.assertEqual(leitura.niveis["baixos"]["status"], URGENTE)

    def test_demanda_com_alvo_pendente_aparece_no_andar(self):
        terceiro = self.local("3º andar")
        decimo = self.local("10º andar")
        criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar a fachada",
            alvos=[decimo, terceiro],
        )

        leitura = niveis_do_predio(self.condominio, hoje=self.hoje)
        registro = next(
            item
            for item in leitura.niveis["baixos"]["locais"]
            if item["nome"] == "3º andar"
        )

        self.assertIn(
            "Pintar a fachada",
            [item["titulo"] for item in registro["demandas"]],
        )


class PainelDoPredioTests(BaseDoPredioTests):
    """O painel abre com o que há em cada nível — e o morador não entra."""

    def test_painel_lista_os_equipamentos_do_nivel(self):
        local = self.local("G4 · Casa de bombas de recalque")
        Equipamento.objects.create(
            condominio=self.condominio, nome="Bomba de recalque", local=local
        )

        resposta = self.get_predio(self.gestao)

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Bomba de recalque")

    def test_morador_nao_ve_o_predio(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)

        resposta = self.get_predio(morador)

        self.assertEqual(resposta.status_code, 403)


class CustoDoPredioTests(BaseDoPredioTests):
    """A tela do prédio lê tudo em consultas fixas — nada cresce por local."""

    # A leitura agregada do prédio mais o que a requisição autenticada sempre
    # gasta — inclusive o item de menu "Chegou por e-mail" e o contador dele —
    # e o carimbo da versão, que soma sete agregados fixos (um por tabela do
    # desenho) para a tela saber se mudou — e a checagem de quem vê o link
    # "Automações" no topo, que custa uma consulta fixa. Não é um número mágico:
    # é o orçamento da tela, com a folga de uma consulta. Se a leitura passar a
    # consultar por local, este teto acusa.
    LIMITE_DE_CONSULTAS = 41

    def test_a_tela_nao_multiplica_consultas_por_local(self):
        for numero in range(1, 17):
            local = self.local(f"{numero}º andar")
            Equipamento.objects.create(
                condominio=self.condominio, nome="Extintor", local=local
            )
            self.plano(local, dias=numero - 20)
            self.rotina(local, dias=numero - 25)

        self.client.force_login(self.gestao)
        with CaptureQueriesContext(connection) as capturadas:
            resposta = self.client.get(reverse("core:predio"))

        self.assertEqual(resposta.status_code, 200)
        # A leitura agrega em memória: dezesseis andares custam o mesmo que um.
        self.assertLessEqual(len(capturadas), self.LIMITE_DE_CONSULTAS)
