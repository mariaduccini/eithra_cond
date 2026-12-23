"""Apresentação do detalhe da demanda: uma leitura só, de cima para baixo.

O detalhe deixou de ser um painel de abas e virou seções contínuas: o que
aconteceu, o que qualifica o problema, quem cuida dele, o que já passou e o que
se liga a ele. Quem separa uma seção da outra é o fio discreto entre elas, não
uma superfície com moldura própria. Estes testes travam esse contrato: a leitura
segue nessa ordem, a descrição continua, as informações essenciais continuam em
grade, o acompanhamento vazio é curto, as ações continuam disponíveis no
cabeçalho e nenhum caminho funcional foi removido.
"""
from pathlib import Path

from django.conf import settings
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.constants import TipoLocal
from apps.condominios.constants import Papel
from apps.demandas.constants import StatusAlvo, StatusDemanda
from apps.demandas.services import (
    alterar_status,
    alterar_status_alvo,
    atualizar_acompanhamento,
    criar_demanda,
)
from apps.demandas.tests.apoio import (
    criar_condominio,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from apps.governanca.models import Projeto, ProjetoDemanda


class DetalheDaDemandaTests(TestCase):
    """O detalhe de uma demanda comum, lido pela gestão do condomínio."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Fernanda")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)
        self.local = criar_local(
            self.condominio, "Casa de máquinas", tipo=TipoLocal.CASA_DE_MAQUINAS
        )
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Bomba de recalque com vazamento",
            descricao="Vazamento visível junto da base da bomba.",
            local=self.local,
        )

    def _abrir(self, demanda=None, **parametros):
        alvo = demanda or self.demanda
        resposta = self.client.get(
            reverse("demandas:detalhe", args=[alvo.pk]), parametros
        )
        self.assertEqual(resposta.status_code, 200)
        return resposta

    # -- Estrutura da tela ----------------------------------------------------

    def test_as_secoes_da_demanda_aparecem(self):
        """O corpo é uma sequência de seções, não um painel de abas."""
        conteudo = self._abrir().content.decode()
        for titulo in (
            ">Resumo da demanda</h2>",
            ">Informações principais</h2>",
            ">Acompanhamento</h2>",
            ">Histórico</h2>",
        ):
            self.assertIn(titulo, conteudo)
        # Nada de abas: a leitura é uma só, sem alternância de painéis.
        self.assertNotIn('role="tablist"', conteudo)
        self.assertNotIn("Visão geral", conteudo)

    def test_a_leitura_segue_de_cima_para_baixo(self):
        """As seções se sucedem na ordem em que se lê a demanda."""
        conteudo = self._abrir().content.decode()
        ordem = [
            conteudo.index(">Resumo da demanda</h2>"),
            conteudo.index(">Informações principais</h2>"),
            conteudo.index(">Acompanhamento</h2>"),
            conteudo.index(">Histórico</h2>"),
        ]
        self.assertEqual(ordem, sorted(ordem))

    def test_a_descricao_continua_renderizada(self):
        conteudo = self._abrir().content.decode()
        self.assertIn("Resumo da demanda", conteudo)
        self.assertIn("Vazamento visível junto da base da bomba.", conteudo)

    def test_as_informacoes_essenciais_continuam(self):
        """O que qualifica a demanda continua legível — parte nos dados, parte
        nos chips do topo (local, prazo e prioridade vivem ali)."""
        conteudo = self._abrir().content.decode()
        for rotulo in ("Responsável", "Registrada em", "Origem"):
            self.assertIn(rotulo, conteudo)
        self.assertIn("Casa de máquinas", conteudo)
        # Prioridade comum não vira chip: só aparece quando foge do normal.
        self.assertNotIn("Prioridade:", conteudo)

    def test_as_informacoes_sao_linhas_finas(self):
        """Os dados preenchidos viram quadrinhos; o que falta, uma linha só."""
        resposta = self._abrir()
        self.assertContains(resposta, "eithra-doc-fatos")
        self.assertContains(resposta, "eithra-doc-fato-valor")

    def test_cada_dado_aparece_uma_vez(self):
        """Local, prazo e prioridade vivem só nos chips do topo — uma vez cada."""
        conteudo = self._abrir().content.decode()
        # O corpo (topo + grade), antes das janelas: as listas de apoio das
        # janelas de edição não entram nesta conta.
        corpo = conteudo[
            conteudo.index("eithra-doc-topo"):conteudo.index('id="editar-demanda"')
        ]
        # O local vive só no chip do topo. Conta-se pelo ícone porque a Área —
        # outro dado — pode coincidir com o nome do lugar: o tipo do local e a
        # área derivada usam o mesmo rótulo ("Casa de máquinas"), e o texto
        # sozinho não distinguiria o chip do dado.
        self.assertEqual(corpo.count("bx-map-pin"), 1)
        self.assertEqual(conteudo.count("Sem prazo"), 1)
        # Prioridade comum não vira chip; quando foge do normal, aparece uma vez.
        self.assertLessEqual(corpo.count("Prioridade"), 1)

    def test_secao_vazia_nao_renderiza_titulo(self):
        """Sem descrição não existe a seção "Resumo da demanda" na página."""
        sem_resumo = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Demanda sem descrição",
        )
        conteudo = self._abrir(demanda=sem_resumo).content.decode()
        self.assertNotIn(">Resumo da demanda</h2>", conteudo)

    # -- Acompanhamento -------------------------------------------------------

    def test_sem_acompanhamento_a_mensagem_e_curta(self):
        conteudo = self._abrir().content.decode()
        self.assertIn("Nenhum acompanhamento definido.", conteudo)
        self.assertNotIn("Nada em acompanhamento", conteudo)

    def test_com_acompanhamento_so_o_preenchido_aparece(self):
        atualizar_acompanhamento(
            demanda=self.demanda,
            usuario=self.gestao,
            proxima_acao="Confirmar a visita técnica",
        )
        conteudo = self._abrir().content.decode()
        self.assertIn("Próxima ação", conteudo)
        self.assertIn("Confirmar a visita técnica", conteudo)
        self.assertNotIn("Nenhum acompanhamento definido.", conteudo)

    # -- Ações ----------------------------------------------------------------

    def test_as_acoes_vivem_no_cabecalho(self):
        """O que fazer agora fica no cabeçalho, junto do estado que o explica.

        São as mesmas ações da linha da lista, com os mesmos ícones: concluir e
        contar novidade como ícones sem borda, e o menu de três pontos com o que
        é raro.
        """
        conteudo = self._abrir().content.decode()
        cabecalho = conteudo[
            conteudo.index("eithra-doc-topo"):conteudo.index("eithra-doc-grade")
        ]
        for marca in (
            "Concluir demanda",
            "Contar novidade",
            "Mais ações",
        ):
            self.assertIn(marca, cabecalho)
        self.assertIn("bx-check-circle", cabecalho)
        self.assertIn("bx-message-rounded-dots", cabecalho)

    def test_nenhum_caminho_funcional_foi_removido(self):
        conteudo = self._abrir().content.decode()
        # Voltar para a lista continua valendo.
        self.assertIn(reverse("demandas:listagem"), conteudo)
        # Contar novidade abre o Registrar atualização, que já aceita evidência:
        # a evidência anexada continua alcançável pelo mesmo fluxo.
        self.assertIn("?abrir=atualizar", conteudo)
        self.assertNotIn("?abrir=acompanhamento", conteudo)
        self.assertNotIn("Atualizar acompanhamento", conteudo)
        self.assertIn('id="atualizar-demanda"', conteudo)
        self.assertIn('id="adicionar-evidencia"', conteudo)

    def test_o_editar_continua_alcancavel_pelas_mais_acoes(self):
        """O lápis solto saiu da descrição; editar vive nas Mais ações."""
        conteudo = self._abrir().content.decode()
        self.assertIn("Mais ações", conteudo)
        self.assertIn("Editar demanda", conteudo)
        self.assertIn("?abrir=editar", conteudo)

    # -- Separação visual -----------------------------------------------------

    def test_o_css_do_documento_separa_as_secoes_por_um_fio(self):
        """A leitura contínua se apoia nas classes eithra-doc-*, sem cards."""
        css = Path(settings.BASE_DIR, "static", "css", "eithra.css").read_text(
            encoding="utf-8"
        )
        self.assertIn(".eithra-doc-secao", css)
        self.assertIn(".eithra-doc-titulo", css)
        self.assertIn(".eithra-doc-dados", css)

    # -- Estado encerrado -----------------------------------------------------

    def test_demanda_concluida_nao_mostra_concluir(self):
        """Encerrada, o topo não oferece concluir de novo nem contar novidade."""
        alterar_status(
            demanda=self.demanda,
            usuario=self.gestao,
            novo_status=StatusDemanda.CONCLUIDA,
        )
        conteudo = self._abrir().content.decode()
        cabecalho = conteudo[
            conteudo.index("eithra-doc-topo"):conteudo.index("eithra-doc-grade")
        ]
        self.assertNotIn("Concluir demanda", cabecalho)
        self.assertNotIn("bx-check-circle", cabecalho)
        self.assertNotIn("Contar novidade", cabecalho)

    # -- Frase-resumo ---------------------------------------------------------

    def test_frase_de_aberta_sem_novidade(self):
        """Aberta e sem novidade, a frase diz desde quando ninguém registrou."""
        conteudo = self._abrir().content.decode()
        self.assertIn("Ninguém registrou novidade desde", conteudo)

    def test_frase_de_concluida_com_observacao(self):
        """Concluída, a frase conta quando, por quem e o que foi feito."""
        resposta = self.client.post(
            reverse("demandas:concluir", args=[self.demanda.pk]),
            {"texto": "Bomba trocada e testada."},
        )
        self.assertEqual(resposta.status_code, 302)
        conteudo = self._abrir().content.decode()
        self.assertIn("Concluída em", conteudo)
        self.assertIn("Bomba trocada e testada.", conteudo)

    def test_feito_em_n_de_m_com_varios_lugares(self):
        """"Feito em N de M" continua aparecendo na demanda de vários lugares."""
        outra = criar_local(self.condominio, "Portaria")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Pintar dois lugares",
            alvos=[self.local, outra],
        )
        alterar_status_alvo(
            alvo=demanda.alvos.get(local=self.local),
            usuario=self.gestao,
            novo_status=StatusAlvo.FEITO,
        )
        conteudo = self._abrir(demanda=demanda).content.decode()
        self.assertIn("Feito em 1 de 2", conteudo)


class ProjetoNaDemandaTests(TestCase):
    """O vínculo com um projeto aparece na demanda de forma discreta."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Fernanda")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.demanda = criar_demanda(
            condominio=cls.condominio,
            criado_por=cls.gestao,
            titulo="Reunir pranchas do AVCB",
        )
        cls.projeto = Projeto.objects.create(
            condominio=cls.condominio,
            nome="Regularização do AVCB",
            criado_por=cls.gestao,
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _abrir(self):
        resposta = self.client.get(
            reverse("demandas:detalhe", args=[self.demanda.pk])
        )
        self.assertEqual(resposta.status_code, 200)
        return resposta.content.decode()

    def test_sem_vinculo_nao_ha_chip_de_projeto(self):
        self.assertNotIn("Projeto: Regularização do AVCB", self._abrir())

    def test_o_chip_do_projeto_aparece_na_demanda_ligada(self):
        ProjetoDemanda.objects.create(projeto=self.projeto, demanda=self.demanda)
        conteudo = self._abrir()
        self.assertIn("Projeto: Regularização do AVCB", conteudo)
        self.assertIn(
            reverse("projetos:detalhe", args=[self.projeto.pk]), conteudo
        )

    def test_o_operacional_nao_ve_o_chip_do_projeto(self):
        # Sem acompanhar projetos, o topo não abre a porta que daria 403.
        ProjetoDemanda.objects.create(projeto=self.projeto, demanda=self.demanda)
        operacional = criar_pessoa("operacional@exemplo.test", "Operação")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        self.client.force_login(operacional)
        conteudo = self._abrir()
        self.assertNotIn("Projeto: Regularização do AVCB", conteudo)
        self.assertNotIn(
            reverse("projetos:detalhe", args=[self.projeto.pk]), conteudo
        )
