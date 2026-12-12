"""A rede viva do prédio: o grafo montado das ligações que já existem.

Estes testes travam o essencial: nunca há nó de pessoa ou de unidade, o que está
aberto entra e o que envelheceu sai, a repetição pesa na ligação, o foco recorta
os vizinhos e o que a gestão vê o morador não vê.
"""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
from apps.condominios.constants import Papel
from apps.core import rede
from apps.demandas.constants import StatusDemanda
from apps.demandas.models import Demanda
from apps.demandas.tests.apoio import criar_condominio, criar_pessoa, criar_vinculo
from apps.governanca.constants import DisciplinaTecnica
from apps.governanca.tests.apoio import (
    criar_documento,
    criar_local_do,
    criar_tipo_documento,
)
from apps.manutencoes.constants import StatusManutencao
from apps.manutencoes.models import Manutencao


class BaseDaRedeTests(TestCase):
    """Um condomínio, a gestão que responde por ele e o cache limpo."""

    def setUp(self):
        self.hoje = timezone.localdate()
        self.condominio = criar_condominio("Alpha")
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        criar_vinculo(self.gestao, self.condominio, Papel.SINDICA)
        cache.clear()

    def local(self, nome):
        return LocalOperacional.objects.create(condominio=self.condominio, nome=nome)

    def equipamento(self, nome, local=None):
        return Equipamento.objects.create(
            condominio=self.condominio, nome=nome, local=local
        )

    def fornecedor(self, nome="Silva Serviços"):
        return Fornecedor.objects.create(
            condominio=self.condominio, nome_razao_social=nome
        )

    def demanda(self, titulo="Ocorrência", *, local=None, equipamento=None,
                status=StatusDemanda.ABERTA, **campos):
        # A demanda concluída registra quando: a constraint do banco exige isso.
        if status == StatusDemanda.CONCLUIDA:
            campos.setdefault("concluido_em", timezone.now())
        return Demanda.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo=titulo,
            local=local,
            equipamento=equipamento,
            status=status,
            **campos,
        )

    def manutencao(self, equipamento, fornecedor):
        return Manutencao.objects.create(
            condominio=self.condominio,
            criado_por=self.gestao,
            titulo="Troca do selo mecânico",
            equipamento=equipamento,
            fornecedor=fornecedor,
            status=StatusManutencao.ABERTA,
        )


class GrafoTests(BaseDaRedeTests):
    """Sem foco: o essencial da operação, e nunca uma pessoa."""

    def test_grafo_sem_foco_nao_tem_pessoa_nem_unidade(self):
        local = self.local("3º andar")
        aberta = self.demanda("Pintura do hall", local=local)
        antiga = self.demanda("Vazamento antigo", local=local, status=StatusDemanda.CONCLUIDA)
        Demanda.objects.filter(pk=antiga.pk).update(
            criado_em=timezone.now() - timedelta(days=400)
        )

        dados = rede.grafo(self.condominio)
        tipos = {no["tipo"] for no in dados["nos"]}
        ids = {no["id"] for no in dados["nos"]}

        self.assertNotIn("pessoa", tipos)
        self.assertNotIn("unidade", tipos)
        self.assertIn(f"local:{local.pk}", ids)
        self.assertIn(f"demanda:{aberta.pk}", ids)
        self.assertNotIn(f"demanda:{antiga.pk}", ids)

    def test_repeticao_do_servico_pesa_na_ligacao(self):
        local = self.local("Casa de máquinas")
        equipamento = self.equipamento("Bomba de recalque", local)
        fornecedor = self.fornecedor("Silva Serviços")
        for _ in range(3):
            self.manutencao(equipamento, fornecedor)

        dados = rede.grafo(
            self.condominio, foco=f"equipamento:{equipamento.pk}", profundidade=1
        )
        alvo = {f"equipamento:{equipamento.pk}", f"fornecedor:{fornecedor.pk}"}
        peso = next(
            ligacao["peso"]
            for ligacao in dados["ligacoes"]
            if {ligacao["de"], ligacao["para"]} == alvo
        )

        self.assertGreaterEqual(peso, 3)

    def test_foco_limita_a_profundidade(self):
        local = self.local("Casa de máquinas")
        equipamento = self.equipamento("Bomba de recalque", local)
        demanda = self.demanda("Vazamento", local=local)

        um = rede.grafo(
            self.condominio, foco=f"demanda:{demanda.pk}", profundidade=1
        )
        ids_um = {no["id"] for no in um["nos"]}

        self.assertIn(f"demanda:{demanda.pk}", ids_um)
        self.assertIn(f"local:{local.pk}", ids_um)
        self.assertNotIn(f"equipamento:{equipamento.pk}", ids_um)

        dois = rede.grafo(
            self.condominio, foco=f"demanda:{demanda.pk}", profundidade=2
        )
        ids_dois = {no["id"] for no in dois["nos"]}

        self.assertIn(f"equipamento:{equipamento.pk}", ids_dois)

    def test_limite_de_nos_marca_os_ocultos(self):
        for numero in range(1, 7):
            self.local(f"{numero}º andar")

        with mock.patch("apps.core.rede.LIMITE_NOS", 5):
            dados = rede.grafo(self.condominio)

        self.assertEqual(len(dados["nos"]), 5)
        self.assertGreater(dados["ocultos"], 0)


