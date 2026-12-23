"""A carga única da limpeza (``limpeza_rve.json`` v3).

A carga transforma o arquivo combinado em atividades programadas. O que estes
testes vigiam é o contrato mais sensível dela: aceita a versão 3 e recusa a 2,
não cria locais, liga cada item aos locais e equipamentos citados, não grava
nada quando falta um cadastro e é idempotente — a rotina nasce com checklist e
com a primeira ocorrência já preparada.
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
from apps.rotinas.tests.apoio import (
    criar_condominio,
    criar_equipamento,
    criar_local,
    criar_pessoa,
)


def dados_de_teste():
    """Um arquivo mínimo, no mesmo formato do limpeza_rve.json v3."""
    return {
        "versao": 3,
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
                        "local": "16º ao 9º",
                        "detalhe": "Portaria: balcão, piso e lixeira",
                        "olhe_tambem": "Portões fecham sozinhos?",
                        "locais": ["Entrada · Portaria (guarita)"],
                        "equipamentos": ["Elevador 1"],
                    },
                    {
                        "tarefa": "T01",
                        "titulo": "Conferir o elevador",
                        "horario": "07:55",
                        "minutos": 20,
                        "local": "G1",
                        "detalhe": "Cabine: espelho e piso",
                        "olhe_tambem": "Porta trava?",
                        "locais": ["G1"],
                        "equipamentos": ["Elevador 2"],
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

    def test_versao_2_e_recusada_com_mensagem_clara(self):
        with self.assertRaises(ErroDeCarga) as erro:
            conferir_arquivo({"versao": 2, "tarefas": [{}], "atividades": [{}]})
        self.assertIn("versão 3", str(erro.exception))

    def test_versao_desconhecida_e_recusada(self):
        with self.assertRaises(ErroDeCarga):
            conferir_arquivo({"versao": 1, "tarefas": [{}], "atividades": [{}]})

    def test_sem_atividades_e_recusado(self):
        with self.assertRaises(ErroDeCarga):
            conferir_arquivo({"versao": 3, "tarefas": [{}], "atividades": []})

    def test_le_o_arquivo_valido(self):
        dados = ler_arquivo(self._arquivo(dados_de_teste()))
        self.assertEqual(dados["versao"], 3)
        self.assertEqual(len(dados["atividades"]), 1)


class CargaTests(TestCase):
    """A carga cria a rotina, o checklist e a primeira ocorrência."""

    @classmethod
    def setUpTestData(cls):
        cls.condominio = criar_condominio()
        cls.usuario = criar_pessoa("gestao@exemplo.test", "Gestão")

    def _cadastro(self):
        criar_local(self.condominio, nome="Entrada · Portaria (guarita)")
        criar_local(self.condominio, nome="G1")
        criar_equipamento(self.condominio, nome="Elevador 1", tipo_texto="Elevador")
        criar_equipamento(self.condominio, nome="Elevador 2", tipo_texto="Elevador")

    def test_simulacao_nao_grava_nada(self):
        self._cadastro()
        relatorio = executar_carga(
            dados=dados_de_teste(),
            condominio=self.condominio,
            usuario=self.usuario,
            gravar=False,
        )
        self.assertEqual(relatorio["total_itens"], 2)
        self.assertEqual(len(relatorio["atividades"]), 1)
        self.assertFalse(relatorio["atividades"][0]["criada"])
        self.assertEqual(relatorio["locais_faltando"], [])
        self.assertEqual(relatorio["equipamentos_faltando"], [])
        self.assertEqual(RotinaRecorrente.objects.count(), 0)
        self.assertEqual(ExecucaoRotina.objects.count(), 0)

    def test_falta_de_local_impede_a_carga(self):
        criar_local(self.condominio, nome="Entrada · Portaria (guarita)")
        # falta "G1"
        with self.assertRaises(ErroDeCarga) as erro:
            executar_carga(
                dados=dados_de_teste(),
                condominio=self.condominio,
                usuario=self.usuario,
                gravar=True,
            )
        self.assertIn("G1", str(erro.exception))
        self.assertEqual(RotinaRecorrente.objects.count(), 0)

    def test_falta_de_equipamento_lista_e_nao_grava(self):
        criar_local(self.condominio, nome="Entrada · Portaria (guarita)")
        criar_local(self.condominio, nome="G1")
        criar_equipamento(self.condominio, nome="Elevador A", tipo_texto="Elevador")
        # só há um elevador: "Elevador 2" não tem como ser resolvido
        with self.assertRaises(ErroDeCarga) as erro:
            executar_carga(
                dados=dados_de_teste(),
                condominio=self.condominio,
                usuario=self.usuario,
                gravar=True,
            )
        self.assertIn("Elevador 2", str(erro.exception))
        self.assertEqual(RotinaRecorrente.objects.count(), 0)

    def test_equipamento_sem_nome_casa_pelo_tipo_elevador(self):
        criar_local(self.condominio, nome="Entrada · Portaria (guarita)")
        criar_local(self.condominio, nome="G1")
        criar_equipamento(self.condominio, nome="Elevador A", tipo_texto="Elevador")
        criar_equipamento(self.condominio, nome="Elevador B", tipo_texto="Elevador")
        executar_carga(
            dados=dados_de_teste(),
            condominio=self.condominio,
            usuario=self.usuario,
            gravar=True,
        )
        rotina = RotinaRecorrente.objects.get()
        itens = list(rotina.checklist_modelo.itens.order_by("ordem"))
        self.assertEqual(
            [equipamento.nome for equipamento in itens[0].equipamentos.all()],
            ["Elevador A"],
        )
        self.assertEqual(
            [equipamento.nome for equipamento in itens[1].equipamentos.all()],
            ["Elevador B"],
        )

    def test_casa_nome_de_local_sem_acento_e_sem_maiuscula(self):
        criar_local(self.condominio, nome="G1 · Depósito")
        dados = dados_de_teste()
        for item in dados["atividades"][0]["itens"]:
            item["locais"] = ["g1 · deposito"]
            item["equipamentos"] = []
        executar_carga(
            dados=dados, condominio=self.condominio, usuario=self.usuario, gravar=True
        )
        rotina = RotinaRecorrente.objects.get()
        for item in rotina.checklist_modelo.itens.all():
            self.assertEqual(
                [local.nome for local in item.locais.all()], ["G1 · Depósito"]
            )

    def test_local_de_apoio_vai_para_o_detalhe_e_nao_e_buscado(self):
        self._cadastro()
        executar_carga(
            dados=dados_de_teste(),
            condominio=self.condominio,
            usuario=self.usuario,
            gravar=True,
        )
        rotina = RotinaRecorrente.objects.get()
        item = rotina.checklist_modelo.itens.order_by("ordem").first()
        self.assertIn("16º ao 9º", item.olhe_tambem)
        self.assertNotIn("16º ao 9º", [local.nome for local in item.locais.all()])

    def test_gravar_cria_rotina_checklist_e_execucao(self):
        self._cadastro()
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
        self.assertEqual(
            [local.nome for local in itens[0].locais.all()],
            ["Entrada · Portaria (guarita)"],
        )
        self.assertEqual(
            [equipamento.nome for equipamento in itens[0].equipamentos.all()],
            ["Elevador 1"],
        )
        self.assertEqual(itens[0].minutos, 45)
        self.assertEqual(itens[0].horario_sugerido.strftime("%H:%M"), "07:10")
        self.assertIn("Portaria", itens[0].olhe_tambem)
        self.assertIn("Portões fecham sozinhos?", itens[0].olhe_tambem)

        execucao = rotina.execucoes.get()
        self.assertEqual(execucao.itens.count(), 2)
        copia = execucao.itens.order_by("ordem").first()
        self.assertEqual(
            [local.nome for local in copia.locais.all()],
            ["Entrada · Portaria (guarita)"],
        )
        self.assertEqual(
            [equipamento.nome for equipamento in copia.equipamentos.all()],
            ["Elevador 1"],
        )

    def test_rodar_de_novo_nao_duplica(self):
        self._cadastro()
        dados = dados_de_teste()
        executar_carga(
            dados=dados, condominio=self.condominio, usuario=self.usuario, gravar=True
        )
        relatorio = executar_carga(
            dados=dados, condominio=self.condominio, usuario=self.usuario, gravar=True
        )
        self.assertEqual(
            relatorio["ja_existiam"], ["Limpeza · Torre · Segunda (semana A)"]
        )
        self.assertEqual(RotinaRecorrente.objects.count(), 1)
        self.assertEqual(Pessoa.objects.filter(nome="Amanda").count(), 1)
