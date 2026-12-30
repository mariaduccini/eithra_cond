"""Gera o que o dia pede, de uma vez: as prevenções vencidas e as rotinas do dia.

A tarefa da madrugada tem um propósito só — deixar prontas as ocorrências que
esperam alguém amanhã — e não decide nada por conta própria. Ela usa os mesmos
services que a tela usa: ``gerar_preventivas_pendentes`` (as manutenções
preventivas que já venceram) e ``gerar_proxima_execucao`` (a próxima ocorrência
de cada rotina ativa). Nenhuma regra de recorrência ou de idempotência mora
aqui: quem garante que rodar duas vezes não duplica é o serviço.

As duas gerações são independentes. Sem ator automático configurado, as
preventivas não são geradas — a autoria nunca é atribuída a qualquer pessoa por
adivinhação —, mas as rotinas do dia seguem, e vice-versa: uma falha não cala a
outra.
"""
from django.core.management.base import BaseCommand

from apps.core.automacao import ErroDeAutomacao
from apps.core.automacoes import registrar_execucao
from apps.manutencoes.services import gerar_preventivas_pendentes
from apps.rotinas.models import RotinaRecorrente
from apps.rotinas.services import gerar_proxima_execucao


class Command(BaseCommand):
    help = (
        "Gera o que o dia pede: as prevenções vencidas e a próxima ocorrência "
        "de cada rotina ativa."
    )

    def handle(self, *args, **opcoes):
        with registrar_execucao("gerar_programadas") as situacao:
            ocorrencias = self._gerar_preventivas()
            rotinas = self._gerar_rotinas()
            situacao.itens = ocorrencias + rotinas

    def _gerar_preventivas(self) -> int:
        try:
            resumo = gerar_preventivas_pendentes()
        except ErroDeAutomacao as erro:
            # Não há quem assine: as preventivas ficam para a próxima rodada, e
            # a falha não impede as rotinas.
            self.stderr.write(f"Preventivas: não geradas — {erro}")
            return 0
        self.stdout.write(
            "Preventivas: "
            f"{resumo.ocorrencias_geradas} ocorrência(s) em "
            f"{resumo.planos_processados} plano(s)."
        )
        return resumo.ocorrencias_geradas

    def _gerar_rotinas(self) -> int:
        verificadas = 0
        for rotina in RotinaRecorrente.objects.filter(ativo=True):
            gerar_proxima_execucao(rotina)
            verificadas += 1
        self.stdout.write(
            f"Rotinas: {verificadas} rotina(s) ativa(s) conferida(s)."
        )
        return verificadas
