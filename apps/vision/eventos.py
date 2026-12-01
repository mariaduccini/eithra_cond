"""O motor de eventos: transformar o que a análise viu em algo que se decide.

A escada é curta de propósito. Uma detecção é só um indício; repetida dentro da
janela, vira a mesma ocorrência (sem encher a tela de linhas iguais); quando se
repete o bastante, vira uma **sugestão de demanda** para a gestão confirmar ou
descartar. Nada aqui cria demanda sozinho: o Vision propõe, a pessoa decide.

Nenhuma detecção isolada, e nenhuma sequência delas, produz sanção, medida
disciplinar ou decisão de segurança. O que sai daqui é um convite ao olhar
humano — com o rótulo, o quando e a confiança à vista.
"""
from datetime import timedelta

from django.utils import timezone

from apps.demandas.constants import OrigemDemanda, PrioridadeDemanda
from apps.demandas.services import criar_demanda

from .constants import (
    JANELA_DE_DEDUPLICACAO_MIN,
    LIMITE_DE_CONFIANCA,
    REPETICOES_PARA_SUGESTAO,
    EstadoDoEvento,
    TipoDeEvento,
)
from .models import EventoVision


class ErroDeEvento(Exception):
    """Uma decisão sobre o evento que a gestão precisa saber."""


def avaliar_deteccoes(camera, deteccoes, *, agora=None) -> list[EventoVision]:
    """Registra o que a análise viu nesta leitura, sem duplicar ocorrência.

    Uma detecção só entra se a câmera permite análise e a confiança passa do
    limite. Repetida dentro da janela, ela incrementa a ocorrência já aberta em
    vez de criar outra; ao passar das repetições mínimas, a ocorrência vira
    sugestão de demanda. Devolve os eventos tocados nesta leitura.
    """
    agora = agora or timezone.now()
    if camera is None or not camera.analise_habilitada:
        return []

    tocados = []
    for deteccao in deteccoes:
        if deteccao.confianca < LIMITE_DE_CONFIANCA:
            continue
        if not deteccao.dentro_de(camera.regiao_de_interesse):
            continue

        evento = _ocorrencia_aberta(camera, deteccao.rotulo, agora)
        if evento is not None:
            tocados.append(_repetir(evento, deteccao, agora))
            continue
        tocados.append(_abrir(camera, deteccao, agora))
    return tocados


def _ocorrencia_aberta(camera, rotulo, agora):
    """A ocorrência do mesmo rótulo que ainda está dentro da janela, se houver."""
    limite = agora - timedelta(minutes=JANELA_DE_DEDUPLICACAO_MIN)
    return (
        EventoVision.objects.filter(
            camera=camera,
            rotulo=rotulo,
            estado=EstadoDoEvento.ABERTO,
            quando__gte=limite,
        )
        .order_by("-quando")
        .first()
    )


def _abrir(camera, deteccao, agora) -> EventoVision:
    """A primeira vez do rótulo nesta janela: nasce uma ocorrência."""
    tipo = TipoDeEvento.ALERTA if camera.critica else TipoDeEvento.EVENTO
    return EventoVision.objects.create(
        condominio=camera.condominio,
        gravador=camera.gravador,
        camera=camera,
        tipo=tipo,
        rotulo=deteccao.rotulo,
        confianca=deteccao.confianca,
        regiao=deteccao.caixa,
        descricao=_descricao(camera, deteccao.rotulo),
        quando=agora,
    )


def _repetir(evento, deteccao, agora) -> EventoVision:
    """A mesma coisa de novo: soma a repetição e, no limite, sugere a demanda."""
    evento.repeticoes += 1
    evento.quando = agora
    evento.confianca = max(evento.confianca or 0.0, deteccao.confianca)
    evento.regiao = deteccao.caixa
    campos = ["repeticoes", "quando", "confianca", "regiao", "atualizado_em"]
    if (
        evento.repeticoes >= REPETICOES_PARA_SUGESTAO
        and evento.tipo != TipoDeEvento.SUGESTAO
    ):
        evento.tipo = TipoDeEvento.SUGESTAO
        campos.append("tipo")
    evento.save(update_fields=campos)
    return evento


def _descricao(camera, rotulo) -> str:
    local = camera.equipamento.local
    onde = f" em {local.nome}" if local is not None else ""
    return f"{rotulo.capitalize()} vista pela câmera {camera.nome}{onde}."


def confirmar_sugestao(evento, usuario):
    """A gestão confirmou: a sugestão vira uma demanda de verdade.

    A demanda nasce pelo caminho de sempre, com procedência de sistema (foi o
    Vision que viu) e assinada por quem confirmou — porque foi a pessoa que
    decidiu que aquilo é um chamado.
    """
    if evento.tipo != TipoDeEvento.SUGESTAO:
        raise ErroDeEvento("Só uma sugestão pode virar demanda.")
    if evento.estado != EstadoDoEvento.ABERTO:
        raise ErroDeEvento("Esta sugestão já foi tratada.")

    camera = evento.camera
    local = camera.equipamento.local if camera is not None else None
    onde = f" ({local.nome})" if local is not None else ""
    # Import tardio: evita o ciclo entre este módulo e os serviços do Vision.
    from .services import responsavel_do_condominio

    demanda = criar_demanda(
        condominio=evento.condominio,
        criado_por=usuario,
        titulo=f"{evento.rotulo.capitalize()} detectada: câmera {camera}{onde}"
        if camera is not None
        else f"{evento.rotulo.capitalize()} detectada",
        descricao=(
            f"O Eithra Vision registrou {evento.rotulo} {evento.repeticoes} vezes "
            f"nesta câmera. Sugestão confirmada por quem acompanha o Vision."
        ),
        origem=OrigemDemanda.SISTEMA,
        prioridade=(
            PrioridadeDemanda.ALTA
            if camera is not None and camera.critica
            else PrioridadeDemanda.NORMAL
        ),
        responsavel=responsavel_do_condominio(evento.condominio),
        local=local,
        equipamento=camera.equipamento if camera is not None else None,
    )
    evento.tipo = TipoDeEvento.SUGESTAO
    evento.estado = EstadoDoEvento.CONFIRMADO
    evento.demanda = demanda
    evento.confirmado_por = usuario
    evento.confirmado_em = timezone.now()
    evento.save(
        update_fields=[
            "estado",
            "demanda",
            "confirmado_por",
            "confirmado_em",
            "atualizado_em",
        ]
    )
    return demanda


def descartar_sugestao(evento, usuario) -> EventoVision:
    """A gestão olhou e não é um chamado: o evento é descartado, sem demanda."""
    if evento.estado != EstadoDoEvento.ABERTO:
        raise ErroDeEvento("Este evento já foi tratado.")
    evento.estado = EstadoDoEvento.DESCARTADO
    evento.confirmado_por = usuario
    evento.confirmado_em = timezone.now()
    evento.save(
        update_fields=["estado", "confirmado_por", "confirmado_em", "atualizado_em"]
    )
    return evento


def listar_atencao(condominio):
    """O que pede o olhar da gestão: alertas e sugestões ainda abertos."""
    return (
        EventoVision.objects.filter(
            condominio=condominio,
            estado=EstadoDoEvento.ABERTO,
            tipo__in=[TipoDeEvento.ALERTA, TipoDeEvento.SUGESTAO],
        )
        .select_related("camera__equipamento", "gravador__equipamento")
        .order_by("-quando")
    )


__all__ = [
    "ErroDeEvento",
    "avaliar_deteccoes",
    "confirmar_sugestao",
    "descartar_sugestao",
    "listar_atencao",
]
