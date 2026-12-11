"""Ajusta a próxima data dos planos preventivos que ficaram no passado.

Um plano ativo cuja próxima data já passou, e cuja ocorrência daquela
competência nunca foi gerada, fica anunciando uma vez que não volta a
acontecer: a data continua vencida porque nada a moveu. Este comando empurra a
próxima data para a primeira ocorrência que ainda está por vir — sem gerar
ocorrência nenhuma, porque gerar é trabalho do serviço de preventivas, não de
um ajuste de calendário.

A conta de recorrência não mora aqui: ela vem de ``periodicidade.proxima_data``,
a mesma que o gerador de preventivas usa, para que a data sugerida seja a que o
sistema gravaria sozinho.

Ele é simulação por padrão: mostra o que mudaria e não grava. Com ``--gravar``
aplica o ajuste. Onde já existe uma ocorrência aberta para a competência
vencida, o plano não é tocado — ali não há data errada, há uma vez pendente.
"""
from datetime import date

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.manutencoes.models import (
    SITUACOES_ENCERRADAS,
    Manutencao,
    PlanoPreventivo,
)
from apps.manutencoes.periodicidade import proxima_data


class Command(BaseCommand):
    help = "Ajusta a próxima data dos planos ativos cuja vez já passou."

    def add_arguments(self, parser):
        parser.add_argument(
            "--gravar",
            action="store_true",
            help="Aplica o ajuste. Sem esta opção, apenas simula.",
        )

    def handle(self, *args, **opcoes):
        gravar = opcoes["gravar"]
        hoje = timezone.localdate()

        planos = (
            PlanoPreventivo.objects.filter(
                ativo=True, proxima_data_prevista__lt=hoje
            )
            .select_related("condominio")
            .order_by("condominio__nome", "titulo")
        )

        ajustados = 0
        for plano in planos:
            if self._tem_ocorrencia_aberta(plano):
                continue

            sugerida = self._proxima_no_futuro(plano, hoje)
            self.stdout.write(
                f"{plano.titulo} · {plano.proxima_data_prevista:%d/%m/%Y} · "
                f"{sugerida:%d/%m/%Y}"
            )
            ajustados += 1

            if gravar:
                plano.proxima_data_prevista = sugerida
                plano.save(update_fields=["proxima_data_prevista", "atualizado_em"])

        if gravar:
            self.stdout.write(f"Planos ajustados: {ajustados}")
        else:
            self.stdout.write(
                f"Simulação: {ajustados} plano(s) seriam ajustados. "
                "Rode com --gravar para aplicar."
            )

    @staticmethod
    def _tem_ocorrencia_aberta(plano: PlanoPreventivo) -> bool:
        """Se a vez vencida já virou uma ocorrência que ainda está em aberto."""
        return (
            Manutencao.objects.filter(
                plano_preventivo=plano,
                competencia_preventiva=plano.proxima_data_prevista,
            )
            .exclude(status__in=SITUACOES_ENCERRADAS)
            .exists()
        )

    @staticmethod
    def _proxima_no_futuro(plano: PlanoPreventivo, hoje: date) -> date:
        """Avança o intervalo até a primeira competência que ainda está por vir."""
        sugerida = proxima_data(
            unidade=plano.frequencia_unidade,
            intervalo=plano.frequencia_intervalo,
            a_partir_de=plano.proxima_data_prevista,
        )
        while sugerida < hoje:
            sugerida = proxima_data(
                unidade=plano.frequencia_unidade,
                intervalo=plano.frequencia_intervalo,
                a_partir_de=sugerida,
            )
        return sugerida