class AchadosTests(BaseDaRedeTests):
    """O que o painel do nó diz sem IA."""

    def test_achados_contam_chamados(self):
        equipamento = self.equipamento("Bomba de recalque")
        for numero in range(4):
            self.demanda(f"Chamado {numero}", equipamento=equipamento)

        textos = [
            achado["texto"]
            for achado in rede.achados(self.condominio, f"equipamento:{equipamento.pk}")
        ]

        self.assertIn("4 chamados em 90 dias", textos)

    def test_achados_avisam_sem_plano(self):
        equipamento = self.equipamento("Portão da garagem")

        textos = [
            achado["texto"]
            for achado in rede.achados(self.condominio, f"equipamento:{equipamento.pk}")
        ]

        self.assertIn("Sem plano preventivo", textos)


class PerguntasTests(BaseDaRedeTests):
    """Sem IA local, as fixas do tipo; com IA, as que ela devolver."""

    def test_perguntas_fixas_sem_ia(self):
        no = {"id": "equipamento:1", "tipo": "equipamento", "rotulo": "Bomba"}

        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=False):
            perguntas = rede.perguntas_sugeridas(no, [], [])

        self.assertIn("Quanto gastamos com Bomba nos últimos 12 meses?", perguntas)

    def test_perguntas_da_ia_quando_ligada(self):
        no = {"id": "equipamento:1", "tipo": "equipamento", "rotulo": "Bomba"}

        with (
            mock.patch("apps.governanca.importacao.ia_ligada", return_value=True),
            mock.patch(
                "apps.core.llm.pedir_json_para",
                return_value={"perguntas": ["Qual a vida útil da Bomba?"]},
            ),
        ):
            perguntas = rede.perguntas_sugeridas(no, [], [])

        self.assertEqual(perguntas, ["Qual a vida útil da Bomba?"])


class EndpointDaRedeTests(BaseDaRedeTests):
    """O JSON da rede: a gestão recebe, quem opera é barrado, o morador não sabe."""

    def get_rede(self, usuario):
        self.client.force_login(usuario)
        return self.client.get(
            reverse("core:predio"), {"formato": "json", "visao": "rede"}
        )

    def test_sindica_recebe_a_rede(self):
        self.local("3º andar")

        resposta = self.get_rede(self.gestao)

        self.assertEqual(resposta.status_code, 200)
        self.assertIn("nos", resposta.json())

    def test_operacional_recebe_403(self):
        operacional = criar_pessoa("operacional@exemplo.test", "Operação")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)

        resposta = self.get_rede(operacional)

        self.assertEqual(resposta.status_code, 403)

    def test_morador_recebe_404(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)

        resposta = self.get_rede(morador)

        self.assertEqual(resposta.status_code, 404)


class ProcurarPontoTests(BaseDaRedeTests):
    """A busca por nome: sem IA, compara o que se digitou com o nome dos pontos."""

    def buscar(self, usuario, texto):
        self.client.force_login(usuario)
        return self.client.get(
            reverse("core:predio"),
            {"formato": "json", "visao": "procurar", "busca": texto},
        )

    def test_encontra_pelo_nome_sem_acento(self):
        equipamento = self.equipamento("Elevador social")

        resposta = self.buscar(self.gestao, "elevador")

        self.assertEqual(resposta.status_code, 200)
        ids = [ponto["id"] for ponto in resposta.json()["pontos"]]
        self.assertIn(f"equipamento:{equipamento.pk}", ids)

    def test_o_mais_movimentado_vem_primeiro(self):
        local = self.local("Casa de máquinas")
        usado = self.equipamento("Bomba 1", local)
        self.equipamento("Bomba 2", local)
        fornecedor = self.fornecedor()
        for _ in range(3):
            self.manutencao(usado, fornecedor)

        pontos = self.buscar(self.gestao, "bomba").json()["pontos"]

        self.assertEqual(pontos[0]["id"], f"equipamento:{usado.pk}")

    def test_texto_curto_nao_busca(self):
        self.equipamento("Elevador social")

        self.assertEqual(self.buscar(self.gestao, "e").json()["pontos"], [])

    def test_morador_recebe_404(self):
        morador = criar_pessoa("morador@exemplo.test", "Morador")
        criar_vinculo(morador, self.condominio, papel=Papel.MORADOR)

        self.assertEqual(self.buscar(morador, "elevador").status_code, 404)


