"""Reclassifica categoria e natureza dos balanços já gravados.

A regra de classificação do Eithra mudou e os meses gravados antes da mudança
continuam com a leitura antiga. Este comando relê cada lançamento com a regra
vigente — categoria (``categorias.py``) e natureza (``natureza_despesa.py``) — e
atualiza só o que a máquina classificou.

O que ele **não** faz, de propósito:

* não toca no lançamento que a gestão já corrigiu à mão — a decisão humana vence
  a regra;
* não mexe nos totais oficiais do documento (receitas e despesas declaradas) —
  o que se recategoriza é o detalhamento;
* sem ``--aplicar``, não grava nada: só mostra, mês a mês, o que mudaria.

Por padrão ele alcança as importações ainda **não confirmadas**. Com
``--confirmados``, alcança também os meses confirmados, gravando uma nova versão
pelo mesmo mecanismo da correção manual.

A natureza ganha a memória da própria série: o mesmo lançamento visto em pelo
menos 2 dos 3 balanços anteriores do condomínio é recorrente, e o motivo
("todo mês desde mai/2025") fica guardado para a tela mostrar.
"""
from __future__ import annotations

from datetime import datetime

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.balancos import correcoes, services
from apps.balancos.categorias import (
    CategoriaEithra,
    categoria_para,
    eh_movimentacao_interna,
    rotulo,
)
from apps.balancos.constants import StatusBalanco
from apps.balancos.contratos import de_dicionario_validado
from apps.balancos.models import BalancoMensal, ImportacaoBalanco
from apps.balancos.natureza_despesa import natureza_e_motivo, rotulo as rotulo_natureza
from apps.balancos.normalizadores import texto_para_decimal

# O motivo que fica no histórico do balanço. A data entra na hora de gravar.
MOTIVO_DA_REVISAO = "Reclassificação automática de categorias em {data}"

# As categorias "em aberto" que o comando mede: quanto saiu daqui.
CATEGORIAS_EM_ABERTO = (CategoriaEithra.NAO_CLASSIFICADO, CategoriaEithra.OUTROS)


def reclassificar_leitura(leitura: dict, *, condominio=None, historico=None) -> list[dict]:
    """Relê a categoria e a natureza de cada lançamento que a gestão não corrigiu.

    Devolve, em ordem, o que mudaria — com o campo ("categoria" ou "natureza"),
    a descrição, o valor de e para. O lançamento corrigido à mão fica de fora
    daquele campo: aí quem decidiu foi a gestão, e a regra não passa por cima.
    A releitura usa as mesmas pistas da leitura: a regra que o condomínio já
    ensinou, o fornecedor com contrato, as palavras da descrição, o grupo do
    documento — e, na natureza, o histórico da série. Nada é gravado: quem
    decide é o comando.
    """
    mudancas = []
    for despesa in leitura.get("despesas") or []:
        correcao = despesa.get("correcao") or {}
        descricao = despesa.get("descricao_original") or ""

        if not correcao.get("categoria_eithra"):
            antiga = despesa.get("categoria_eithra")
            nova = categoria_para(
                condominio,
                descricao=descricao,
                categoria_original=despesa.get("categoria_original"),
                fornecedor=despesa.get("fornecedor_candidato"),
                documento=despesa.get("documento"),
            )
            if nova != antiga:
                despesa["categoria_eithra"] = nova
                mudancas.append(
                    {
                        "campo": "categoria",
                        "descricao": descricao,
                        "de": antiga,
                        "para": nova,
                        "valor": despesa.get("valor"),
                    }
                )

        if not correcao.get("natureza"):
            antiga = despesa.get("natureza")
            chave = correcoes.chave_do_lancamento(
                descricao, despesa.get("fornecedor_candidato")
            )
            nova, motivo = natureza_e_motivo(
                descricao,
                categoria_eithra=despesa.get("categoria_eithra"),
                valor=despesa.get("valor"),
                historico=(historico or {}).get(chave),
            )
            if nova != antiga:
                despesa["natureza"] = nova
                despesa["motivo_natureza"] = motivo
                mudancas.append(
                    {
                        "campo": "natureza",
                        "descricao": descricao,
                        "de": antiga,
                        "para": nova,
                        "valor": despesa.get("valor"),
                    }
                )

        # A movimentação interna (transferência entre contas) é parte da regra de
        # categoria: sai dos agregados por categoria e do gasto do mês, mas o
        # total oficial do documento continua contando com ela.
        interna = eh_movimentacao_interna(descricao)
        if interna != bool(despesa.get("interna")):
            mudancas.append(
                {
                    "campo": "interna",
                    "descricao": descricao,
                    "de": bool(despesa.get("interna")),
                    "para": interna,
                    "valor": despesa.get("valor"),
                }
            )
            despesa["interna"] = interna
    return mudancas


