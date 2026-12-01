"""O laço de trabalho do Vision: a checagem contínua, fora do Django web.

O Eithra entrega a checagem por um comando (`vision_checar`) que o Agendador do
Windows dispara a cada dez minutos. Isso basta para a operação de hoje, mas não
é um worker de verdade: não há como saber se ele está vivo, não há desligamento
limpo e não há teto de recurso. Este módulo prepara esse passo **sem instalá-lo**
— o laço roda no processo do comando, nunca dentro de uma requisição web: o
processamento de vídeo não pode segurar a resposta ao usuário.

O que ele acrescenta ao comando de uma rodada:

- **batida de coração** (heartbeat): um arquivo pequeno com PID, máquina,
  carimbo de tempo, número da rodada e último erro — é o que a saúde lê.
- **saúde** (health check): lê a batida e diz se o worker está vivo ou parado,
  sem abrir câmera nem tocar no banco.
- **desligamento seguro**: um pedido de parada (``parar()``, ou SIGINT/SIGTERM
  pelo comando) faz a rodada em curso **terminar** e só então o laço sai — nunca
  se mata a rodada no meio de uma conexão.
- **controle de concorrência**: a trava de arquivo de sempre envolve o laço
  inteiro; um worker e um `vision_checar` agendado nunca rodam juntos.
- **controle de frequência**: o intervalo entre rodadas é configurável.
- **controle de recursos**: teto de duração por rodada (já existe em
  `configuracao`), teto de memória e teto de CPU. Acima do teto, a rodada é
  **pulada**, não travada; o laço espera e tenta de novo.
- **logs estruturados**: pelo `log.registrar`, que já tira a credencial.

Nada aqui fala com câmera real por conta própria: quem faz isso é
`services.checar_todos`, o mesmo caminho do comando de uma rodada. E nada é
lido em disco além da própria batida: cada quadro é lido sob demanda e
descartado (``captura.ler_quadro`` abre, lê **um** quadro e fecha) — não há
buffer de quadros antigos para descartar.
"""
import json
import os
import socket
import tempfile
import time
from datetime import datetime, timezone as _tz
from pathlib import Path

from . import configuracao
from . import log as vision_log
from .trava import Trava, TravaOcupada

NOME_BATIDA = "eithra-vision-worker.heartbeat.json"


# ---------------------------------------------------------------------------
# Percursos e leitura do relógio
# ---------------------------------------------------------------------------


def caminho_batida(diretorio=None) -> Path:
    """Onde mora o arquivo de batida. Em produção, na pasta temporária."""
    base = Path(diretorio) if diretorio else Path(tempfile.gettempdir())
    return base / NOME_BATIDA


def _agora_iso() -> str:
    return datetime.now(_tz.utc).isoformat()


def _agora_segundos() -> float:
    return time.time()


# ---------------------------------------------------------------------------
# Batida de coração
# ---------------------------------------------------------------------------


def gravar_batida(dados: dict, *, diretorio=None) -> None:
    """Grava a batida de coração, de forma atômica.

    Escreve num arquivo temporário ao lado e troca o nome: quem lê a batida
    nunca encontra um arquivo pela metade, mesmo que o worker morra no meio da
    escrita. É um arquivo de verdade (não memória): sobrevive à queda do processo
    e é o que a saúde de outro processo consegue ler.
    """
    destino = caminho_batida(diretorio)
    temporario = destino.with_name(destino.name + ".tmp")
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump(dados, arquivo)
    os.replace(temporario, destino)


def ler_batida(*, diretorio=None):
    """A batida gravada, ou ``None`` quando não há ou está ilegível."""
    try:
        with open(caminho_batida(diretorio), encoding="utf-8") as arquivo:
            return json.load(arquivo)
    except (OSError, ValueError):
        return None


# Os estados possíveis da saúde. ``ok`` é o único vivo.
SAUDE_OK = "ok"
SAUDE_AUSENTE = "ausente"
SAUDE_CORROMPIDA = "corrompida"
SAUDE_ATRASADA = "atrasada"
SAUDE_OUTRA_MAQUINA = "outra_maquina"


