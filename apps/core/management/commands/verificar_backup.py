"""Confere que o backup mais recente abre e devolve os dados.

O backup só passa a valer depois de aberto uma vez. Este comando pega o pacote
mais recente, restaura-o num banco descartável, conta as tabelas principais e
grava o resultado. O banco do sistema nunca é tocado, o banco de verificação
nunca sobrevive à rodada, e o resultado é o que o Inspetor lê para avisar
quando o backup anda sem conferência.

Ele não decide nada sobre o conteúdo: só responde "o pacote abre, restaura e
traz registros?".
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core import backup_verificacao
from apps.core.automacoes import registrar_execucao


class Command(BaseCommand):
    help = (
        "Restaura o backup mais recente num banco descartável, conta as tabelas "
        "principais e registra o resultado."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--zip",
            default="",
            help="Um pacote .zip específico. Sem ele, vale o mais recente da pasta.",
        )
        parser.add_argument(
            "--pasta",
            default="",
            help="A pasta dos backups. Sem ela, vale EITHRA_BACKUP_DESTINO.",
        )

    def handle(self, *args, **opcoes):
        with registrar_execucao("verificar_backup") as situacao:
            if opcoes["zip"]:
                pacote = Path(opcoes["zip"])
            else:
                pasta = Path(opcoes["pasta"]) if opcoes["pasta"] else None
                pacote = backup_verificacao.ultimo_backup(pasta)

            if pacote is None:
                backup_verificacao.registrar(
                    ok=False, detalhe="Nenhum pacote de backup foi encontrado."
                )
                self.stderr.write(
                    "Nenhum pacote de backup encontrado; nada foi verificado."
                )
                return

            try:
                resultado = backup_verificacao.verificar(pacote)
            except Exception as erro:  # a fronteira do comando: vira aviso, não traceback
                backup_verificacao.registrar(ok=False, detalhe=str(erro))
                raise CommandError(f"A verificação do backup falhou: {erro}")

            backup_verificacao.registrar(
                ok=resultado.get("ok", False),
                contagens=resultado.get("contagens"),
                detalhe=resultado.get("detalhe", ""),
            )
            situacao.itens = len(resultado.get("contagens") or {})
            self._relatar(pacote, resultado)

    def _relatar(self, pacote, resultado) -> None:
        escrever = self.stdout.write
        escrever("Verificação de backup")
        escrever(f"Pacote: {pacote}")
        if not resultado.get("ok"):
            escrever(f"Resultado: falhou — {resultado.get('detalhe', '')}")
            return
        escrever("Resultado: o pacote abre, restaura e traz registros.")
        for tabela, quantidade in (resultado.get("contagens") or {}).items():
            escrever(f"  - {tabela}: {quantidade}")
