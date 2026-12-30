"""Roda o Inspetor do prédio em todos os condomínios ativos.

É a casca fina do que o Agendador de Tarefas do Windows dispara de madrugada: roda
as regras em cada condomínio ativo e, quando a IA local está ligada, pede o
resumo do Ollama. Nenhuma regra mora aqui — quem confere é ``servicos``.

Com ``--sem-ia`` a rodada é só de regras: grava os achados e não chama o Ollama.
Serve para o horário em que a máquina está desligada ou para conferir sem gastar
tempo com o modelo.
"""
from django.core.management.base import BaseCommand

from apps.condominios.models import Condominio
from apps.core.automacoes import registrar_execucao

from apps.inspecao import ia, servicos
from apps.inspecao.models import OrigemInspecao, SituacaoAchado


class Command(BaseCommand):
    help = "Confere o prédio pelas regras em todos os condomínios ativos."

    def add_arguments(self, parser):
        parser.add_argument(
            "--sem-ia",
            action="store_true",
            help="Roda só as regras, sem pedir o resumo à IA local.",
        )

    def handle(self, *args, **opcoes):
        with registrar_execucao("inspecionar_predio") as situacao:
            sem_ia = opcoes["sem_ia"]
            condominios = Condominio.objects.filter(ativo=True)

            for condominio in condominios:
                inspecao = servicos.inspecionar(
                    condominio, origem=OrigemInspecao.AGENDADA
                )
                if not sem_ia:
                    ia.resumir_com_ia(inspecao)
                abertos = condominio.achados_do_inspetor.filter(
                    situacao=SituacaoAchado.ABERTO
                ).count()
                self.stdout.write(
                    f"{condominio.nome}: inspeção concluída, "
                    f"{abertos} achado(s) aberto(s)."
                )

            situacao.itens = condominios.count()
            self.stdout.write(
                f"Condomínios conferidos: {condominios.count()}"
                + (" (sem IA)" if sem_ia else "")
            )
