"""Análise local de imagem: o que há no quadro, sem sair da máquina.

A primeira camada é leve e honesta: detecta **pessoas** com o descritor HOG que
já vem dentro do OpenCV — nada de baixar modelo nem de mandar imagem para fora.
O desenho é plugável: quem trocar o detector por um modelo ONNX mais forte não
mexe no resto, porque todo mundo fala a mesma língua — uma lista de
:class:`Deteccao`.

Não há reconhecimento facial nem identificação individual. O Vision diz "há uma
pessoa aqui", nunca "é fulano".
"""
from dataclasses import dataclass

from django.conf import settings

from .constants import LIMITE_DE_CONFIANCA, ROTULO_PESSOA


def _cv2():
    """O OpenCV, se estiver disponível. Sem ele, a análise simplesmente não roda."""
    try:
        import cv2  # import tardio
    except Exception:  # pragma: no cover - depende do ambiente
        return None
    return cv2


def detector_disponivel() -> bool:
    """Se a análise local pode rodar neste ambiente.

    Não basta o OpenCV existir: o detector configurado precisa estar de fato
    operante. Um build de OpenCV sem o módulo ``objdetect`` tem ``cv2``, mas não
    tem ``HOGDescriptor`` — e aí a resposta honesta é "indisponível".
    """
    return detector_por_nome().disponivel()


@dataclass(frozen=True)
class Deteccao:
    """Uma coisa vista no quadro: rótulo, confiança e onde.

    A caixa é guardada em fração do quadro (0 a 1), não em pixels — assim a
    mesma detecção vale para qualquer resolução e a região de interesse da
    câmera pode ser comparada sem saber o tamanho da imagem.
    """

    rotulo: str
    confianca: float
    caixa: dict

    @property
    def centro(self) -> tuple[float, float]:
        return (
            self.caixa["x"] + self.caixa["largura"] / 2,
            self.caixa["y"] + self.caixa["altura"] / 2,
        )

    def dentro_de(self, regiao) -> bool:
        """Se o centro da detecção cai na região de interesse (fração do quadro)."""
        if not regiao:
            return True
        cx, cy = self.centro
        return (
            regiao["x"] <= cx <= regiao["x"] + regiao["largura"]
            and regiao["y"] <= cy <= regiao["y"] + regiao["altura"]
        )


class Detector:
    """O contrato de um detector. Quem implementa só precisa devolver detecções."""

    rotulo = "?"

    def disponivel(self) -> bool:
        return True

    def detectar(self, quadro) -> list[Deteccao]:  # pragma: no cover - interface
        raise NotImplementedError


class DetectorDePessoasHOG(Detector):
    """Detecta pessoas com o HOG embutido no OpenCV. Leve e sem download.

    É um detector clássico: acerta pessoas de corpo inteiro e de frente, e erra
    em ângulos ruins. Serve como primeira camada — melhor um indício honesto com
    limite de confiança do que prometer precisão que este hardware não dá.

    Depende de ``cv2.HOGDescriptor`` existir no OpenCV instalado. Em builds que
    não trazem o módulo ``objdetect`` (acontece no OpenCV 5.x), o detector se
    declara indisponível em vez de estourar no meio da rodada — a análise
    simplesmente não roda, e o diagnóstico aponta o porquê.
    """

    rotulo = ROTULO_PESSOA
    _win_stride = (8, 8)
    _padding = (8, 8)
    _escala = 1.05
    _tamanho_minimo = 64

    def __init__(self):
        self._hog = None

    def disponivel(self) -> bool:
        cv2 = _cv2()
        return cv2 is not None and hasattr(cv2, "HOGDescriptor")

    def _carregar(self):
        cv2 = _cv2()
        hog = cv2.HOGDescriptor()
        hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
        return hog

    def detectar(self, quadro) -> list[Deteccao]:
        cv2 = _cv2()
        if cv2 is None or quadro is None or not hasattr(cv2, "HOGDescriptor"):
            return []
        altura, largura = quadro.shape[0], quadro.shape[1]
        if min(altura, largura) < self._tamanho_minimo:
            return []
        if self._hog is None:
            self._hog = self._carregar()
        caixas, pesos = self._hog.detectMultiScale(
            quadro,
            winStride=self._win_stride,
            padding=self._padding,
            scale=self._escala,
        )
        deteccoes = []
        for (x, y, w, h), peso in zip(caixas, pesos):
            confianca = float(peso)
            if confianca < LIMITE_DE_CONFIANCA:
                continue
            deteccoes.append(
                Deteccao(
                    rotulo=self.rotulo,
                    confianca=confianca,
                    caixa={
                        "x": x / largura,
                        "y": y / altura,
                        "largura": w / largura,
                        "altura": h / altura,
                    },
                )
            )
        return deteccoes


def analisar_quadro(quadro, *, detector=None, regiao=None) -> list[Deteccao]:
    """Roda o detector e mantém só o que cai na região de interesse.

    Sem região, o quadro inteiro vale. É o ponto único por onde a análise passa,
    para que a regra de recorte viva em um lugar só.
    """
    detector = detector or detector_por_nome()
    if not detector.disponivel():
        return []
    deteccoes = detector.detectar(quadro)
    if regiao:
        deteccoes = [d for d in deteccoes if d.dentro_de(regiao)]
    return deteccoes


# O registro dos detectores conhecidos. Trocar de detector é trocar o nome na
# configuração (``EITHRA_VISION["detector"]``); nada mais muda, porque todos
# falam a mesma língua — uma lista de :class:`Deteccao`. Enquanto não houver
# evidência de benchmark, o HOG segue como padrão.
DETECTORES = {
    "hog": DetectorDePessoasHOG,
}
DETECTOR_PADRAO = "hog"


def detector_por_nome(nome=None) -> Detector:
    """O detector pedido, ou o padrão quando o nome não está no registro.

    Nome desconhecido não derruba a análise: cai no padrão. Assim uma
    configuração errada não deixa o Vision cego.
    """
    if nome is None:
        nome = getattr(settings, "EITHRA_VISION", {}).get("detector", DETECTOR_PADRAO)
    return DETECTORES.get(nome, DetectorDePessoasHOG)()


__all__ = [
    "DETECTOR_PADRAO",
    "DETECTORES",
    "Deteccao",
    "Detector",
    "DetectorDePessoasHOG",
    "analisar_quadro",
    "detector_disponivel",
    "detector_por_nome",
]
