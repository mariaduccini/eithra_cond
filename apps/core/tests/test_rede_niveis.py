"""67 — na rede, nenhum lugar fica solto: cada local se liga ao seu nível, e as
ligações de dependência (água, energia, gás) aparecem como "alimenta"."""
from django.core.cache import cache
from django.test import TestCase

from apps.cadastros.models import Dependencia, Equipamento, LocalOperacional
from apps.cadastros.models import TipoDeDependencia as T
from apps.core import rede
from apps.demandas.tests.apoio import criar_condominio


class RedeComNiveisTests(TestCase):
    def setUp(self):
        cache.clear()
        self.c = criar_condominio("Rede 67")
        self.vrp = LocalOperacional.objects.create(condominio=self.c, nome="10º andar · VRP")
        self.quinto = LocalOperacional.objects.create(condominio=self.c, nome="5º andar")
        self.bomba = Equipamento.objects.create(condominio=self.c, nome="Bomba de recalque 1")

    def ligacoes_de(self, dados, chave):
        return [l for l in dados["ligacoes"] if chave in (l["de"], l["para"])]

    def test_local_sem_nada_se_liga_ao_nivel(self):
        dados = rede._montar(self.c)
        chave = f"local:{self.quinto.pk}"
        ligadas = self.ligacoes_de(dados, chave)
        self.assertTrue(any("nivel:baixos" in (l["de"], l["para"]) for l in ligadas))
        self.assertEqual(dados["nos"]["nivel:baixos"]["tipo"], "nivel")

    def test_dependencia_vira_ligacao_alimenta(self):
        Dependencia.objects.create(condominio=self.c, tipo=T.AGUA, origem_equipamento=self.bomba,
                                   destino_local=self.vrp)
        Dependencia.objects.create(condominio=self.c, tipo=T.AGUA, origem_local=self.vrp,
                                   andar_de=3, andar_ate=10)
        dados = rede._montar(self.c)
        tipos = {(l["de"], l["para"]): l["tipo"] for l in dados["ligacoes"]}
        par = tuple(sorted((f"equipamento:{self.bomba.pk}", f"local:{self.vrp.pk}")))
        self.assertIn("alimenta", tipos[par])
        par_faixa = tuple(sorted((f"local:{self.vrp.pk}", f"local:{self.quinto.pk}")))
        self.assertIn(par_faixa, tipos)
