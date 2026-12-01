"""Apaga as observações antigas que nunca viraram nada.

Minimização de dados: o Vision guarda o que a análise viu, e uma observação que
ficou aberta só como "vi algo sem consequência" não serve à operação depois de
um tempo. Este comando aplica a retenção (``retencao_observacao_dias``) e apaga
essas linhas — nunca alertas, sugestões ou eventos já decididos.

Uso:
    python manage.py vision_limpar
"""
from django.core.management.base import BaseCommand

from apps.vision import eventos


class Command(BaseCommand):
    help = "Apaga observações antigas que nunca viraram alerta nem sugestão."

    def handle(self, *args, **opcoes):
        total = eventos.limpar_observacoes_antigas()
        self.stdout.write(
            self.style.SUCCESS(f"{total} observação(ões) antiga(s) apagada(s).")
        )
