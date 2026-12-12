"""O prédio agora, na portaria: quem está dentro, quem se espera e as encomendas.

O que estes testes travam: o acesso aberto contando no andar certo e deixando de
contar quando há saída; a encomenda esperando retirada e a liberação permanente
que vale hoje aparecendo como esperado; a leitura que sai em JSON nunca trazendo
o nome do morador nem o documento; e quem não opera nem gere a portaria não lendo
o desenho.
"""
from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comunidade.tests import apoio as comunidade_apoio
from apps.condominios.constants import Papel
from apps.portaria.constants import InstrucaoChegada, RelacaoLiberado
from apps.portaria.models import LiberacaoPermanente
from apps.portaria.tests import apoio


class PredioAgoraTests(TestCase):
    def setUp(self):
        self.condominio = apoio.criar_condominio()
        self.porteiro = apoio.criar_pessoa("porteiro.agora@teste.com", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.sindica = apoio.criar_pessoa("sindica.agora@teste.com", "Síndica")
        apoio.criar_vinculo(self.sindica, self.condominio, papel=Papel.SINDICA)

    def _unidade(self, identificador):
        return comunidade_apoio.criar_unidade(
            self.condominio, identificador=identificador
        )

    def _json(self, usuario=None):
        self.client.force_login(usuario or self.porteiro)
        return self.client.get(
            reverse("portaria:predio_agora"),
            {"condominio": str(self.condominio.pk), "formato": "json"},
        )

    # -- Quem está dentro ---------------------------------------------------

    def test_acesso_aberto_conta_no_andar(self):
        unidade = self._unidade("1202")
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            unidade=unidade,
            tipo_acesso="prestador",
        )

        leitura = self._json().json()

        self.assertEqual(leitura["niveis"]["duplex:12"]["dentro"], 1)
        self.assertEqual(leitura["resumo"]["dentro"], 1)

    def test_acesso_com_saida_nao_conta(self):
        unidade = self._unidade("1202")
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            unidade=unidade,
            tipo_acesso="prestador",
            saida_em=timezone.localtime(),
        )

        leitura = self._json().json()

        self.assertEqual(leitura["niveis"].get("duplex:12", {}).get("dentro", 0), 0)
        self.assertEqual(leitura["resumo"]["dentro"], 0)

    # -- A encomenda que espera retirada ------------------------------------

    def test_encomenda_esperando_conta_no_andar(self):
        unidade = self._unidade("802")
        apoio.criar_acesso(
            self.condominio,
            self.porteiro,
            unidade=unidade,
            tipo_acesso="correios",
            nome="Caixa",
        )

        leitura = self._json().json()

        self.assertEqual(leitura["niveis"]["baixos:8"]["encomendas"], 1)
        self.assertEqual(leitura["niveis"]["baixos:8"]["dentro"], 0)
        self.assertEqual(leitura["resumo"]["encomendas"], 1)

    # -- A liberação permanente do 60 ---------------------------------------

    def test_liberacao_que_vale_hoje_aparece_como_esperado(self):
        unidade = self._unidade("401")
        LiberacaoPermanente.objects.create(
            condominio=self.condominio,
            unidade=unidade,
            nome="Maria Diarista",
            relacao=RelacaoLiberado.DIARISTA,
            valido_ate=timezone.localdate() + timedelta(days=30),
            instrucao_chegada=InstrucaoChegada.SOBE_SEM_INTERFONAR,
            criado_por=self.sindica,
        )

        leitura = self._json().json()

        esperados = leitura["niveis"]["baixos:4"]["esperados"]
        self.assertEqual(len(esperados), 1)
        self.assertEqual(esperados[0]["rotulo"], "Maria Diarista")

    # -- O desenho não mostra quem mora onde --------------------------------

    def test_json_nao_traz_nome_de_morador_nem_documento(self):
        unidade = self._unidade("1202")
        morador = comunidade_apoio.criar_pessoa_da_comunidade(
            self.condominio, nome="Fulana Moradora", documento="52998224725"
        )
        comunidade_apoio.criar_vinculo_pessoa_unidade(
            self.condominio, morador, unidade
        )
        apoio.criar_acesso(
            self.condominio, self.porteiro, unidade=unidade, tipo_acesso="prestador"
        )

        resposta = self._json()
        corpo = resposta.content.decode()

        self.assertNotIn("Fulana Moradora", corpo)
        self.assertNotIn("52998224725", corpo)
        # Por campo: a unidade do nível tem só o rótulo e o endereço da ficha.
        for bloco in resposta.json()["niveis"].values():
            for item in bloco["unidades"]:
                self.assertEqual(set(item), {"rotulo", "url"})

    # -- Quem lê o desenho --------------------------------------------------

    def test_quem_opera_e_quem_gerencia_leem_o_json(self):
        self.assertEqual(self._json(self.porteiro).status_code, 200)
        self.assertEqual(self._json(self.sindica).status_code, 200)

    def test_morador_e_operacional_nao_leem_o_json(self):
        morador = apoio.criar_pessoa("morador.agora@teste.com", "Morador")
        apoio.criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        operacional = apoio.criar_pessoa("operacional.agora@teste.com", "Operacional")
        apoio.criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)

        self.assertIn(self._json(morador).status_code, (403, 404))
        self.assertIn(self._json(operacional).status_code, (403, 404))
