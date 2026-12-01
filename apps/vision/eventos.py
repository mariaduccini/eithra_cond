"""O motor de eventos: transformar o que a análise viu em algo que se decide.

A escada é curta de propósito, e começa devagar. Uma detecção é só uma
**observação** — ver uma pessoa no quadro não é, por si só, motivo de alerta nem
de chamado. A observação repetida dentro da janela continua sendo a mesma
ocorrência (não enche a tela de linhas iguais). Só quando uma **regra
operacional ativa** casa com a câmera e com o rótulo é que a ocorrência sobe
para alerta ou para sugestão de demanda, conforme a regra mandar.

Nada aqui cria demanda sozinho: o Vision propõe, a pessoa decide. E sem regra
ativa — que só existe com a reprovação da gestão — a presença de alguém
permanece observação, sem incomodar ninguém.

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
    EstadoDoEvento,
    TipoDeEvento,
)
from .models import EventoVision, RegraOperacional


class ErroDeEvento(Exception):
    """Uma decisão sobre o evento que a gestão precisa saber."""


def avaliar_deteccoes(camera, deteccoes, *, agora=None) -> list[EventoVision]:
    """Registra o que a análise viu nesta leitura, sem duplicar ocorrência.

    Uma detecção só entra se a câmera permite análise e tem finalidade, e a
    confiança passa do limite. Nasce sempre como observação. Repetida dentro da
    janela (que a regra, quando existe, define), incrementa a ocorrência já
    aberta; quando a regra ativa manda e o número de repetições dela é atingido,
    a ocorrência sobe para o que a regra produz. Devolve os eventos tocados.
    """
    agora = agora or timezone.now()
    if camera is None or not camera.analise_habilitada or not camera.finalidade:
        return []

    regras = list(
        RegraOperacional.objects.filter(condominio=camera.condominio, ativa=True)
    )
    tocados = []
    for deteccao in deteccoes:
        if deteccao.confianca < LIMITE_DE_CONFIANCA:
            continue
        if not deteccao.dentro_de(camera.regiao_de_interesse):
            continue

        regra = _regra_aplicavel(regras, camera, deteccao.rotulo, deteccao.confianca)
        janela = regra.janela_min if regra is not None else JANELA_DE_DEDUPLICACAO_MIN
        evento = _ocorrencia_aberta(camera, deteccao.rotulo, agora, janela)
        if evento is not None:
            tocados.append(_repetir(evento, deteccao, agora, regra))
            continue
        tocados.append(_abrir(camera, deteccao, agora))
    return tocados


def _regra_aplicavel(regras, camera, rotulo, confianca):
    """A primeira regra ativa que casa com esta câmera, este rótulo e esta confiança.

    Além de casar a câmera e o rótulo, a regra pode exigir uma confiança mínima
    própria: uma detecção fraca não basta para disparar uma regra mais exigente.
    """
    for regra in regras:
        if confianca < regra.confianca_min:
            continue
        if regra.vale_para(camera, rotulo):
            return regra
    return None


def _ocorrencia_aberta(camera, rotulo, agora, janela_min):
    """A ocorrência do mesmo rótulo que ainda está dentro da janela, se houver."""
    limite = agora - timedelta(minutes=janela_min)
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
    """A primeira vez do rótulo nesta janela: nasce uma observação.

    Observação, e não alerta: o que a análise viu, sozinho, ainda não é motivo
    para incomodar ninguém. Quem decide se aquilo importa é a regra — e, na
    ponta, a pessoa.
    """
    return EventoVision.objects.create(
        condominio=camera.condominio,
        gravador=camera.gravador,
        camera=camera,
        tipo=TipoDeEvento.OBSERVACAO,
        rotulo=deteccao.rotulo,
        confianca=deteccao.confianca,
        regiao=deteccao.caixa,
        descricao=_descricao(camera, deteccao.rotulo),
        quando=agora,
    )


def _repetir(evento, deteccao, agora, regra) -> EventoVision:
    """A mesma coisa de novo: soma a repetição e, se a regra mandar, sobe o tipo."""
    evento.repeticoes += 1
    evento.quando = agora
    evento.confianca = max(evento.confianca or 0.0, deteccao.confianca)
    evento.regiao = deteccao.caixa
    campos = ["repeticoes", "quando", "confianca", "regiao", "atualizado_em"]
    if regra is not None and evento.repeticoes >= regra.repeticoes:
        # ``ResultadoDaRegra`` e ``TipoDeEvento`` falam a mesma língua: o valor
        # guardado é o mesmo texto, então a promoção é direta.
        if evento.tipo != regra.resultado:
            evento.tipo = regra.resultado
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


def limpar_observacoes_antigas(*, agora=None) -> int:
    """Apaga as observações que nunca viraram nada, passada a retenção.

    Minimização de dados: uma observação que o tempo todo foi só "vi algo sem
    consequência" não serve à operação e só engorda a base. O que se apaga são
    **observações abertas** mais antigas que ``retencao_observacao_dias`` — nunca
    alertas, sugestões ou qualquer evento já decidido, que são histórico. Devolve
    quantas foram apagadas.
    """
    from . import configuracao

    agora = agora or timezone.now()
    limite = agora - timedelta(days=configuracao.retencao_observacao_dias())
    antigas = EventoVision.objects.filter(
        tipo=TipoDeEvento.OBSERVACAO,
        estado=EstadoDoEvento.ABERTO,
        quando__lt=limite,
    )
    total = antigas.count()
    antigas.delete()
    return total


__all__ = [
    "ErroDeEvento",
    "avaliar_deteccoes",
    "confirmar_sugestao",
    "descartar_sugestao",
    "limpar_observacoes_antigas",
    "listar_atencao",
]
