"""A trava de execução: não deixa duas rodadas juntas e não fica presa.

Nenhum processo real é morto aqui: a trava de um dono inexistente é simulada
escrevendo o arquivo com um PID que não existe. O que se prova é a decisão da
trava — quando desistir e quando assumir uma trava órfã —, sem depender de
apagar arquivos à mão.
"""
import json
import os
import socket
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from apps.vision import trava


class TravaTests(SimpleTestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.diretorio = Path(self._dir.name)
        self.caminho = self.diretorio / trava.NOME_PADRAO

    def tearDown(self):
        self._dir.cleanup()

    def _trava(self, **kwargs):
        kwargs.setdefault("diretorio", self.diretorio)
        return trava.Trava(**kwargs)

    def _escrever(self, pid, *, batida_em=None, host=None, token="de-outro"):
        conteudo = {
            "versao": 1,
            "pid": pid,
            "host": host or socket.gethostname(),
            "token": token,
            "criado_em": batida_em,
            "batida_em": batida_em,
        }
        self.caminho.write_text(json.dumps(conteudo), encoding="ascii")

    # -- o caminho feliz ---------------------------------------------------
    def test_cria_e_libera(self):
        with self._trava():
            self.assertTrue(self.caminho.exists())
        self.assertFalse(self.caminho.exists())

    def test_guarda_quem_e_o_dono(self):
        with self._trava():
            dono = json.loads(self.caminho.read_text(encoding="ascii"))
        self.assertEqual(dono["pid"], os.getpid())
        self.assertEqual(dono["host"], socket.gethostname())
        self.assertTrue(dono["token"])

    def test_enquanto_esta_viva_uma_segunda_desiste(self):
        with self._trava():
            with self.assertRaises(trava.TravaOcupada):
                with self._trava():
                    self.fail("duas travas não podem rodar juntas")
            # A segunda tentativa não apagou a trava da primeira.
            self.assertTrue(self.caminho.exists())

    # -- a trava órfã ------------------------------------------------------
    def test_processo_morto_e_assumido(self):
        self._escrever(pid=999_999_999)  # PID que não existe
        with self._trava():
            dono = json.loads(self.caminho.read_text(encoding="ascii"))
        self.assertEqual(dono["pid"], os.getpid())

    def test_trava_antiga_demais_e_assumida_mesmo_com_pid_vivo(self):
        # O dono é este processo (vivo), mas a batida é muito antiga: um PID
        # pode ter sido reciclado, então a idade decide.
        antigo = 0.0
        self._escrever(pid=os.getpid(), batida_em=antigo)
        with self._trava(agora=lambda: antigo + trava.IDADE_MAXIMA_SEGUNDOS + 10):
            dono = json.loads(self.caminho.read_text(encoding="ascii"))
        self.assertEqual(dono["pid"], os.getpid())

    def test_trava_recente_com_dono_vivo_nao_e_assumida(self):
        self._escrever(pid=os.getpid(), batida_em=1000.0)
        with self.assertRaises(trava.TravaOcupada):
            with self._trava(agora=lambda: 1001.0):
                self.fail("trava recente de dono vivo não pode ser assumida")

    def test_trava_de_outra_maquina_so_e_assumida_com_idade(self):
        self._escrever(pid=os.getpid(), host="maquina-inexistente", batida_em=1000.0)
        with self.assertRaises(trava.TravaOcupada):
            with self._trava(agora=lambda: 1010.0):
                self.fail("trava de outra máquina e recente não é assumida")

        with self._trava(agora=lambda: 1000.0 + trava.CARENCIA_SEGUNDOS + 5):
            dono = json.loads(self.caminho.read_text(encoding="ascii"))
        self.assertEqual(dono["host"], socket.gethostname())

    def test_arquivo_ilegivel_so_e_assumido_apos_a_carencia(self):
        self.caminho.write_text("conteudo-que-nao-e-json", encoding="ascii")
        with self.assertRaises(trava.TravaOcupada):
            with self._trava(agora=lambda: 1000.0):
                self.fail("arquivo ilegível recente não é assumido")

    def test_reivindicacao_concorrente_desiste(self):
        # Se a marca de reivindicação já existe, outra pessoa está assumindo.
        self._escrever(pid=999_999_999)
        marca = self.diretorio / (trava.NOME_PADRAO + ".steal")
        marca.write_text("", encoding="ascii")
        with self.assertRaises(trava.TravaOcupada):
            with self._trava():
                self.fail("sem reivindicar, não pode assumir")

    # -- liberação segura --------------------------------------------------
    def test_liberar_nao_apaga_a_trava_de_outro_dono(self):
        self._escrever(pid=os.getpid())
        self._trava().liberar()
        self.assertTrue(self.caminho.exists())
