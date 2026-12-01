"""Mede o desempenho do detector atual sobre quadros sintéticos.

Sem imagem real do condomínio: os quadros são gerados de números. O que se mede
é o tempo de detecção — latência média e quadros por segundo —, para comparar
alternativas com o mesmo material. É o número que falta antes de trocar o
detector: a escolha só se faz com benchmark na mão, nunca por impressão.

Uso:
    python manage.py vision_benchmark --quadros 5 --lado 320
"""
import time

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Mede a latência e o FPS do detector sobre quadros sintéticos."

    def add_arguments(self, parser):
        parser.add_argument(
            "--quadros", type=int, default=5, help="Quantos quadros sintéticos medir."
        )
        parser.add_argument(
            "--lado", type=int, default=320, help="Lado do quadro quadrado, em pixels."
        )
        parser.add_argument(
            "--detector",
            default=None,
            help="Nome do detector (padrão: o configurado). Ex.: hog.",
        )

    def handle(self, *args, **opcoes):
        from apps.vision import deteccao

        try:
            import numpy as np
        except Exception:
            self.stderr.write("NumPy ausente: não há como gerar os quadros sintéticos.")
            return

        detector = deteccao.detector_por_nome(opcoes["detector"])
        if not detector.disponivel():
            self.stderr.write("O detector não está disponível neste ambiente.")
            return

        lado = opcoes["lado"]
        quadros = opcoes["quadros"]
        if lado < 64:
            self.stderr.write("Lado mínimo: 64 px (abaixo disso o detector não olha).")
            return

        rng = np.random.default_rng(0)
        material = [
            rng.integers(0, 256, (lado, lado, 3), dtype=np.uint8) for _ in range(quadros)
        ]

        inicio = time.perf_counter()
        detectadas = 0
        for quadro in material:
            detectadas += len(detector.detectar(quadro))
        total = time.perf_counter() - inicio

        latencia = (total / quadros) * 1000 if quadros else 0.0
        taxa = (quadros / total) if total else 0.0
        self.stdout.write(
            f"Detector: {type(detector).__name__} · {quadros} quadro(s) de {lado}×{lado}"
        )
        self.stdout.write(f"Tempo total: {total:.3f} s")
        self.stdout.write(f"Latência média: {latencia:.1f} ms/quadro")
        self.stdout.write(f"Taxa: {taxa:.1f} quadros/s")
        self.stdout.write(
            f"Detecções somadas (ruído, sem pessoa real): {detectadas}"
        )
