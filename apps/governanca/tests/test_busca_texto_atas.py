"""A busca no texto inteiro das atas: acha a frase, não só o item.

A síndica pergunta "onde ficou o saquinho de gelo?" e a resposta quase nunca é um
item registrado — é uma frase no meio do texto lido por OCR. Estes testes cobrem
o que a busca no texto promete: sem acento, várias palavras na mesma página,
trecho com a página certa, CPF fora do trecho e só a gestão enxergando.
"""
from datetime import date

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.condominios.constants import Papel
from apps.governanca.constants import SituacaoImportacaoAta, TipoAta
from apps.governanca.models import Ata, ImportacaoAta
from apps.governanca.views import (
    _busca_no_texto_ativa,
    _buscar_no_texto_das_atas,
)

from .apoio import criar_documento

TEXTO_DA_ATA = (
    "=== Página 1 ===\n"
    "Ata da Assembleia do Condomínio Residencial. Ficou decidido o saquinho de\n"
    "gelo para a festa.\n"
    "=== Página 2 ===\n"
    "O morador Fulano, CPF 123.456.789-00, pediu prazo para o saquinho de gelo.\n"
    "=== Página 3 ===\n"
    "O guarda-corpo foi aprovado por unanimidade.\n"
    "=== Página 4 ===\n"
    "O guarda-corpo precisa de reparo no segundo andar.\n"
)


def _trecho_em_texto(trecho) -> str:
    """O trecho como aparece na tela, com as partes juntadas."""
    return "".join(parte["texto"] for parte in trecho["partes"])


def criar_ata_importada(condominio, autor, *, texto=TEXTO_DA_ATA, data=None):
    """Uma ata com o PDF e o texto lido guardados na importação."""
    documento = criar_documento(condominio, autor, titulo="Ata importada")
    ata = Ata.objects.create(
        condominio=condominio,
        criado_por=autor,
        tipo=TipoAta.AGO,
        data=data or date(2026, 3, 10),
        assunto="Assembleia de teste",
        documento=documento,
    )
    ImportacaoAta.objects.create(
        condominio=condominio,
        criado_por=autor,
        documento=documento,
        texto_extraido=texto,
        leitura={},
        situacao=SituacaoImportacaoAta.GRAVADA,
    )
    return ata


class BuscaNoTextoDaAtaTests(TestCase):
    """O que a busca no texto acha, e como ela recorta o trecho."""

    @classmethod
    def setUpTestData(cls):
        cls.gestao = criar_pessoa("sindica@exemplo.test", "Usuária Gestão")
        cls.condominio = criar_condominio("Alpha")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.ata = criar_ata_importada(cls.condominio, cls.gestao)

    def test_termo_sem_acento_acha_texto_com_acento(self):
        resultados = _buscar_no_texto_das_atas(self.condominio, "condominio")
        self.assertEqual(len(resultados), 1)
        self.assertEqual(resultados[0]["trechos"][0]["pagina"], 1)

    def test_duas_palavras_na_mesma_pagina_acham(self):
        resultados = _buscar_no_texto_das_atas(
            self.condominio, "guarda-corpo aprovado"
        )
        self.assertEqual(len(resultados), 1)
        paginas = [trecho["pagina"] for trecho in resultados[0]["trechos"]]
        self.assertEqual(paginas, [3])

    def test_duas_palavras_em_paginas_diferentes_nao_acham(self):
        # "gelo" está na página 1 e "aprovado" na 3: não é a mesma página.
        self.assertEqual(
            _buscar_no_texto_das_atas(self.condominio, "gelo aprovado"), []
        )

    def test_trecho_traz_a_pagina_certa(self):
        resultados = _buscar_no_texto_das_atas(self.condominio, "saquinho")
        self.assertEqual(len(resultados), 1)
        paginas = [trecho["pagina"] for trecho in resultados[0]["trechos"]]
        self.assertEqual(paginas, [1, 2])

    def test_cpf_nao_aparece_no_trecho(self):
        resultados = _buscar_no_texto_das_atas(self.condominio, "saquinho")
        trechos = resultados[0]["trechos"]
        texto_do_trecho = " ".join(_trecho_em_texto(trecho) for trecho in trechos)
        self.assertNotIn("123.456.789-00", texto_do_trecho)
        self.assertIn("***", texto_do_trecho)

    def test_termo_curto_nao_busca_no_texto(self):
        self.assertFalse(_busca_no_texto_ativa("ab"))
        self.assertEqual(_buscar_no_texto_das_atas(self.condominio, "ab"), [])

    def test_ata_sem_importacao_nao_entra_no_texto(self):
        outro = criar_condominio("Beta")
        # Ata com documento, mas sem importação gravada: não há texto para olhar.
        documento = criar_documento(outro, self.gestao, titulo="Sem texto")
        Ata.objects.create(
            condominio=outro,
            criado_por=self.gestao,
            tipo=TipoAta.AGO,
            data=date(2026, 4, 1),
            assunto="Sem leitura",
            documento=documento,
        )
        self.assertEqual(_buscar_no_texto_das_atas(outro, "saquinho"), [])


class BuscaNoTextoNaTelaTests(TestCase):
    """Quem vê a busca no texto e o que a tela mostra."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("sindica@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.ata = criar_ata_importada(cls.condominio, cls.gestao)

    def setUp(self):
        self.client.force_login(self.gestao)

    def _url(self, *, termo=""):
        base = reverse("governanca:atas")
        return f"{base}?condominio={self.condominio.pk}&q={termo}"

    def test_a_gestao_ve_o_bloco_no_texto_com_a_pagina(self):
        resposta = self.client.get(self._url(termo="saquinho"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Itens das atas")
        self.assertContains(resposta, "No texto das atas")
        self.assertContains(resposta, "pág. 1")
        # O termo sai em negrito no trecho.
        self.assertContains(resposta, "<strong>saquinho</strong>")

    def test_termo_curto_so_busca_nos_itens(self):
        resposta = self.client.get(self._url(termo="ab"))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Digite ao menos 3 letras")

    def test_o_morador_nao_ve_a_busca(self):
        self.client.logout()
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )
        self.assertEqual(self.client.get(self._url(termo="saquinho")).status_code, 404)

    def test_a_ata_abre_na_pagina_do_trecho(self):
        resposta = self.client.get(
            reverse("governanca:conferir_ata", args=[self.ata.pk])
            + f"?condominio={self.condominio.pk}&pagina=3"
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Abrindo na pág. 3")
