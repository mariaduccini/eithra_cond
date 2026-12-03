"""A empresa não é a pessoa, e o lugar da ocorrência sai do título.

Duas leituras erradas que a portaria pagava caro:

* "chegou o técnico da Atlas" virava uma pessoa chamada Atlas — a empresa
  entrava no campo de pessoa. Agora a empresa é a Atlas, a pessoa fica vazia, e
  o nome dito com um erro ("da Atlass") ainda casa com o cadastro.
* "vazamento no hall do 7º" criava a demanda sem local, ou com o lugar no
  título. Agora o lugar vira campo da demanda e o título é só o problema.

Nada disto inventa cadastro nem chama a IA de fora: o lugar sai do cadastro
deste condomínio, e a ajuda de IA só é consultada quando ela é local.
"""
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.cadastros.tests import apoio as cadastros_apoio
from apps.condominios.constants import Papel
from apps.portaria import interpretacao, views
from apps.portaria.tests import apoio


class EmpresaNaoEhPessoaTests(TestCase):
    """Um condomínio com a Atlas no cadastro de fornecedores."""

    def setUp(self):
        self.condominio = apoio.criar_condominio("Alpha")
        cadastros_apoio.criar_fornecedor(
            self.condominio,
            nome_razao_social="Atlas Elevadores Ltda.",
            nome_fantasia="Atlas",
        )

    def _ler(self, fala):
        return interpretacao.interpretar(fala, condominio=self.condominio)

    def test_tecnico_da_atlas_e_empresa_e_nao_pessoa(self):
        leitura = self._ler("chegou o técnico da Atlas")

        self.assertEqual(leitura.entidade("empresa").valor, "Atlas")
        self.assertNotIn("pessoa", leitura.entidades)

    def test_atlass_com_um_erro_casa_com_a_atlas(self):
        leitura = self._ler("chegou o técnico da Atlass")

        self.assertEqual(leitura.entidade("empresa").valor, "Atlas")
        self.assertNotIn("pessoa", leitura.entidades)

    def test_nome_proprio_continua_sendo_pessoa_com_a_empresa(self):
        leitura = self._ler("chegou João da Atlas")

        self.assertEqual(leitura.entidade("pessoa").valor, "João")
        self.assertEqual(leitura.entidade("empresa").valor, "Atlas")


class LocalDaOcorrenciaTests(TestCase):
    """Um condomínio com o Hall do 7º e duas garagens no cadastro."""

    def setUp(self):
        self.condominio = apoio.criar_condominio("Beta")
        cadastros_apoio.criar_local(self.condominio, nome="Hall do 7º andar")
        cadastros_apoio.criar_local(self.condominio, nome="Garagem G1")
        cadastros_apoio.criar_local(self.condominio, nome="Garagem G2")

    def test_hall_do_setimo_vira_local_e_sai_do_titulo(self):
        dados = views._dados_da_ocorrencia(
            "vazamento no hall do 7º", self.condominio
        )

        self.assertEqual(dados["local"], "Hall do 7º andar")
        self.assertEqual(dados["titulo"], "Vazamento")
        self.assertEqual(dados["candidatos"], [])

    def test_garagem_ambigua_devolve_os_dois_candidatos(self):
        dados = views._dados_da_ocorrencia(
            "lâmpada queimada na garagem", self.condominio
        )

        nomes = sorted(c["nome"] for c in dados["candidatos"])
        self.assertEqual(nomes, ["Garagem G1", "Garagem G2"])
        self.assertEqual(dados["local"], "")
        self.assertEqual(dados["titulo"], "Lâmpada queimada")

    def test_unidade_citada_nao_vai_para_o_titulo(self):
        dados = views._dados_da_ocorrencia("barulho no apto 104", self.condominio)

        self.assertNotIn("104", dados["titulo"])


class CandidatosNaTelaTests(TestCase):
    """Os candidatos de lugar aparecem em botões na confirmação."""

    def setUp(self):
        self.condominio = apoio.criar_condominio("Gama")
        self.porteiro = apoio.criar_pessoa("portaria@teste.com", "Porteiro")
        apoio.criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(self.porteiro)
        cadastros_apoio.criar_local(self.condominio, nome="Garagem G1")
        cadastros_apoio.criar_local(self.condominio, nome="Garagem G2")

    def test_dois_lugares_viram_botoes_de_escolha(self):
        resposta = self.client.post(
            reverse("portaria:interpretar"),
            {
                "condominio": str(self.condominio.pk),
                "relato": "lâmpada queimada na garagem",
            },
        )

        html = resposta.content.decode()
        self.assertIn('name="local"', html)
        self.assertIn("Garagem G1", html)
        self.assertIn("Garagem G2", html)


class IpaSoLocalTests(TestCase):
    """A fala da portaria só vai à IA quando o endereço é da própria máquina."""

    def setUp(self):
        self.condominio = apoio.criar_condominio("Delta")
        cadastros_apoio.criar_local(self.condominio, nome="Hall do 7º andar")

    @override_settings(
        EITHRA_INSPETOR_BASE_URL="https://api.exemplo.com",
        EITHRA_INSPETOR_MODEL="modelo",
    )
    def test_endereco_de_nuvem_nao_chama_a_ia(self):
        with patch("apps.governanca.importacao.ler_com_ia") as chamada:
            dados = views._dados_da_ocorrencia("cheiro de gás", self.condominio)

        chamada.assert_not_called()
        self.assertEqual(dados["candidatos"], [])

    @override_settings(
        EITHRA_INSPETOR_BASE_URL="http://127.0.0.1:11434",
        EITHRA_INSPETOR_MODEL="modelo",
    )
    def test_endereco_local_permite_a_consulta(self):
        with patch(
            "apps.governanca.importacao.ler_com_ia", return_value=None
        ) as chamada:
            views._dados_da_ocorrencia("cheiro de gás", self.condominio)

        chamada.assert_called_once()
