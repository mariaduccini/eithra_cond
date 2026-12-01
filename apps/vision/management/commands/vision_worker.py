"""Roda a checagem das câmeras em laço, fora do Django web.

É o passo adiante do `vision_checar`: em vez de uma rodada por disparo do
Agendador, o processo fica de pé, checando no intervalo configurado, com batida
de coração, desligamento limpo e sem segurar requisição web nenhuma. **Nenhum
serviço permanente é instalado por este comando** — quem instalar decide rodá-lo
pelo Agendador (ver `docs/vision/worker.md`).

Uso:
    python manage.py vision_worker
    python manage.py vision_worker --uma-vez
    python manage.py vision_worker --intervalo 600 --rodadas 5
"""
import signal

from django.core.management.base import BaseCommand

from apps.vision import configuracao, worker


class Command(BaseCommand):
    help = "Checa a disponibilidade das câmeras em laço, com batida de coração."

    def add_arguments(self, parser):
        parser.add_argument(
            "--intervalo",
            type=int,
            default=None,
            help="Segundos entre rodadas (padrão: intervalo base = 600).",
        )
        parser.add_argument(
            "--rodadas",
            type=int,
            default=0,
            help="Quantas rodadas dar e parar (0 = sem limite).",
        )
        parser.add_argument(
            "--max-minutos",
            type=int,
            default=0,
            help="Tempo máximo de vida em minutos (0 = sem limite).",
        )
        parser.add_argument(
            "--uma-vez",
            action="store_true",
            help="Dá uma única rodada e sai (equivale a vision_checar, mas com batida).",
        )

    def _intervalo(self, opcoes) -> int:
        if opcoes["intervalo"]:
            return opcoes["intervalo"]
        return configuracao.intervalo_base_min() * 60

    def handle(self, *args, **opcoes):
        rodadas = 1 if opcoes["uma_vez"] else opcoes["rodadas"]
        executor = worker.Worker(
            intervalo_segundos=self._intervalo(opcoes),
            rodadas=rodadas,
            max_segundos=opcoes["max_minutos"] * 60,
        )

        def _pedir_parada(*_):
            self.stdout.write(self.style.WARNING("Parada pedida; terminando a rodada..."))
            executor.parar()

        # Ctrl+C (SIGINT) e SIGTERM viram pedido de parada limpa. No Windows o
        # SIGTERM pode não existir; se não existir, o Ctrl+C basta.
        for nome in ("SIGINT", "SIGTERM"):
            sinal = getattr(signal, nome, None)
            if sinal is not None:
                try:
                    signal.signal(sinal, _pedir_parada)
                except (ValueError, OSError):  # pragma: no cover - ambiente
                    pass

        resumo = executor.executar()
        if resumo["motivo"] == "trava_ocupada":
            self.stderr.write(
                self.style.ERROR("Já existe uma checagem do Eithra Vision em andamento.")
            )
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Worker encerrado ({resumo['motivo']}): "
                f"{resumo['rodadas']} rodada(s), {resumo['puladas']} pulada(s)."
            )
        )
