"""O comunicado que já chega montado quando vem de uma demanda ou manutenção.

O que se verifica aqui é o item central do pedido: abrir a tela a partir de uma
origem não deixa o campo vazio nem copia o texto interno cru — a montagem lê o
título, a descrição, o local, a situação, o fornecedor, a previsão e as últimas
atualizações, e devolve o comunicado pronto para revisão. O que não pode ir para
o morador (unidade com nome, valor) é mascarado antes de falar com a assistente.
Um assunto interno não gera card sozinho: a tela pergunta antes. O formulário
enxuto esconde o que é padrão em "Mais opções", e a prévia é a imagem real do
A4, com a logo do condomínio. Sem assistente, o título nasce do local e da
situação, e a mensagem fica para a síndica.

Nada de rede: a assistente é simulada e o armazenamento é o de mentira.
"""
from datetime import date
from io import BytesIO
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from PIL import Image

from apps.condominios.constants import Papel
from apps.manutencoes.tests.apoio import criar_fornecedor

from .. import services
from .apoio import (
    criar_condominio,
    criar_demanda,
    criar_local,
    criar_manutencao,
    criar_pessoa,
    criar_vinculo,
)


class BaseDaOrigemTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.autor = criar_pessoa("sindica@exemplo.test", "Síndica")
        criar_vinculo(self.autor, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.autor)
        self.local = criar_local(self.condominio, nome="Garagem")

    def _endereco(self, origem, pk):
        return f"{reverse('comunicacao:criar')}?{origem}={pk}"


class MontagemDaOrigemTests(BaseDaOrigemTests):
    """A tela abre montada: a síndica revisa, não digita."""

    def test_abrir_da_demanda_ja_traz_titulo_e_mensagem(self):
        demanda = criar_demanda(
            self.condominio,
            self.autor,
            titulo="Vazamento na garagem",
            descricao="Água no chão da garagem.",
            local=self.local,
        )
        resposta_ia = {
            "titulo": "Água na garagem",
            "mensagem": "A garagem está molhada e será seca nos próximos dias.",
        }

        with patch("apps.comunicacao.services.llm.disponivel", return_value=True):
            with patch(
                "apps.comunicacao.services.llm.pedir_json", return_value=resposta_ia
            ):
                resposta = self.client.get(
                    self._endereco("demanda", demanda.pk)
                )

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Água na garagem")
        self.assertContains(
            resposta, "A garagem está molhada e será seca nos próximos dias."
        )

    def test_payload_da_ia_tem_os_fatos_e_nao_vaza_dado_do_morador(self):
        fornecedor = criar_fornecedor(self.condominio, nome="Atlas Elevadores")
        manutencao = criar_manutencao(
            self.condominio,
            self.autor,
            titulo="Analisar a vazão de água",
            descricao_problema=(
                "A moradora do apto 301 Anastasia pediu a análise. "
                "Orçamento estimado em R$ 5.000."
            ),
            local=self.local,
            fornecedor=fornecedor,
            data_prevista=date(2026, 3, 10),
        )
        capturado = {}

        def pedir_json(*, sistema, pedido, modulo, condominio):
            capturado["pedido"] = pedido
            return {"titulo": "Variação na água", "mensagem": "Pode variar."}

        with patch("apps.comunicacao.services.llm.disponivel", return_value=True):
            with patch(
                "apps.comunicacao.services.llm.pedir_json", side_effect=pedir_json
            ):
                self.client.get(self._endereco("manutencao", manutencao.pk))

        pedido = capturado["pedido"]
        self.assertIn("Garagem", pedido)
        self.assertIn("Aberta", pedido)
        self.assertIn("Atlas Elevadores", pedido)
        self.assertIn("10/03/2026", pedido)
        self.assertNotIn("301", pedido)
        self.assertNotIn("Anastasia", pedido)
        self.assertNotIn("R$", pedido)

    def test_assunto_interno_pergunta_antes_de_montar(self):
        demanda = criar_demanda(
            self.condominio,
            self.autor,
            titulo="Estudo de orçamento",
            descricao="Cotação de três empresas para revisar o contrato.",
        )

        with patch("apps.comunicacao.services.llm.disponivel", return_value=True):
            with patch(
                "apps.comunicacao.services.llm.pedir_json",
                return_value={"sem_impacto": True},
            ):
                resposta = self.client.get(self._endereco("demanda", demanda.pk))

        self.assertContains(
            resposta,
            "Esta demanda parece interna. Quer avisar os moradores mesmo assim?",
        )
        self.assertContains(resposta, "Montar assim mesmo")
        self.assertNotContains(resposta, 'id="eithra-previa"')

    def test_mais_opcoes_vem_fechado_e_publico_e_todos_os_moradores(self):
        demanda = criar_demanda(
            self.condominio,
            self.autor,
            titulo="Vazamento na garagem",
            descricao="Água no chão.",
            local=self.local,
        )

        with patch("apps.comunicacao.services.llm.disponivel", return_value=True):
            with patch(
                "apps.comunicacao.services.llm.pedir_json",
                return_value={"titulo": "Água", "mensagem": "Vamos secar."},
            ):
                resposta = self.client.get(self._endereco("demanda", demanda.pk))

        self.assertContains(resposta, "Mais opções")
        self.assertNotContains(resposta, 'class="eithra-bloco-predio mt-3" open')
        self.assertContains(resposta, 'value="todos" selected')

    def test_sem_ia_o_titulo_vem_do_local_e_da_situacao(self):
        demanda = criar_demanda(
            self.condominio,
            self.autor,
            titulo="Assunto interno",
            descricao="Detalhe da origem.",
            local=self.local,
        )

        with patch("apps.comunicacao.services.llm.disponivel", return_value=False):
            campos = services.montar_da_origem(
                condominio=self.condominio,
                origem={"origem_demanda": demanda},
            )

        self.assertEqual(campos["titulo"], "Garagem · Aberta")
        self.assertEqual(campos["mensagem"], "")


class PreviaRealTests(BaseDaOrigemTests):
    """A prévia é a imagem que vai sair: o A4 real, com a logo do condomínio."""

    def test_previa_devolve_png_a4_com_a_logo(self):
        self.condominio.logo_storage_key = "condominios/logos/alpha.png"
        self.condominio.save(update_fields=["logo_storage_key"])

        buffer = BytesIO()
        Image.new("RGB", (240, 80), "white").save(buffer, "PNG")
        logo = buffer.getvalue()

        endereco = (
            f"{reverse('comunicacao:previa')}?condominio={self.condominio.pk}"
            "&layout=predio&titulo=Aviso&mensagem=Olá, moradores"
        )
        with patch(
            "apps.comunicacao.services.logo_do_condominio.conteudo", return_value=logo
        ) as conteudo:
            resposta = self.client.get(endereco)

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta["Content-Type"], "image/png")
        imagem = Image.open(BytesIO(resposta.content))
        self.assertEqual(imagem.size, (1240, 1754))
        conteudo.assert_called_once()
