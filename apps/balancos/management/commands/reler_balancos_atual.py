"""Relê os balanços do modelo atual já confirmados, sem perder as correções.

A leitura do modelo atual melhorou: cada linha passa a herdar o grupo impresso
acima dela, as receitas são lidas por linha e a natureza dos serviços passa a
ser a certa. Um mês já confirmado continua valendo pela leitura antiga até que
alguém releia o mesmo PDF — e é isto que este comando faz.

Ele pega os balanços **em vigor** do modelo atual no intervalo pedido, repete a
leitura sobre o arquivo já guardado e mostra, lado a lado, o antes e o depois:
as receitas (linhas e soma contra o total), as despesas por grupo e quantas
linhas mudaram de grupo e de natureza.

Por padrão ele **só mostra**. Com ``--gravar``, o mês ganha uma **versão nova**:
a anterior fica guardada, marcada como substituída, e a nova passa a valer. O
que a gestão decidiu à mão não se perde — as correções por linha viajam para a
versão nova quando a linha continua existindo (mesma descrição normalizada e
mesmo valor), e os lançamentos acrescentados à mão continuam no mês. Nunca se
altera a versão confirmada no lugar.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError

from apps.balancos import correcoes
from apps.balancos.constants import LayoutBalanco, StatusBalanco
from apps.balancos.contratos import de_dicionario_validado, para_dicionario
from apps.balancos.detector import ErroDeDeteccaoDeLayout, _baixar_pdf_privado
from apps.balancos.extrator_atual import ErroDeExtracao, ler_balanco_atual
from apps.balancos.models import BalancoMensal
from apps.balancos.normalizadores import texto_para_decimal
from apps.balancos.services import publicar_nova_versao
from apps.balancos.storage import obter_provider

# Diferença acima da qual a soma das linhas de receita é considerada fora do
# total declarado — a mesma folga de R$ 1,00 usada na leitura.
LIMITE_DA_DIVERGENCIA = Decimal("1.00")


class Command(BaseCommand):
    help = (
        "Relê os balanços do modelo atual já confirmados, mostrando antes e "
        "depois. Com --gravar, publica uma versão nova sem perder as correções."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--de",
            required=True,
            help="Primeiro mês do intervalo, no formato AAAA-MM (ex.: 2026-05).",
        )
        parser.add_argument(
            "--ate",
            required=True,
            help="Último mês do intervalo, no formato AAAA-MM (ex.: 2026-10).",
        )
        parser.add_argument(
            "--gravar",
            action="store_true",
            help="Publica a versão nova do mês; sem esta opção, apenas mostra.",
        )
        parser.add_argument(
            "--condominio",
            type=int,
            default=None,
            help="Restringe a releitura a um condomínio (pelo id).",
        )

    def handle(self, *args, **opcoes):
        inicio = _mes(opcoes["de"])
        fim = _mes(opcoes["ate"])
        if inicio > fim:
            raise CommandError("O mês inicial não pode ser posterior ao final.")

        balancos = (
            BalancoMensal.objects.select_related("condominio")
            .filter(
                status=StatusBalanco.VALIDADO,
                layout_detectado=LayoutBalanco.ATUAL_CANONICO,
                competencia__gte=inicio,
                competencia__lte=fim,
            )
            .order_by("condominio__nome", "competencia")
        )
        if opcoes["condominio"] is not None:
            balancos = balancos.filter(condominio_id=opcoes["condominio"])

        gravar = opcoes["gravar"]
        if not gravar:
            self.stdout.write("Somente leitura. Use --gravar para publicar a versão nova.")

        total = 0
        for balanco in balancos:
            total += 1
            self._reler(balanco, gravar=gravar)

        if not total:
            self.stdout.write("Nenhum balanço do modelo atual no intervalo pedido.")
        else:
            self.stdout.write(f"\n{total} balanço(s) do modelo atual no intervalo.")

    def _reler(self, balanco, *, gravar: bool) -> None:
        """Relê um mês e escreve o antes e o depois."""
        cabecalho = (
            f"{balanco.competencia:%Y-%m} — {balanco.condominio.nome} "
            f"(versão {balanco.versao or 1})"
        )
        documento = balanco.documentos.first()
        if documento is None:
            self.stderr.write(f"{cabecalho}: sem arquivo de origem; não há o que reler.")
            return

        anterior = _leitura_do(balanco)
        try:
            conteudo, _ = _baixar_pdf_privado(documento, provider=obter_provider())
            lido, inconsistencias = ler_balanco_atual(conteudo)
        except (ErroDeDeteccaoDeLayout, ErroDeExtracao) as erro:
            self.stderr.write(f"{cabecalho}: falhou: {erro}")
            return

        novo = para_dicionario(lido)
        self.stdout.write(cabecalho)
        self._mostrar_receitas(anterior, novo)
        self._mostrar_despesas(anterior, novo)
        self._mostrar_grupos(anterior, novo)
        grupo, natureza = _linhas_mudadas(novo, anterior)
        self.stdout.write(
            f"  linhas que mudaram: grupo {grupo}, natureza {natureza}"
        )

        if not gravar:
            return

        copiadas = _copiar_decisoes(novo, anterior)
        correcoes.recalcular_agregados(
            novo, inconsistencias=[asdict(i) for i in inconsistencias]
        )
        usuario = balanco.validado_por or balanco.criado_por
        if usuario is None:
            self.stderr.write(
                f"{cabecalho}: sem responsável registrado; nada foi gravado."
            )
            return
        nova = publicar_nova_versao(
            balanco=balanco,
            dados_lidos=novo,
            inconsistencias=[asdict(i) for i in inconsistencias],
            usuario=usuario,
            documento=documento,
        )
        self.stdout.write(
            f"  publicada a versão {nova.versao}: "
            f"{copiadas} correção(ões) por linha preservada(s)"
        )

    def _mostrar_receitas(self, anterior: dict, novo: dict) -> None:
        antes_n, antes_s, antes_t = _receitas(anterior)
        depois_n, depois_s, depois_t = _receitas(novo)
        self.stdout.write(
            f"  receitas: antes {antes_n} linha(s) somando {antes_s} × total {antes_t} "
            f"| depois {depois_n} linha(s) somando {depois_s} × total {depois_t}"
        )

    def _mostrar_despesas(self, anterior: dict, novo: dict) -> None:
        antes_n, antes_s, antes_t = _despesas(anterior)
        depois_n, depois_s, depois_t = _despesas(novo)
        self.stdout.write(
            f"  despesas: antes {antes_n} linha(s) somando {antes_s} × total {antes_t} "
            f"| depois {depois_n} linha(s) somando {depois_s} × total {depois_t}"
        )
        # A diferença acima de R$ 1,00 entre a soma lida e o total declarado é a
        # parte do mês que a leitura ainda não explicou. Aparece como atenção,
        # não como falha: o total continua sendo o que o documento afirma.
        if depois_t not in (None, "—"):
            divergencia = (texto_para_decimal(depois_t) or Decimal("0.00")) - depois_s
            if abs(divergencia) > LIMITE_DA_DIVERGENCIA:
                self.stdout.write(
                    f"    atenção: soma lida e total declarado diferem em {divergencia}"
                )

    def _mostrar_grupos(self, anterior: dict, novo: dict) -> None:
        antes = _grupos(anterior)
        depois = _grupos(novo)
        for nome in sorted(set(antes) | set(depois)):
            self.stdout.write(
                f"    {nome or '(sem grupo)'}: "
                f"antes {antes.get(nome, Decimal('0.00'))} → "
                f"depois {depois.get(nome, Decimal('0.00'))}"
            )


def _mes(texto: str) -> date:
    """Converte 'AAAA-MM' no primeiro dia daquele mês."""
    try:
        ano, mes = texto.strip().split("-")
        return date(int(ano), int(mes), 1)
    except (ValueError, AttributeError) as erro:
        raise CommandError(
            f"Mês inválido: {texto!r}. Use o formato AAAA-MM (ex.: 2026-05)."
        ) from erro


def _leitura_do(balanco) -> dict:
    """A leitura em vigor deste balanço, como ela está validada."""
    validado = de_dicionario_validado(balanco.dados_validados)
    return validado.leitura or {}


def _receitas(leitura: dict) -> tuple[int, Decimal, str]:
    """Quantas linhas de receita, quanto somam e o total declarado."""
    receitas = leitura.get("receitas") or []
    soma = sum(
        (texto_para_decimal(r.get("valor")) or Decimal("0.00")) for r in receitas
    )
    total = leitura.get("receitas_total") or "—"
    return len(receitas), soma, total


def _despesas(leitura: dict) -> tuple[int, Decimal, str]:
    """Quantas linhas de despesa, quanto somam e o total declarado.

    É a conta que a gestão confere à mão: o que a leitura identificou lançamento
    a lançamento contra o que o documento declara como total do mês. As duas
    coisas não precisam coincidir sempre — o que sobra é a parte do mês que a
    leitura ainda não explicou.
    """
    despesas = leitura.get("despesas") or []
    soma = sum(
        (texto_para_decimal(d.get("valor")) or Decimal("0.00")) for d in despesas
    )
    total = leitura.get("despesas_total") or "—"
    return len(despesas), soma, total


def _grupos(leitura: dict) -> dict[str, Decimal]:
    """A soma lida de cada agrupamento de despesa, por nome."""
    return {
        (grupo.get("nome") or ""): (texto_para_decimal(grupo.get("soma_extraida")) or Decimal("0.00"))
        for grupo in leitura.get("grupos") or []
    }


def _chave_da_linha(despesa: dict) -> tuple[str, str]:
    """A identidade da linha entre duas leituras: descrição normalizada e valor."""
    return (
        despesa.get("descricao_normalizada") or "",
        despesa.get("valor") or "",
    )


def _linhas_mudadas(novo: dict, anterior: dict) -> tuple[int, int]:
    """Quantas linhas do mesmo mês mudaram de grupo e de natureza entre as leituras."""
    antigas = _por_chave(anterior)
    grupo = natureza = 0
    for despesa in novo.get("despesas") or []:
        antiga = antigas.get(_chave_da_linha(despesa))
        if antiga is None:
            continue
        if (antiga.get("categoria_original") or "") != (
            despesa.get("categoria_original") or ""
        ):
            grupo += 1
        if (antiga.get("natureza") or "") != (despesa.get("natureza") or ""):
            natureza += 1
    return grupo, natureza


def _por_chave(leitura: dict) -> dict[tuple[str, str], dict]:
    """Indexa os lançamentos por descrição normalizada e valor."""
    indexado: dict[tuple[str, str], dict] = {}
    for despesa in leitura.get("despesas") or []:
        indexado.setdefault(_chave_da_linha(despesa), despesa)
    return indexado


def _copiar_decisoes(novo: dict, anterior: dict) -> int:
    """Leva para a versão nova o que a gestão decidiu à mão.

    As correções por linha seguem a linha quando ela continua existindo — mesma
    descrição normalizada e mesmo valor. Os lançamentos acrescentados à mão não
    vêm do PDF e por isso viajam inteiros, para que a releitura não os perca.
    """
    antigas = _por_chave(anterior)
    copiadas = 0
    for despesa in novo.get("despesas") or []:
        antiga = antigas.get(_chave_da_linha(despesa))
        if antiga is None:
            continue
        if antiga.get("correcao"):
            despesa["correcao"] = dict(antiga["correcao"])
            copiadas += 1
        if antiga.get("excluida"):
            despesa["excluida"] = True

    despesas_novas = novo.setdefault("despesas", [])
    for antiga in anterior.get("despesas") or []:
        if (antiga.get("origem") or "") == correcoes.ORIGEM_MANUAL:
            despesas_novas.append(dict(antiga))
    return copiadas
