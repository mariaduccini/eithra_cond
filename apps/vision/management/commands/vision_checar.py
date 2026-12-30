"""Checa se gravadores e câmeras estão entregando imagem.

É o comando que o Agendador do Windows roda a cada dez minutos. Para cada
gravador ativo: confere a porta, depois cada câmera ativa, uma de cada vez.
Sem imagem ou imagem congelada por três rodadas seguidas vira uma demanda para a
gestão; quando a imagem volta, o histórico registra, e a demanda continua aberta
— concluir é decisão de quem acompanha.

Uma trava de arquivo impede duas rodadas ao mesmo tempo: a rodada anterior pode
ainda estar falando com um gravador lento.

Uso:
    python manage.py vision_checar
"""
from django.core.management.base import BaseCommand, CommandError

from apps.core.automacoes import registrar_execucao
from apps.vision import services
from apps.vision.trava import Trava, TravaOcupada


class Command(BaseCommand):
    help = "Checa a disponibilidade das câmeras e avisa a gestão quando falham."

    def handle(self, *args, **opcoes):
        # A trava fica por fora: rodada que nem chegou a começar, por causa de
        # outra em andamento, não é falha nem execução — e por isso não é
        # registrada.
        try:
            with Trava():
                with registrar_execucao("vision_checar") as situacao:
                    gravadores = services.checar_todos()
                    situacao.itens = len(gravadores)
        except TravaOcupada as erro:
            raise CommandError(str(erro))

        self.stdout.write(
            self.style.SUCCESS(f"{len(gravadores)} gravador(es) checado(s).")
        )
