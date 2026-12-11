"""O comunicado no modelo do prédio, montado pelo texto, em PNG e PDF.

O que se verifica aqui é o que o prompt pediu: a página sai no tamanho A4 do
desenho aprovado e o PDF tem uma página; o comunicado mínimo — só título e
mensagem — desenha; o formulário recusa o texto que não cabe no bloco; um ícone
fora do catálogo vira o padrão; a montagem preenche os campos com a assistente e,
sem ela, cai no título e na mensagem; o dado pessoal é recusado antes de falar
com a assistente; a volta ao normal nasce verde e ligada ao aviso anterior; e o
comunicado antigo continua saindo pelo card simples.

Nada de rede: a assistente é simulada e o armazenamento é o de mentira.
"""
from io import BytesIO
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from PIL import Image
from pypdf import PdfReader

from apps.condominios.constants import Papel
from apps.condominios.models import Condominio

from .apoio import (
    criar_comunicacao,
    criar_condominio,
    criar_demanda,
    criar_manutencao,
    criar_pessoa,
    criar_vinculo,
)
from .. import cartao, layout_predio, services
from ..constants import (
    ICONE_PADRAO,
    LIMITE_DA_MENSAGEM_DO_PREDIO,
    LIMITE_DO_BLOCO_DE_APOIO,
    EstiloDeFechamento,
    LayoutComunicado,
    OrigemComunicado,
    OrientacaoDoCard,
    TomDoSelo,
)
from ..forms import ComunicacaoForm


class BaseDoPredioTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.autor = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.autor, self.condominio, papel=Papel.SINDICA)

    def _comunicacao(self, **campos):
        dados = {
            "titulo": "Elevador de serviço",
            "mensagem": "O elevador parou e a Atlas já foi chamada.",
        }
        dados.update(campos)
        return services.criar_comunicacao(
            condominio=self.condominio, criado_por=self.autor, **dados
        )

    def _dados_do_formulario(self, **campos):
        dados = {
            "condominio": str(self.condominio.pk),
            "modelo": "aviso",
            "orientacao": "vertical",
            "layout": LayoutComunicado.PREDIO,
            "titulo": "Elevador de serviço",
            "mensagem": "O elevador parou e a Atlas já foi chamada.",
            "publico": "todos",
        }
        dados.update(campos)
        return dados


class DesenhoDoPredioTests(BaseDoPredioTests):
    """A página que sai da oficina, no tamanho e no número de páginas certos."""

    def test_png_sai_no_tamanho_a4_do_desenho(self):
        comunicacao = self._comunicacao()

        dados = services.desenhar_png(comunicacao)

        self.assertTrue(dados.startswith(b"\x89PNG\r\n\x1a\n"))
        imagem = Image.open(BytesIO(dados))
        self.assertEqual(imagem.size, (layout_predio.LARGURA, layout_predio.ALTURA))
        self.assertEqual(imagem.size, (1240, 1754))

    def test_pdf_tem_uma_pagina(self):
        comunicacao = self._comunicacao()

        dados = services.desenhar_pdf(comunicacao)

        self.assertTrue(dados.startswith(b"%PDF"))
        self.assertEqual(len(PdfReader(BytesIO(dados)).pages), 1)

    def test_comunicado_minimo_desenha_sem_erro(self):
        """Só título e mensagem: nenhum bloco opcional precisa existir."""
        comunicacao = self._comunicacao(
            mensagem="", bloco_apoio="", lista_titulo="", nota="", fechamento=""
        )

        dados = services.desenhar_png(comunicacao)

        imagem = Image.open(BytesIO(dados))
        self.assertEqual(imagem.size, (1240, 1754))

    def test_comunicado_antigo_sai_pelo_card_simples(self):
        """O comunicado antigo continua no desenho de sempre, não no do prédio."""
        antigo = self._comunicacao(layout=LayoutComunicado.SIMPLES)

        dados = services.desenhar_png(antigo)

        imagem = Image.open(BytesIO(dados))
        self.assertEqual(imagem.size, cartao.TAMANHOS[OrientacaoDoCard.VERTICAL])
        self.assertNotEqual(imagem.size, (1240, 1754))


