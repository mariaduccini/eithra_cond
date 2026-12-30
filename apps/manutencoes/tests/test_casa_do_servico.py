"""A casa de cada serviço: onde ele abre, e a lista que deixou de existir.

Todo serviço tem um lugar de onde se lê o assunto inteiro: a demanda que o
pediu, a atividade programada que o gerou, o plano que o prevê — ou, quando não
há nada disso, a própria ficha. A lista de manutenções saiu do ar; os endereços
antigos só redirecionam. Nada aqui depende de rede.
"""
from datetime import date

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests import apoio as cadastros_apoio
from apps.condominios.constants import Papel
from apps.demandas.constants import OrigemDemanda
from apps.demandas.models import Demanda
from apps.manutencoes.casa import casa_do_servico
from apps.manutencoes.constants import FrequenciaUnidade
from apps.manutencoes.models import Manutencao
from apps.manutencoes.services import (
    criar_manutencao,
    criar_plano_preventivo,
    gerar_ocorrencia_preventiva,
)
from apps.manutencoes.tests.apoio import (
    criar_condominio,
    criar_demanda,
    criar_pessoa,
    criar_vinculo,
)
from apps.portaria.tests import apoio as portaria_apoio
from apps.rotinas.models import ExecucaoRotina, RotinaRecorrente


class BaseDaCasaDoServico(TestCase):
    """Um condomínio com a gestão dentro, para ler a casa de cada serviço."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        # O plano preventivo é acompanhado pela Administradora do condomínio.
        self.administradora = criar_pessoa("adm@exemplo.test", "Administradora")
        criar_vinculo(self.administradora, self.condominio, papel=Papel.ADMINISTRADORA)
        self.client.force_login(self.gestao)

    def _servico(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Serviço de teste",
        }
        base.update(campos)
        return criar_manutencao(**base)


class CasaDoServicoTests(BaseDaCasaDoServico):
    """casa_do_servico diz onde cada serviço mora, na ordem das decisões."""

    def test_com_demanda_mora_na_demanda(self):
        demanda = criar_demanda(
            self.condominio, self.gestao, titulo="Vazamento no subsolo"
        )
        servico = self._servico(demanda_origem=demanda)

        casa = casa_do_servico(servico)

        self.assertEqual(casa["tipo"], "demanda")
        self.assertEqual(casa["url"], reverse("demandas:detalhe", args=[demanda.pk]))
        self.assertEqual(casa["rotulo"], "Demanda: Vazamento no subsolo")

    def test_gerada_por_atividade_mora_na_execucao(self):
        rotina = RotinaRecorrente.objects.create(
            condominio=self.condominio,
            titulo="Limpeza da caixa",
            data_inicio=date(2026, 1, 10),
            criado_por=self.gestao,
        )
        servico = self._servico()
        execucao = ExecucaoRotina.objects.create(
            rotina=rotina,
            condominio=self.condominio,
            data_prevista=date(2026, 1, 10),
            manutencao_gerada=servico,
        )

        casa = casa_do_servico(servico)

        self.assertEqual(casa["tipo"], "atividade")
        self.assertEqual(casa["url"], reverse("rotinas:execucao", args=[execucao.pk]))
        self.assertEqual(casa["rotulo"], "Atividade: Limpeza da caixa")

    def test_so_com_plano_mora_nos_planos(self):
        plano = criar_plano_preventivo(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Revisão do reservatório",
            frequencia_unidade=FrequenciaUnidade.MESES,
            frequencia_intervalo=1,
            proxima_data_prevista=date(2026, 2, 1),
        )
        servico = gerar_ocorrencia_preventiva(plano=plano, usuario=self.gestao)

        casa = casa_do_servico(servico)

        self.assertEqual(casa["tipo"], "plano")
        self.assertEqual(casa["url"], reverse("manutencoes:planos"))
        self.assertEqual(casa["rotulo"], "Plano: Revisão do reservatório")

    def test_avulsa_mora_na_propria_ficha(self):
        servico = self._servico()

        casa = casa_do_servico(servico)

        self.assertEqual(casa["tipo"], "avulso")
        self.assertEqual(casa["url"], reverse("manutencoes:detalhe", args=[servico.pk]))
        self.assertEqual(casa["rotulo"], "Serviço avulso")


class RedirecionamentoDAListaTests(BaseDaCasaDoServico):
    """A lista de manutenções deixou de existir: cada endereço antigo redireciona."""

    def test_listagem_com_demanda_leva_a_demanda(self):
        demanda = criar_demanda(
            self.condominio, self.gestao, titulo="Vazamento no subsolo"
        )

        resposta = self.client.get(
            reverse("manutencoes:listagem"), {"demanda": demanda.pk}
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(resposta.url, reverse("demandas:detalhe", args=[demanda.pk]))

    def test_listagem_sem_parametro_leva_as_demandas(self):
        resposta = self.client.get(reverse("manutencoes:listagem"))

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(resposta.url, reverse("demandas:listagem"))


class FichaDoServicoTests(BaseDaCasaDoServico):
    """A ficha mostra de onde veio o serviço, com o link de volta à casa."""

    def test_ficha_com_demanda_mostra_o_link_da_casa(self):
        demanda = criar_demanda(
            self.condominio, self.gestao, titulo="Vazamento no subsolo"
        )
        servico = self._servico(demanda_origem=demanda)

        resposta = self.client.get(reverse("manutencoes:detalhe", args=[servico.pk]))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, f"Demanda: {demanda.titulo}")
        self.assertEqual(resposta.context["casa"]["tipo"], "demanda")


class PortariaAbreDemandaTests(TestCase):
    """A portaria não cria mais serviço solto: a visita de prestador abre demanda."""

    RELATO = (
        "O prestador de serviço da Atlas esteve hoje no condomínio para "
        "consertar o elevador social."
    )

    def setUp(self):
        self.condominio = portaria_apoio.criar_condominio()
        self.sindica = portaria_apoio.criar_pessoa("sindica@teste.com", "Síndica")
        portaria_apoio.criar_vinculo(
            self.sindica, self.condominio, papel=Papel.SINDICA
        )
        self.client.force_login(self.sindica)
        local = portaria_apoio.criar_local(self.condominio, nome="Casa de máquinas")
        cadastros_apoio.criar_fornecedor(
            self.condominio,
            nome_razao_social="Atlas Elevadores Ltda.",
            nome_fantasia="Atlas",
        )
        self.elevador = cadastros_apoio.criar_equipamento(
            self.condominio, nome="Elevador social", local=local
        )

    def test_registrar_manutencao_cria_demanda_e_nao_servico(self):
        resposta = self.client.post(
            reverse("portaria:registrar_manutencao"),
            {"condominio": str(self.condominio.pk), "relato": self.RELATO},
        )

        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(Manutencao.objects.count(), 0)
        demanda = Demanda.objects.get()
        self.assertEqual(demanda.equipamento_id, self.elevador.pk)
        self.assertEqual(demanda.origem, OrigemDemanda.PORTARIA)
        self.assertFalse(demanda.fora_de_uso)
