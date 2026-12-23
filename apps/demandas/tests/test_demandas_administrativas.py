"""Demandas administrativas: o que se resolve no escritório, não no prédio.

A demanda operacional continua o que sempre foi — o prédio e a sua gente. A
administrativa é a que se resolve no escritório: cobrar, contratar, segurar,
documentar, reunir, tratar de gente. Ela não tem lugar no prédio: nunca pergunta
local nem equipamento, não entra no mapa e nasce oculta ao morador. Estes testes
prendem o que o lote prometeu — a leitura por palavras, a fala que diz a quem a
demanda pertence, os chips com "Ninguém", o recorte da lista, a página pública e
a leitura que não gasta IA no assunto de escritório.
"""
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.comunidade.tests.apoio import criar_pessoa_da_comunidade
from apps.condominios.constants import Papel
from apps.core.predio import niveis_do_predio
from apps.demandas import derivacao, interpretacao
from apps.demandas.constants import AreaDemanda, TipoAdministrativo
from apps.demandas.models import AcompanhamentoMorador, Demanda
from apps.demandas.services import (
    ErroDeDemanda,
    criar_demanda,
    definir_visibilidade_para_morador,
)
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)

RELATO_DE_COBRANCA = "Preciso cobrar a taxa do morador inadimplente."


class LeituraAdministrativaTests(SimpleTestCase):
    """A palavra do relato é o que sustenta o assunto de escritório."""

    def test_a_palavra_de_escritorio_marca_a_area_e_o_assunto(self):
        leitura = derivacao.interpretar(RELATO_DE_COBRANCA)

        self.assertTrue(leitura.e_administrativa)
        self.assertEqual(leitura.area_demanda.valor, AreaDemanda.ADMINISTRATIVA)
        self.assertEqual(
            leitura.tipo_administrativo.valor, TipoAdministrativo.FINANCEIRO_COBRANCA
        )

    def test_a_ordem_decide_o_empate_do_assunto(self):
        # "renovar" é contrato; "apólice" é seguro, e o seguro vem antes. O
        # assunto fica com a palavra mais específica, não com a primeira que
        # aparece no texto.
        leitura = derivacao.interpretar("Vamos renovar a apólice do seguro do prédio.")

        self.assertTrue(leitura.e_administrativa)
        self.assertEqual(leitura.tipo_administrativo.valor, TipoAdministrativo.SEGUROS)

    def test_sem_palavra_de_escritorio_a_demanda_e_do_predio(self):
        leitura = derivacao.interpretar("O portão está fazendo barulho quando abre.")

        self.assertFalse(leitura.e_administrativa)
        self.assertFalse(leitura.area_demanda.existe)

    def test_a_fala_diz_a_quem_a_demanda_pertence(self):
        casos = (
            ("Deixa comigo que eu resolvo.", "eu"),
            ("Isso é com a administradora.", "administradora"),
            ("Repassa para a supervisão.", "supervisao"),
        )
        for relato, esperado in casos:
            with self.subTest(relato=relato):
                self.assertEqual(derivacao.alvo_do_responsavel_no_relato(relato), esperado)

    def test_a_leitura_sem_fala_nao_inventa_responsavel(self):
        self.assertEqual(
            derivacao.alvo_do_responsavel_no_relato("O portão parou."), ""
        )


