"""89 — A síndica escolhe, na assembleia, quais obras abrem no desenho e em que local."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from apps.cadastros.models import LocalOperacional
from apps.cadastros.tests.apoio import entrar_como
from apps.condominios.constants import Papel
from apps.governanca.assembleia_projeto import locais_marcados, obra_discreta, obras_no_predio
from apps.governanca.constants import ClasseProjeto
from apps.governanca.models import Projeto
from apps.governanca.tests.test_assembleia import criar_condominio, criar_unidade, preencher


class EscolherObrasTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Alpha")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        criar_unidade(self.condominio, "Ap 1", Decimal("0.5"))
        preencher(self.condominio, self.gestao, 3, receita=1000, despesa=800)
        self.local = LocalOperacional.objects.create(condominio=self.condominio, nome="Piscina (borda infinita) e deck")
        self.projeto = Projeto.objects.create(
            condominio=self.condominio, nome="Obra", classe=ClasseProjeto.NECESSARIA,
            criado_por=self.gestao, observacao="Nota que fica",
        )
        self.url = reverse("governanca:obra_no_predio")

    def _post(self, local, discreta=False):
        dados = {"condominio": self.condominio.pk, "projeto": self.projeto.pk, "local": local}
        if discreta:
            dados["discreta"] = "1"
        return self.client.post(self.url, dados)

    def test_escolhe_e_tira_sem_mexer_no_resto_da_observacao(self):
        self._post(self.local.nome)
        self.projeto.refresh_from_db()
        self.assertEqual(locais_marcados(self.projeto), [self.local.nome])
        self.assertIn("Nota que fica", self.projeto.observacao)
        self.assertEqual(len(obras_no_predio(self.condominio)), 1)

        self._post("")
        self.projeto.refresh_from_db()
        self.assertEqual(locais_marcados(self.projeto), [])
        self.assertEqual(self.projeto.observacao, "Nota que fica")

    def test_obra_discreta_abre_mas_sem_destaque(self):
        self._post(self.local.nome, discreta=True)
        self.projeto.refresh_from_db()
        self.assertTrue(obra_discreta(self.projeto))
        self.assertEqual(locais_marcados(self.projeto), [self.local.nome])
        self.assertTrue(obras_no_predio(self.condominio)[0]["discreta"])
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertContains(resposta, '"discreta": true')

    def test_local_fora_da_lista_e_recusado(self):
        self._post("Lugar inventado")
        self.projeto.refresh_from_db()
        self.assertEqual(locais_marcados(self.projeto), [])

    def test_tela_mostra_o_seletor_so_para_a_gestao(self):
        resposta = self.client.get(f"{reverse('governanca:assembleia')}?condominio={self.condominio.pk}")
        self.assertContains(resposta, "Escolher as obras que abrem no desenho")
        self.assertContains(resposta, 'class="eithra-so-gestao eithra-obras-escolher')

    def test_lista_so_os_lugares_do_desenho(self):
        from apps.governanca.assembleia_projeto import locais_do_desenho

        locais = locais_do_desenho()
        self.assertIn("Piscina (borda infinita) e deck", locais)
        self.assertIn("Elevador social", locais)
        self.assertIn("Quadro elétrico / subestação", locais)
        self.assertFalse(any("{" in local for local in locais))