def _historico_do_condominio(condominio, competencia) -> dict:
    """As chaves dos lançamentos nos 3 balanços anteriores do condomínio.

    Devolve, por chave (a descrição sem números), a lista de ocorrências com a
    competência e o valor. É o que permite dizer "todo mês desde mai/2025" sem
    depender de palavra nenhuma na linha.
    """
    if competencia is None:
        return {}

    anteriores = (
        BalancoMensal.objects.filter(
            condominio=condominio,
            status=StatusBalanco.VALIDADO,
            competencia__lt=competencia,
        )
        .order_by("-competencia")[:3]
    )

    indice: dict[str, list[dict]] = {}
    for balanco in anteriores:
        leitura = de_dicionario_validado(balanco.dados_validados).leitura or {}
        competencia_iso = (
            balanco.competencia.isoformat() if balanco.competencia else None
        )
        for item in correcoes.despesas_efetivas(leitura):
            chave = correcoes.chave_do_lancamento(
                item.get("descricao"), item.get("fornecedor")
            )
            if not chave:
                continue
            indice.setdefault(chave, []).append(
                {"competencia": competencia_iso, "valor": item.get("valor")}
            )
    return indice


def _competencia_por_extenso(competencia) -> str:
    """O mês como a gestão o lê: ``MM/AAAA``."""
    if competencia is None:
        return "sem competência"
    if isinstance(competencia, str):
        try:
            competencia = datetime.fromisoformat(competencia)
        except ValueError:
            return competencia
    return competencia.strftime("%m/%Y")


def _moeda(valor) -> str:
    """Escreve um valor decimal do jeito que ele aparece na tela."""
    numero = texto_para_decimal(valor)
    if numero is None:
        return "—"
    return f"R$ {numero:,.2f}".replace(",", "@").replace(".", ",").replace("@", ".")


def _rotulo_interna(interna: bool) -> str:
    """Como o relatório diz se a linha é movimentação interna ou gasto do mês."""
    return "fora do gasto do mês" if interna else "gasto do mês"


def _resumo_do_mes(mudancas: list[dict]) -> dict:
    """Conta o que mudou no mês e quanto saiu de "Outros/A classificar"."""
    de_categoria = [m for m in mudancas if m["campo"] == "categoria"]
    de_natureza = [m for m in mudancas if m["campo"] == "natureza"]
    saiu_de_aberto = sum(
        (texto_para_decimal(m["valor"]) or texto_para_decimal("0.00"))
        for m in de_categoria
        if m["de"] in CATEGORIAS_EM_ABERTO
    )
    return {
        "categoria": len(de_categoria),
        "natureza": len(de_natureza),
        "saiu_de_aberto": saiu_de_aberto,
    }


