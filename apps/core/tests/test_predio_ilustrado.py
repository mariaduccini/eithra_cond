"""O desenho ilustrado do prédio: o mesmo SVG na gestão e na portaria.

O que estes testes travam: a tela da gestão inclui o desenho novo, com os oito
níveis marcados em ``.marcadores``; o nível com demanda urgente acende o ponto
dele; e o elevador social com demanda corretiva aberta acende o sinal de "fora de
uso" nos dois lugares que mostram o prédio — a gestão e a portaria.
"""
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import Equipamento, LocalOperacional
from apps.condominios.constants import Papel
from apps.demandas.constants import PrioridadeDemanda
from apps.demandas.models import Demanda
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo

NIVEIS_DO_DESENHO = ("cobertura", "duplex", "baixos", "playground", "g1", "g2", "g3", "g4")


class PredioIlustradoTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Ilustrado")
        self.gestao = criar_pessoa("gestao.ilustrado@teste.com", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        self.porteiro = criar_pessoa("porteiro.ilustrado@teste.com", "Porteiro")
        criar_vinculo(self.porteiro, self.condominio, Papel.PORTEIRO)

    def _local(self, nome):
        return LocalOperacional.objects.create(condominio=self.condominio, nome=nome)

    def _demanda(
        self,
        titulo,
        local=None,
        equipamento=None,
        prioridade=PrioridadeDemanda.NORMAL,
        fora_de_uso=False,
    ):
        return Demanda.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo=titulo,
            prioridade=prioridade,
            local=local,
            equipamento=equipamento,
            fora_de_uso=fora_de_uso,
        )

    def _gestao(self):
        self.client.force_login(self.gestao)
        return self.client.get(reverse("core:predio"))

    def _portaria(self):
        self.client.force_login(self.porteiro)
        return self.client.get(
            reverse("portaria:predio_agora"),
            {"condominio": str(self.condominio.pk), "formato": "json"},
        )

    def test_gestao_traz_o_desenho_com_os_oito_niveis(self):
        resposta = self._gestao()

        self.assertEqual(resposta.status_code, 200)
        conteudo = resposta.content.decode()
        self.assertIn('class="marcadores-status"', conteudo)
        for chave in NIVEIS_DO_DESENHO:
            self.assertIn('data-nivel="%s"' % chave, conteudo)
        self.assertEqual(conteudo.count('class="ponto ponto-'), len(NIVEIS_DO_DESENHO))

    def test_nivel_urgente_acende_o_ponto_no_marcador(self):
        self._demanda(
            "Trocar a bomba",
            local=self._local("3º andar"),
            prioridade=PrioridadeDemanda.URGENTE,
        )

        conteudo = self._gestao().content.decode()

        self.assertIn('class="ponto ponto-urgente" data-nivel="baixos"', conteudo)

    def test_elevador_social_parado_acende_o_sinal(self):
        equipamento = Equipamento.objects.create(
            condominio=self.condominio, nome="Elevador social"
        )
        self._demanda("Elevador social parado", equipamento=equipamento, fora_de_uso=True)

        gestao = self._gestao().content.decode()
        self.assertIn('data-sinal="elevador-social"', gestao)
        self.assertNotIn('data-sinal="elevador-social" visibility="hidden"', gestao)

        leitura = self._portaria().json()
        sinais = {item["sinal"] for item in leitura["resumo"]["fora_de_uso"]}
        self.assertIn("elevador-social", sinais)
