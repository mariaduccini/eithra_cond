"""O padrão de listagem em duas telas: o Inspetor e o acervo técnico.

O componente ``components/_listagem.html`` reúne chips, busca, a grade no cartão
e o rodapé de paginação. Aqui se trava o que cada tela promete por cima dele: o
Inspetor recorta por situação e por sistema, conta o que mostra e ordena urgente
antes de atenção; o acervo segue a ordem dos chips e deixa a revisão substituída
fora da grade. As demandas continuam no mesmo HTML — quem vigia isso são os
testes do próprio app, que a rodada final executa junto.

No fim, o padrão que vale para toda grade: uma barra de rolagem só (a da
página) e a coluna de valor sem quebrar linha.
"""
from datetime import date, timedelta

from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.tests.apoio import criar_condominio, entrar_como
from apps.condominios.constants import Papel
from apps.estoque.services import criar_compra
from apps.estoque.tests import apoio as apoio_compras
from apps.governanca import acervo
from apps.governanca.constants import DisciplinaTecnica
from apps.governanca.services import criar_prancha
from apps.inspecao.models import AchadoInspecao, Ficha, Gravidade, SituacaoAchado
from apps.inspecao.tests.apoio import (
    BackupJaVerificadoMixin,
    criar_condominio as criar_predio,
    criar_pessoa,
    criar_vinculo,
)


class InspetorNaGradeTests(BackupJaVerificadoMixin, TestCase):
    """A grade do Inspetor: chips de situação e de sistema, ordem e paginação."""

    def setUp(self):
        self.registrar_backup_verificado()
        self.condominio = criar_predio()
        self.sindica = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.sindica, self.condominio, Papel.SINDICA)
        self.client.force_login(self.sindica)

    def _achado(self, titulo, *, gravidade=Gravidade.ATENCAO, ficha=Ficha.INCENDIO, dias=0):
        return AchadoInspecao.objects.create(
            condominio=self.condominio,
            chave=f"{ficha}:regra:{titulo}",
            ficha=ficha,
            regra="regra",
            gravidade=gravidade,
            titulo=titulo,
            motivo="Sem documento",
            situacao=SituacaoAchado.ABERTO,
            primeira_vez_em=timezone.now() - timedelta(days=dias),
        )

    def _abrir(self, **parametros):
        resposta = self.client.get(reverse("inspecao:painel"), parametros)
        self.assertEqual(resposta.status_code, 200)
        return resposta

    def _chip(self, resposta, chave):
        return next(chip for chip in resposta.context["chips"] if chip["chave"] == chave)

    def test_o_chip_de_urgentes_filtra_e_o_contador_bate_com_as_linhas(self):
        self._achado("AVCB vencido", gravidade=Gravidade.URGENTE)
        self._achado("Extintor sem carga", gravidade=Gravidade.URGENTE)
        self._achado("Luz do corredor queimada", gravidade=Gravidade.ATENCAO)

        sem_filtro = self._abrir()
        self.assertEqual(self._chip(sem_filtro, "urgentes")["total"], 2)
        self.assertEqual(len(sem_filtro.context["achados"]), 3)

        com_filtro = self._abrir(filtro="urgentes")
        self.assertEqual(len(com_filtro.context["achados"]), 2)
        self.assertTrue(self._chip(com_filtro, "urgentes")["ativo"])
        self.assertEqual(
            {linha["tom"] for linha in com_filtro.context["achados"]}, {"danger"}
        )

    def test_o_chip_de_sistema_filtra_pelo_sistema_do_achado(self):
        self._achado("Sem AVCB", ficha=Ficha.INCENDIO)
        self._achado("Sem laudo predial", ficha=Ficha.PREDIAL)

        resposta = self._abrir(sistema=Ficha.PREDIAL)

        self.assertEqual(
            [linha["titulo"] for linha in resposta.context["achados"]],
            ["Sem laudo predial"],
        )
        chips = {chip["chave"]: chip for chip in resposta.context["chips_de_sistema"]}
        self.assertEqual(chips[Ficha.PREDIAL]["total"], 1)
        self.assertTrue(chips[Ficha.PREDIAL]["ativo"])

    def test_a_ordem_e_urgente_antes_de_atencao_e_o_mais_antigo_na_frente(self):
        self._achado("Atenção antiga", gravidade=Gravidade.ATENCAO, dias=10)
        self._achado("Urgente nova", gravidade=Gravidade.URGENTE, dias=1)

        resposta = self._abrir()

        self.assertEqual(
            [linha["titulo"] for linha in resposta.context["achados"]],
            ["Urgente nova", "Atenção antiga"],
        )

    def test_mais_de_vinte_itens_mostra_o_rodape_de_paginacao(self):
        for numero in range(1, 26):
            self._achado(f"Achado {numero:02d}")

        resposta = self._abrir()

        self.assertEqual(len(resposta.context["achados"]), 20)
        self.assertEqual(resposta.context["pagina_achados"].number, 1)
        self.assertContains(resposta, "Mostrando 1–20 de 25 registros")


