"""CR1 — duas correções de privacidade da revisão dos 64 commits da fila.

1. A fala da portaria nunca vai à IA externa. O relato traz nome de visitante,
   morador e funcionário; a leitura de Demandas que a portaria chamava podia
   alcançar ``llm.pedir_json`` (OpenAI por padrão). Aqui a ocorrência é
   registrada só pelas regras, e a ajuda semântica é a IA local da portaria —
   quando o endereço é da própria máquina.

2. A prestação de contas dos moradores não mostra nome de pessoa nem de
   fornecedor. O lançamento passa a exibir só o rótulo do grupo do balanço, e
   quem não responde pelo balanço nunca recebe a versão do conselho — nem com
   ``?versao=conselho``.
"""
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse

from apps.balancos import prestacao
from apps.balancos.categorias import CategoriaEithra
from apps.balancos.constants import VersaoDaPrestacao
from apps.balancos.tests.apoio import (
    criar_balanco_confirmado,
    criar_pessoa,
    criar_vinculo,
    linha_de_despesa,
)
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio
from apps.demandas.constants import OrigemDemanda
from apps.demandas.models import Demanda
from apps.portaria import views as portaria_views
from apps.portaria.tests import apoio as portaria_apoio


class PortariaSemIaExternaTests(TestCase):
    """A ocorrência da portaria nasce sem nunca chamar a IA externa."""

    def setUp(self):
        self.usuario = portaria_apoio.criar_pessoa("porteiro@teste.com", "Porteiro")
        self.condominio = portaria_apoio.criar_condominio()
        portaria_apoio.criar_vinculo(self.usuario, self.condominio, papel=Papel.PORTEIRO)
        self.client.force_login(self.usuario)
        portaria_apoio.criar_local(self.condominio, nome="Hall do 7º andar")

    def test_registrar_ocorrencia_nao_chama_a_ia_externa(self):
        relato = "vazamento no hall do 7º, avisado pelo João do 104"

        with mock.patch(
            "apps.core.llm.pedir_json",
            side_effect=AssertionError("a portaria não pode chamar a IA externa"),
        ) as externa:
            lido = self.client.post(
                reverse("portaria:interpretar"),
                {"condominio": str(self.condominio.pk), "relato": relato},
            )
            self.assertEqual(lido.status_code, 200)
            self.assertContains(lido, 'name="acao" value="ocorrencia"')

            criado = self.client.post(
                reverse("portaria:confirmar"),
                {
                    "condominio": str(self.condominio.pk),
                    "relato": relato,
                    "acao": "ocorrencia",
                },
            )

        externa.assert_not_called()
        self.assertEqual(criado.status_code, 302)
        demanda = Demanda.objects.get()
        self.assertEqual(demanda.origem, OrigemDemanda.PORTARIA)
        self.assertEqual(demanda.criado_por_id, self.usuario.pk)

    @override_settings(
        EITHRA_INSPETOR_BASE_URL="http://127.0.0.1:11434",
        EITHRA_INSPETOR_MODEL="modelo",
    )
    def test_ajuda_local_e_usada_quando_o_endereco_e_local(self):
        portaria_apoio.criar_local(self.condominio, nome="Salão de festas")

        with mock.patch(
            "apps.governanca.importacao.ler_com_ia",
            return_value={"local_texto": "Salão de festas"},
        ) as local:
            dados = portaria_views._dados_da_ocorrencia(
                "teve um problema lá embaixo, avisado pelo João do 104",
                self.condominio,
            )

        local.assert_called_once()
        self.assertEqual(dados["local"], "Salão de festas")

    @override_settings(
        EITHRA_INSPETOR_BASE_URL="https://api.exemplo.com",
        EITHRA_INSPETOR_MODEL="modelo",
    )
    def test_endereco_de_nuvem_nao_consulta_nem_externa_nem_local(self):
        with mock.patch("apps.core.llm.pedir_json") as externa:
            with mock.patch("apps.governanca.importacao.ler_com_ia") as local:
                portaria_views._dados_da_ocorrencia(
                    "cheiro de gás na garagem", self.condominio
                )

        externa.assert_not_called()
        local.assert_not_called()