class Command(BaseCommand):
    help = (
        "Relê categoria e natureza dos balanços gravados com a regra vigente. "
        "Sem --aplicar, apenas mostra o que mudaria. Por padrão alcança só as "
        "importações não confirmadas; --confirmados inclui os meses confirmados."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--aplicar",
            action="store_true",
            help="Grava o que foi recalculado. Sem esta opção, nada muda.",
        )
        parser.add_argument(
            "--confirmados",
            action="store_true",
            help="Alcança também os meses já confirmados (grava nova versão).",
        )

    def handle(self, *args, **opcoes):
        aplicar = opcoes["aplicar"]
        incluir_confirmados = opcoes["confirmados"]

        total = {"balancos": 0, "categoria": 0, "natureza": 0, "aberto": 0}

        self._processar_importacoes(aplicar=aplicar, total=total)
        if incluir_confirmados:
            self._processar_confirmados(aplicar=aplicar, total=total)

        if not total["balancos"]:
            self.stdout.write("Nenhuma categoria a reclassificar.")
            return

        resumo = (
            f"\n{total['categoria']} lançamento(s) mudariam de categoria e "
            f"{total['natureza']} de natureza, em {total['balancos']} balanço(s). "
            f"Sairiam de Outros/A classificar: {_moeda(total['aberto'])}."
        )
        if not aplicar:
            self.stdout.write(
                resumo
                + "\nModo de conferência: nada foi alterado. "
                "Repita com --aplicar para gravar."
            )
            return
        self.stdout.write(resumo + "\nAlterações gravadas.")

    # -- Importações ainda não confirmadas --------------------------------------

    def _processar_importacoes(self, *, aplicar: bool, total: dict) -> None:
        pendentes = (
            ImportacaoBalanco.objects.select_related("condominio")
            .filter(confirmado_em__isnull=True, descartado_em__isnull=True)
            .order_by("condominio__nome", "criado_em")
        )
        for importacao in pendentes:
            leitura = dict(importacao.resultado_extraido or {})
            if not leitura.get("despesas"):
                continue
            competencia = leitura.get("competencia")
            historico = _historico_do_condominio(importacao.condominio, competencia)
            mudancas = reclassificar_leitura(
                leitura, condominio=importacao.condominio, historico=historico
            )
            if not mudancas:
                continue

            self._relatar(importacao.condominio.nome, competencia, mudancas, total)
            if not aplicar:
                continue

            with transaction.atomic():
                correcoes.recalcular_agregados(
                    leitura, inconsistencias=importacao.inconsistencias or ()
                )
                importacao.resultado_extraido = leitura
                importacao.save(update_fields=["resultado_extraido", "atualizado_em"])

    # -- Meses confirmados (nova versão) ----------------------------------------

    def _processar_confirmados(self, *, aplicar: bool, total: dict) -> None:
        balancos = (
            BalancoMensal.objects.select_related("condominio")
            .filter(status=StatusBalanco.VALIDADO)
            .order_by("condominio__nome", "competencia")
        )
        for balanco in balancos:
            validado = de_dicionario_validado(balanco.dados_validados)
            leitura = validado.leitura or {}
            historico = _historico_do_condominio(balanco.condominio, balanco.competencia)
            mudancas = reclassificar_leitura(
                leitura, condominio=balanco.condominio, historico=historico
            )
            if not mudancas:
                continue

            self._relatar(balanco.condominio.nome, balanco.competencia, mudancas, total)
            if not aplicar:
                continue

            with transaction.atomic():
                bloqueado = BalancoMensal.objects.select_for_update().get(pk=balanco.pk)
                correcoes.registrar_revisao_automatica(
                    leitura,
                    tipo="reclassificacao",
                    justificativa=MOTIVO_DA_REVISAO.format(
                        data=timezone.localtime().strftime("%d/%m/%Y")
                    ),
                )
                correcoes.recalcular_agregados(
                    leitura, inconsistencias=bloqueado.inconsistencias or ()
                )
                services._gravar_leitura_corrigida(bloqueado, validado, leitura)

    # -- Relatório ---------------------------------------------------------------

    def _relatar(self, nome, competencia, mudancas, total: dict) -> None:
        contagem = _resumo_do_mes(mudancas)
        total["balancos"] += 1
        total["categoria"] += contagem["categoria"]
        total["natureza"] += contagem["natureza"]
        total["aberto"] += contagem["saiu_de_aberto"]

        self.stdout.write(f"\n{nome} — {_competencia_por_extenso(competencia)}")
        for mudanca in mudancas:
            if mudanca["campo"] == "categoria":
                de, para = rotulo(mudanca["de"]), rotulo(mudanca["para"])
            elif mudanca["campo"] == "interna":
                de, para = _rotulo_interna(mudanca["de"]), _rotulo_interna(
                    mudanca["para"]
                )
            else:
                de, para = (
                    rotulo_natureza(mudanca["de"]),
                    rotulo_natureza(mudanca["para"]),
                )
            self.stdout.write(
                f"  [{mudanca['campo']}] {de} → {para} "
                f"| {_moeda(mudanca['valor'])} | {mudanca['descricao']}"
            )
        self.stdout.write(
            f"  {contagem['categoria']} categoria(s), {contagem['natureza']} "
            f"natureza(s); saiu de aberto: {_moeda(contagem['saiu_de_aberto'])}"
        )
