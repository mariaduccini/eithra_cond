"""Relê os comprovantes anexos ao balancete de um mês.

O balancete do modelo atual traz, depois do demonstrativo, os comprovantes de
cada despesa. Este comando percorre os meses pedidos, casa cada comprovante com
a sua linha e diz o que faria: quantos comprovantes existem, quantos acharam a
linha, quantos ficaram para conferência e quantas duplicidades apareceram.

Por padrão ele **só mostra**. Com ``--gravar``, cada comprovante vira um
documento do condomínio, a linha de material ganha a compra confirmada com a
nota anexada e o vínculo apontando para ela, e a linha de serviço recebe só o
anexo. Nada é apagado: duplicidade se mostra, não se corrige sozinha.
"""
from __future__ import annotations

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from apps.balancos.comprovantes import reler_comprovantes
from apps.balancos.constants import LayoutBalanco, StatusBalanco
from apps.balancos.models import BalancoMensal


class Command(BaseCommand):
    help = (
        "Relê os comprovantes anexos ao balancete. Sem --gravar, apenas mostra "
        "o que a releitura faria."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--mes",
            default=None,
            help="Mês a reler, no formato AAAA-MM (ex.: 2026-09). Sem ele, todos.",
        )
        parser.add_argument(
            "--gravar",
            action="store_true",
            help="Grava os comprovantes e as compras; sem esta opção, apenas mostra.",
        )
        parser.add_argument(
            "--condominio",
            type=int,
            default=None,
            help="Restringe a releitura a um condomínio (pelo id).",
        )

    def handle(self, *args, **opcoes):
        balancos = BalancoMensal.objects.select_related("condominio").filter(
            status=StatusBalanco.VALIDADO,
            layout_detectado=LayoutBalanco.ATUAL_CANONICO,
        )
        if opcoes["mes"] is not None:
            inicio = _mes(opcoes["mes"])
            fim = date(inicio.year + (inicio.month == 12), inicio.month % 12 + 1, 1)
            balancos = balancos.filter(competencia__gte=inicio, competencia__lt=fim)
        if opcoes["condominio"] is not None:
            balancos = balancos.filter(condominio_id=opcoes["condominio"])
        balancos = balancos.order_by("condominio__nome", "competencia")

        gravar = opcoes["gravar"]
        if not gravar:
            self.stdout.write("Somente leitura. Use --gravar para guardar a releitura.")

        total = 0
        for balanco in balancos:
            total += 1
            self._reler(balanco, gravar=gravar)

        if not total:
            self.stdout.write("Nenhum balanço do modelo atual no intervalo pedido.")

    def _reler(self, balanco, *, gravar: bool) -> None:
        cabecalho = (
            f"{balanco.competencia:%Y-%m} — {balanco.condominio.nome} "
            f"(versão {balanco.versao or 1})"
        )
        usuario = balanco.validado_por or balanco.criado_por
        if gravar and usuario is None:
            self.stderr.write(
                f"{cabecalho}: sem responsável registrado; nada foi gravado."
            )
            return

        resumo = reler_comprovantes(balanco, usuario=usuario, gravar=gravar)
        for linha in _linhas_do_resumo(cabecalho, resumo):
            self.stdout.write(linha)


def _mes(texto: str) -> date:
    """Converte 'AAAA-MM' no primeiro dia daquele mês."""
    try:
        ano, mes = texto.strip().split("-")
        return date(int(ano), int(mes), 1)
    except (ValueError, AttributeError) as erro:
        raise CommandError(
            f"Mês inválido: {texto!r}. Use o formato AAAA-MM (ex.: 2026-09)."
        ) from erro


def _linhas_do_resumo(cabecalho: str, resumo) -> list[str]:
    """O resumo de um mês, em poucas linhas legíveis."""
    return [
        cabecalho,
        f"  comprovantes: {resumo.comprovantes} "
        f"({resumo.casados} casados, {resumo.ambiguos} ambíguos, "
        f"{resumo.sem_linha} sem linha)",
        f"  linhas do mês: {resumo.total_de_linhas}, "
        f"com comprovante {resumo.linhas_com_comprovante}",
        f"  compras confirmadas: {resumo.compras}; anexos guardados: {resumo.anexados}",
        f"  duplicidades: {resumo.duplicidades}",
    ]
