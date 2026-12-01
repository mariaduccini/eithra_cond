"""A trava que impede duas checagens ao mesmo tempo — e que não fica presa.

A checagem roda a cada dez minutos pelo Agendador do Windows, mas nada garante
que a rodada anterior já terminou — um gravador lento pode segurar a vez. Duas
rodadas simultâneas dobrariam conexões ao DVR e contariam falhas em duplicidade.
A trava resolve isso: quem chega primeiro roda; quem chega depois desiste.

O problema clássico de uma trava por arquivo é a **trava órfã**: se o processo
morre sem apagar o arquivo (queda de energia, ``taskkill``, reinício), a trava
fica presa e o Vision para de checar até alguém apagar o arquivo à mão. Aqui
isso não acontece: o arquivo guarda quem é o dono (PID, máquina e um carimbo de
tempo), e quem chega depois decide sozinho se pode assumir.

Três sinais dizem que a trava é órfã — qualquer um deles basta:

- o processo dono não existe mais (verificado de verdade, inclusive no Windows);
- o processo é de outra máquina (endereço diferente) e o arquivo é antigo;
- a trava é antiga demais, mesmo que o PID ainda exista (um PID pode ser
  reciclado por outro processo, então a idade é o desempate conservador).

A recuperação é segura para rodar em paralelo: quem vai assumir cria antes uma
marca de reivindicação exclusiva; se dois processos tentam ao mesmo tempo, só
um consegue, e o outro desiste — nunca os dois rodam juntos.
"""
import json
import os
import socket
import tempfile
import time
import uuid
from pathlib import Path

NOME_PADRAO = "eithra-vision-checagem.lock"

# A trava nunca é assumida antes disso: dá tempo de o dono escrever o carimbo.
CARENCIA_SEGUNDOS = 30

# Idade máxima de uma trava. Passado isso, o dono é dado como morto mesmo que o
# PID ainda responda — um PID pode ter sido reciclado por outro processo.
IDADE_MAXIMA_SEGUNDOS = 2 * 60 * 60


class TravaOcupada(Exception):
    """Já existe uma checagem do Eithra Vision em andamento."""


def _processo_vivo(pid: int) -> bool:
    """Diz se o processo existe de verdade, no Windows e fora dele.

    Não basta o PID estar na lista: no Windows ``os.kill`` não confirma
    existência. Aqui se pergunta ao próprio sistema operacional se o processo
    ainda está rodando, sem instalar nada.
    """
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        return _processo_vivo_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Existe, mas é de outro usuário — existe é o que importa aqui.
        return True
    return True


def _processo_vivo_windows(pid: int) -> bool:  # pragma: no cover - só no Windows
    import ctypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    SYNCHRONIZE = 0x00100000
    STILL_ACTIVE = 259
    kernel32 = ctypes.windll.kernel32

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if not handle:
        return False
    try:
        codigo = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(codigo)):
            return False
        return codigo.value == STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


class Trava:
    """Trava por arquivo, usada como gerenciador de contexto.

    ``diretorio`` e ``agora`` existem só para os testes — em produção a trava
    mora na pasta temporária e usa o relógio de verdade.
    """

    def __init__(self, nome: str = NOME_PADRAO, *, diretorio=None, agora=None):
        base = Path(diretorio) if diretorio else Path(tempfile.gettempdir())
        self.caminho = base / nome
        self._marca_reivindicacao = self.caminho.with_name(self.caminho.name + ".steal")
        self._agora = agora or time.time
        self._token = None

    # -- uso como contexto -------------------------------------------------
    def __enter__(self):
        if self._criar():
            return self

        if self._e_orfa() and self._reivindicar():
            # Alguém assumiu a trava órfã; só um processo chega aqui.
            if self._criar():
                return self

        raise TravaOcupada(
            "Já existe uma checagem do Eithra Vision em andamento."
        )

    def __exit__(self, *excecao):
        self.liberar()
        return False

    def liberar(self) -> None:
        """Apaga a trava, mas só se ainda for nossa. Apagar a dos outros seria pior."""
        dono = self._ler()
        if dono and dono.get("token") == self._token:
            self._apagar(self.caminho)
        self._token = None

    # -- internos ----------------------------------------------------------
    def _conteudo(self) -> dict:
        agora = self._agora()
        return {
            "versao": 1,
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "token": self._token,
            "criado_em": agora,
            "batida_em": agora,
        }

    def _criar(self) -> bool:
        """Cria a trava do zero. Devolve False se já existe."""
        self._token = uuid.uuid4().hex
        try:
            descritor = os.open(
                self.caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY
            )
        except FileExistsError:
            self._token = None
            return False
        with os.fdopen(descritor, "w", encoding="ascii") as arquivo:
            json.dump(self._conteudo(), arquivo)
        return True

    def _ler(self):
        try:
            with open(self.caminho, encoding="ascii") as arquivo:
                return json.load(arquivo)
        except (OSError, ValueError):
            return None

    def _e_orfa(self) -> bool:
        """Decide se a trava existente pode ser assumida.

        Sem conteúdo legível, só depois da carência (pode estar sendo escrita
        agora). Com conteúdo, quando o dono morreu ou quando é antiga demais.
        """
        idade = self._idade()
        dono = self._ler()
        if dono is None:
            return idade is not None and idade > CARENCIA_SEGUNDOS

        if dono.get("host") and dono["host"] != socket.gethostname():
            # De outra máquina: só a idade decide (não dá para falar com o PID).
            return idade is not None and idade > CARENCIA_SEGUNDOS
        if not _processo_vivo(int(dono.get("pid") or 0)):
            return True
        return idade is not None and idade > IDADE_MAXIMA_SEGUNDOS

    def _idade(self):
        """Há quantos segundos a trava existe, pelo carimbo ou pelo arquivo.

        ``batida_em`` pode ser ``0.0`` (época), então a checagem é por ``None``
        e não por veracidade — um carimbo zerado ainda é um carimbo.
        """
        dono = self._ler()
        if dono and dono.get("batida_em") is not None:
            return self._agora() - float(dono["batida_em"])
        try:
            return self._agora() - self.caminho.stat().st_mtime
        except OSError:
            return None

    def _reivindicar(self) -> bool:
        """Assume-se dono da limpeza da trava órfã — só um processo consegue."""
        try:
            descritor = os.open(
                self._marca_reivindicacao, os.O_CREAT | os.O_EXCL | os.O_WRONLY
            )
        except FileExistsError:
            return False
        os.close(descritor)
        try:
            self._apagar(self.caminho)
        finally:
            self._apagar(self._marca_reivindicacao)
        return True

    @staticmethod
    def _apagar(caminho: Path) -> None:
        try:
            caminho.unlink()
        except FileNotFoundError:
            pass
