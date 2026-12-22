"""A carga única da limpeza (``limpeza_rve.json`` v2).

A carga transforma o arquivo combinado em atividades programadas. O que estes
testes vigiam é o contrato mais sensível dela: não cria locais, não grava nada
quando falta um local, é idempotente e reaproveita os serviços existentes — a
rotina nasce com checklist e com a primeira ocorrência já preparada.
"""
import json
import os
import tempfile

from django.test import TestCase

from apps.comunidade.models import Pessoa
from apps.rotinas.carga_limpeza import (
    ErroDeCarga,
    conferir_arquivo,
    executar_carga,
    ler_arquivo,
)
from apps.rotinas.constants import CategoriaRotina
from apps.rotinas.models import ExecucaoRotina, RotinaRecorrente
from apps.rotinas.tests.apoio import criar_condominio, criar_local, criar_pessoa


def dados_de_teste():
    """Um arquivo mínimo, no mesmo formato do limpeza_rve.json."""
    return {
        "versao": 2,
        "executantes": ["Amanda"],
        "tarefas": [
            {
                "codigo": "T01",
                "titulo": "Limpar o hall de entrada",
                "onde": "P: hall de entrada",
            }
        ],
        "atividades": [
            {
                "titulo": "Limpeza · Torre · Segunda (semana A)",
                "executante": "Amanda",
                "posto": "Torre",
                "dia_semana": 0,
                "primeira_data": "2026-12-28",
                "inicio": "07:00",
                "fim": "16:24",
                "itens": [
                    {
                        "tarefa": "T01",
                        "titulo": "Limpar o hall de entrada",
                        "horario": "07:10",
                        "minutos": 45,
                        "local": "Entrada e P",
                        "detalhe": "Portaria: balcão, piso e lixeira",
                        "olhe_tambem": "Portões fecham sozinhos?",
                    },
                    {
                        "tarefa": "T01",
                        "titulo": "Conferir o elevador",
                        "horario": "07:55",
                        "minutos": 20,
                        "local": "G1",
                        "detalhe": "Cabine: espelho e piso",
                        "olhe_tambem": "Porta trava?",
                    },
                ],
            }
        ],
    }


class ArquivoTests(TestCase):
    """A leitura do arquivo confere o que a carga espera."""

    def _arquivo(self, dados):
        pasta = tempfile.mkdtemp()
        caminho = os.path.join(pasta, "limpeza.json")
        with open(caminho, "w", encoding="utf-8") as arquivo:
            json.dump(dados, arquivo, ensure_ascii=False)
        return caminho

    def test_versao_errada_e_recusada(self):
        with self.assertRaises(ErroDeCarga):
            conferir_arquivo({"versao": 1, "tarefas": [{}], "atividades": [{}]})

    def test_sem_atividades_e_recusado(self):
        with self.assertRaises(ErroDeCarga):
            conferir_arquivo({"versao": 2, "tarefas": [{}], "atividades": []})

    def test_le_o_arquivo_valido(self):
        dados = ler_arquivo(self._arquivo(dados_de_teste()))
        self.assertEqual(dados["versao"], 2)
        self.assertEqual(len(dados["atividades"]), 1)


class CargaTests(TestCase):
    """A carga cria a rotina, o checklist e a primeira ocorrência."""

    def setUp(self):
        self.condominio = criar_condominio()
        self.usuario = criar_pessoa("gestao@exemplo.test", "Gestão")

    def _locais(self):
        criar_local(self.condominio, nome="Entrada e P")
        criar_local(self.condominio, nome="G1")

    def test_simulacao_nao_grava_nada(self):
        self._locais()
        relatorio = executar_carga(
            dados=dados_de_teste(),
            condominio=self.condominio,
            usuario=self.usuario,
            gravar=False,
        )
        self.assertEqual(relatorio["total_itens"], 2)
        self.assertEqual(len(relatorio["atividades"]), 1)
        self.assertFalse(relatorio["atividades"][0]["criada"])
        self.assertEqual(RotinaRecorrente.objects.count(), 0)
        self.assertEqual(ExecucaoRotina.objects.count(), 0)

    def test_falta_de_local_impede_a_carga(self):
        criar_local(self.condominio, nome="Entrada e P")  # falta "G1"
        with self.assertRaises(ErroDeCarga) as erro:
            executar_carga(
                dados=dados_de_teste(),
                condominio=self.condominio,
                usuario=self.usuario,
                gravar=True,
            )
        self.assertIn("G1", str(erro.exception))
        self.assertEqual(RotinaRecorrente.objects.count(), 0)

    def test_gravar_cria_rotina_checklist_e_execucao(self):
        self._locais()
        relatorio = executar_carga(
            dados=dados_de_teste(),
            condominio=self.condominio,
            usuario=self.usuario,
            gravar=True,
        )
        self.assertEqual(relatorio["executantes_novos"], ["Amanda"])

        rotina = RotinaRecorrente.objects.get()
        self.assertEqual(rotina.titulo, "Limpeza · Torre · Segunda (semana A)")
        self.assertEqual(rotina.categoria, CategoriaRotina.LIMPEZA)
        self.assertEqual(rotina.intervalo, 2)
        self.assertEqual(rotina.dia_semana, 0)
        self.assertEqual(rotina.executante.nome, "Amanda")

        itens = list(rotina.checklist_modelo.itens.order_by("ordem"))
        self.assertEqual(len(itens), 2)
        self.assertEqual(itens[0].local.nome, "Entrada e P")
        self.assertEqual(itens[0].minutos, 45)
        self.assertEqual(itens[0].horario_sugerido.strftime("%H:%M"), "07:10")
        self.assertIn("Portaria", itens[0].olhe_tambem)
        self.assertIn("Portões fecham sozinhos?", itens[0].olhe_tambem)

        execucao = rotina.execucoes.get()
        self.assertEqual(execucao.itens.count(), 2)

    def test_rodar_de_novo_nao_duplica(self):
        self._locais()
        dados = dados_de_teste()
        executar_carga(
            dados=dados, condominio=self.condominio, usuario=self.usuario, gravar=True
        )
        relatorio = executar_carga(
            dados=dados, condominio=self.condominio, usuario=self.usuario, gravar=True
        )
        self.assertEqual(relatorio["ja_existiam"], ["Limpeza · Torre · Segunda (semana A)"])
        self.assertEqual(RotinaRecorrente.objects.count(), 1)
        self.assertEqual(Pessoa.objects.filter(nome="Amanda").count(), 1)