class LeituraAdministrativaComCadastroTests(TestCase):
    """O escritório não monta lugar nem equipamento — e não gasta IA."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.local = criar_local(cls.condominio, "Portão da garagem")

    def test_o_escritorio_nao_monta_local_nem_equipamento(self):
        # O mesmo lugar que a leitura operacional reconhece é ignorado quando o
        # relato é de escritório: não há pergunta de lugar a ser feita.
        do_predio = derivacao.interpretar(
            "O portão da garagem está travando.", condominio=self.condominio
        )
        self.assertEqual(do_predio.local, self.local)

        do_escritorio = derivacao.interpretar(
            "Preciso de orçamento para o portão da garagem.",
            condominio=self.condominio,
        )
        self.assertTrue(do_escritorio.e_administrativa)
        self.assertIsNone(do_escritorio.local)
        self.assertIsNone(do_escritorio.equipamento)

    def test_a_interpretacao_nao_gasta_ia_no_assunto_de_escritorio(self):
        with patch("apps.demandas.interpretacao.llm.pedir_json") as pedir:
            leitura = interpretacao.interpretar(
                RELATO_DE_COBRANCA, condominio=self.condominio
            )

        pedir.assert_not_called()
        self.assertTrue(leitura.e_administrativa)


class VisibilidadeParaMoradorTests(TestCase):
    """Quem o morador pode ver — e o que nunca aparece, nem revelado."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def _demanda(self, area=AreaDemanda.OPERACIONAL, tipo_administrativo=None):
        return criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Demanda de teste",
            area=area,
            tipo_administrativo=tipo_administrativo,
        )

    def test_a_operacional_aparece_para_o_morador(self):
        demanda = self._demanda()

        self.assertTrue(demanda.pode_aparecer_para_morador)

    def test_a_administrativa_nasce_oculta(self):
        demanda = self._demanda(AreaDemanda.ADMINISTRATIVA, TipoAdministrativo.SEGUROS)

        self.assertFalse(demanda.visivel_para_morador)
        self.assertFalse(demanda.pode_aparecer_para_morador)

    def test_a_sindica_revela_o_assunto_de_interesse_geral(self):
        demanda = self._demanda(AreaDemanda.ADMINISTRATIVA, TipoAdministrativo.SEGUROS)

        definir_visibilidade_para_morador(
            demanda=demanda, usuario=self.gestao, visivel=True
        )
        demanda.refresh_from_db()

        self.assertTrue(demanda.pode_aparecer_para_morador)

    def test_cobranca_e_pessoal_nunca_aparecem(self):
        for tipo in (
            TipoAdministrativo.FINANCEIRO_COBRANCA,
            TipoAdministrativo.PESSOAL,
        ):
            with self.subTest(tipo=tipo):
                demanda = self._demanda(AreaDemanda.ADMINISTRATIVA, tipo)
                self.assertFalse(demanda.pode_aparecer_para_morador)

    def test_revelar_o_que_e_sempre_oculto_e_erro(self):
        demanda = self._demanda(
            AreaDemanda.ADMINISTRATIVA, TipoAdministrativo.FINANCEIRO_COBRANCA
        )

        with self.assertRaises(ErroDeDemanda):
            definir_visibilidade_para_morador(
                demanda=demanda, usuario=self.gestao, visivel=True
            )


class RegistroAdministrativoTests(TestCase):
    """O relato de escritório vira demanda administrativa pelo fluxo de sempre."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _registrar(self, relato):
        return self.client.post(
            reverse("demandas:criar"),
            {"condominio": str(self.condominio.pk), "relato": relato},
        )

    def test_o_relato_de_escritorio_vira_demanda_administrativa(self):
        self._registrar(RELATO_DE_COBRANCA)

        demanda = Demanda.objects.get()
        self.assertEqual(demanda.area, AreaDemanda.ADMINISTRATIVA)
        self.assertEqual(
            demanda.tipo_administrativo, TipoAdministrativo.FINANCEIRO_COBRANCA
        )
        self.assertIsNone(demanda.local)
        self.assertFalse(demanda.pode_aparecer_para_morador)

    def test_o_relato_do_predio_continua_operacional(self):
        self._registrar("O portão está fazendo barulho quando abre.")

        demanda = Demanda.objects.get()
        self.assertEqual(demanda.area, AreaDemanda.OPERACIONAL)
        self.assertIsNone(demanda.tipo_administrativo)


class ResponsavelPelaFalaTests(TestCase):
    """Os chips de responsável e a escolha de não apontar ninguém."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Demanda de teste",
        )

    def _chips(self):
        resposta = self.client.get(
            reverse("demandas:detalhe", args=[self.demanda.pk])
        )
        self.assertEqual(resposta.status_code, 200)
        return {chip["alvo"] for chip in resposta.context["acoes_rapidas"]["responsaveis"]}

    def test_os_chips_incluem_ninguem(self):
        self.assertIn("ninguem", self._chips())

    def test_ninguem_tira_o_responsavel(self):
        self.demanda.responsavel = self.gestao
        self.demanda.save(update_fields=["responsavel"])

        resposta = self.client.post(
            reverse("demandas:mudar_responsavel", args=[self.demanda.pk]),
            {"alvo": "ninguem"},
        )

        self.assertEqual(resposta.status_code, 302)
        self.demanda.refresh_from_db()
        self.assertIsNone(self.demanda.responsavel)


