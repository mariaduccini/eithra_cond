"""A limpeza dentro das atividades programadas — extensões genéricas.

A limpeza não é um cadastro à parte: é uma categoria de atividade programada,
com o mesmo executante, checklist e execução de todo mundo. O que estes testes
vigiam é o que passou a valer para qualquer família de trabalho — a categoria,
quem faz, os campos novos do item e as folhas da limpeza no painel.
"""
from datetime import date, time, timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.comunidade.models import Pessoa
from apps.condominios.constants import Papel
from apps.core.painel import precisa_de_voce
from apps.rotinas.constants import (
    CategoriaRotina,
    DiaSemana,
    Periodicidade,
    StatusExecucao,
    StatusItemChecklist,
)
from apps.rotinas.models import (
    ExecucaoRotina,
    ItemModeloChecklist,
    RotinaRecorrente,
)
from apps.rotinas.services import (
    criar_checklist,
    criar_item_do_checklist,
    criar_rotina,
    editar_item_do_checklist,
    gerar_proxima_execucao,
)
from apps.rotinas.tests.apoio import (
    criar_condominio,
    criar_local,
    criar_pessoa,
    criar_vinculo,
)


class BaseDeLimpeza(TestCase):
    """Um condomínio, a gestão e dois executantes fictícios."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        cls.asg_um = Pessoa.objects.create(condominio=cls.condominio, nome="ASG Um")
        cls.asg_dois = Pessoa.objects.create(condominio=cls.condominio, nome="ASG Dois")

    def _criar(self, **campos):
        base = {
            "condominio": self.condominio,
            "criado_por": self.gestao,
            "titulo": "Limpeza do salão",
            "data_inicio": date(2026, 1, 10),
            "periodicidade_tipo": Periodicidade.MENSAL,
            "dia_mes": 10,
        }
        base.update(campos)
        return criar_rotina(**base)


class CategoriaEExecutanteTests(BaseDeLimpeza):
    """A categoria e quem faz são genéricos — nascem vazios e podem ser ditos."""

    def test_sem_dizer_categoria_ela_e_geral(self):
        rotina = self._criar()
        self.assertEqual(rotina.categoria, CategoriaRotina.GERAL)
        self.assertIsNone(rotina.executante)

    def test_guardam_categoria_e_executante(self):
        rotina = self._criar(
            categoria=CategoriaRotina.LIMPEZA, executante=self.asg_um
        )
        self.assertEqual(rotina.categoria, CategoriaRotina.LIMPEZA)
        self.assertEqual(rotina.executante, self.asg_um)


class CadaDuasSemanasTests(BaseDeLimpeza):
    """Semanal com intervalo: de duas em duas semanas, no dia combinado."""

    def test_gera_de_duas_em_duas_semanas(self):
        # 28/12/2025 é um domingo; a ocorrência seguinte é 11/01/2026.
        rotina = self._criar(
            data_inicio=date(2025, 12, 28),
            periodicidade_tipo=Periodicidade.SEMANAL,
            intervalo=2,
            dia_semana=DiaSemana.DOMINGO,
            categoria=CategoriaRotina.LIMPEZA,
        )
        gerar_proxima_execucao(rotina)

        datas = set(rotina.execucoes.values_list("data_prevista", flat=True))
        self.assertEqual(datas, {date(2025, 12, 28), date(2026, 1, 11)})
        self.assertNotIn(date(2026, 1, 4), datas)


class ChecklistEOcorrenciaTests(BaseDeLimpeza):
    """O item copia os campos novos e o retrato não muda depois."""

    def test_execucao_copia_local_horario_minutos_e_olhe_tambem(self):
        checklist = criar_checklist(
            condominio=self.condominio, criado_por=self.gestao, nome="Limpeza do salão"
        )
        local = criar_local(self.condominio, nome="Hall de entrada")
        criar_item_do_checklist(
            checklist=checklist,
            descricao="Passar pano",
            ordem=1,
            locais=[local],
            horario_sugerido=time(7, 30),
            minutos=20,
            olhe_tambem="usar pano de microfibra",
        )
        rotina = self._criar(checklist_modelo=checklist)

        copia = rotina.execucoes.get().itens.get()
        self.assertEqual(copia.descricao, "Passar pano")
        self.assertEqual([item.nome for item in copia.locais.all()], [local.nome])
        self.assertEqual(copia.horario_sugerido, time(7, 30))
        self.assertEqual(copia.minutos, 20)
        self.assertEqual(copia.olhe_tambem, "usar pano de microfibra")

    def test_mudar_o_checklist_nao_altera_execucao_ja_gerada(self):
        checklist = criar_checklist(
            condominio=self.condominio, criado_por=self.gestao, nome="Limpeza do salão"
        )
        item = criar_item_do_checklist(
            checklist=checklist, descricao="Passar pano", ordem=1
        )
        rotina = self._criar(checklist_modelo=checklist)
        copia = rotina.execucoes.get().itens.get()

        editar_item_do_checklist(
            item=item, descricao="Passar pano úmido", ordem=1, obrigatorio=True
        )
        criar_item_do_checklist(
            checklist=checklist, descricao="Recolher o lixo", ordem=2
        )

        itens_da_execucao = rotina.execucoes.get().itens.all()
        self.assertEqual(itens_da_execucao.count(), 1)
        self.assertEqual(itens_da_execucao.get().descricao, "Passar pano")


class PainelDaLimpezaTests(BaseDeLimpeza):
    """A limpeza não aparece folha a folha no painel: vira contagem."""

    def test_limpeza_de_hoje_vira_linha_resumo(self):
        hoje = timezone.localdate()
        self._criar(
            data_inicio=hoje,
            dia_mes=hoje.day,
            categoria=CategoriaRotina.LIMPEZA,
        )

        linhas = precisa_de_voce(self.gestao, self.condominio, hoje)
        titulos = [linha["titulo"] for linha in linhas]
        self.assertIn("Limpeza de hoje: 0 de 1 folhas lançadas", titulos)
        self.assertFalse(any(linha["tipo"] == "Rotina" for linha in linhas))

    def test_limpeza_de_dia_anterior_vira_sem_lancar(self):
        hoje = timezone.localdate()
        ontem = hoje - timedelta(days=1)
        self._criar(
            data_inicio=ontem,
            dia_mes=ontem.day,
            categoria=CategoriaRotina.LIMPEZA,
        )

        linhas = precisa_de_voce(self.gestao, self.condominio, hoje)
        titulos = [linha["titulo"] for linha in linhas]
        self.assertIn("Folhas de limpeza sem lançar: 1", titulos)

    def test_rotina_comum_continua_item_a_item(self):
        hoje = timezone.localdate()
        ontem = hoje - timedelta(days=1)
        self._criar(
            titulo="Testar o gerador",
            data_inicio=ontem,
            dia_mes=ontem.day,
        )

        linhas = precisa_de_voce(self.gestao, self.condominio, hoje)
        self.assertTrue(
            any(
                linha["tipo"] == "Rotina" and linha["titulo"] == "Testar o gerador"
                for linha in linhas
            )
        )


class EdicaoPelaTelaTests(BaseDeLimpeza):
    """A síndica mantém a rotina pela tela: duplicar, trocar quem faz e editar."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)

    def setUp(self):
        self.client.force_login(self.gestao)
        self.checklist = criar_checklist(
            condominio=self.condominio, criado_por=self.gestao, nome="Limpeza do salão"
        )
        self.rotina = self._criar(
            checklist_modelo=self.checklist,
            categoria=CategoriaRotina.LIMPEZA,
            executante=self.asg_um,
        )

    def test_duplicar_leva_categoria_executante_e_checklist(self):
        resposta = self.client.post(reverse("rotinas:duplicar", args=[self.rotina.pk]))

        nova = RotinaRecorrente.objects.exclude(pk=self.rotina.pk).get()
        self.assertEqual(resposta.status_code, 302)
        self.assertEqual(nova.categoria, CategoriaRotina.LIMPEZA)
        self.assertEqual(nova.executante, self.asg_um)
        self.assertEqual(nova.checklist_modelo, self.checklist)
        self.assertIn("(cópia)", nova.titulo)

    def test_trocar_executante_em_lote_so_atinge_a_categoria(self):
        outra_categoria = self._criar(
            titulo="Testar o gerador", categoria=CategoriaRotina.GERAL, executante=self.asg_um
        )
        outra_pessoa = self._criar(
            titulo="Limpeza da garagem",
            categoria=CategoriaRotina.LIMPEZA,
            executante=self.asg_dois,
        )

        self.client.post(
            reverse("rotinas:trocar_executante", args=[self.rotina.pk]),
            {"de": self.asg_um.pk, "para": self.asg_dois.pk},
        )

        self.rotina.refresh_from_db()
        outra_categoria.refresh_from_db()
        outra_pessoa.refresh_from_db()
        self.assertEqual(self.rotina.executante, self.asg_dois)
        self.assertEqual(outra_categoria.executante, self.asg_um)
        self.assertEqual(outra_pessoa.executante, self.asg_dois)

    def test_reordenar_guarda_a_nova_ordem(self):
        primeira = criar_item_do_checklist(
            checklist=self.checklist, descricao="Primeira", ordem=1
        )
        segunda = criar_item_do_checklist(
            checklist=self.checklist, descricao="Segunda", ordem=2
        )

        self.client.post(
            reverse("rotinas:checklist_reordenar", args=[self.checklist.pk]),
            {"ordem": [str(segunda.pk), str(primeira.pk)]},
        )

        primeira.refresh_from_db()
        segunda.refresh_from_db()
        self.assertEqual(segunda.ordem, 1)
        self.assertEqual(primeira.ordem, 2)

    def test_remover_tarefa_pela_tela(self):
        item = criar_item_do_checklist(
            checklist=self.checklist, descricao="Passar pano", ordem=1
        )

        self.client.post(
            reverse(
                "rotinas:checklist_item_remover", args=[self.checklist.pk, item.pk]
            )
        )

        self.assertFalse(ItemModeloChecklist.objects.filter(pk=item.pk).exists())

    def test_detalhe_mostra_checklist_e_soma_de_minutos(self):
        criar_item_do_checklist(
            checklist=self.checklist, descricao="Passar pano", ordem=1, minutos=400
        )
        criar_item_do_checklist(
            checklist=self.checklist, descricao="Recolher lixo", ordem=2, minutos=60
        )

        resposta = self.client.get(reverse("rotinas:detalhe", args=[self.rotina.pk]))

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "7h40 de 8h")
        self.assertContains(resposta, "Passar pano")

    def test_editar_tarefa_pela_tela_volta_para_a_atividade(self):
        item = criar_item_do_checklist(
            checklist=self.checklist, descricao="Passar pano", ordem=1
        )
        destino = reverse("rotinas:detalhe", args=[self.rotina.pk])

        resposta = self.client.post(
            reverse(
                "rotinas:checklist_item_editar", args=[self.checklist.pk, item.pk]
            ),
            {"descricao": "Passar pano úmido", "ordem": 1, "obrigatorio": "on", "next": destino},
        )

        item.refresh_from_db()
        self.assertRedirects(resposta, destino)
        self.assertEqual(item.descricao, "Passar pano úmido")


