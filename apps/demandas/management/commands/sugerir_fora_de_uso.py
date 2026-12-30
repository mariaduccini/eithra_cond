"""Relata as pendências abertas que a regra de "fora de uso" marcaria.

A marca nasce da leitura do relato quando o texto diz que algo não pode ser
usado E há equipamento ou lugar para apontar. A demanda de compra fica de fora:
comprar não põe nada fora de uso. O comando não grava sozinho — por padrão só
relata, para a síndica conferir e decidir. Quem grava é ``--gravar``.
"""
from django.core.management.base import BaseCommand

from apps.core.automacoes import registrar_execucao
from apps.demandas.models import Demanda, parece_fora_de_uso
from apps.demandas.services import definir_fora_de_uso as definir_fora_de_uso_da_demanda
from apps.manutencoes.models import SITUACOES_ENCERRADAS, Manutencao
from apps.manutencoes.services import (
    definir_fora_de_uso as definir_fora_de_uso_da_manutencao,
)


class Command(BaseCommand):
    help = (
        "Lista as demandas e manutenções abertas que a leitura do relato "
        "marcaria como fora de uso. Só grava com --gravar."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Só relata o que seria marcado. É o padrão; existe para ser dito às claras.",
        )
        parser.add_argument(
            "--gravar",
            action="store_true",
            help="Aplica a marca nas pendências listadas. Sem esta opção, só relata.",
        )

    def handle(self, *args, **opcoes):
        with registrar_execucao("sugerir_fora_de_uso") as situacao:
            gravar = opcoes["gravar"]
            linhas = []

            demandas = (
                Demanda.objects.filter(ativo=True, fora_de_uso=False, e_compra=False)
                .abertas()
                .select_related("equipamento", "local", "condominio")
            )
            for demanda in demandas:
                alvo = demanda.equipamento or demanda.local
                if alvo is None:
                    continue
                if not parece_fora_de_uso(f"{demanda.titulo} {demanda.descricao}"):
                    continue
                linhas.append(
                    f"Demanda    · {demanda.condominio} · {alvo.nome} · {demanda.titulo}"
                )
                if gravar:
                    definir_fora_de_uso_da_demanda(
                        demanda=demanda, usuario=None, fora=True
                    )

            manutencoes = (
                Manutencao.objects.filter(ativo=True, fora_de_uso=False)
                .exclude(status__in=SITUACOES_ENCERRADAS)
                .select_related("equipamento", "local", "condominio")
            )
            for manutencao in manutencoes:
                alvo = manutencao.equipamento or manutencao.local
                if alvo is None:
                    continue
                if not parece_fora_de_uso(
                    f"{manutencao.titulo} {manutencao.descricao_problema}"
                ):
                    continue
                linhas.append(
                    f"Manutenção · {manutencao.condominio} · {alvo.nome} · "
                    f"{manutencao.titulo}"
                )
                if gravar:
                    definir_fora_de_uso_da_manutencao(
                        manutencao=manutencao, usuario=None, fora=True
                    )

            situacao.itens = len(linhas)
            for linha in linhas:
                self.stdout.write(linha)

            if not linhas:
                self.stdout.write(
                    "Nenhuma pendência aberta para marcar como fora de uso."
                )
                return

            if gravar:
                self.stdout.write(
                    self.style.SUCCESS(f"{len(linhas)} pendência(s) marcada(s).")
                )
            else:
                self.stdout.write(
                    self.style.WARNING(
                        f"{len(linhas)} pendência(s) a marcar. "
                        "Use --gravar para aplicar."
                    )
                )
