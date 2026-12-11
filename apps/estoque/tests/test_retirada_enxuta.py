"""A retirada enxuta: item, local em chips, quem pegou e para quê.

O que se fixa aqui: o modal da portaria perdeu o «select» de local e ganhou os
chips; os locais mais usados vêm primeiro; a portaria cobra quem pegou antes de
gravar, e fora dela quem registra assume a retirada; o vínculo a uma demanda é
gravado; e o relato sugere o item, o destino e a pessoa.
"""
from decimal import Decimal

from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.services import criar_demanda
from apps.estoque.constants import TipoMovimentacaoEstoque
from apps.estoque.models import MovimentacaoEstoque
from apps.estoque.services import (
    locais_mais_usados,
    registrar_saida_do_trabalho,
)
from apps.estoque.tests.apoio import (
    criar_condominio,
    criar_item_estoque,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)

from decimal import Decimal


class BaseDeEstoque(TestCase):
    """Uma gestão ligada a um condomínio, com um item e um lugar de onde sai."""

    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, papel=Papel.SINDICA)
        self.client.force_login(self.gestao)
        self.item = criar_item_estoque(self.condominio, self.gestao)

    def _saida(self, item, quantidade, local=None):
        return registrar_saida_do_trabalho(
            condominio=self.condominio,
            item=item,
            usuario=self.gestao,
            quantidade=Decimal(quantidade),
            tipo=TipoMovimentacaoEstoque.SAIDA_USO,
            motivo="Uso de teste",
            local=local,
        )


class RetiradaNoPainelDaPortariaTests(BaseDeEstoque):
    """O modal da portaria usa chips de local, não o «select» antigo."""

    def test_o_modal_da_portaria_nao_tem_select_de_local(self):
        resposta = self.client.get(
            reverse("portaria:painel"), {"condominio": str(self.condominio.pk)}
        )
        self.assertEqual(resposta.status_code, 200)
        # O painel tem outros «select name="local"» (a agenda da portaria).
        # A conferência é só sobre o trecho do modal «Peguei do estoque».
        html = resposta.content.decode()
        inicio = html.find('id="retirada-rapida"')
        self.assertNotEqual(inicio, -1)
        trecho = html[inicio : html.find("</form>", inicio)]
        self.assertNotIn('<select name="local"', trecho)
        self.assertIn("data-eithra-local-chips", trecho)


class LocaisChipsTests(BaseDeEstoque):
    """Os locais mais usados vêm primeiro na lista de chips."""

    def test_mais_retirado_vem_primeiro(self):
        g4 = criar_local(self.condominio, "G4")
        playground = criar_local(self.condominio, "Playground")
        for _ in range(3):
            self._saida(self.item, 1, local=g4)
        self._saida(self.item, 1, local=playground)

        locais = locais_mais_usados(self.condominio)
        self.assertEqual(locais[0], g4)

        resposta = self.client.get(
            reverse("estoque:material_do_trabalho"),
            {"condominio": str(self.condominio.pk)},
        )
        self.assertEqual(resposta.json()["locais_chips"][0]["pk"], str(g4.pk))


class QuemPegouTests(BaseDeEstoque):
    """A portaria cobra quem pegou; fora dela, quem registra assume."""

    def setUp(self):
        super().setUp()
        # Quem opera a portaria é o porteiro. Nesta conta ele também alcança o
        # estoque (escopo global), para exercitar a regra do backend — que só
        # cobra o recado de quem pegou de quem tem o papel PORTEIRO.
        self.porteiro = criar_pessoa("porteiro@exemplo.test", "Porteiro")
        self.porteiro.is_superuser = True
        self.porteiro.save(update_fields=["is_superuser"])
        criar_vinculo(self.porteiro, self.condominio, papel=Papel.PORTEIRO)

    def _post(self, **campos):
        dados = {
            "condominio": str(self.condominio.pk),
            "material": f"{self.item.pk}:1",
        }
        dados.update(campos)
        return self.client.post(reverse("estoque:retirar_rapido"), dados)

    def test_portaria_sem_quem_pegou_nao_grava(self):
        self.client.force_login(self.porteiro)
        resposta = self._post()
        self.assertFalse(MovimentacaoEstoque.objects.exists())
        mensagens = [str(m) for m in get_messages(resposta.wsgi_request)]
        self.assertIn("Diga quem pegou o material.", mensagens)

    def test_sindica_sem_quem_pegou_assume_ela_mesma(self):
        self._post()
        movimento = MovimentacaoEstoque.objects.get()
        self.assertEqual(movimento.retirado_por, self.gestao)
        self.assertEqual(movimento.usuario, self.gestao)

    def test_prestador_grava_o_texto(self):
        self._post(retirado_por_texto="Zé da Empresa")
        movimento = MovimentacaoEstoque.objects.get()
        self.assertIsNone(movimento.retirado_por)
        self.assertEqual(movimento.retirado_por_texto, "Zé da Empresa")


