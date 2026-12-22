"""A limpeza dentro das atividades programadas — extensões genéricas.

A limpeza não é um cadastro à parte: é uma categoria de atividade programada,
com o mesmo executante, checklist e execução de todo mundo. O que estes testes
vigiam é o que passou a valer para qualquer família de trabalho — a categoria,
quem faz, os campos novos do item e as folhas da limpeza no painel.
"""
from datetime import date, time, timedelta

from django.test import TestCase
from django.utils import timezone

from apps.comunidade.models import Pessoa
from apps.core.painel import precisa_de_voce
from apps.rotinas.constants import CategoriaRotina, DiaSemana, Periodicidade
from apps.rotinas.services import (
    criar_checklist,
    criar_item_do_checklist,
    criar_rotina,
    editar_item_do_checklist,
    gerar_proxima_execucao,
)
from apps.rotinas.tests.apoio import criar_condominio, criar_local, criar_pessoa


class BaseDeLimpeza(TestCase):
    """Um condomínio, a gestão e dois executantes fictícios."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.gestao = criar_pessoa("gestao@exemplo.test", "Gestão")
        self.asg_um = Pessoa.objects.create(condominio=self.condominio, nome="ASG Um")
        self.asg_dois = Pessoa.objects.create(condominio=self.condominio, nome="ASG Dois")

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
            local=local,
            horario_sugerido=time(7, 30),
            minutos=20,
            olhe_tambem="usar pano de microfibra",
        )
        rotina = self._criar(checklist_modelo=checklist)

        copia = rotina.execucoes.get().itens.get()
        self.assertEqual(copia.descricao, "Passar pano")
        self.assertEqual(copia.local, local)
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
