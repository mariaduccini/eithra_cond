"""Os números que governam o monitoramento, todos ajustáveis sem recompilar.

O comportamento do Vision tem meia dúzia de limiares que a operação pode querer
mudar — de quanto em quanto tempo checar, quantas falhas até avisar, por quanto
tempo uma imagem parada é suspeita antes de ser congelada. Eles moram aqui, com
padrões vindos de :mod:`.constants`, e podem ser sobrescritos por um dicionário
``EITHRA_VISION`` no ``settings`` — sem migração e sem tocar no código.

Cada função relê o ``settings`` a cada chamada, de propósito: assim um teste (ou
uma instalação) troca o valor com ``override_settings`` e a mudança vale na hora.
"""
from django.conf import settings

from .constants import (
    BATIDA_VALIDA_SEGUNDOS,
    CONGELADO_MINIMO_MIN,
    CPU_MAX_PCT,
    DEGRADADA_LIMITE_MIN,
    FALHAS_PARA_AVISO,
    INTERVALO_BASE_MIN,
    INTERVALO_MAX_MIN,
    LIMITE_RODADA_SEGUNDOS,
    MEMORIA_MAX_MB,
    RETENCAO_OBSERVACAO_DIAS,
    SUSPEITA_CONGELADO_MIN,
    TIMEOUT_RTSP_MS,
    TIMEOUT_TCP,
)

# Os padrões de fábrica. Quem quiser mudar passa um ``EITHRA_VISION`` no settings
# com só as chaves que importam — o resto segue daqui.
PADROES = {
    "intervalo_base_min": INTERVALO_BASE_MIN,
    "intervalo_max_min": INTERVALO_MAX_MIN,
    "falhas_para_aviso": FALHAS_PARA_AVISO,
    "congelado_minimo_min": CONGELADO_MINIMO_MIN,
    "suspeita_congelado_min": SUSPEITA_CONGELADO_MIN,
    "limite_rodada_segundos": LIMITE_RODADA_SEGUNDOS,
    "timeout_tcp": TIMEOUT_TCP,
    "timeout_rtsp_ms": TIMEOUT_RTSP_MS,
    "degradada_limite_min": DEGRADADA_LIMITE_MIN,
    "retencao_observacao_dias": RETENCAO_OBSERVACAO_DIAS,
    # Saúde do worker (Etapa G): quando a batida de coração vence, e os tetos de
    # recurso por rodada. Zero em memória/CPU significa "sem teto" (não se mede).
    "batida_valida_segundos": BATIDA_VALIDA_SEGUNDOS,
    "memoria_max_mb": MEMORIA_MAX_MB,
    "cpu_max_pct": CPU_MAX_PCT,
    # Política de degradação: por padrão a imagem escura/clara **não** vira
    # demanda — só marca o estado. Ligar isto é decisão da gestão.
    "degradada_gera_aviso": False,
}


def _valor(chave):
    """O valor da chave: do ``settings`` se houver, senão o padrão de fábrica."""
    return getattr(settings, "EITHRA_VISION", {}).get(chave, PADROES[chave])


def intervalo_base_min() -> int:
    return int(_valor("intervalo_base_min"))


def intervalo_max_min() -> int:
    return int(_valor("intervalo_max_min"))


def falhas_para_aviso() -> int:
    return int(_valor("falhas_para_aviso"))


def congelado_minimo_min() -> int:
    return int(_valor("congelado_minimo_min"))


def suspeita_congelado_min() -> int:
    return int(_valor("suspeita_congelado_min"))


def limite_rodada_segundos() -> int:
    return int(_valor("limite_rodada_segundos"))


def timeout_tcp() -> float:
    return float(_valor("timeout_tcp"))


def timeout_rtsp_ms() -> int:
    return int(_valor("timeout_rtsp_ms"))


def degradada_limite_min() -> int:
    return int(_valor("degradada_limite_min"))


def degradada_gera_aviso() -> bool:
    return bool(_valor("degradada_gera_aviso"))


def retencao_observacao_dias() -> int:
    return int(_valor("retencao_observacao_dias"))


def batida_valida_segundos() -> int:
    return int(_valor("batida_valida_segundos"))


def memoria_max_mb() -> int:
    return int(_valor("memoria_max_mb"))


def cpu_max_pct() -> int:
    return int(_valor("cpu_max_pct"))


def timeout_da_camera(camera) -> int:
    """O timeout de leitura desta câmera, em milissegundos.

    A câmera pode ter um timeout próprio (campo ``timeout_s``); zero significa
    "usa o padrão". Um canal mais lento — ou um trecho de rede pior — ganha mais
    tempo sem afrouxar o resto.
    """
    proprio = getattr(camera, "timeout_s", 0) or 0
    if proprio:
        return proprio * 1000
    return timeout_rtsp_ms()


__all__ = [
    "PADROES",
    "batida_valida_segundos",
    "congelado_minimo_min",
    "cpu_max_pct",
    "degradada_gera_aviso",
    "degradada_limite_min",
    "falhas_para_aviso",
    "intervalo_base_min",
    "intervalo_max_min",
    "limite_rodada_segundos",
    "memoria_max_mb",
    "retencao_observacao_dias",
    "suspeita_congelado_min",
    "timeout_da_camera",
    "timeout_rtsp_ms",
    "timeout_tcp",
]