def saude(*, diretorio=None, agora=None) -> dict:
    """Diz se o worker está vivo, lendo só a batida de coração.

    Não abre câmera nem toca no banco: serve para um monitor externo (ou para a
    própria pessoa) responder "o worker está de pé?" sem interferir no trabalho.

    Devolve um dicionário com ``estado``, ``vivo``, ``idade_segundos`` e os
    ``dados`` da batida (quando há). A ordem das decisões:

    - sem arquivo → ``ausente``;
    - arquivo ilegível → ``corrompida``;
    - batida de outra máquina → ``outra_maquina`` (não dá para julgar o PID);
    - batida velha demais → ``atrasada``;
    - caso contrário → ``ok``.
    """
    caminho = caminho_batida(diretorio)
    if not caminho.exists():
        return {"estado": SAUDE_AUSENTE, "vivo": False, "idade_segundos": None, "dados": None}

    dados = ler_batida(diretorio=diretorio)
    if dados is None:
        return {"estado": SAUDE_CORROMPIDA, "vivo": False, "idade_segundos": None, "dados": None}

    relogio = agora or _agora_segundos
    carimbo = dados.get("batida_em")
    idade = None
    if carimbo is not None:
        idade = relogio() - float(carimbo)

    if dados.get("host") and dados["host"] != socket.gethostname():
        return {
            "estado": SAUDE_OUTRA_MAQUINA,
            "vivo": False,
            "idade_segundos": idade,
            "dados": dados,
        }

    if idade is None or idade > configuracao.batida_valida_segundos():
        return {
            "estado": SAUDE_ATRASADA,
            "vivo": False,
            "idade_segundos": idade,
            "dados": dados,
        }

    return {"estado": SAUDE_OK, "vivo": True, "idade_segundos": idade, "dados": dados}


# ---------------------------------------------------------------------------
# Teto de recursos
# ---------------------------------------------------------------------------


def _memoria_usada_mb():
    """Memória usada pelo processo, em MB, ou ``None`` sem ``psutil``.

    Sem ``psutil`` não há como medir sem dependência nova — e instalar depende de
    autorização. Nesse caso o teto de memória simplesmente não se aplica, e isso
    é dito no log, não escondido.
    """
    try:
        import psutil
    except Exception:
        return None
    return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)


def _cpu_usado_pct():
    """CPU usado pelo processo, em %, ou ``None`` sem ``psutil``."""
    try:
        import psutil
    except Exception:
        return None
    # A primeira leitura precisa de uma segunda para ter base de comparação.
    processo = psutil.Process(os.getpid())
    processo.cpu_percent(None)
    time.sleep(0.05)
    return processo.cpu_percent(None)


def recurso_excedido() -> tuple[bool, str]:
    """Se a rodada deve ser **pulada** por teto de recurso, e por quê.

    Devolve ``(excedido, motivo)``. Um teto em zero é "sem teto". Um recurso que
    não se consegue medir (sem ``psutil``) não barra a rodada — o laço segue; a
    limitação fica registrada no log e na documentação.
    """
    teto_memoria = configuracao.memoria_max_mb()
    if teto_memoria:
        usado = _memoria_usada_mb()
        if usado is not None and usado > teto_memoria:
            return True, f"memoria: {usado:.0f} MB acima de {teto_memoria} MB"

    teto_cpu = configuracao.cpu_max_pct()
    if teto_cpu:
        usado = _cpu_usado_pct()
        if usado is not None and usado > teto_cpu:
            return True, f"cpu: {usado:.0f}% acima de {teto_cpu}%"

    return False, ""


# ---------------------------------------------------------------------------
# O laço
# ---------------------------------------------------------------------------