class AbertosDoLocalTests(BaseDeEstoque):
    """O que está aberto volta só do local e do condomínio certos."""

    def setUp(self):
        super().setUp()
        self.g4 = criar_local(self.condominio, "G4")
        self.demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Vazamento na G4",
            local=self.g4,
        )
        outro = criar_condominio("Beta")
        self.local_alheio = criar_local(outro, "G4")
        gestao_alheia = criar_pessoa("beta@exemplo.test", "Beatriz")
        criar_vinculo(gestao_alheia, outro, papel=Papel.SINDICA)
        self.demanda_alheia = criar_demanda(
            condominio=outro,
            criado_por=gestao_alheia,
            titulo="Vazamento alheio",
            local=self.local_alheio,
        )

    def test_traz_so_o_aberto_do_local_e_do_condominio(self):
        resposta = self.client.get(
            reverse("estoque:abertos_do_local"),
            {"condominio": str(self.condominio.pk), "local": str(self.g4.pk)},
        )
        abertos = [item["pk"] for item in resposta.json()["abertos"]]
        self.assertIn(str(self.demanda.pk), abertos)
        self.assertNotIn(str(self.demanda_alheia.pk), abertos)

    def test_local_de_outro_condominio_nao_vaza(self):
        resposta = self.client.get(
            reverse("estoque:abertos_do_local"),
            {
                "condominio": str(self.condominio.pk),
                "local": str(self.local_alheio.pk),
            },
        )
        self.assertEqual(resposta.json()["abertos"], [])


class VinculoDaRetiradaTests(BaseDeEstoque):
    """A retirada pode ser ligada a uma demanda aberta do lugar."""

    def test_vinculo_com_demanda_grava_a_demanda(self):
        local = criar_local(self.condominio, "G4")
        demanda = criar_demanda(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Lâmpada queimada",
            local=local,
        )
        self.client.post(
            reverse("estoque:retirar_rapido"),
            {
                "condominio": str(self.condominio.pk),
                "material": f"{self.item.pk}:1",
                "local": str(local.pk),
                "vinculo": f"demanda:{demanda.pk}",
            },
        )
        movimento = MovimentacaoEstoque.objects.get()
        self.assertEqual(movimento.demanda, demanda)


class SugestaoDoRelatoTests(BaseDeEstoque):
    """O relato sugere o item, o destino e a pessoa — sem IA."""

    def test_relato_sugere_item_local_e_pessoa(self):
        g4 = criar_local(self.condominio, "G4")
        gerusio = criar_pessoa("gerusio@exemplo.test", "Gerusio")
        criar_vinculo(gerusio, self.condominio, papel=Papel.SUPERVISORA)

        resposta = self.client.get(
            reverse("estoque:material_do_trabalho"),
            {
                "condominio": str(self.condominio.pk),
                "texto": "peguei 2 lâmpadas para a G4, quem levou foi o Gerusio",
            },
        )
        dados = resposta.json()
        self.assertEqual(dados["chips"][0]["quantidade"], 2)
        self.assertEqual(dados["local_sugerido"], str(g4.pk))
        self.assertEqual(dados["pessoa_sugerida"], str(gerusio.pk))