def _com_categorias(balanco, *categorias):
    """Escreve as categorias agregadas no estado validado do mês confirmado."""
    dados = balanco.dados_validados
    dados["leitura"]["categorias"] = list(categorias)
    balanco.dados_validados = dados
    balanco.save(update_fields=["dados_validados"])
    return balanco


class PrestacaoMoradoresSemNomeTests(TestCase):
    """A versão dos moradores não mostra nome de pessoa, nota nem fornecedor."""

    def setUp(self):
        self.pessoa = criar_pessoa("sindica@example.com", nome="Síndica de Teste")
        self.condominio = Condominio.objects.create(nome="Condomínio Eithra")
        criar_vinculo(self.pessoa, self.condominio, papel=Papel.SINDICA)

    def _balanco_com_nomes(self):
        jardim = linha_de_despesa(
            "Manutenção Jardim - Davi Gomes dos Santos - NF.: 7",
            "800.00",
            fornecedor="Davi Gomes dos Santos",
        )
        jardim["categoria_original"] = "Manutenção de jardim"
        jardim["categoria_eithra"] = CategoriaEithra.MANUTENCAO
        limpeza = linha_de_despesa(
            "Reembolso Bruna", "200.00", fornecedor="Bruna da Silva"
        )
        limpeza["categoria_original"] = "Material de limpeza"
        limpeza["categoria_eithra"] = CategoriaEithra.MANUTENCAO
        balanco = criar_balanco_confirmado(
            self.condominio, self.pessoa, jardim, limpeza
        )
        return _com_categorias(
            balanco, {"categoria": CategoriaEithra.MANUTENCAO, "total": "1000.00"}
        )

    def test_versao_moradores_mostra_so_o_grupo_do_balanco(self):
        balanco = self._balanco_com_nomes()

        moradores = prestacao.montar_prestacao(
            balanco, versao=VersaoDaPrestacao.MORADORES
        )

        descricoes = {
            linha["descricao"]
            for linha in moradores["categorias"][0]["lancamentos"]
        }
        self.assertEqual(descricoes, {"Manutenção de jardim", "Material de limpeza"})
        for linha in moradores["categorias"][0]["lancamentos"]:
            self.assertEqual(linha["fornecedor"], "")
        texto = str(moradores["categorias"])
        self.assertNotIn("Davi", texto)
        self.assertNotIn("Bruna", texto)
        self.assertNotIn("NF", texto)

    def test_versao_conselho_continua_com_historico_e_fornecedor(self):
        balanco = self._balanco_com_nomes()

        conselho = prestacao.montar_prestacao(
            balanco, versao=VersaoDaPrestacao.CONSELHO
        )

        texto = str(conselho["categorias"])
        self.assertIn("Davi Gomes dos Santos", texto)
        self.assertIn("NF.: 7", texto)


class PrestacaoDaVersaoNaTelaTests(TestCase):
    """A versão mostrada é decidida pelo vínculo, nunca pelo endereço."""

    def setUp(self):
        self.pessoa = criar_pessoa("sindica@example.com", nome="Síndica de Teste")
        self.condominio = Condominio.objects.create(nome="Condomínio Eithra")
        criar_vinculo(self.pessoa, self.condominio, papel=Papel.SINDICA)

    def test_sem_gestao_recebe_a_versao_moradores_mesmo_pedindo_conselho(self):
        balanco = criar_balanco_confirmado(self.condominio, self.pessoa)
        morador = criar_pessoa("morador@example.com", nome="Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)
        self.client.force_login(morador)

        with mock.patch(
            "apps.balancos.views._balanco_autorizado", return_value=balanco
        ):
            resposta = self.client.get(
                reverse("balancos:prestacao_de_contas", args=[balanco.pk]),
                {"versao": VersaoDaPrestacao.CONSELHO},
            )

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "versão Moradores")

    def test_gestao_continua_recebendo_a_versao_do_conselho(self):
        balanco = criar_balanco_confirmado(self.condominio, self.pessoa)
        self.client.force_login(self.pessoa)

        resposta = self.client.get(
            reverse("balancos:prestacao_de_contas", args=[balanco.pk]),
            {"versao": VersaoDaPrestacao.CONSELHO},
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "versão Conselho")
