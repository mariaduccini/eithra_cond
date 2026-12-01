"""A leitura do quadro: imagem vira número, nunca arquivo.

Nesta fase o Vision não entende conteúdo — só responde se a imagem está
chegando. "Sem imagem" é um quadro preto ou de uma cor só (desvio-padrão baixo);
"imagem congelada" é o mesmo quadro repetido. Para decidir isso sem guardar
imagem nenhuma, o quadro é reduzido a um resumo: a média e uma assinatura 8x8 em
cinza. Nada além de números pequenos é retido, e por isso a câmera nunca vira
arquivo em disco, banco ou log.
"""
import numpy as np

from .constants import (
    LIMITE_CLARO,
    LIMITE_CONGELADO,
    LIMITE_ESCURO,
    LIMITE_UNIFORME,
)

LADO_DA_ASSINATURA = 8
CAMPOS_DA_ASSINATURA = LADO_DA_ASSINATURA * LADO_DA_ASSINATURA


def _cinza(quadro) -> np.ndarray:
    """O quadro em tons de cinza, como matriz de floats.

    Aceita imagem colorida (média dos canais) e já em cinza. A média basta:
    aqui não se procura forma nem cor, só se há variação na tela.
    """
    dados = np.asarray(quadro, dtype="float32")
    if dados.ndim == 3:
        return dados.mean(axis=2)
    return dados


def uniforme(quadro) -> bool:
    """Diz se o quadro é quase uniforme — tela preta ou de uma cor só.

    Sem uma flor de imagem, um DVR costuma entregar um retângulo preto; para a
    operação isso é o mesmo que imagem nenhuma.
    """
    cinza = _cinza(quadro)
    if cinza.size == 0:
        return True
    return float(cinza.std()) < LIMITE_UNIFORME


def classificar_quadro(quadro) -> dict:
    """Descreve o quadro em números, sem afirmar mais do que a evidência permite.

    Devolve média, desvio e três leituras: quase uniforme (sem imagem), muito
    escuro e muito claro. Escuro e claro **não** são "sem imagem" — podem ser a
    cena de madrugada ou um farol na lente —; são um aviso de que a imagem está
    degradada, e por isso continuam contando como imagem que chegou.
    """
    cinza = _cinza(quadro)
    if cinza.size == 0:
        return {"media": 0.0, "desvio": 0.0, "uniforme": True, "escuro": False, "claro": False}
    media = float(cinza.mean())
    desvio = float(cinza.std())
    return {
        "media": round(media, 3),
        "desvio": round(desvio, 3),
        "uniforme": desvio < LIMITE_UNIFORME,
        "escuro": media < LIMITE_ESCURO and desvio >= LIMITE_UNIFORME,
        "claro": media > LIMITE_CLARO and desvio >= LIMITE_UNIFORME,
    }


def resumo_do_quadro(quadro) -> dict:
    """O resumo numérico do quadro: média e assinatura 8x8 em cinza."""
    cinza = _cinza(quadro)
    return {
        "media": round(float(cinza.mean()), 3),
        "assinatura": _assinatura(cinza),
    }


def quadros_parecidos(anterior, atual) -> bool:
    """Diz se dois resumos descrevem quadros praticamente iguais.

    A comparação é pela diferença média das assinaturas. É o que distingue uma
    câmera transmitindo de uma câmera travada na mesma imagem.
    """
    if not anterior or not atual:
        return False
    assinatura_a = anterior.get("assinatura") or []
    assinatura_b = atual.get("assinatura") or []
    if len(assinatura_a) != len(assinatura_b) or not assinatura_a:
        return False
    diferenca = float(np.mean(np.abs(np.asarray(assinatura_a) - np.asarray(assinatura_b))))
    return diferenca < LIMITE_CONGELADO


def _assinatura(cinza: np.ndarray) -> list[float]:
    """Reduz o quadro a uma grade 8x8 de médias.

    É pequena de propósito: cabe num JSONField sem guardar imagem e é sensível o
    bastante para perceber movimento grosseiro entre um quadro e o seguinte.
    """
    altura, largura = cinza.shape
    linhas = _faixas(altura)
    colunas = _faixas(largura)
    valores = []
    for inicio_l, fim_l in linhas:
        for inicio_c, fim_c in colunas:
            bloco = cinza[inicio_l:fim_l, inicio_c:fim_c]
            valores.append(round(float(bloco.mean()) if bloco.size else 0.0, 3))
    return valores


def _faixas(tamanho: int) -> list[tuple[int, int]]:
    """Divide a dimensão em 8 faixas, sem perder a última linha ou coluna."""
    cortes = np.linspace(0, tamanho, LADO_DA_ASSINATURA + 1).astype(int)
    return [(int(cortes[i]), int(cortes[i + 1])) for i in range(LADO_DA_ASSINATURA)]