class ChaveDaRedeTests(BaseDaRedeTests):
    """A chave Desenho | Rede: só quem responde pelo condomínio a vê."""

    def test_sindica_ve_a_chave(self):
        self.client.force_login(self.gestao)

        resposta = self.client.get(reverse("core:predio"))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "eithra-predio-vistas")
        self.assertContains(resposta, "Rede")

    def test_operacional_nao_ve_a_chave(self):
        operacional = criar_pessoa("operacional@exemplo.test", "Operação")
        criar_vinculo(operacional, self.condominio, papel=Papel.OPERACIONAL)
        self.client.force_login(operacional)

        resposta = self.client.get(reverse("core:predio"))

        self.assertEqual(resposta.status_code, 403)

    def test_a_rede_traz_o_campo_de_procurar(self):
        self.client.force_login(self.gestao)

        resposta = self.client.get(reverse("core:predio"))

        self.assertContains(resposta, "data-eithra-rede-procurar")


class PainelDoNoTests(BaseDaRedeTests):
    """O painel de um nó: os achados e as três perguntas fixas, sem IA."""

    def painel(self, usuario, no_id):
        self.client.force_login(usuario)
        return self.client.get(
            reverse("core:predio"),
            {"formato": "json", "visao": "rede", "no": no_id, "painel": "1"},
        )

    def test_painel_do_equipamento_traz_achados_e_perguntas(self):
        equipamento = self.equipamento("Bomba de recalque")
        for numero in range(4):
            self.demanda(f"Chamado {numero}", equipamento=equipamento)

        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=False):
            resposta = self.painel(self.gestao, f"equipamento:{equipamento.pk}")

        self.assertEqual(resposta.status_code, 200)
        dados = resposta.json()
        self.assertEqual(dados["no"]["id"], f"equipamento:{equipamento.pk}")
        self.assertIn("4 chamados em 90 dias", [a["texto"] for a in dados["achados"]])
        self.assertEqual(len(dados["perguntas"]), 3)


class PerguntaDaRedeTests(BaseDaRedeTests):
    """A resposta da pergunta em JSON, com os locais que a tela vai acender."""

    def setUp(self):
        super().setUp()
        self.playground = criar_local_do(
            self.condominio, self.gestao, nome="Playground"
        )
        tipo = criar_tipo_documento(self.condominio)
        self.ppci = criar_documento(
            self.condominio,
            self.gestao,
            titulo="PPCI 08/15 · Playground",
            tipo_documento=tipo,
            disciplina=DisciplinaTecnica.INCENDIO,
            prancha="08/15",
            ficha="PPCI · prancha 08/15, playground.",
            texto_extraido="Legenda: CENTRAL DE ALARME junto à guarita, acionador manual.",
        )
        self.ppci.locais.set([self.playground])

    def test_pergunta_devolve_locais_ids(self):
        self.client.force_login(self.gestao)

        with mock.patch("apps.governanca.importacao.ia_ligada", return_value=False):
            resposta = self.client.get(
                reverse("core:predio"),
                {
                    "formato": "json",
                    "visao": "pergunta",
                    "pergunta": "central de alarme",
                },
            )

        self.assertEqual(resposta.status_code, 200)
        self.assertIn(str(self.playground.pk), resposta.json()["locais_ids"])


class OperacionalNaRedeTests(BaseDaRedeTests):
    """Quem opera o prédio não vê o JSON: nem o painel, nem a pergunta."""

    def setUp(self):
        super().setUp()
        self.operacional = criar_pessoa("operacional@exemplo.test", "Operação")
        criar_vinculo(self.operacional, self.condominio, papel=Papel.OPERACIONAL)
        self.client.force_login(self.operacional)

    def test_painel_recebe_403(self):
        equipamento = self.equipamento("Bomba de recalque")

        resposta = self.client.get(
            reverse("core:predio"),
            {
                "formato": "json",
                "visao": "rede",
                "no": f"equipamento:{equipamento.pk}",
                "painel": "1",
            },
        )

        self.assertEqual(resposta.status_code, 403)

    def test_pergunta_recebe_403(self):
        resposta = self.client.get(
            reverse("core:predio"),
            {"formato": "json", "visao": "pergunta", "pergunta": "central de alarme"},
        )

        self.assertEqual(resposta.status_code, 403)
