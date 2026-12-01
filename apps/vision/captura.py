"""O único ponto do Vision que fala com a câmera.

Rede e OpenCV moram aqui, e nada daqui pode sair com credencial: a URL carrega
usuário e senha em memória, e qualquer texto que vá para tela, log ou exceção
passa por :func:`apps.vision.seguranca.sem_credencial`.

A leitura abre o stream, pega **um** quadro e fecha. O quadro não é guardado:
quem o analisa é :mod:`apps.vision.analise`, e o que sobrevive é só o resumo
numérico. Nenhuma imagem toca o disco, o banco ou o log.

A senha errada e a câmera muda se parecem: as duas não entregam quadro. O que as
separa é um ``DESCRIBE`` curto no próprio RTSP, que diz se o gravador respondeu
``401``. É por esse sinal que o Vision sabe parar de tentar aquele gravador em
vez de insistir numa senha que já foi recusada.
"""
import base64
import socket

from .constants import TIMEOUT_RTSP_MS
from .seguranca import sem_credencial


class Leitura:
    """O que uma tentativa de leitura devolveu.

    ``quadro`` traz a imagem só em memória; ``recusada`` diz que o gravador
    negou a credencial. Os dois nunca são verdadeiros ao mesmo tempo.
    """

    def __init__(self, quadro=None, recusada: bool = False):
        self.quadro = quadro
        self.recusada = recusada

    @property
    def tem_imagem(self) -> bool:
        return self.quadro is not None


def caminho_do_canal(canal, subtype) -> str:
    """A parte da URL que muda por canal. É o mesmo caminho em todo DVR Dahua/Intelbras."""
    return f"/cam/realmonitor?channel={int(canal)}&subtype={int(subtype)}"


def porta_aberta(host, porta, timeout) -> bool:
    """Diz se a porta TCP do gravador responde. Nunca abre RTSP."""
    if not host:
        return False
    try:
        with socket.create_connection((host, int(porta)), timeout=timeout):
            return True
    except OSError:
        return False


def url_da_camera(gravador, canal, subtype, usuario: str, senha: str) -> str:
    """Monta a URL RTSP, com a credencial só em memória.

    A URL nunca é registrada crua: quem for exibi-la precisa passar por
    ``sem_credencial``.
    """
    caminho = caminho_do_canal(canal, subtype)
    if usuario or senha:
        return (
            f"rtsp://{usuario}:{senha}@{gravador.host}:{gravador.porta_rtsp}{caminho}"
        )
    return f"rtsp://{gravador.host}:{gravador.porta_rtsp}{caminho}"


def ler_quadro(url: str, timeout_ms: int = TIMEOUT_RTSP_MS) -> Leitura:
    """Abre a URL, lê um quadro e fecha. Nunca deixa a imagem sair daqui.

    Sem OpenCV instalado, devolve uma leitura vazia em vez de derrubar o
    processo — a checagem segue, apenas sem imagem.
    """
    try:
        import cv2
    except ImportError:  # pragma: no cover - ambiente sem OpenCV
        return Leitura()

    captura = cv2.VideoCapture(url)
    try:
        captura.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, timeout_ms)
        captura.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, timeout_ms)
        if not captura.isOpened():
            return Leitura(recusada=autenticacao_recusada(url))
        conseguiu, quadro = captura.read()
        if not conseguiu or quadro is None:
            return Leitura(recusada=autenticacao_recusada(url))
        return Leitura(quadro=quadro)
    finally:
        captura.release()


def autenticacao_recusada(url: str, timeout: int = 2) -> bool:
    """Distingue "senha recusada" de "câmera muda" com um DESCRIBE curto.

    Não é a leitura da imagem: é uma pergunta ao gravador. Se ele responde
    ``401``, a credencial está errada e o Vision para de tentar aquele DVR até a
    próxima rodada. Qualquer outra resposta — inclusive nenhuma — é tratada como
    ausência de imagem, não como senha errada.
    """
    from urllib.parse import urlparse, urlunparse

    try:
        partes = urlparse(url)
        host = partes.hostname
        porta = partes.port or 554
        usuario = partes.username or ""
        senha = partes.password or ""
    except ValueError:  # URL malformada não deve derrubar a checagem
        return False
    if not host:
        return False

    alvo = urlunparse(partes._replace(netloc=f"{host}:{porta}"))
    requisicao = f"DESCRIBE {alvo} RTSP/1.0\r\nCSeq: 1\r\n"
    if usuario:
        token = base64.b64encode(f"{usuario}:{senha}".encode("utf-8")).decode("ascii")
        requisicao += f"Authorization: Basic {token}\r\n"
    requisicao += "\r\n"

    try:
        with socket.create_connection((host, int(porta)), timeout=timeout) as conexao:
            conexao.sendall(requisicao.encode("latin-1", "replace"))
            resposta = conexao.recv(256).decode("latin-1", "replace")
    except OSError:
        return False

    primeira_linha = resposta.split("\r\n", 1)[0]
    return "401" in primeira_linha
