"""Filtro e paginação na lista de manutenções.

Filtrar e paginar valem juntos: a página mostra o recorte do que foi filtrado,
nunca um recorte do conjunto inteiro. Mudar de página mantém o que foi pedido,
e mudar o filtro recomeça da primeira página.
"""
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.manutencoes.constants import StatusManutencao, TipoManutencao
from apps.manutencoes.models import EvidenciaManutencao
from apps.manutencoes.services import (
    alterar_status,
    concluir_manutencao,
    criar_manutencao,
)
from apps.manutencoes.tests.apoio import (
    StorageDeMentira,
    criar_condominio,
    criar_pessoa,
    criar_vinculo,
    jpg,
)

TAMANHO = 20


class ListagemFiltradaEPaginadaTests(TestCase):
    """Trinta manutenções: vinte e cinco abertas e cinco em andamento."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

        for numero in range(1, 26):
            self._manutencao(f"Aberta {numero:02d}")
        for numero in range(1, 6):
            manutencao = self._manutencao(f"Andamento {numero:02d}")
            alterar_status(
                manutencao=manutencao,
                usuario=self.gestao,
                novo_status=StatusManutencao.EM_ANDAMENTO,
            )

    def _manutencao(self, titulo):
        return criar_manutencao(
            condominio=self.condominio, criado_por=self.gestao, titulo=titulo
        )

    def _abrir(self, **parametros):
        resposta = self.client.get(reverse("manutencoes:listagem"), parametros)
        self.assertEqual(resposta.status_code, 200)
        return resposta

    def test_o_total_e_o_do_filtro_e_nao_o_do_condominio(self):
        resposta = self._abrir(status=StatusManutencao.ABERTA)
        self.assertEqual(resposta.context["total"], 25)
        self.assertEqual(len(resposta.context["manutencoes"]), TAMANHO)
        self.assertContains(resposta, "Mostrando 1–20 de 25 registros")

    def test_a_pagina_seguinte_continua_dentro_do_filtro(self):
        resposta = self._abrir(status=StatusManutencao.ABERTA, page=2)
        pagina = resposta.context["pagina_manutencoes"]
        self.assertEqual(pagina.number, 2)
        self.assertEqual(pagina.paginator.count, 25)
        self.assertEqual(len(resposta.context["manutencoes"]), 5)
        self.assertFalse(pagina.has_next())

    def test_filtro_sem_resultado_distingue_ausencia_de_resultado(self):
        resposta = self._abrir(status=StatusManutencao.CANCELADA)
        self.assertEqual(resposta.context["manutencoes"], [])
        self.assertEqual(resposta.context["total"], 0)
        self.assertContains(resposta, "Nenhum resultado encontrado")

    def test_navegar_de_pagina_nao_apaga_o_filtro(self):
        resposta = self._abrir(status=StatusManutencao.ABERTA, page=2)
        self.assertContains(resposta, f"status={StatusManutencao.ABERTA}")
        self.assertContains(resposta, "page=1")

    def test_so_ofertas_de_limpar_aparecem_quando_ha_o_que_limpar(self):
        com_filtro = self._abrir(status=StatusManutencao.ABERTA)
        self.assertContains(com_filtro, "Limpar filtros")

        sem_filtro = self._abrir()
        self.assertNotContains(sem_filtro, "Limpar filtros")

    def test_trocar_o_tamanho_traz_mais_registros_numa_pagina(self):
        resposta = self._abrir(per_page=50)
        pagina = resposta.context["pagina_manutencoes"]
        self.assertEqual(pagina.paginator.per_page, 50)
        self.assertEqual(len(resposta.context["manutencoes"]), 30)
        self.assertContains(resposta, "Mostrando 1–30 de 30 registros")

    def test_tamanho_fora_das_opcoes_cai_no_padrao(self):
        resposta = self._abrir(per_page=37)
        pagina = resposta.context["pagina_manutencoes"]
        self.assertEqual(pagina.paginator.per_page, TAMANHO)

    def test_pagina_fora_do_alcance_cai_na_ultima_disponivel(self):
        resposta = self._abrir(status=StatusManutencao.ABERTA, page=99)
        pagina = resposta.context["pagina_manutencoes"]
        self.assertEqual(pagina.number, 2)
        self.assertEqual(len(resposta.context["manutencoes"]), 5)

    def test_pagina_sem_numero_cai_na_primeira(self):
        resposta = self._abrir(page="abc")
        pagina = resposta.context["pagina_manutencoes"]
        self.assertEqual(pagina.number, 1)

    def test_lista_vazia_nao_mostra_rodape(self):
        resposta = self._abrir(status=StatusManutencao.CANCELADA)
        self.assertNotContains(resposta, "Mostrando")


class BaseDaListagemObjetiva(TestCase):
    """Um condomínio com a gestão dentro, para as telas da lista."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)

    def _manutencao(self, titulo, **campos):
        return criar_manutencao(
            condominio=self.condominio, criado_por=self.gestao, titulo=titulo, **campos
        )

    def _listar(self, **parametros):
        resposta = self.client.get(reverse("manutencoes:listagem"), parametros)
        self.assertEqual(resposta.status_code, 200)
        return resposta

    def _concluir(self, manutencao):
        return concluir_manutencao(
            manutencao=manutencao, usuario=self.gestao, descricao_servico="Feito."
        )


