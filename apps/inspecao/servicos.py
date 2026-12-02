"""O serviço do Inspetor: roda as regras e guarda o resultado.

``inspecionar`` não decide nada — quem decide é ``regras.py``. Aqui só se faz o
que um achado precisa: gravar o novo, atualizar o mesmo (pela chave estável) e
marcar como resolvido o que deixou de aparecer. É rápido de propósito: nenhuma
IA participa desta parte.

A IA local entra depois, à parte, só para escrever o resumo (``ia.py``). Se ela
falhar, a inspeção continua inteira.
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.demandas.constants import OrigemDemanda
from apps.demandas.models import Demanda
from apps.demandas.services import criar_demanda

from . import regras
from .models import (
    AchadoInspecao,
    Gravidade,
    InspecaoPredio,
    OrigemInspecao,
    SituacaoAchado,
)


@transaction.atomic
def inspecionar(condominio, origem: str = OrigemInspecao.MANUAL) -> InspecaoPredio:
    """Confere o condomínio pelas regras e devolve a inspeção do momento.

    O upsert é por ``(condominio, chave)``: o achado que já existia tem a data da
    última vez atualizada, sem duplicar linha. O que estava aberto e não
    disparou mais vira ``resolvido`` — menos o que alguém marcou como
    ``não se aplica``, que não volta a abrir sozinho.
    """
    inspecao = InspecaoPredio.objects.create(condominio=condominio, origem=origem)
    achados = regras.conferir(condominio)
    agora = timezone.now()

    chaves = []
    for dados in achados:
        chaves.append(dados["chave"])
        achado, criado = AchadoInspecao.objects.get_or_create(
            condominio=condominio,
            chave=dados["chave"],
            defaults={
                "ficha": dados["ficha"],
                "regra": dados["regra"],
                "gravidade": dados["gravidade"],
                "titulo": dados["titulo"],
                "motivo": dados["motivo"],
                "objeto_tipo": dados["objeto_tipo"],
                "objeto_id": dados["objeto_id"],
                "primeira_vez_em": agora,
                "ultima_vez_em": agora,
                "situacao": SituacaoAchado.ABERTO,
            },
        )
        if criado or achado.situacao == SituacaoAchado.NAO_SE_APLICA:
            continue

        achado.ficha = dados["ficha"]
        achado.regra = dados["regra"]
        achado.gravidade = dados["gravidade"]
        achado.titulo = dados["titulo"]
        achado.motivo = dados["motivo"]
        achado.objeto_tipo = dados["objeto_tipo"]
        achado.objeto_id = dados["objeto_id"]
        achado.ultima_vez_em = agora
        achado.situacao = SituacaoAchado.ABERTO
        achado.resolvido_em = None
        achado.save(
            update_fields=[
                "ficha",
                "regra",
                "gravidade",
                "titulo",
                "motivo",
                "objeto_tipo",
                "objeto_id",
                "ultima_vez_em",
                "situacao",
                "resolvido_em",
            ]
        )

    (
        AchadoInspecao.objects.filter(
            condominio=condominio, situacao=SituacaoAchado.ABERTO
        )
        .exclude(chave__in=chaves)
        .update(
            situacao=SituacaoAchado.RESOLVIDO,
            resolvido_em=agora,
            ultima_vez_em=agora,
        )
    )

    inspecao.concluida_em = timezone.now()
    inspecao.save(update_fields=["concluida_em"])
    return inspecao


@transaction.atomic
def marcar_nao_se_aplica(*, achado: AchadoInspecao, justificativa: str) -> AchadoInspecao:
    """Marca o achado como "não se aplica" — e ele para de reabrir sozinho."""
    achado.situacao = SituacaoAchado.NAO_SE_APLICA
    achado.justificativa = (justificativa or "").strip()
    achado.save(update_fields=["situacao", "justificativa"])
    return achado


@transaction.atomic
def abrir_demanda(*, achado: AchadoInspecao, usuario):
    """Abre uma demanda a partir do achado e liga uma coisa à outra.

    A demanda nasce pelo serviço oficial de demandas — é o mesmo caminho de
    qualquer outra —, com o título e o motivo do achado como descrição, o local
    do objeto quando ele é um registro único e a origem "sistema", porque quem
    levantou o problema foram as regras, não uma pessoa.
    """
    local = _local_do_achado(achado)
    demanda = criar_demanda(
        condominio=achado.condominio,
        criado_por=usuario,
        titulo=achado.titulo,
        descricao=achado.motivo,
        origem=OrigemDemanda.SISTEMA,
        local=local,
    )
    achado.demanda = demanda
    achado.save(update_fields=["demanda"])
    return demanda


def _local_do_achado(achado: AchadoInspecao):
    """O local que o achado aponta, quando ele aponta para um lugar só."""
    if achado.objeto_tipo == "demanda" and achado.objeto_id:
        demanda = Demanda.objects.filter(pk=achado.objeto_id).first()
        return getattr(demanda, "local", None)

    if achado.objeto_tipo == "equipamento":
        equipamentos = _equipamentos_do_termo(achado.condominio, achado.objeto_id)
        locais = {item.local_id for item in equipamentos}
        if len(locais) == 1 and None not in locais:
            return equipamentos[0].local
    return None


def _equipamentos_do_termo(condominio, termo):
    from apps.cadastros.models import Equipamento

    return [
        equipamento
        for equipamento in Equipamento.objects.filter(
            condominio=condominio, ativo=True
        ).select_related("local")
        if regras._contem(regras._texto_do_equipamento(equipamento), [termo])
    ]


def ordenar_achados(achados, ordem_ia=()):
    """Ordena os achados para a tela: urgente primeiro, depois a ordem da IA.

    A ordem da IA vale só dentro da mesma gravidade: ela nunca põe um "atenção"
    na frente de um "urgente". O que ela não ordenou fica por ordem de
    aparição.
    """
    posicao = {chave: indice for indice, chave in enumerate(ordem_ia or [])}
    fora_da_ordem = len(posicao)

    def chave(item):
        return (
            regras.PESO_DA_GRAVIDADE.get(item.gravidade, 3),
            posicao.get(item.chave, fora_da_ordem),
            item.primeira_vez_em,
        )

    return sorted(achados, key=chave)


def achados_abertos(condominio, ordem_ia=()):
    """Os achados abertos do condomínio, já na ordem da tela."""
    itens = list(
        AchadoInspecao.objects.filter(
            condominio=condominio, situacao=SituacaoAchado.ABERTO
        ).select_related("demanda")
    )
    return ordenar_achados(itens, ordem_ia)


def ultima_inspecao(condominio):
    return InspecaoPredio.objects.filter(condominio=condominio).first()


def resumo_para_home(condominio, limite: int = 3) -> dict:
    """O que a Home mostra: quantos urgentes e os primeiros achados."""
    ultima = ultima_inspecao(condominio)
    ordenados = achados_abertos(condominio, ultima.ordem_ia if ultima else ())
    urgentes = sum(1 for item in ordenados if item.gravidade == Gravidade.URGENTE)
    return {
        "total_urgentes": urgentes,
        "itens": ordenados[:limite],
        "tem_mais": len(ordenados) > limite,
    }
