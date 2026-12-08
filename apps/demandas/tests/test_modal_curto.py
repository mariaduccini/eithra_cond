"""Os modais curtos da demanda: o essencial à vista, o resto em Mais detalhes.

Vigia o recorte do modal de edição — título, local e responsável antes do link
"+ Mais detalhes", o resto depois dele — e o "Completar", que mostra só os
campos vazios, com os demais escondidos para a mesma gravação.
"""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel

from .apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from ..services import criar_demanda


def _formulario(corpo, id_modal):
    """O trecho do formulário de um modal, do id do modal até o fim do form."""
    inicio = corpo.index(f'id="{id_modal}"')
    return corpo[inicio : corpo.index("</form>", inicio)]


class ModalCurtoDeDemandaTests(TestCase):
    """Título, local e responsável à vista; o resto fica em Mais detalhes."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Fernanda")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)
        self.local = criar_local(self.condominio, "Casa de máquinas")
        # Sem responsável: é justamente a falta que o "Completar" preenche.
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Bomba de recalque com vazamento",
            descricao="Vazamento visível junto da base da bomba.",
            local=self.local,
        )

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
        self.assertIn("+ Mais detalhes (relato, tipo, prazo, equipamento)", formulario)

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

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao-equip@exemplo.test", "Sandra")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)
        self.decimo = criar_local(self.condominio, "10º andar")
        self.terreo = criar_local(self.condominio, "Térreo")
        criar_equipamento(
            self.condominio,
            "Acionador e sirene de alarme",
            local=self.decimo,
            patrimonio="AL-10",
        )
        criar_equipamento(
            self.condominio,
            "Acionador e sirene de alarme",
            local=self.terreo,
        )
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Alarme do 10º andar",
            descricao="O acionador dispara sozinho.",
            local=self.decimo,
        )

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
