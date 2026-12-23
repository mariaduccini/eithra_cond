"""69 — a síndica inclui, edita, tira e ordena assuntos da pauta; a tela mostra só os ativos."""
from django.test import TestCase
from django.urls import reverse

from apps.condominios.constants import Papel
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.governanca.models import ItemDePauta


class PautaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.c = criar_condominio("Pauta")
        cls.sindica = criar_pessoa("pauta@exemplo.test", "Síndica")
        criar_vinculo(cls.sindica, cls.c, Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.sindica)

    def post(self, nome, *args, **dados):
        dados["condominio"] = str(self.c.pk)
        return self.client.post(reverse(f"governanca:{nome}", args=args), dados)

    def tela(self):
        return self.client.get(reverse("governanca:assembleia") + f"?condominio={self.c.pk}")

    def test_incluir_aparece_na_tela(self):
        self.post("criar_item_de_pauta", titulo="Aluguel por temporada", proposta="Regras de uso", tipo="votacao", quorum="simples")
        self.assertContains(self.tela(), "Aluguel por temporada")

    def test_tirar_da_pauta_some_da_lista_e_volta(self):
        self.post("criar_item_de_pauta", titulo="Pet na área comum")
        item = ItemDePauta.objects.get()
        self.post("alternar_item_de_pauta", item.pk)
        item.refresh_from_db()
        self.assertFalse(item.ativo)
        self.assertContains(self.tela(), "fora da pauta")
        self.post("alternar_item_de_pauta", item.pk)
        item.refresh_from_db()
        self.assertTrue(item.ativo)

    def test_mover_troca_a_ordem(self):
        self.post("criar_item_de_pauta", titulo="Primeiro")
        self.post("criar_item_de_pauta", titulo="Segundo")
        segundo = ItemDePauta.objects.get(titulo="Segundo")
        self.post("mover_item_de_pauta", segundo.pk, direcao="subir")
        ordem = list(ItemDePauta.objects.order_by("ordem").values_list("titulo", flat=True))
        self.assertEqual(ordem, ["Segundo", "Primeiro"])

    def test_morador_nao_inclui(self):
        morador = criar_pessoa("m-pauta@exemplo.test", "Morador")
        criar_vinculo(morador, self.c, Papel.MORADOR)
        self.client.force_login(morador)
        resposta = self.post("criar_item_de_pauta", titulo="Invasão")
        self.assertIn(resposta.status_code, (403, 404))
        self.assertFalse(ItemDePauta.objects.exists())
