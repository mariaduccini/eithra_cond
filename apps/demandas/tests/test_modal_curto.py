"""Os modais curtos da demanda: o essencial à vista, o resto em Mais detalhes.

Vigia o recorte do modal de edição — título, local e responsável antes do link
"+ Mais detalhes", o resto depois dele — e o "Completar", que mostra só os
campos vazios, com os demais escondidos para a mesma gravação.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.condominios.models import Condominio

from .apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from ..derivacao import equipamento_do_relato
from ..forms import DemandaForm
from ..services import criar_demanda


def _formulario(corpo, id_modal):
    """O trecho do formulário de um modal, do id do modal até o fim do form."""
    inicio = corpo.index(f'id="{id_modal}"')
    return corpo[inicio : corpo.index("</form>", inicio)]


class ModalCurtoDeDemandaTests(TestCase):
    """Título, local e responsável à vista; o resto fica em Mais detalhes."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Fernanda")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.local = criar_local(cls.condominio, "Casa de máquinas")
        # Sem responsável: é justamente a falta que o "Completar" preenche.
        cls.demanda = criar_demanda(
            condominio=cls.condominio,
            criado_por=cls.gestao,
            titulo="Bomba de recalque com vazamento",
            descricao="Vazamento visível junto da base da bomba.",
            local=cls.local,
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _abrir(self):
        resposta = self.client.get(
            reverse("demandas:detalhe", args=[self.demanda.pk]),
            {"abrir": "editar"},
        )
        self.assertEqual(resposta.status_code, 200)
        return resposta.content.decode()

    def test_editar_demanda_mostra_so_o_essencial(self):
        formulario = _formulario(self._abrir(), "editar-demanda")
        referencia = formulario.index('id="mais-detalhes-demanda-edicao"')
        # O essencial fica antes do link de mais detalhes.
        self.assertLess(formulario.index('name="titulo"'), referencia)
        self.assertLess(formulario.index('name="local_texto"'), referencia)
        self.assertLess(formulario.index('name="responsavel"'), referencia)
        # O resto fica dentro de Mais detalhes.
        self.assertGreater(formulario.index('name="relato"'), referencia)
        self.assertGreater(formulario.index('name="equipamento"'), referencia)
        self.assertGreater(formulario.index('name="tipo_problema"'), referencia)
        self.assertGreater(formulario.index('name="prazo"'), referencia)
        self.assertIn(
            "+ Mais detalhes (relato, tipo, compra, prazo, equipamento)", formulario
        )

    def test_completar_mostra_so_o_que_falta(self):
        corpo = self._abrir()
        # A falta vira botão que abre o Completar já no campo certo.
        self.assertIn('data-eithra-foco="responsavel"', corpo)
        self.assertIn('data-bs-target="#completar-demanda"', corpo)
        # E o Completar existe, com o que faltava à vista e o resto escondido.
        formulario = _formulario(corpo, "completar-demanda")
        self.assertIn('name="responsavel"', formulario)
        # O título não falta: vai escondido, com o valor atual, para a gravação.
        self.assertIn('name="titulo"', formulario)
        self.assertIn('type="hidden"', formulario)

    def test_sem_responsavel_nao_vira_fato_preenchido(self):
        corpo = self._abrir()
        # "Sem responsável" é ausência: não conta como dado preenchido.
        self.assertNotIn(
            '<div class="eithra-doc-fato-valor">Sem responsável</div>', corpo
        )


class BuscaDeEquipamentoTests(TestCase):
    """O campo de equipamento distingue os homônimos do cadastro.

    O cadastro tem vários equipamentos com o mesmo nome em lugares diferentes —
    "Acionador e sirene de alarme" em cada andar. O rótulo de cada um passa a
    trazer o local (e o patrimônio, quando existe), e a tela troca a lista
    comprida por uma busca. Nenhum registro é unido nem apagado.
    """

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio("Alpha")
        cls.gestao = criar_pessoa("gestao-equip@exemplo.test", "Sandra")
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.decimo = criar_local(cls.condominio, "10º andar")
        cls.terreo = criar_local(cls.condominio, "Térreo")
        criar_equipamento(
            cls.condominio,
            "Acionador e sirene de alarme",
            local=cls.decimo,
            patrimonio="AL-10",
        )
        criar_equipamento(
            cls.condominio,
            "Acionador e sirene de alarme",
            local=cls.terreo,
        )
        cls.demanda = criar_demanda(
            condominio=cls.condominio,
            criado_por=cls.gestao,
            titulo="Alarme do 10º andar",
            descricao="O acionador dispara sozinho.",
            local=cls.decimo,
        )

    def setUp(self):
        self.client.force_login(self.gestao)

    def _abrir(self):
        resposta = self.client.get(
            reverse("demandas:detalhe", args=[self.demanda.pk]),
            {"abrir": "editar"},
        )
        self.assertEqual(resposta.status_code, 200)
        return resposta.content.decode()

    def _campo_equipamento(self, corpo):
        inicio = corpo.index('<select name="equipamento"')
        return corpo[inicio : corpo.index("</select>", inicio)]

    def test_o_rotulo_traz_o_local_e_o_patrimonio(self):
        campo = self._campo_equipamento(self._abrir())
        self.assertIn("Acionador e sirene de alarme — 10º andar — AL-10", campo)
        self.assertIn("Acionador e sirene de alarme — Térreo", campo)

    def test_sem_equipamento_continua_sendo_uma_escolha(self):
        campo = self._campo_equipamento(self._abrir())
        self.assertIn(">Sem equipamento definido</option>", campo)

    def test_o_equipamento_do_local_da_demanda_vem_primeiro(self):
        campo = self._campo_equipamento(self._abrir())
        self.assertLess(campo.index("10º andar"), campo.index("Térreo"))

    def test_a_busca_com_sugestoes_esta_na_tela(self):
        corpo = self._abrir()
        self.assertIn("data-eithra-busca-equipamento", corpo)
        self.assertIn("data-eithra-equipamento-campo", corpo)
        self.assertIn("Nenhum equipamento do cadastro combina com a busca.", corpo)

    def test_a_opcao_do_equipamento_traz_o_local_em_dados_proprios(self):
        # A busca recorta pelo local escolhido; para isso a opção carrega o
        # vínculo em dados próprios, sem depender de ler o rótulo.
        campo = self._campo_equipamento(self._abrir())
        self.assertIn(f'data-local="{self.decimo.pk}"', campo)
        self.assertIn(f'data-local-nome="{self.decimo.nome}"', campo)

    def test_a_lista_de_locais_traz_o_id_de_cada_um(self):
        corpo = self._abrir()
        self.assertIn(f'data-local-id="{self.decimo.pk}"', corpo)
        self.assertIn(f'data-local-id="{self.terreo.pk}"', corpo)

    def test_a_nota_do_recorte_esta_na_tela(self):
        corpo = self._abrir()
        self.assertIn("data-eithra-equipamento-local-nota", corpo)
        self.assertIn("eithra-equipamento-local-nota", corpo)


class VinculoLocalEquipamentoTests(TestCase):
    """O local recorta os equipamentos, e o vínculo do cadastro não muda sozinho.

    Escolher o lugar não escolhe equipamento por conta própria: uma compra para
    a piscina pode ser do lugar, sem ser do filtro. Quando o equipamento vive em
    outro sublocal, a tela mostra o caminho inteiro e recusa, sem tocar no
    cadastro.
    """

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao-vinculo@exemplo.test", "Rita")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)
        self.piscina = criar_local(self.condominio, "Playground · Piscina")
        self.casa_de_bombas = criar_local(
            self.condominio, "G2 · Casa de bombas da piscina"
        )
        self.filtro = criar_equipamento(
            self.condominio, "Filtro da piscina", local=self.casa_de_bombas
        )

    def _montar(self, **campos):
        dados = {
            "condominio": str(self.condominio.pk),
            "titulo": "Comprar cloro para a piscina",
            "descricao": "Precisamos repor o cloro.",
        }
        dados.update(campos)
        return DemandaForm(
            dados,
            condominios=Condominio.objects.filter(pk=self.condominio.pk),
        )

    def test_o_local_escolhido_nao_traz_equipamento_sozinho(self):
        form = self._montar(local_texto=self.piscina.nome, equipamento="")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["local"], self.piscina)
        self.assertIsNone(form.cleaned_data["equipamento"])

    def test_o_relato_da_compra_nao_vira_o_filtro_da_piscina(self):
        # Mesmo sistema e mesma área não bastam: só o nome citado casa.
        equipamento, _ = equipamento_do_relato(
            "Comprar cloro e produto para a piscina.", self.condominio
        )
        self.assertIsNone(equipamento)

    def test_o_equipamento_do_local_combina(self):
        luz = criar_equipamento(
            self.condominio, "Iluminação da piscina", local=self.piscina
        )
        form = self._montar(local_texto=self.piscina.nome, equipamento=str(luz.pk))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["equipamento"], luz)

    def test_equipamento_de_outro_sublocal_recusa_com_o_caminho(self):
        form = self._montar(
            local_texto=self.piscina.nome, equipamento=str(self.filtro.pk)
        )
        self.assertFalse(form.is_valid())
        erro = " ".join(form.errors["equipamento"])
        self.assertIn(self.casa_de_bombas.nome, erro)
        self.assertIn(self.piscina.nome, erro)
        self.assertIn("não foi alterado", erro)
        # O vínculo cadastral segue intacto.
        self.filtro.refresh_from_db()
        self.assertEqual(self.filtro.local_id, self.casa_de_bombas.pk)
