"""Apaga os rascunhos de evidência parados há mais de um dia.

O rascunho guarda o arquivo escolhido na primeira etapa da atualização antes de
confirmar. Se ninguém confirma em um dia, ele não é mais trabalho em andamento —
é arquivo sem dono. O comando usa a mesma regra da chamada oportunista que abre
a janela de atualização: o registro e o objeto no bucket privado somem juntos,
para nada ficar guardado sem registro que o explique.
"""
from django.core.management.base import BaseCommand

from apps.core.automacoes import registrar_execucao
from apps.demandas import rascunhos


class Command(BaseCommand):
    help = (
        "Apaga os rascunhos de evidência parados há mais de um dia, "
        "arquivo incluído."
    )

    def handle(self, *args, **opcoes):
        with registrar_execucao("limpar_rascunhos_de_demanda") as situacao:
            situacao.itens = rascunhos.limpar_rascunhos_vencidos()
        self.stdout.write(
            self.style.SUCCESS(
                f"{situacao.itens} rascunho(s) de evidência apagado(s)."
            )
        )
