"""Descobre quais canais do gravador têm câmera.

Confere a porta TCP antes de tudo; depois, canal por canal — um de cada vez,
nunca dois ao mesmo tempo —, abre o RTSP, lê um quadro e fecha. O canal que
entrega imagem vira um Equipamento "Câmera" com nome "DVR01 · canal N", sem
local (a síndica liga na tela depois). Rodar de novo não duplica.

Nenhuma imagem é guardada. Sem miniatura, sem arquivo.

Uso:
    python manage.py vision_descobrir --gravador DVR01 [--ate 16]
"""
from django.core.management.base import BaseCommand, CommandError

from apps.vision import services
from apps.vision.models import ConfiguracaoGravador


class Command(BaseCommand):
    help = "Procura câmeras nos canais do gravador e cadastra as que respondem."

    def add_arguments(self, parser):
        parser.add_argument("--gravador", required=True, help="Nome do Equipamento do gravador.")
        parser.add_argument("--ate", type=int, default=None, help="Limite de canais a testar.")

    def handle(self, *args, **opcoes):
        gravador = (
            ConfiguracaoGravador.objects.select_related(
                "equipamento", "equipamento__condominio"
            )
            .filter(equipamento__nome__iexact=opcoes["gravador"])
            .first()
        )
        if gravador is None:
            raise CommandError(
                f"Nenhum gravador configurado com o nome {opcoes['gravador']!r}. "
                "Rode vision_preparar antes."
            )

        try:
            linhas = services.descobrir_canais(gravador, ate=opcoes["ate"])
        except services.ErroDeVision as erro:
            raise CommandError(str(erro))

        com_imagem = 0
        for linha in linhas:
            marca = "sim" if linha["tem_imagem"] else "não"
            resolucao = linha["resolucao"] or "-"
            self.stdout.write(
                f"canal {linha['canal']:>2} · imagem {marca:<3} · {resolucao}"
            )
            if linha["tem_imagem"]:
                com_imagem += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"{com_imagem} canal(is) com imagem em {gravador.nome}."
            )
        )
