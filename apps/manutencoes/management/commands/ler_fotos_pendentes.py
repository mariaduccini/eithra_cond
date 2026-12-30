"""Lê, com a IA local, as fotos que ficaram sem leitura.

A leitura da foto roda na própria requisição do anexo. Quando a IA não responde
— desligada, fora do ar, acima do prazo —, a evidência continua salva e a
leitura fica pendente. Este comando é o que o Agendador chama para varrer essas
pendências: só ele relê o que ficou para trás, e nunca refaz o que já foi lido.

Sem IA local configurada (``EITHRA_INSPETOR_MODEL`` vazio, ou endereço que não é
local), o comando não faz nada — a foto não sai da máquina.
"""
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand

from apps.core import leitura_foto
from apps.core.automacoes import registrar_execucao
from apps.core.storage import ErroDeStorage
from apps.demandas import evidencias as evidencias_de_demanda
from apps.demandas.models import EvidenciaDemanda
from apps.manutencoes import evidencias as evidencias_de_manutencao
from apps.manutencoes.models import EvidenciaManutencao


class Command(BaseCommand):
    help = "Lê com a IA local as fotos de evidência que ainda não foram lidas."

    def add_arguments(self, parser):
        parser.add_argument(
            "--limite",
            type=int,
            default=50,
            help="Quantas fotos ler nesta rodada (padrão: 50).",
        )

    def handle(self, *args, **options):
        from apps.governanca.importacao import ia_ligada

        with registrar_execucao("ler_fotos_pendentes") as situacao:
            base_url = getattr(settings, "EITHRA_INSPETOR_BASE_URL", "")
            modelo = str(
                getattr(settings, "EITHRA_INSPETOR_MODEL", "") or ""
            ).strip()
            if not ia_ligada(base_url, modelo):
                self.stdout.write("IA local não configurada: nada a ler.")
                return

            limite = max(1, int(options["limite"]))
            lidas = self._ler_manutencoes(limite) + self._ler_demandas(limite)
            situacao.itens = lidas
            self.stdout.write(f"Fotos lidas: {lidas}.")

    def _ler_manutencoes(self, limite: int) -> int:
        pendentes = list(
            EvidenciaManutencao.objects.filter(
                leitura_ia__isnull=True, mime_type__startswith="image/"
            )
            .select_related("manutencao")
            .order_by("enviada_em")[:limite]
        )
        if not pendentes:
            return 0
        try:
            provider = evidencias_de_manutencao.provedor_das_evidencias()
        except (ErroDeStorage, ImproperlyConfigured):
            return 0

        lidas = 0
        for evidencia in pendentes:
            referencia, referencia_mime = evidencias_de_manutencao.referencia_do_equipamento(
                evidencia.manutencao
            )
            if leitura_foto.ler_e_guardar(
                evidencia,
                provider=provider,
                referencia=referencia,
                referencia_mime=referencia_mime,
            ):
                lidas += 1
        return lidas

    def _ler_demandas(self, limite: int) -> int:
        pendentes = list(
            EvidenciaDemanda.objects.filter(
                leitura_ia__isnull=True, mime_type__startswith="image/"
            ).order_by("criado_em")[:limite]
        )
        if not pendentes:
            return 0
        try:
            provider = evidencias_de_demanda.provedor_das_evidencias()
        except (ErroDeStorage, ImproperlyConfigured):
            return 0

        lidas = 0
        for evidencia in pendentes:
            if leitura_foto.ler_e_guardar(evidencia, provider=provider):
                lidas += 1
        return lidas