class TelaDoDiaDaLimpezaTests(BaseDeLimpeza):
    """A tela do dia: quem executa marca; quem responde lança.

    A folha é a mesma ocorrência de sempre — só ganhou a porta do chão do
    prédio. O que estes testes vigiam é que a operação marca, desmarca, diz por
    que não fez e abre um problema, sem alcançar o lançamento nem a regra.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        criar_vinculo(cls.gestao, cls.condominio, papel=Papel.SINDICA)
        cls.operador = criar_pessoa("operacao@exemplo.test", "Operação")
        criar_vinculo(cls.operador, cls.condominio, papel=Papel.OPERACIONAL)

        cls.local = criar_local(cls.condominio, nome="Hall de entrada")

    def setUp(self):
        self.checklist = criar_checklist(
            condominio=self.condominio, criado_por=self.gestao, nome="Limpeza do salão"
        )
        criar_item_do_checklist(
            checklist=self.checklist,
            descricao="Passar pano",
            ordem=1,
            locais=[self.local],
            horario_sugerido=time(7, 30),
        )
        criar_item_do_checklist(
            checklist=self.checklist, descricao="Recolher o lixo", ordem=2
        )
        self.rotina = self._criar(
            checklist_modelo=self.checklist,
            categoria=CategoriaRotina.LIMPEZA,
            executante=self.asg_um,
        )
        self.execucao = self.rotina.execucoes.get()
        self.passar_pano, self.recolher_lixo = self.execucao.itens.order_by("ordem")

    def _url_do_dia(self) -> str:
        return (
            f"{reverse('rotinas:limpeza_dia')}"
            f"?data={self.execucao.data_prevista.isoformat()}"
        )

    def _marcar(self, item):
        return self.client.post(
            reverse("rotinas:limpeza_item_marcar", args=[self.execucao.pk, item.pk])
        )

    def _nao_feito(self, item, motivo):
        return self.client.post(
            reverse(
                "rotinas:limpeza_item_nao_feito", args=[self.execucao.pk, item.pk]
            ),
            {"motivo": motivo},
        )

    def test_operacao_ve_a_limpeza_do_dia(self):
        self.client.force_login(self.operador)

        resposta = self.client.get(self._url_do_dia())

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Passar pano")
        self.assertContains(resposta, "Recolher o lixo")

    def test_marcar_e_desmarcar_no_mesmo_toque(self):
        self.client.force_login(self.operador)

        self._marcar(self.passar_pano)
        self.passar_pano.refresh_from_db()
        self.assertEqual(self.passar_pano.status, StatusItemChecklist.CONCLUIDO)

        self._marcar(self.passar_pano)
        self.passar_pano.refresh_from_db()
        self.assertEqual(self.passar_pano.status, StatusItemChecklist.PENDENTE)
        self.assertIsNone(self.passar_pano.concluido_em)

    def test_nao_feito_guarda_o_motivo(self):
        self.client.force_login(self.operador)

        self._nao_feito(self.passar_pano, "Falta de material")

        self.passar_pano.refresh_from_db()
        self.assertEqual(self.passar_pano.status, StatusItemChecklist.NAO_APLICAVEL)
        self.assertEqual(self.passar_pano.observacao, "Falta de material")

    def test_nao_feito_sem_motivo_nao_trata_a_tarefa(self):
        self.client.force_login(self.operador)

        self._nao_feito(self.passar_pano, "   ")

        self.passar_pano.refresh_from_db()
        self.assertEqual(self.passar_pano.status, StatusItemChecklist.PENDENTE)

    def test_marcar_resto_nao_reescreve_o_nao_aplicavel(self):
        self.client.force_login(self.operador)
        self._nao_feito(self.passar_pano, "Local ocupado")

        self.client.post(
            reverse("rotinas:limpeza_marcar_resto", args=[self.execucao.pk])
        )

        self.passar_pano.refresh_from_db()
        self.recolher_lixo.refresh_from_db()
        self.assertEqual(self.passar_pano.status, StatusItemChecklist.NAO_APLICAVEL)
        self.assertEqual(self.recolher_lixo.status, StatusItemChecklist.CONCLUIDO)

    def test_operacao_nao_lanca_a_folha(self):
        self.client.force_login(self.operador)

        resposta = self.client.post(
            reverse("rotinas:limpeza_lancar", args=[self.execucao.pk])
        )

        self.assertEqual(resposta.status_code, 403)
        self.execucao.refresh_from_db()
        self.assertNotEqual(self.execucao.status, StatusExecucao.CONCLUIDA)

    def test_gestao_lanca_a_folha_concluindo_a_ocorrencia(self):
        self.client.force_login(self.operador)
        self.client.post(
            reverse("rotinas:limpeza_marcar_resto", args=[self.execucao.pk])
        )

        self.client.force_login(self.gestao)
        resposta = self.client.post(
            reverse("rotinas:limpeza_lancar", args=[self.execucao.pk])
        )

        self.assertEqual(resposta.status_code, 302)
        self.execucao.refresh_from_db()
        self.assertEqual(self.execucao.status, StatusExecucao.CONCLUIDA)

    def test_abrir_problema_cria_demanda_com_o_local_da_linha(self):
        self.client.force_login(self.operador)

        resposta = self.client.post(
            reverse("rotinas:limpeza_problema", args=[self.execucao.pk]),
            {
                "titulo": "Vazamento no hall",
                "descricao": "Piso molhado perto do elevador.",
                "prioridade": "alta",
                "local": str(self.local.pk),
            },
        )

        self.assertEqual(resposta.status_code, 302)
        self.execucao.refresh_from_db()
        self.assertIsNotNone(self.execucao.demanda_gerada_id)
        self.assertEqual(self.execucao.demanda_gerada.titulo, "Vazamento no hall")
        self.assertEqual(self.execucao.demanda_gerada.local, self.local)

    def test_folha_impressa_lista_as_tarefas(self):
        self.client.force_login(self.gestao)

        resposta = self.client.get(
            f"{reverse('rotinas:limpeza_imprimir')}"
            f"?inicio={self.execucao.data_prevista.isoformat()}&dias=1"
        )

        self.assertEqual(resposta.status_code, 200)
        self.assertContains(resposta, "Passar pano")
        self.assertContains(resposta, "Recolher o lixo")
        self.assertContains(resposta, "Hall de entrada")
