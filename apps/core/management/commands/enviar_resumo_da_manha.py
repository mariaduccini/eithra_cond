"""Envia o resumo da manhã para a síndica e a supervisão de cada condomínio.

É a casca fina do que o Agendador de Tarefas do Windows dispara às 7h. Nenhuma
regra mora aqui: quem monta o resumo é ``apps.core.resumo_da_manha``.

Com ``--simular`` o resumo é impresso na tela e não sai e-mail nenhum — serve
para conferir o texto sem incomodar ninguém. Com ``--condominio`` o envio fica
restrito a um condomínio (pelo id ou pelo nome); sem ele, roda em todos os
condomínios ativos.
"""
from django.core.management.base import BaseCommand

from apps.core.automacoes import registrar_execucao
from apps.core.resumo_da_manha import (
    condominios_por_referencia,
    destinatarios_do_resumo,
    enviar_resumo_da_manha,
    montar_resumo,
    texto_do_resumo,
)


class Command(BaseCommand):
    help = "Envia o resumo da manhã por e-mail para a síndica e a supervisão."

    def add_arguments(self, parser):
        parser.add_argument(
            "--condominio",
            default="",
            help="Id ou nome de um condomínio. Sem isto, todos os ativos.",
        )
        parser.add_argument(
            "--simular",
            action="store_true",
            help="Imprime o resumo e não envia e-mail nenhum.",
        )

    def handle(self, *args, **opcoes):
        with registrar_execucao("enviar_resumo_da_manha") as situacao:
            simular = opcoes["simular"]
            condominios = condominios_por_referencia(opcoes.get("condominio"))
            if not condominios.exists():
                self.stderr.write("Nenhum condomínio encontrado para o resumo.")
                return

            enviados_no_total = 0
            for condominio in condominios:
                if simular:
                    resumo = montar_resumo(condominio)
                    self.stdout.write(f"[{condominio.nome}] {resumo.assunto}")
                    self.stdout.write(texto_do_resumo(resumo))
                    continue

                destinatarios = destinatarios_do_resumo(condominio)
                if not destinatarios:
                    self.stdout.write(
                        f"{condominio.nome}: sem destinatários; nada enviado."
                    )
                    continue

                enviados = enviar_resumo_da_manha(condominio)
                enviados_no_total += enviados
                self.stdout.write(
                    f"{condominio.nome}: resumo enviado a {enviados} destinatário(s)."
                )
            situacao.itens = enviados_no_total