class AcervoNaGradeTests(TestCase):
    """O acervo técnico numa grade só, na ordem dos chips e com a antiga à parte."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio)
        self.url_documentos = reverse("governanca:documentos")

    def _prancha(self, titulo, disciplina=DisciplinaTecnica.INCENDIO, **campos):
        dados = {"titulo": titulo, "disciplina": disciplina}
        dados.update(
            {
                chave: campos.pop(chave)
                for chave in ("prancha", "revisao", "ficha")
                if chave in campos
            }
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

    def test_a_grade_tem_cabecalho_e_mostra_vinte_por_pagina(self):
        for numero in range(1, 26):
            self._prancha(f"Prancha {numero:02d}")

        resposta = self._acervo()

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Prancha</th>")
        self.assertContains(resposta, "Disciplina</th>")
        self.assertEqual(len(resposta.context["acervo_linhas"]), 20)
        self.assertContains(resposta, "Mostrando 1–20 de 25 registros")

    def test_o_chip_de_disciplina_filtra_e_se_mantem_na_pagina_dois(self):
        for numero in range(1, 26):
            self._prancha(f"Elétrica {numero:02d}", disciplina=DisciplinaTecnica.ELETRICA)
        self._prancha("Hidráulica do subsolo", disciplina=DisciplinaTecnica.HIDROSSANITARIA)

        segunda = self._acervo(disciplina=DisciplinaTecnica.ELETRICA, page=2)

        self.assertEqual(segunda.context["disciplina_filtrada"], DisciplinaTecnica.ELETRICA)
        self.assertEqual(len(segunda.context["acervo_linhas"]), 5)
        rotulo = acervo.rotulo_da_disciplina(DisciplinaTecnica.ELETRICA)
        self.assertEqual(
            {linha["disciplina"] for linha in segunda.context["acervo_linhas"]},
            {rotulo},
        )
        # O chip ativo continua marcado e viaja no endereço ao trocar de página.
        self.assertTrue(any(chip["ativo"] for chip in segunda.context["acervo_disciplinas"]))
        self.assertContains(segunda, "disciplina=eletrica")

    def test_a_revisao_substituida_sai_da_grade_e_fica_nas_antigas(self):
        antiga = self._prancha("PPCI antigo", prancha="01/15", revisao="R01")
        nova = self._prancha("PPCI atual", prancha="01/15", revisao="R02", substitui=antiga)

        resposta = self._acervo()

        na_grade = [linha["titulo"] for linha in resposta.context["acervo_linhas"]]
        nas_antigas = [linha["titulo"] for linha in resposta.context["acervo_antigas"]]
        self.assertIn(nova.titulo, na_grade)
        self.assertNotIn(antiga.titulo, na_grade)
        self.assertIn(antiga.titulo, nas_antigas)
        self.assertContains(resposta, "Ver revisões antigas")


class RolagemDaGradeTests(TestCase):
    """Uma barra só, a da página: a grade não rola por dentro."""

    def setUp(self):
        self.condominio = apoio_compras.criar_condominio("Alpha")
        self.gestao = apoio_compras.criar_pessoa("gestao@exemplo.test", "Gestão")
        apoio_compras.criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _compras(self, quantas=30):
        for _ in range(quantas):
            criar_compra(
                condominio=self.condominio,
                criado_por=self.gestao,
                data_compra=date.today(),
            )

    def _grade(self, resposta):
        """O trecho da grade, recortado do corpo da página."""
        html = resposta.content.decode()
        inicio = html.index('class="table-responsive')
        return html[inicio : html.index("</table>", inicio)]

    def test_grade_nao_cria_rolagem_vertical_por_dentro(self):
        self._compras()

        resposta = self.client.get(reverse("compras:listagem"))

        self.assertEqual(resposta.status_code, 200)
        grade = self._grade(resposta)
        self.assertNotIn("max-height", grade)
        self.assertNotIn("overflow-y", grade)

    def test_coluna_de_valor_tem_a_classe_que_alinha(self):
        self._compras()

        resposta = self.client.get(reverse("compras:listagem"))

        self.assertContains(resposta, 'eithra-col-valor">Total</th>')
        self.assertContains(resposta, 'eithra-col-valor">')

    def test_o_menu_da_grade_flutua_preso_a_janela(self):
        caminho = finders.find("js/eithra-listagens.js")
        self.assertIsNotNone(caminho)

        with open(caminho, encoding="utf-8") as arquivo:
            script = arquivo.read()

        self.assertIn("strategy", script)
        self.assertIn("fixed", script)

    def test_a_grade_trava_a_rolagem_vertical_no_css(self):
        caminho = finders.find("css/eithra.css")
        self.assertIsNotNone(caminho)

        with open(caminho, encoding="utf-8") as arquivo:
            css = " ".join(arquivo.read().split())

        self.assertIn(".table-responsive { overflow-y: hidden; }", css)
