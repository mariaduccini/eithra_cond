"""P2 — "Recebi uma proposta": a proposta chega sem destino, o sistema sugere e
a gestão leva para uma demanda ou uma etapa de obra. Nenhum teste chama a IA.
"""
from django.test import TestCase
from django.urls import reverse

from apps.cadastros.tests.apoio import criar_condominio, entrar_como
from apps.condominios.constants import Papel
from apps.demandas.models import Demanda
from apps.governanca import propostas_recebidas, services
from apps.governanca.constants import SituacaoProposta, StatusProjeto, TipoItemProjeto
from apps.governanca.models import Projeto, ProjetoItem

TEXTO = """LN ELETRICA LTDA
ESCOPO DOS SERVIÇOS
1. Trocar tampas cegas das garagens
2. Etiquetar os quadros elétricos
VALOR TOTAL: R$ 1.500,00
Forma de pagamento: à vista
"""


class RecebiUmaPropostaTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Aurora")
        self.gestao = entrar_como(self.client, Papel.SINDICA, self.condominio, email="sindica@exemplo.test")
        self.demanda = Demanda.objects.create(
            condominio=self.condominio, titulo="Faltam tampas cegas nas garagens", criado_por=self.gestao
        )
        self.outra = Demanda.objects.create(
            condominio=self.condominio, titulo="Pintar o hall de entrada", criado_por=self.gestao
        )
        projeto = Projeto.objects.create(
            condominio=self.condominio, nome="Elétrica do prédio", criado_por=self.gestao,
            status=StatusProjeto.EM_ESTUDO,
        )
        self.etapa = ProjetoItem.objects.create(projeto=projeto, tipo=TipoItemProjeto.ETAPA, nome="Quadros elétricos")

    def _recebida(self):
        return services.registrar_proposta(
            condominio=self.condominio, criado_por=self.gestao, texto=TEXTO, sem_destino=True
        )

    def test_registra_sem_destino_e_aparece_na_lista(self):
        proposta = self._recebida()
        self.assertIsNone(proposta.demanda_id)
        self.assertIsNone(proposta.projeto_item_id)
        self.assertEqual(list(propostas_recebidas.sem_destino(self.condominio)), [proposta])

    def test_sem_destino_continua_recusado_no_caminho_de_sempre(self):
        with self.assertRaises(services.ErroDeGovernanca):
            services.registrar_proposta(condominio=self.condominio, criado_por=self.gestao, texto=TEXTO)

    def test_sugere_a_demanda_e_a_etapa_que_combinam(self):
        sugestoes = propostas_recebidas.destinos_sugeridos(self._recebida())
        self.assertIn(self.demanda, sugestoes["demandas"])
        self.assertNotIn(self.outra, sugestoes["demandas"])
        self.assertIn(self.etapa, sugestoes["etapas"])

    def test_levar_para_a_demanda(self):
        proposta = self._recebida()
        resposta = self.client.post(
            reverse("governanca:destinar_proposta", args=[proposta.pk]),
            {"condominio": self.condominio.pk, "destino": f"demanda:{self.demanda.pk}"},
        )
        self.assertRedirects(
            resposta, reverse("governanca:propostas_demanda", args=[self.demanda.pk]), fetch_redirect_response=False
        )
        proposta.refresh_from_db()
        self.assertEqual(proposta.demanda_id, self.demanda.pk)
        self.assertFalse(propostas_recebidas.sem_destino(self.condominio).exists())

    def test_proposta_com_destino_nao_muda_de_lugar(self):
        proposta = self._recebida()
        services.destinar_proposta(proposta=proposta, usuario=self.gestao, demanda=self.demanda)
        with self.assertRaises(services.ErroDeGovernanca):
            services.destinar_proposta(proposta=proposta, usuario=self.gestao, projeto_item=self.etapa)

    def test_descartar(self):
        proposta = self._recebida()
        self.client.post(
            reverse("governanca:descartar_proposta_recebida", args=[proposta.pk]),
            {"condominio": self.condominio.pk},
        )
        proposta.refresh_from_db()
        self.assertEqual(proposta.situacao, SituacaoProposta.DESCARTADA)

    def test_tela_lista_servicos_e_sugestoes(self):
        self._recebida()
        resposta = self.client.get(reverse("governanca:propostas_recebidas") + f"?condominio={self.condominio.pk}")
        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Trocar tampas cegas das garagens")
        self.assertContains(resposta, f"demanda:{self.demanda.pk}")
        self.assertContains(resposta, "Para onde vai?")

    def test_painel_mostra_a_linha_so_quando_ha_proposta(self):
        from django.utils import timezone

        from apps.core.painel import precisa_de_voce

        hoje = timezone.localdate()
        self.assertFalse(any(linha["tipo"] == "Proposta" for linha in precisa_de_voce(self.gestao, self.condominio, hoje)))
        self._recebida()
        linhas = [linha for linha in precisa_de_voce(self.gestao, self.condominio, hoje) if linha["tipo"] == "Proposta"]
        self.assertEqual(len(linhas), 1)
        self.assertIn("1 proposta esperando destino", linhas[0]["titulo"])