class Worker:
    """Checa as câmeras em laço, com batida de coração e parada limpa.

    Os parâmetros existem para o teste e para o comando: ``rodada`` (o que fazer
    a cada volta — por padrão ``services.checar_todos``), ``dormir`` (a espera
    entre voltas — por padrão ``time.sleep``) e ``agora`` (o relógio). Em
    produção, todos ficam no padrão.

    ``rodadas`` limita quantas voltas dar (0 = sem limite); ``max_segundos``
    limita o tempo total (0 = sem limite). Um executor de teste passa ``rodadas``
    pequeno para terminar rápido.
    """

    def __init__(
        self,
        *,
        intervalo_segundos=600,
        rodadas=0,
        max_segundos=0,
        diretorio=None,
        rodada=None,
        dormir=None,
        agora=None,
    ):
        self.intervalo_segundos = intervalo_segundos
        self.rodadas = rodadas
        self.max_segundos = max_segundos
        self.diretorio = diretorio
        self._rodada = rodada
        self._dormir = dormir or time.sleep
        self._agora = agora or _agora_segundos
        self._parar = False
        self._iniciado_em = None

    # -- controle ----------------------------------------------------------
    def parar(self) -> None:
        """Pede a parada. A rodada em curso termina antes de o laço sair."""
        self._parar = True

    # -- batida ------------------------------------------------------------
    def _gravar(self, *, rodada: int, ultimo_erro: str = "") -> None:
        gravar_batida(
            {
                "versao": 1,
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "iniciado_em": self._iniciado_em,
                "batida_em": self._agora(),
                "rodada": rodada,
                "ultimo_erro": ultimo_erro,
            },
            diretorio=self.diretorio,
        )

    # -- execução ----------------------------------------------------------
    def _fazer_rodada(self):
        if self._rodada is None:
            from . import services

            return services.checar_todos()
        return self._rodada()

    def executar(self) -> dict:
        """Roda o laço até o limite, a parada ou a trava ocupada.

        Devolve um resumo: quantas voltas deu, quantas foram puladas por recurso,
        e o motivo da parada. ``rodadas`` conta **tentativas** — rodadas feitas
        mais rodadas puladas por teto de recurso —, para que um ambiente sempre
        no teto não faça o laço girar sem fim.

        O laço **não** deixa um erro de uma volta derrubá-lo: o erro é registrado
        no log e a volta seguinte tenta de novo.
        """
        self._iniciado_em = _agora_iso()
        resumo = {"rodadas": 0, "puladas": 0, "motivo": "limite"}
        inicio = self._agora()
        tentativas = 0

        try:
            with Trava():
                self._gravar(rodada=0)
                vision_log.registrar("worker_inicio", pid=os.getpid())

                while not self._parar:
                    if self.max_segundos and (self._agora() - inicio) >= self.max_segundos:
                        resumo["motivo"] = "tempo"
                        break
                    if self.rodadas and tentativas >= self.rodadas:
                        resumo["motivo"] = "rodadas"
                        break
                    tentativas += 1

                    excedido, motivo = recurso_excedido()
                    if excedido:
                        resumo["puladas"] += 1
                        vision_log.registrar("worker_rodada_pulada", nivel=30, motivo=motivo)
                        self._gravar(rodada=resumo["rodadas"], ultimo_erro=motivo)
                    else:
                        resumo["rodadas"] += 1
                        erro = ""
                        try:
                            gravadores = self._fazer_rodada()
                            vision_log.registrar(
                                "worker_rodada",
                                rodada=resumo["rodadas"],
                                gravadores=len(gravadores or []),
                            )
                        except Exception as excecao:  # noqa: BLE001 - uma volta não derruba o laço
                            erro = str(excecao)
                            vision_log.registrar(
                                "worker_rodada_erro", nivel=40, erro=erro
                            )
                        self._gravar(rodada=resumo["rodadas"], ultimo_erro=erro)

                    if self._parar:
                        break
                    # Não dorme se este era o último ciclo permitido: o limite é
                    # conferido antes de esperar, para o `--uma-vez` (e o teste)
                    # não ficarem presos no `sleep`.
                    if self.rodadas and tentativas >= self.rodadas:
                        resumo["motivo"] = "rodadas"
                        break
                    if self.max_segundos and (self._agora() - inicio) >= self.max_segundos:
                        resumo["motivo"] = "tempo"
                        break
                    self._dormir(self.intervalo_segundos)
        except TravaOcupada:
            resumo["motivo"] = "trava_ocupada"
            vision_log.registrar("worker_trava_ocupada", nivel=30)
            return resumo

        if self._parar:
            resumo["motivo"] = "parada"
        vision_log.registrar("worker_fim", motivo=resumo["motivo"], rodadas=resumo["rodadas"])
        return resumo


__all__ = [
    "NOME_BATIDA",
    "SAUDE_ATRASADA",
    "SAUDE_AUSENTE",
    "SAUDE_CORROMPIDA",
    "SAUDE_OK",
    "SAUDE_OUTRA_MAQUINA",
    "Worker",
    "caminho_batida",
    "gravar_batida",
    "ler_batida",
    "recurso_excedido",
    "saude",
]
