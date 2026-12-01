"""Diagnostica o ambiente da análise local: a máquina em que ela vai rodar.

Responde à primeira pergunta da Etapa F — "que máquina é esta?" — antes de
escolher qualquer modelo. Lê o sistema, o processador, a memória (quando dá para
medir sem dependência nova), a versão do OpenCV e quais runtimes de inferência
estão instalados. Nada aqui acessa câmera, credencial ou imagem.

Uso:
    python manage.py vision_diagnostico
"""
import importlib
import os
import platform
import sys

from django.core.management.base import BaseCommand


def _memoria_gb():
    """Memória total em GB, se puder medir sem instalar nada. Senão, ``None``.

    Ordem: ``psutil`` quando existe; no Windows, a API do próprio sistema por
    ``ctypes``; fora disso, não se mede — melhor dizer "não medida" do que
    arriscar um número errado.
    """
    try:
        import psutil

        return round(psutil.virtual_memory().total / 1024 ** 3, 1)
    except Exception:
        pass

    if platform.system() == "Windows":
        try:
            import ctypes

            class _Memoria(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            memoria = _Memoria()
            memoria.dwLength = ctypes.sizeof(_Memoria)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memoria))
            return round(memoria.ullTotalPhys / 1024 ** 3, 1)
        except Exception:
            return None

    return None


def _versao(pacote):
    """A versão do pacote, ou ``None`` quando ele não está instalado."""
    try:
        return getattr(importlib.import_module(pacote), "__version__", "?")
    except Exception:
        return None


class Command(BaseCommand):
    help = "Diagnostica o ambiente (hardware, OpenCV, runtimes) para a análise local."

    def handle(self, *args, **opcoes):
        from apps.vision import deteccao

        memoria = _memoria_gb()
        linhas = [
            ("Sistema", platform.platform()),
            ("Máquina", platform.machine()),
            ("Processador", platform.processor() or "não informado"),
            ("Núcleos lógicos", str(os.cpu_count())),
            ("Memória (GB)", str(memoria) if memoria else "não medida"),
            ("Python", sys.version.split()[0]),
            ("OpenCV", _versao("cv2") or "ausente"),
            ("NumPy", _versao("numpy") or "ausente"),
            ("onnxruntime", _versao("onnxruntime") or "ausente"),
            ("openvino", _versao("openvino") or "ausente"),
        ]
        for rotulo, valor in linhas:
            self.stdout.write(f"{rotulo}: {valor}")

        self.stdout.write(
            "Análise local: "
            + ("disponível" if deteccao.detector_disponivel() else "indisponível")
        )
        self.stdout.write(
            f"Detectores registrados: {', '.join(deteccao.DETECTORES)}"
        )
