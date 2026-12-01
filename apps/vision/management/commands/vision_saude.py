"""Diz se o worker do Vision está vivo, lendo só a batida de coração.

Serve a um monitor externo ou a quem está na tela: responde "o worker está de
pé?" sem abrir câmera nem tocar no banco. Sai com código 0 quando está vivo e
diferente de zero quando não — assim um agendador consegue reagir sem interpretar
texto.

Uso:
    python manage.py vision_saude
"""
import json

from django.core.management.base import BaseCommand

from apps.vision import worker


class Command(BaseCommand):
    help = "Confere a batida de coração do worker; código de saída != 0 se parado."

    def handle(self, *args, **opcoes):
        estado = worker.saude()
        resumo = {
            "estado": estado["estado"],
            "vivo": estado["vivo"],
            "idade_segundos": estado["idade_segundos"],
        }
        self.stdout.write(json.dumps(resumo, ensure_ascii=False))
        if not estado["vivo"]:
            raise SystemExit(1)