class FormularioDoPredioTests(BaseDoPredioTests):
    """A régua da revisão: o que não cabe no bloco é recusado com o nome dele."""

    def _formulario(self, **campos):
        return ComunicacaoForm(
            self._dados_do_formulario(**campos),
            condominios=Condominio.objects.all(),
        )

    def test_texto_acima_do_limite_do_bloco_e_recusado(self):
        formulario = self._formulario(bloco_apoio="a" * (LIMITE_DO_BLOCO_DE_APOIO + 1))

        self.assertFalse(formulario.is_valid())
        self.assertIn("bloco_apoio", formulario.errors)

    def test_mensagem_acima_do_limite_do_predio_e_recusada(self):
        formulario = self._formulario(
            mensagem="palavra " * (LIMITE_DA_MENSAGEM_DO_PREDIO // 5 + 5)
        )

        self.assertFalse(formulario.is_valid())
        self.assertIn("mensagem", formulario.errors)

    def test_icone_fora_do_catalogo_vira_o_padrao(self):
        formulario = self._formulario(icone_assunto="nao-existe")

        self.assertTrue(formulario.is_valid(), formulario.errors)
        self.assertEqual(formulario.cleaned_data["icone_assunto"], ICONE_PADRAO)


class MontagemPorTextoTests(BaseDoPredioTests):
    """O texto do morador vira comunicado — com a assistente e sem ela."""

    def test_texto_com_dado_pessoal_e_recusado_antes_da_ia(self):
        for texto in (
            "O morador do apto 302 Fulano reclamou do barulho.",
            "Fale com o síndico pelo CPF 123.456.789-00.",
        ):
            with self.subTest(texto=texto):
                with patch("apps.comunicacao.services.llm.disponivel", return_value=True):
                    with patch(
                        "apps.comunicacao.services.llm.pedir_json"
                    ) as pedir:
                        with self.assertRaises(services.ErroDeComunicacao):
                            services.montar_por_texto(
                                condominio=self.condominio, texto=texto
                            )
                        pedir.assert_not_called()

    def test_sem_ia_o_titulo_e_a_mensagem_recebem_o_texto(self):
        texto = "O elevador de serviço parou e a Atlas já foi chamada."

        with patch("apps.comunicacao.services.llm.disponivel", return_value=False):
            campos = services.montar_por_texto(
                condominio=self.condominio, texto=texto
            )

        self.assertEqual(campos["mensagem"], texto)
        self.assertEqual(campos["titulo"], texto[:120].strip())

    def test_com_ia_os_campos_sao_preenchidos(self):
        resposta = {
            "titulo": "Elevador parado",
            "selo": "EM CONSERTO",
            "tom_do_selo": TomDoSelo.URGENTE,
            "mensagem": "O elevador de serviço parou. A Atlas já foi chamada.",
            "bloco_apoio": "Previsão de volta ainda hoje.",
            "lista_titulo": "O QUE MUDA?",
            "itens_lista": [
                {"icone": "elevador", "texto": "Use o elevador social"},
                {"icone": "relogio", "texto": "Serviço das 8h às 18h"},
            ],
            "nota": "Agradecemos a compreensão.",
            "fechamento": "Contamos com vocês.",
            "icone_assunto": "elevador",
            "icone_mensagem": "ferramenta",
            "icone_apoio": "info",
        }

        with patch("apps.comunicacao.services.llm.disponivel", return_value=True):
            with patch(
                "apps.comunicacao.services.llm.pedir_json", return_value=resposta
            ):
                campos = services.montar_por_texto(
                    condominio=self.condominio,
                    texto="O elevador de serviço parou, a Atlas já foi chamada.",
                )

        self.assertEqual(campos["titulo"], "Elevador parado")
        self.assertEqual(campos["selo"], "EM CONSERTO")
        self.assertEqual(campos["tom_do_selo"], TomDoSelo.URGENTE)
        self.assertEqual(campos["icone_assunto"], "elevador")
        self.assertEqual(len(campos["itens_lista"]), 2)
        self.assertEqual(campos["itens_lista"][0]["icone"], "elevador")

    def test_icone_fora_do_catalogo_na_resposta_vira_o_padrao(self):
        resposta = {"icone_assunto": "inexistente", "icone_mensagem": "tambem-nao"}

        with patch("apps.comunicacao.services.llm.disponivel", return_value=True):
            with patch(
                "apps.comunicacao.services.llm.pedir_json", return_value=resposta
            ):
                campos = services.montar_por_texto(
                    condominio=self.condominio, texto="Aviso qualquer."
                )

        self.assertEqual(campos["icone_assunto"], ICONE_PADRAO)
        self.assertEqual(campos["icone_mensagem"], ICONE_PADRAO)


class AvisarNormalizadoTests(BaseDoPredioTests):
    """A volta ao normal em um toque: verde, com check, ligada ao anterior."""

    def test_cria_o_novo_verde_ligado_ao_anterior(self):
        anterior = self._comunicacao(icone_assunto="elevador")

        novo = services.avisar_normalizado(anterior, usuario=self.autor)

        self.assertEqual(novo.selo, "FUNCIONANDO")
        self.assertEqual(novo.tom_do_selo, TomDoSelo.RESOLVIDO)
        self.assertEqual(novo.icone_mensagem, "check")
        self.assertEqual(novo.estilo_fechamento, EstiloDeFechamento.FRASE)
        self.assertEqual(novo.icone_assunto, "elevador")
        self.assertEqual(novo.comunicado_anterior, anterior)
        self.assertTrue(novo.e_do_predio)

    def test_o_novo_aponta_para_o_anterior(self):
        anterior = self._comunicacao()

        novo = services.avisar_normalizado(anterior, usuario=self.autor)

        self.assertIn(novo, list(anterior.normalizacoes.all()))


class LembreteDeNormalizacaoTests(BaseDoPredioTests):
    """O lembrete de normalização: a origem concluída que ainda espera o aviso."""

    def _demanda_com_comunicado(self):
        demanda = criar_demanda(self.condominio, self.autor, titulo="Falta de água")
        aberto = services.criar_comunicacao(
            condominio=self.condominio,
            criado_por=self.autor,
            titulo="Falta de água",
            origem_tipo=OrigemComunicado.DEMANDA,
            origem_demanda=demanda,
        )
        demanda.refresh_from_db()
        return demanda, aberto

    def test_sem_comunicado_nao_pede_normalizacao(self):
        demanda = criar_demanda(self.condominio, self.autor, titulo="Falta de água")
        self.assertFalse(services.precisa_avisar_normalizacao(demanda))

    def test_com_comunicado_em_aberto_pede_normalizacao(self):
        demanda, _ = self._demanda_com_comunicado()
        self.assertTrue(services.precisa_avisar_normalizacao(demanda))

    def test_com_a_volta_ao_normal_avisada_nao_pede_mais(self):
        demanda, aberto = self._demanda_com_comunicado()
        services.avisar_normalizado(aberto, usuario=self.autor)
        demanda.refresh_from_db()
        self.assertFalse(services.precisa_avisar_normalizacao(demanda))


class AtalhoDeNormalizacaoAoConcluirTests(BaseDoPredioTests):
    """Concluir a manutenção sugere a volta ao normal quando há comunicado aberto.

    A conclusão redireciona para o detalhe, e é lá que a mensagem aparece. O
    atalho aponta para o mesmo endpoint da tela do comunicado; nada é criado
    sozinho — só se a pessoa tocar no botão.
    """

    def setUp(self):
        super().setUp()
        self.client.force_login(self.autor)

    def _concluir(self, manutencao):
        return self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {"descricao_servico": "Serviço concluído no dia."},
            follow=True,
        )

    def test_com_comunicado_em_aberto_a_mensagem_traz_o_atalho(self):
        manutencao = criar_manutencao(
            self.condominio, self.autor, titulo="Bomba parada"
        )
        aberto = criar_comunicacao(
            self.condominio,
            self.autor,
            titulo="Bomba parada",
            tom_do_selo=TomDoSelo.PADRAO,
            origem_tipo=OrigemComunicado.MANUTENCAO,
            origem_manutencao=manutencao,
        )

        resposta = self._concluir(manutencao)

        self.assertContains(resposta, "Avisar que voltou ao normal")
        self.assertContains(
            resposta, reverse("comunicacao:normalizar", args=[aberto.pk])
        )

    def test_sem_comunicado_a_mensagem_nao_traz_o_atalho(self):
        manutencao = criar_manutencao(
            self.condominio, self.autor, titulo="Bomba parada"
        )

        resposta = self._concluir(manutencao)

        self.assertNotContains(resposta, "Avisar que voltou ao normal")