class AbasEChipsDaListagemTests(BaseDaListagemObjetiva):
    """A operação corrente de um lado, o encerrado do outro; chips com contador."""

    def test_a_lista_nao_usa_eyebrow_de_operacao(self):
        resposta = self._listar()
        self.assertNotContains(resposta, "OPERAÇÃO")

    def test_aba_ativas_nao_mostra_concluida(self):
        self._manutencao("Em curso")
        self._concluir(self._manutencao("Encerrada"))

        resposta = self._listar()

        self.assertEqual(resposta.context["aba"], "ativas")
        self.assertContains(resposta, "Em curso")
        self.assertNotContains(resposta, "Encerrada")

    def test_aba_concluidas_mostra_so_as_encerradas(self):
        self._manutencao("Em curso")
        self._concluir(self._manutencao("Encerrada"))

        resposta = self._listar(aba="concluidas")

        self.assertEqual(resposta.context["aba"], "concluidas")
        self.assertContains(resposta, "Encerrada")
        self.assertNotContains(resposta, "Em curso")

    def test_chip_conta_exatamente_as_linhas_que_mostra(self):
        self._manutencao("Atrasada", data_prevista=date(2020, 1, 1))
        esperando = self._manutencao("Esperando")
        alterar_status(
            manutencao=esperando,
            usuario=self.gestao,
            novo_status=StatusManutencao.AGUARDANDO,
        )
        self._concluir(self._manutencao("Fechada"))

        resposta = self._listar()
        chips = {chip["chave"]: chip["total"] for chip in resposta.context["chips"]}

        self.assertEqual(chips["atrasadas"], 1)
        self.assertEqual(chips["esperando"], 1)
        self.assertEqual(chips["sem_responsavel"], 2)
        self.assertEqual(chips["concluidas_mes"], 1)
        self.assertContains(resposta, "Atrasadas")

        # O número do chip é o número de linhas que ele abre.
        recorte = self._listar(chip="atrasadas")
        self.assertEqual(len(recorte.context["manutencoes"]), chips["atrasadas"])

    def test_chip_concluidas_do_mes_abre_a_aba_concluidas(self):
        self._concluir(self._manutencao("Fechada"))

        resposta = self._listar(chip="concluidas_mes")

        self.assertEqual(resposta.context["aba"], "concluidas")
        self.assertContains(resposta, "Fechada")


class MaisDetalhesERevisaoTests(BaseDaListagemObjetiva):
    """Só o essencial à vista; o resto mora no bloco recolhido e volta ao editar."""

    def test_campos_de_mais_detalhes_ficam_no_bloco_recolhido(self):
        resposta = self._listar()
        html = resposta.content.decode()
        inicio = html.index('id="mais-detalhes-manutencao"')
        bloco = html[inicio:]

        for campo in (
            "responsavel",
            "equipamento",
            "fornecedor",
            "proximo_passo",
            "data_prevista",
            "custo_previsto",
        ):
            self.assertIn(f'name="{campo}"', bloco)

    def test_editar_salva_sem_servico_realizado(self):
        manutencao = self._manutencao("Antiga", descricao_problema="Vazando.")
        # O serviço realizado já guardado não pode ser apagado ao editar.
        manutencao.descricao_servico = "Serviço anterior."
        manutencao.save(update_fields=["descricao_servico"])

        resposta = self.client.post(
            reverse("manutencoes:editar", args=[manutencao.pk]),
            {
                "condominio": str(self.condominio.pk),
                "tipo": TipoManutencao.CORRETIVA,
                "titulo": "Nova",
                "descricao_problema": "Ainda vazando.",
                "local": "",
                "responsavel": "",
            },
        )

        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.titulo, "Nova")
        self.assertEqual(manutencao.descricao_servico, "Serviço anterior.")

    def test_modal_de_editar_leva_o_condominio_escondido(self):
        """O modal edita dentro do condomínio certo: o campo vai junto, escondido."""
        manutencao = self._manutencao("Antiga")
        resposta = self.client.get(
            reverse("manutencoes:detalhe", args=[manutencao.pk])
        )
        html = resposta.content.decode()
        inicio = html.index('id="editar-manutencao"')
        modal = html[inicio : html.index("</form>", inicio)]
        self.assertIn('name="condominio"', modal)


class ConcluirPelaListaTests(BaseDaListagemObjetiva):
    """Concluir pelo modal da lista grava serviço, custo real e foto num só passo."""

    def setUp(self):
        super().setUp()
        self.provider = StorageDeMentira()
        patcher = patch(
            "apps.manutencoes.evidencias.obter_provider", return_value=self.provider
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_concluir_grava_servico_custo_e_foto(self):
        manutencao = self._manutencao("Bomba")

        resposta = self.client.post(
            reverse("manutencoes:concluir", args=[manutencao.pk]),
            {
                "descricao_servico": "Trocado o selo mecânico.",
                "custo_real": "350.00",
                "evidencias": [jpg()],
            },
        )

        self.assertEqual(resposta.status_code, 302)
        manutencao.refresh_from_db()
        self.assertEqual(manutencao.status, StatusManutencao.CONCLUIDA)
        self.assertEqual(manutencao.descricao_servico, "Trocado o selo mecânico.")
        self.assertEqual(manutencao.custo_real, Decimal("350.00"))
        self.assertEqual(
            EvidenciaManutencao.objects.filter(manutencao=manutencao).count(), 1
        )
