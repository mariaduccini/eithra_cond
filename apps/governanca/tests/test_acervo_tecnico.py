"""O acervo técnico do prédio: as pranchas e os vínculos com o que elas mostram.

A prancha da G2 responde pela dúvida do hidrante da G2. Estes testes cobrem a
leitura da tela (a aba agrupada na ordem do prédio, a revisão antiga escondida),
os atalhos de "repetir em", o bloco "Documentos técnicos" no equipamento e na
demanda, a permissão de cada papel e a leitura do PDF — texto e máscara de CPF.
Nenhum dado real entra aqui.
"""
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
    entrar_como,
)
from apps.condominios.constants import Papel
from apps.demandas.services import criar_demanda
from apps.governanca import acervo
from apps.governanca.constants import DisciplinaTecnica
from apps.governanca.forms import PranchaForm
from apps.governanca.models import Projeto, VinculoDocumentoTecnico
from apps.governanca.services import (
    ErroDeGovernanca,
    criar_prancha,
    ligar_documento_tecnico,
)


def _pdf_com_texto(texto: str) -> bytes:
    """Um PDF de uma página com camada de texto, montado sem dependência nova.

    O conteúdo é o mínimo que o ``pypdf`` precisa ler: um único objeto de texto
    numa página. Serve só para exercitar a extração, nunca um desenho real.
    """
    conteudo = (
        b"BT /F1 12 Tf 72 720 Td (" + texto.encode("latin-1", "replace") + b") Tj ET"
    )
    objetos = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length "
        + str(len(conteudo)).encode()
        + b" >>\nstream\n"
        + conteudo
        + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    partes = [b"%PDF-1.4\n"]
    deslocamentos = []
    for indice, corpo in enumerate(objetos, start=1):
        deslocamentos.append(sum(len(parte) for parte in partes))
        partes.append(str(indice).encode() + b" 0 obj\n" + corpo + b"\nendobj\n")
    inicio_xref = sum(len(parte) for parte in partes)
    total = len(objetos) + 1
    partes.append(b"xref\n0 " + str(total).encode() + b"\n")
    partes.append(b"0000000000 65535 f \n")
    for deslocamento in deslocamentos:
        partes.append(f"{deslocamento:010d} 00000 n \n".encode())
    partes.append(
        b"trailer\n<< /Size "
        + str(total).encode()
        + b" /Root 1 0 R >>\nstartxref\n"
        + str(inicio_xref).encode()
        + b"\n%%EOF"
    )
    return b"".join(partes)


