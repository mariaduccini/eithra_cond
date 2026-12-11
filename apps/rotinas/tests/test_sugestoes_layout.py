"""Testes da tela de sugestões: abas, motivo e ativação em um toque."""
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.core.constants import Prioridade
from apps.manutencoes.models import PlanoPreventivo
from apps.rotinas.constants import Periodicidade, TipoRotina
from apps.rotinas.models import (
    DecisaoModeloAtividade,
    EstadoModeloAtividade,
    ModeloAtividadeProgramada,
    RotinaRecorrente,
)
from apps.rotinas.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_pessoa,
    criar_vinculo,
)


class SugestoesDeAtividadesTests(TestCase):
    def setUp(self):
        self.condominio = criar_condominio("Condomínio Sugestões")
        self.gestora = criar_pessoa("gestora@sugestoes.test")
        criar_vinculo(self.gestora, self.condominio, papel=Papel.SINDICA)
        # Modelos de equipamento viram plano preventivo, que é acompanhado pela
        # administradora do condomínio.
        self.administradora = criar_pessoa("administradora@sugestoes.test")
        criar_vinculo(
            self.administradora, self.condominio, papel=Papel.ADMINISTRADORA
        )
        self.client.force_login(self.gestora)
        self.modelo = self.criar_modelo()

    def criar_modelo(self, **campos):
        dados = {
            "chave": "teste-gerador-sugestoes",
            "titulo": "Testar grupo gerador",
            "categoria": "Geradores",
            "periodicidade_sugerida": "Mensal",
            "periodicidade_tipo": Periodicidade.MENSAL,
            "periodicidade_intervalo": 1,
            "tipo": TipoRotina.PREVENTIVA,
            "gatilhos_equipamento": ["gerador"],
            "checklist_sugerido": ["Conferir nível de combustível"],
        }
        dados.update(campos)
        return ModeloAtividadeProgramada.objects.create(**dados)

    def abrir(self, aba="para_ativar"):
        return self.client.get(
            reverse("rotinas:biblioteca_preventiva"),
            {"condominio": self.condominio.pk, "aba": aba},
        )

    def contagens(self):
        resposta = self.abrir()
        return {aba["chave"]: aba["total"] for aba in resposta.context["abas"]}

    def test_abas_contam_o_recorte_de_cada_uma(self):
        criar_equipamento(self.condominio, nome="Gerador principal")

        self.assertEqual(
            self.contagens(),
            {"para_ativar": 1, "ja_ativas": 0, "nao_aplicam": 0},
        )

    def test_motivo_em_linguagem_simples_aparece_na_linha(self):
        criar_equipamento(self.condominio, nome="Gerador principal")

        resposta = self.abrir()

        self.assertContains(resposta, "Você tem 1 geradores (Gerador principal)")

    def test_modelo_simples_oferece_ativacao_em_um_toque(self):
        resposta = self.abrir()

        self.assertContains(
            resposta,
            reverse("rotinas:ativar_modelo_rapido", args=[self.modelo.chave]),
        )

    def test_ativacao_rapida_cria_atividade_e_move_de_aba(self):
        resposta = self.client.post(
            reverse("rotinas:ativar_modelo_rapido", args=[self.modelo.chave]),
            {"condominio": self.condominio.pk},
            follow=True,
        )

        self.assertContains(resposta, "Atividade criada. Ajuste quando quiser.")
        self.assertTrue(
            PlanoPreventivo.objects.filter(condominio=self.condominio).exists()
        )
        self.assertEqual(
            self.contagens(),
            {"para_ativar": 0, "ja_ativas": 1, "nao_aplicam": 0},
        )

    def test_ativacao_rapida_recusada_quando_o_modelo_pede_confirmacao(self):
        self.modelo.condicional = True
        self.modelo.condicao_necessaria = "O gerador existe."
        self.modelo.save()

        resposta = self.client.post(
            reverse("rotinas:ativar_modelo_rapido", args=[self.modelo.chave]),
            {"condominio": self.condominio.pk},
            follow=True,
        )

        self.assertContains(resposta, "Este modelo pede ajuste antes de ativar.")
        self.assertFalse(RotinaRecorrente.objects.exists())
        self.assertEqual(
            self.contagens(),
            {"para_ativar": 1, "ja_ativas": 0, "nao_aplicam": 0},
        )

    def test_ajuste_da_linha_envia_confirmacoes_e_ativa(self):
        self.modelo.condicional = True
        self.modelo.condicao_necessaria = "O gerador existe."
        self.modelo.exige_fornecedor_especializado = True
        self.modelo.exige_validacao_tecnica = True
        self.modelo.save()
        hoje = timezone.localdate()

        resposta = self.client.post(
            reverse("rotinas:revisar_modelo_preventivo", args=[self.modelo.chave]),
            {
                "condominio": self.condominio.pk,
                "titulo": self.modelo.titulo,
                "descricao": self.modelo.descricao or self.modelo.observacoes,
                "tipo": self.modelo.tipo,
                "periodicidade_tipo": Periodicidade.MENSAL,
                "intervalo": 1,
                "dia_semana": hoje.weekday(),
                "dia_mes": hoje.day,
                "mes_ano": hoje.month,
                "data_inicio": hoje.isoformat(),
                "prioridade": Prioridade.NORMAL,
                "confirmar_frequencia": "on",
                "confirmar_condicao": "on",
                "confirmar_fornecedor": "on",
                "confirmar_validacao_tecnica": "on",
            },
            follow=True,
        )

        self.assertContains(resposta, "Atividade programada criada e vinculada ao modelo.")
        decisao = DecisaoModeloAtividade.objects.get(
            condominio=self.condominio, modelo=self.modelo
        )
        self.assertEqual(decisao.estado, EstadoModeloAtividade.ATIVADA)

    def test_nao_se_aplica_e_reabrir_movem_entre_abas(self):
        resposta = self.client.post(
            reverse("rotinas:dispensar_modelo_preventivo", args=[self.modelo.chave]),
            {"condominio": self.condominio.pk, "observacao": "Não possui gerador."},
            follow=True,
        )

        self.assertContains(resposta, "Modelo marcado como não aplicável.")
        self.assertEqual(
            self.contagens(),
            {"para_ativar": 0, "ja_ativas": 0, "nao_aplicam": 1},
        )

        resposta = self.client.post(
            reverse("rotinas:reabrir_modelo_preventivo", args=[self.modelo.chave]),
            {"condominio": self.condominio.pk},
            follow=True,
        )

        self.assertContains(resposta, "Modelo disponível novamente para revisão.")
        self.assertEqual(
            self.contagens(),
            {"para_ativar": 1, "ja_ativas": 0, "nao_aplicam": 0},
        )
