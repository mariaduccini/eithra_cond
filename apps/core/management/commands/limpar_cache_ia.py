"""Apaga as leituras em cache mais velhas que a retenção.

O cache da leitura semântica guarda a resposta paga por 30 dias. Passado esse
prazo, a linha não serve mais — e manter leitura antiga para sempre seria
guardar conteúdo sem motivo. Este comando aplica a retenção e apaga o que
passou do prazo; o contador de uso não é tocado, porque ele não guarda conteúdo.

Uso:
    python manage.py limpar_cache_ia
"""
from django.core.management.base import BaseCommand

from apps.core import economia


class Command(BaseCommand):
    help = "Apaga as leituras de IA em cache mais velhas que a retenção."

    def handle(self, *args, **opcoes):
        total = economia.limpar_cache_antigo()
        self.stdout.write(
            self.style.SUCCESS(f"{total} leitura(s) em cache antiga(s) apagada(s).")
        )