class BaseDoAcervo(TestCase):
    """O condomínio, o prédio e a gestão logada."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("pessoa@exemplo.test", Papel.SINDICA)
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.url_documentos = reverse("governanca:documentos")

    def setUp(self):
        self.client.force_login(self.gestao)

    def _prancha(self, titulo, disciplina=DisciplinaTecnica.INCENDIO, **campos):
        dados = {"titulo": titulo, "disciplina": disciplina}
        dados.update(
            {chave: campos.pop(chave) for chave in ("prancha", "revisao", "ficha") if chave in campos}
        )
        return criar_prancha(
            condominio=self.condominio,
            criado_por=self.gestao,
            dados=dados,
            **campos,
        )

    def _acervo(self, **parametros):
        consulta = {"condominio": str(self.condominio.pk), "aba": "acervo"}
        consulta.update(parametros)
        return self.client.get(self.url_documentos, consulta)


class AcervoNaTelaTests(BaseDoAcervo):
    """A aba "Acervo técnico": agrupada, na ordem do prédio e com as antigas à parte."""

    def test_aparece_na_aba_e_na_ordem_do_predio(self):
        garagem = criar_local(self.condominio, nome="G2 · Casa de bombas")
        andar = criar_local(self.condominio, nome="16º andar")
        da_garagem = self._prancha("Prancha do hidrante da G2", locais=[garagem])
        do_andar = self._prancha("Prancha do 16º andar", locais=[andar])

        resposta = self._acervo()
        conteudo = resposta.content.decode("utf-8")

        self.assertEqual(resposta.status_code, 200)
        self.assertIn(da_garagem.titulo, conteudo)
        self.assertIn(do_andar.titulo, conteudo)
        # A garagem vem antes do 16º na ordem em que se olha o prédio.
        self.assertLess(
            conteudo.index(da_garagem.titulo), conteudo.index(do_andar.titulo)
        )

    def test_revisao_substituida_sai_da_lista_e_aparece_nas_antigas(self):
        antiga = self._prancha("PPCI antigo", prancha="01/15", revisao="R01")
        nova = self._prancha(
            "PPCI atual", prancha="01/15", revisao="R02", substitui=antiga
        )

        antiga.refresh_from_db()
        self.assertEqual(antiga.substituido_por, nova)

        conteudo = self._acervo().content.decode("utf-8")
        marcador = conteudo.index("Ver revisões antigas")
        self.assertLess(conteudo.index(nova.titulo), marcador)
        self.assertLess(marcador, conteudo.index(antiga.titulo))

    def test_atalho_do_primeiro_ao_oitavo_liga_oito_andares(self):
        for numero in range(1, 9):
            criar_local(self.condominio, nome=f"{numero}º andar")

        formulario = PranchaForm(condominio=self.condominio)
        atalhos = {item["rotulo"]: item["chaves"] for item in formulario.atalhos_de_repetir()}

        self.assertIn("1º ao 8º", atalhos)
        self.assertEqual(len(atalhos["1º ao 8º"]), 8)

        resposta = self.client.post(
            reverse("governanca:criar_prancha"),
            {
                "condominio": str(self.condominio.pk),
                "titulo": "Prancha dos andares baixos",
                "disciplina": DisciplinaTecnica.ARQUITETURA,
                "locais": atalhos["1º ao 8º"],
            },
        )
        self.assertEqual(resposta.status_code, 302)
        prancha = acervo.do_acervo().get(titulo="Prancha dos andares baixos")
        self.assertEqual(prancha.locais.count(), 8)


class BlocoTecnicoTests(BaseDoAcervo):
    """O bloco "Documentos técnicos" no equipamento, na demanda e no projeto."""

    def test_equipamento_mostra_documento_do_proprio_local(self):
        local = criar_local(self.condominio, nome="G2 · Casa de bombas")
        equipamento = criar_equipamento(
            self.condominio, nome="Bomba de recalque", local=local
        )
        prancha = self._prancha("Prancha da casa de bombas", locais=[local])

        resposta = self.client.get(
            reverse("cadastros:equipamento", args=[equipamento.pk])
        )
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, prancha.titulo)

    def test_demanda_com_vazamento_sugere_hidrossanitaria_e_ligar_grava(self):
        prancha = self._prancha(
            "Prancha hidráulica do subsolo", disciplina=DisciplinaTecnica.HIDROSSANITARIA
        )
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Vazamento na casa de bombas",
            descricao="Vazamento de água no ralo da casa de bombas.",
        )

        url_detalhe = reverse("demandas:detalhe", args=[demanda.pk])
        conteudo = self.client.get(url_detalhe).content.decode("utf-8")
        self.assertIn("Sugeridos", conteudo)
        self.assertIn(prancha.titulo, conteudo)

        resposta = self.client.post(
            reverse("governanca:ligar_documento_tecnico", args=[prancha.pk]),
            {"alvo": "demanda", "alvo_id": str(demanda.pk), "voltar": url_detalhe},
        )
        self.assertEqual(resposta.status_code, 302)
        self.assertTrue(
            VinculoDocumentoTecnico.objects.filter(
                documento=prancha, demanda=demanda
            ).exists()
        )

    def test_vinculo_exige_exatamente_um_alvo(self):
        prancha = self._prancha("Prancha do SPDA", disciplina=DisciplinaTecnica.SPDA)
        demanda = criar_demanda(
            condominio=self.condominio, criado_por=self.gestao, titulo="Sem alvo"
        )
        projeto = Projeto.objects.create(
            condominio=self.condominio, nome="Obra do SPDA", criado_por=self.gestao
        )

        # Sem alvo nenhum, não há vínculo a criar.
        with self.assertRaises(ErroDeGovernanca):
            ligar_documento_tecnico(documento=prancha, criado_por=self.gestao)

        # Com dois alvos, também não: o vínculo diz a que fato o documento responde.
        with self.assertRaises(ErroDeGovernanca):
            ligar_documento_tecnico(
                documento=prancha, criado_por=self.gestao,
                demanda=demanda, projeto=projeto,
            )

    def test_projeto_mostra_prancha_ligada(self):
        prancha = self._prancha("Projeto do SPDA", disciplina=DisciplinaTecnica.SPDA)
        projeto = Projeto.objects.create(
            condominio=self.condominio, nome="Instalação do SPDA", criado_por=self.gestao
        )
        ligar_documento_tecnico(
            documento=prancha, criado_por=self.gestao, projeto=projeto
        )

        resposta = self.client.get(reverse("projetos:detalhe", args=[projeto.pk]))
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, prancha.titulo)


class PermissaoDoAcervoTests(BaseDoAcervo):
    """Quem liga, quem só abre e quem nunca enxerga."""

    def _demanda_com_prancha(self):
        local = criar_local(self.condominio, nome="G2 · Casa de bombas")
        prancha = self._prancha("Prancha do hidrante da G2", locais=[local])
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Hidrante sem pressão",
            local=local,
        )
        return prancha, demanda

    def test_operacional_ve_a_prancha_mas_nao_liga(self):
        prancha, demanda = self._demanda_com_prancha()
        entrar_como(
            self.client, Papel.OPERACIONAL, self.condominio, email="operacional@exemplo.test"
        )

        url_detalhe = reverse("demandas:detalhe", args=[demanda.pk])
        conteudo = self.client.get(url_detalhe).content.decode("utf-8")
        self.assertIn(prancha.titulo, conteudo)
        self.assertNotIn(
            reverse("governanca:ligar_documento_tecnico", args=[prancha.pk]), conteudo
        )

        resposta = self.client.post(
            reverse("governanca:ligar_documento_tecnico", args=[prancha.pk]),
            {"alvo": "demanda", "alvo_id": str(demanda.pk), "voltar": url_detalhe},
        )
        self.assertEqual(resposta.status_code, 403)
        self.assertFalse(VinculoDocumentoTecnico.objects.exists())

    def test_morador_e_recusado_ao_ligar_e_ao_abrir(self):
        prancha, demanda = self._demanda_com_prancha()
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )

        resposta = self.client.post(
            reverse("governanca:ligar_documento_tecnico", args=[prancha.pk]),
            {"alvo": "demanda", "alvo_id": str(demanda.pk), "voltar": "/"},
        )
        self.assertEqual(resposta.status_code, 403)

        abrir = self.client.get(
            reverse("governanca:abrir_documento_tecnico", args=[prancha.pk])
        )
        self.assertEqual(abrir.status_code, 403)


class AcervoEmLeituraParaOOperacionalTests(BaseDoAcervo):
    """O operacional enxerga a grade do acervo, sem editar nem cadastrar.

    O item "Acervo técnico" está no menu dele, então a tela não pode responder
    404 nem oferecer o que ele não pode fazer: a grade abre em leitura — busca,
    chips, paginação e o ícone de abrir o PDF —, sem "Nova prancha", sem editar e
    sem as revisões antigas. Fora da aba do acervo, o operacional continua às
    escuras.
    """

    def test_operacional_abre_a_aba_do_acervo_em_leitura(self):
        self._prancha("Prancha do hidrante da G2")
        entrar_como(
            self.client,
            Papel.OPERACIONAL,
            self.condominio,
            email="operacional@exemplo.test",
        )

        resposta = self._acervo()
        conteudo = resposta.content.decode("utf-8")

        self.assertEqual(resposta.status_code, 200)
        self.assertIn("Prancha do hidrante da G2", conteudo)
        self.assertNotIn("Nova prancha", conteudo)
        self.assertNotIn("Editar prancha", conteudo)

    def test_operacional_sem_aba_recebe_404(self):
        entrar_como(
            self.client,
            Papel.OPERACIONAL,
            self.condominio,
            email="operacional@exemplo.test",
        )

        resposta = self.client.get(
            self.url_documentos, {"condominio": str(self.condominio.pk)}
        )

        self.assertEqual(resposta.status_code, 404)

    def test_morador_nao_abre_a_aba_do_acervo(self):
        entrar_como(
            self.client, Papel.MORADOR, self.condominio, email="morador@exemplo.test"
        )

        self.assertEqual(self._acervo().status_code, 404)


class TextoDoAcervoTests(BaseDoAcervo):
    """A leitura do PDF: o texto sai e o CPF sai mascarado."""

    def test_pdf_com_texto_extrai_e_mascara_cpf(self):
        pdf = _pdf_com_texto("Hidrante do 2 andar - CPF 123.456.789-09")
        texto = acervo.texto_do_acervo(conteudo=pdf, mime_type="application/pdf")

        self.assertIn("Hidrante", texto)

        prancha = self._prancha("Prancha lida do PDF")
        prancha.texto_extraido = texto
        prancha.save()
        prancha.refresh_from_db()

        self.assertIn("Hidrante", prancha.texto_extraido)
        self.assertNotIn("123.456.789-09", prancha.texto_extraido)
        self.assertIn("***", prancha.texto_extraido)