class AcompanhamentoPublicoTests(TestCase):
    """O link do morador não abre a demanda que ele não pode ver."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.morador = criar_pessoa_da_comunidade(cls.condominio, nome="Morador")

    def _com_link(self, area, tipo_administrativo=None):
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Demanda de teste",
            area=area,
            tipo_administrativo=tipo_administrativo,
        )
        acompanhamento = AcompanhamentoMorador.objects.create(
            demanda=demanda, pessoa=self.morador, criado_por=self.gestao
        )
        return demanda, acompanhamento

    def _url(self, acompanhamento):
        return reverse("demandas:acompanhar_publico", args=[acompanhamento.token])

    def test_o_assunto_sempre_oculto_nao_abre_no_link(self):
        _, acompanhamento = self._com_link(
            AreaDemanda.ADMINISTRATIVA, TipoAdministrativo.FINANCEIRO_COBRANCA
        )

        self.assertEqual(self.client.get(self._url(acompanhamento)).status_code, 404)

    def test_a_administrativa_oculta_nao_abre_no_link(self):
        _, acompanhamento = self._com_link(
            AreaDemanda.ADMINISTRATIVA, TipoAdministrativo.SEGUROS
        )
        self.assertEqual(self.client.get(self._url(acompanhamento)).status_code, 404)

        definir_visibilidade_para_morador(
            demanda=acompanhamento.demanda, usuario=self.gestao, visivel=True
        )
        self.assertEqual(self.client.get(self._url(acompanhamento)).status_code, 200)

    def test_a_operacional_abre_no_link(self):
        _, acompanhamento = self._com_link(AreaDemanda.OPERACIONAL)

        self.assertEqual(self.client.get(self._url(acompanhamento)).status_code, 200)


class FiltroPorAreaTests(TestCase):
    """O primeiro recorte da lista: o prédio ou o escritório."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _demanda(self, titulo, area=AreaDemanda.OPERACIONAL):
        return criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo=titulo,
            area=area,
        )

    def test_o_filtro_recorta_a_lista(self):
        self._demanda("Portão travado")
        self._demanda("Cobrança do bloco B", area=AreaDemanda.ADMINISTRATIVA)

        resposta = self.client.get(
            reverse("demandas:listagem"), {"area": AreaDemanda.ADMINISTRATIVA}
        )

        titulos = [linha["titulo"] for linha in resposta.context["demandas"]]
        self.assertEqual(titulos, ["Cobrança do bloco B"])


class MapaDoPredioTests(TestCase):
    """O mapa é do prédio: a demanda de escritório não tem nível que a mostre."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def test_a_administrativa_nao_entra_no_mapa(self):
        criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Cobrança do bloco B",
            area=AreaDemanda.ADMINISTRATIVA,
        )

        leitura = niveis_do_predio(self.condominio)

        # Sem lugar, ela cairia em "sem local" — e é justamente isso que não
        # acontece: o escritório não é uma ocorrência sem endereço.
        self.assertEqual(leitura.sem_local, 0)
        titulos = {
            item["titulo"]
            for nivel in leitura.lista
            for item in nivel["demandas"]
        }
        self.assertNotIn("Cobrança do bloco B", titulos)

    def test_a_operacional_sem_local_continua_contada(self):
        criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Lâmpada queimada",
        )

        leitura = niveis_do_predio(self.condominio)

        self.assertEqual(leitura.sem_local, 1)
