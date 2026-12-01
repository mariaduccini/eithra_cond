"""Homologação automatizada da trava com um **subprocesso de verdade**.

O `test_trava.py` prova a decisão da trava com um dono simulado (um PID escrito
no arquivo que não corresponde a processo nenhum). Aqui vai-se além: um
**processo real** pega a trava, e o teste comprova os dois desfechos que a
operação vive —

1. enquanto o processo está **vivo**, a rodada seguinte **desiste**; e
2. quando o processo **morre**, a trava fica órfã e a rodada seguinte **assume**
   sozinha, sem apagar arquivo à mão.

O filho é um `python -c` que carrega `trava.py` pelo caminho (só standard
library), pega a trava e fica vivo lendo a própria entrada. Quando o pai manda a
palavra de saída, o filho chama `os._exit(0)`: termina **sem** liberar a trava —
é essa a órfã que o teste quer. Nenhuma câmera, rede ou banco é tocado, e
`apps/vision/trava.py` não é modificado.

Nota de plataforma: no Windows o `python.exe` do venv é um *shim* — o PID que o
`Popen` devolve **não** é o do interpretador que roda o código. Por isso o teste
não casa pelo PID do `Popen`: espera o **arquivo da trava** aparecer com um dono
desta máquina (é a prova de que o filho assumiu), e a morte do filho é pedida a
ele mesmo, para o `os._exit(0)` encerrar o interpretador de verdade.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from django.test import SimpleTestCase

from apps.vision import trava

_CODIGO_FILHO = r"""
import importlib.util
import os
import sys

caminho, diretorio, nome = sys.argv[1], sys.argv[2], sys.argv[3]
especificacao = importlib.util.spec_from_file_location("trava_filha", caminho)
modulo = importlib.util.module_from_spec(especificacao)
especificacao.loader.exec_module(modulo)

with modulo.Trava(nome, diretorio=diretorio):
    print("PRONTO", flush=True)
    sys.stdin.readline()   # espera o pai
    os._exit(0)            # sai SEM liberar a trava -> deixa a órfã
"""


class TravaComSubprocessoTests(SimpleTestCase):
    """A trava contra um processo real: vivo desiste, morto é assumido."""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.diretorio = Path(self._dir.name)
        self.nome = "integracao.lock"
        self.caminho = self.diretorio / self.nome
        self._filho = None

    def tearDown(self):
        self._encerrar_filho()
        self._dir.cleanup()

    # -- apoio -------------------------------------------------------------
    def _encerrar_filho(self):
        if self._filho is None:
            return
        try:
            if self._filho.poll() is None:
                self._pedir_saida()
                try:
                    self._filho.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._filho.kill()
                    self._filho.wait(timeout=10)
        finally:
            self._filho = None

    def _pedir_saida(self):
        """Manda o filho morrer com `os._exit(0)` (termina sem liberar a trava)."""
        try:
            self._filho.stdin.write("sair\n")
            self._filho.stdin.flush()
        except (OSError, ValueError):
            pass

    def _iniciar_filho(self):
        self._filho = subprocess.Popen(
            [
                sys.executable,
                "-c",
                _CODIGO_FILHO,
                str(Path(trava.__file__)),
                str(self.diretorio),
                self.nome,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        return self._filho

    def _esperar_o_filho_assumir(self, tempo=25):
        """Espera a trava existir com um dono desta máquina — prova que o filho pegou."""
        limite = time.time() + tempo
        while time.time() < limite:
            try:
                dono = json.loads(self.caminho.read_text(encoding="ascii"))
                if dono.get("token") and dono.get("host") == socket.gethostname():
                    return dono
            except (OSError, ValueError):
                pass
            if self._filho.poll() is not None:
                erro = self._filho.stderr.read() if self._filho.stderr else ""
                self.fail(f"o subprocesso saiu antes de assumir a trava: {erro!r}")
            time.sleep(0.05)
        self.fail("o subprocesso não assumiu a trava a tempo")

    # -- os testes ---------------------------------------------------------
    def test_rodada_desiste_enquanto_o_processo_vive(self):
        self._iniciar_filho()
        self._esperar_o_filho_assumir()

        with self.assertRaises(trava.TravaOcupada):
            with trava.Trava(self.nome, diretorio=self.diretorio):
                self.fail("não se roda junto com um processo vivo")

        # A tentativa frustrada não apagou a trava de quem estava rodando.
        self.assertTrue(self.caminho.exists())

    def test_trava_de_processo_morto_de_verdade_e_assumida(self):
        filho = self._iniciar_filho()
        dono_antes = self._esperar_o_filho_assumir()

        # O filho morre sem liberar a trava: a órfã fica, com o PID já morto.
        self._pedir_saida()
        filho.wait(timeout=10)
        self.assertNotEqual(dono_antes["pid"], os.getpid())

        with trava.Trava(self.nome, diretorio=self.diretorio):
            dono = json.loads(self.caminho.read_text(encoding="ascii"))
        self.assertEqual(dono["pid"], os.getpid())
