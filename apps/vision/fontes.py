"""Fontes de vídeo do Vision: de onde o quadro vem, sem o resto precisar saber.

Quem checa a câmera não quer saber se o quadro veio de um RTSP de verdade, de um
arquivo de teste ou de uma imagem sintética: quer um quadro por vez e que o
recurso seja fechado ao terminar. Esta camada existe para isso — e para deixar a
simulação ser plugada onde o DVR real estaria, sem tocar na rede.

O adaptador RTSP delega a leitura a :mod:`apps.vision.captura`, que é quem fala
com a rede. Assim a credencial continua montada só em memória e há um único
ponto por onde a leitura real passa.
"""
from . import captura
from .constants import TIMEOUT_RTSP_MS


class FonteDeVideo:
    """Uma fonte de quadros. Use como contexto: abre, lê e fecha."""

    nome = "fonte"

    def abrir(self):
        return self

    def ler_quadro(self):  # pragma: no cover - contrato da interface
        raise NotImplementedError

    def fechar(self) -> None:
        """Libera o recurso. O padrão não tem nada a liberar."""

    def __enter__(self):
        return self.abrir()

    def __exit__(self, *excecao) -> bool:
        self.fechar()
        return False


class FonteRTSP(FonteDeVideo):
    """O adaptador real: lê um quadro do canal de um gravador por RTSP."""

    nome = "rtsp"

    def __init__(self, gravador, canal, subtype=1, usuario="", senha="", timeout_ms=None):
        # O endereço (com a credencial embutida) vive só nesta instância, em
        # memória, e nunca é guardado, impresso ou devolvido em texto.
        self.url = captura.url_da_camera(gravador, canal, subtype, usuario, senha)
        self.timeout_ms = timeout_ms or TIMEOUT_RTSP_MS

    def ler_quadro(self):
        return captura.ler_quadro(self.url, self.timeout_ms)


class FonteDeArquivo(FonteDeVideo):
    """Lê de um arquivo de vídeo. Existe para teste e homologação — não é o uso
    normal do Vision, que não guarda vídeo nenhum no disco."""

    nome = "arquivo"

    def __init__(self, caminho):
        self.caminho = caminho
        self._captura = None

    def abrir(self):
        import cv2  # import tardio: só quem usa arquivo paga o custo

        self._captura = cv2.VideoCapture(self.caminho)
        return self

    def ler_quadro(self):
        if self._captura is None:
            self.abrir()
        if not self._captura.isOpened():
            return captura.Leitura()
        ok, quadro = self._captura.read()
        return captura.Leitura(quadro=quadro if ok else None)

    def fechar(self) -> None:
        if self._captura is not None:
            self._captura.release()
            self._captura = None


class FonteSintetica(FonteDeVideo):
    """Devolve quadros que já existem na memória, um a um.

    É a fonte dos testes e das simulações: quadros gerados por código, nunca uma
    imagem real. Quando os quadros acabam, a leitura seguinte vem vazia — o
    mesmo que uma câmera que parou de mandar.
    """

    nome = "sintetica"

    def __init__(self, quadros):
        self._quadros = list(quadros)
        self._posicao = 0

    def ler_quadro(self):
        if self._posicao >= len(self._quadros):
            return captura.Leitura()
        quadro = self._quadros[self._posicao]
        self._posicao += 1
        return captura.Leitura(quadro=quadro)


def abrir_fonte(gravador, canal, subtype=1, timeout_ms=None) -> FonteRTSP:
    """A fonte de uma câmera real: o adaptador RTSP, com a credencial do ambiente."""
    from .services import credenciais

    usuario, senha = credenciais(gravador)
    return FonteRTSP(gravador, canal, subtype, usuario, senha, timeout_ms)


__all__ = [
    "FonteDeArquivo",
    "FonteDeVideo",
    "FonteRTSP",
    "FonteSintetica",
    "abrir_fonte",
]
