"""O que para quando algo do prédio para, e onde olhar primeiro numa falta.

Dados de teste, sem nada real. Unidade só entra como andar e contagem.
"""
from django.test import TestCase
from django.urls import reverse

from apps.cadastros import dependencias
from apps.cadastros.models import Dependencia, SituacaoDaDependencia as S, TipoDeDependencia as T
from apps.cadastros.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)
from apps.comunidade.models import Unidade
from apps.condominios.constants import Papel


class DependenciasTests(TestCase):
    def setUp(self):
        self.c = criar_condominio("Dependências")
        self.bomba1 = criar_equipamento(self.c, "Bomba de recalque 1")
        self.bomba2 = criar_equipamento(self.c, "Bomba de recalque 2")
        self.caixa = criar_local(self.c, "Cobertura · Reservatório superior")
        self.vrp = criar_local(self.c, "10º andar · VRP")
        self.elevador = criar_equipamento(self.c, "Elevador social")
        self.gerador = criar_equipamento(self.c, "Gerador")
        for andar in range(1, 13):
            Unidade.objects.create(condominio=self.c, identificador=f"{andar}01", andar=str(andar))

        def liga(origem, destino=None, **kw):
            campos = {"condominio": self.c, "tipo": kw.pop("tipo", T.AGUA)}
            campos["origem_equipamento" if hasattr(origem, "local_id") else "origem_local"] = origem
            if destino is not None:
                campos["destino_equipamento" if hasattr(destino, "local_id") else "destino_local"] = destino
            return Dependencia.objects.create(**campos, **kw)

        liga(self.bomba1, self.caixa, grupo_reserva="recalque")
        liga(self.bomba2, self.caixa, grupo_reserva="recalque")
        liga(self.caixa, andar_de=11, andar_ate=12)
        liga(self.caixa, self.vrp)
        liga(self.vrp, andar_de=3, andar_ate=10)
        liga(self.gerador, self.elevador, tipo=T.ENERGIA, situacao=S.DIVERGE)

    def test_caixa_parada_afeta_as_duas_zonas_juntas(self):
        r = dependencias.afetados(self.c, local=self.caixa)
        self.assertEqual(r["faixas"], [(3, 12)])
        self.assertEqual(r["unidades"], 10)
        self.assertIn(self.vrp, r["locais"])

    def test_uma_bomba_parada_e_coberta_pela_reserva(self):
        r = dependencias.afetados(self.c, equipamento=self.bomba1)
        self.assertEqual(r["faixas"], [])
        self.assertEqual(r["reservas"], ["Bomba de recalque 2"])

    def test_frase_nao_cita_apartamento(self):
        texto = dependencias.frase(self.c, dependencias.afetados(self.c, local=self.vrp))
        self.assertEqual(texto, "Sem água: 3º ao 10º andar.")

    def test_causas_de_um_andar_vao_do_perto_ao_longe(self):
        nomes = [c["nome"] for c in dependencias.causas_provaveis(self.c, andar=5)]
        self.assertEqual(nomes[0], str(self.vrp))
        self.assertIn(str(self.caixa), nomes)
        self.assertIn("Bomba de recalque 1", nomes)

    def test_ligacao_que_diverge_nao_entra_no_calculo(self):
        r = dependencias.afetados(self.c, equipamento=self.gerador)
        self.assertEqual(r["equipamentos"], [])
        self.assertEqual(len(r["divergencias"]), 1)

    def test_tela_das_ligacoes_e_so_da_gestao(self):
        sindica = criar_pessoa("s@exemplo.test")
        criar_vinculo(sindica, self.c, papel=Papel.SINDICA)
        self.client.force_login(sindica)
        resposta = self.client.get(reverse("cadastros:dependencias") + f"?condominio={self.c.pk}")
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Ligações do prédio")

        morador = criar_pessoa("m@exemplo.test")
        criar_vinculo(morador, self.c, papel=Papel.MORADOR)
        self.client.force_login(morador)
        resposta = self.client.get(reverse("cadastros:dependencias") + f"?condominio={self.c.pk}")
        self.assertIn(resposta.status_code, (403, 404))

    def test_confirmar_muda_a_situacao(self):
        sindica = criar_pessoa("s2@exemplo.test")
        criar_vinculo(sindica, self.c, papel=Papel.SINDICA)
        self.client.force_login(sindica)
        dep = Dependencia.objects.filter(origem_local=self.caixa, andar_de=11).get()
        self.client.post(reverse("cadastros:situacao_da_dependencia", args=[dep.pk]), {"situacao": "confirmada"})
        dep.refresh_from_db()
        self.assertEqual(dep.situacao, S.CONFIRMADA)
