"""Os indicadores do Eithra Vision, calculados dos dados que já existem.

Nada aqui é medido por fora: tudo sai das tabelas que o próprio Vision mantém —
o estado atual de cada câmera, o histórico de disponibilidade
(``EventoDeDisponibilidade``) e os eventos da análise (``EventoVision``). Cada
número traz a sua fórmula e o seu denominador à vista, e o mais importante: o
que **não** foi avaliado nunca entra na conta como se estivesse bem. Uma câmera
que o Vision não chegou a olhar não é "disponível" — é "sem avaliação".

As definições estão em ``docs/vision/indicadores.md``. Aqui só se calcula.
"""
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from .constants import (
    EstadoCamera,
    EstadoDoEvento,
    EstadoGravador,
    TipoDeEvento,
)
from .models import (
    ConfiguracaoCamera,
    ConfiguracaoGravador,
    EventoDeDisponibilidade,
    EventoVision,
)

# Os estados que contam como "de pé". Todo o resto — sem imagem, congelada,
# degradada, sem conexão, credencial recusada — é indisponível para o indicador.
_ESTADOS_OK = frozenset({EstadoCamera.OK, EstadoGravador.OK})

# A janela padrão dos indicadores históricos, quando ninguém diz outra coisa.
JANELA_PADRAO_DIAS = 7


def _e_ok(estado) -> bool:
    return estado in _ESTADOS_OK


def _agora(agora):
    return agora or timezone.now()


def cameras_do_condominio(condominio):
    """Todas as câmeras do condomínio, com o que a leitura precisa já carregado."""
    return (
        ConfiguracaoCamera.objects.filter(
            gravador__equipamento__condominio=condominio
        )
        .select_related("equipamento", "equipamento__local", "gravador__equipamento")
        .order_by("gravador__equipamento__nome", "canal")
    )


def resumo_de_cameras(condominio) -> dict:
    """O retrato de agora: quantas câmeras, quantas avaliadas e quantas boas.

    Denominador da disponibilidade atual: só as câmeras **avaliadas** — com
    ``monitoramento_ativo`` e pelo menos uma checagem. Sem nenhuma avaliada, a
    disponibilidade é ``None`` ("não confirmada"), nunca 100%.
    """
    cameras = list(cameras_do_condominio(condominio))
    avaliadas = [
        c for c in cameras if c.monitoramento_ativo and c.ultima_checagem is not None
    ]
    sem_avaliacao = [c for c in cameras if c not in avaliadas]
    ok = sum(1 for c in avaliadas if c.estado == EstadoCamera.OK)
    return {
        "total": len(cameras),
        "avaliadas": len(avaliadas),
        "sem_avaliacao": len(sem_avaliacao),
        "ok": ok,
        "com_problema": len(avaliadas) - ok,
        "disponibilidade": (ok / len(avaliadas)) if avaliadas else None,
    }


def _agrupar(cameras, chave):
    """Agrupa câmeras por um rótulo, contando avaliadas e boas em cada grupo."""
    grupos = {}
    for camera in cameras:
        rotulo = chave(camera)
        grupo = grupos.setdefault(rotulo, {"rotulo": rotulo, "total": 0, "avaliadas": 0, "ok": 0})
        grupo["total"] += 1
        if camera.monitoramento_ativo and camera.ultima_checagem is not None:
            grupo["avaliadas"] += 1
            if camera.estado == EstadoCamera.OK:
                grupo["ok"] += 1
    for grupo in grupos.values():
        grupo["disponibilidade"] = (
            grupo["ok"] / grupo["avaliadas"] if grupo["avaliadas"] else None
        )
    return sorted(grupos.values(), key=lambda g: str(g["rotulo"]))


def disponibilidade_por_gravador(condominio) -> list[dict]:
    """A mesma conta de agora, separada por gravador."""
    cameras = cameras_do_condominio(condominio)
    return _agrupar(cameras, lambda c: c.gravador.nome)


def disponibilidade_por_local(condominio) -> list[dict]:
    """A mesma conta de agora, separada por local. Sem local, "Sem local"."""
    cameras = cameras_do_condominio(condominio)
    return _agrupar(
        cameras,
        lambda c: c.equipamento.local.nome if c.equipamento.local else "Sem local",
    )


def _eventos_do_alvo(camera, desde, agora):
    """Transições que dizem se esta câmera estava de pé: as dela e as do gravador.

    A câmera está indisponível quando ela própria falha **ou** quando o gravador
    dela cai — por isso as duas séries entram na mesma linha do tempo.
    """
    return list(
        EventoDeDisponibilidade.objects.filter(
            Q(camera=camera) | Q(gravador=camera.gravador)
        )
        .filter(criado_em__gt=desde, criado_em__lte=agora)
        .order_by("criado_em")
    )


def _estado_no_inicio(camera, desde):
    """O estado da câmera no começo da janela, lido da última transição anterior.

    Sem nenhuma transição antes da janela, não se sabe como ela estava — e o
    indicador a trata como "sem avaliação" em vez de supor que estava bem.
    """
    evento = (
        EventoDeDisponibilidade.objects.filter(Q(camera=camera) | Q(gravador=camera.gravador))
        .filter(criado_em__lte=desde)
        .order_by("-criado_em")
        .first()
    )
    return evento.estado if evento else None


def tempo_indisponivel(condominio, desde, agora=None) -> dict:
    """Quanto tempo as câmeras ficaram fora do ar na janela.

    Para cada câmera com estado conhecido no início da janela, percorre as
    transições e soma o tempo em cada estado. O denominador é o tempo observado
    de todas as câmeras com avaliação — câmera sem estado inicial não entra.
    """
    agora = _agora(agora)
    total_ok = 0.0
    total_ruim = 0.0
    avaliadas = 0
    for camera in cameras_do_condominio(condominio):
        estado = _estado_no_inicio(camera, desde)
        if estado is None:
            continue
        avaliadas += 1
        inicio = desde
        for evento in _eventos_do_alvo(camera, desde, agora):
            duracao = (evento.criado_em - inicio).total_seconds()
            if _e_ok(estado):
                total_ok += duracao
            else:
                total_ruim += duracao
            estado = evento.estado
            inicio = evento.criado_em
        duracao = (agora - inicio).total_seconds()
        if _e_ok(estado):
            total_ok += duracao
        else:
            total_ruim += duracao
    observado = total_ok + total_ruim
    return {
        "avaliadas": avaliadas,
        "segundos_observados": observado,
        "segundos_indisponivel": total_ruim,
        "fracao_indisponivel": (total_ruim / observado) if observado else None,
    }


def tempo_de_recuperacao(condominio, desde, agora=None) -> dict:
    """Quanto tempo, em média, uma câmera levou para voltar depois de uma falha.

    Um intervalo de recuperação começa quando a câmera (ou o gravador dela) sai
    de "ok" e termina quando volta a "ok". Falhas ainda abertas no fim da janela
    não contam — não se mede a recuperação que não aconteceu.
    """
    agora = _agora(agora)
    recuperacoes = []
    for camera in cameras_do_condominio(condominio):
        estado = _estado_no_inicio(camera, desde)
        if estado is None:
            continue
        caiu_em = None
        for evento in _eventos_do_alvo(camera, desde, agora):
            if not _e_ok(evento.estado) and _e_ok(estado):
                caiu_em = evento.criado_em
            elif _e_ok(evento.estado) and not _e_ok(estado) and caiu_em is not None:
                recuperacoes.append((evento.criado_em - caiu_em).total_seconds())
                caiu_em = None
            estado = evento.estado
    media = sum(recuperacoes) / len(recuperacoes) if recuperacoes else None
    return {"recuperacoes": len(recuperacoes), "media_segundos": media}


def falhas_no_periodo(condominio, desde, agora=None, *, minimo=None) -> dict:
    """Quantas vezes cada câmera caiu na janela; e as que caíram de novo e de novo.

    Uma falha é uma transição de "ok" para "não ok". ``minimo`` separa as câmeras
    recorrentes: as que caíram ``minimo`` vezes ou mais no período.
    """
    agora = _agora(agora)
    por_camera = {}
    for camera in cameras_do_condominio(condominio):
        estado = _estado_no_inicio(camera, desde)
        if estado is None:
            continue
        quedas = 0
        for evento in _eventos_do_alvo(camera, desde, agora):
            if not _e_ok(evento.estado) and _e_ok(estado):
                quedas += 1
            estado = evento.estado
        if quedas:
            por_camera[camera.pk] = quedas
    total = sum(por_camera.values())
    recorrentes = []
    if minimo is not None:
        recorrentes = [
            camera
            for camera in cameras_do_condominio(condominio)
            if por_camera.get(camera.pk, 0) >= minimo
        ]
    return {"total": total, "por_camera": por_camera, "recorrentes": recorrentes}


def degradacao_persistente(condominio, *, agora=None, limite_min=None) -> list:
    """Câmeras com imagem degradada há tempo demais, pela política configurada."""
    from . import configuracao

    agora = _agora(agora)
    limite = limite_min if limite_min is not None else configuracao.degradada_limite_min()
    corte = agora - timedelta(minutes=limite)
    return [
        camera
        for camera in cameras_do_condominio(condominio)
        if camera.degradada_desde is not None and camera.degradada_desde <= corte
    ]


def cameras_sem_avaliacao(condominio) -> list:
    """Câmeras que o Vision não está avaliando: sem checagem ou fora da checagem.

    Não é o mesmo que "ok": é o que ainda não foi visto. Aparecem aqui para que a
    gestão saiba que a ausência delas não é saúde verificada.
    """
    return [
        camera
        for camera in cameras_do_condominio(condominio)
        if not camera.monitoramento_ativo or camera.ultima_checagem is None
    ]


def eventos_pendentes(condominio) -> int:
    """Alertas e sugestões ainda abertos — o que espera uma decisão da gestão."""
    return EventoVision.objects.filter(
        condominio=condominio,
        estado=EstadoDoEvento.ABERTO,
        tipo__in=[TipoDeEvento.ALERTA, TipoDeEvento.SUGESTAO],
    ).count()


def decisoes_sobre_sugestoes(condominio) -> dict:
    """O destino das sugestões: confirmadas (viraram demanda) e descartadas."""
    base = EventoVision.objects.filter(
        condominio=condominio, tipo=TipoDeEvento.SUGESTAO
    )
    confirmadas = base.filter(estado=EstadoDoEvento.CONFIRMADO)
    return {
        "confirmadas": confirmadas.count(),
        "descartadas": base.filter(estado=EstadoDoEvento.DESCARTADO).count(),
        "demandas_originadas": confirmadas.filter(demanda__isnull=False).count(),
    }


def janela_padrao(*, agora=None, dias=None):
    """A janela (início, fim) dos indicadores históricos."""
    agora = _agora(agora)
    dias = dias if dias is not None else JANELA_PADRAO_DIAS
    return agora - timedelta(days=dias), agora


__all__ = [
    "JANELA_PADRAO_DIAS",
    "cameras_do_condominio",
    "cameras_sem_avaliacao",
    "decisoes_sobre_sugestoes",
    "degradacao_persistente",
    "disponibilidade_por_gravador",
    "disponibilidade_por_local",
    "eventos_pendentes",
    "falhas_no_periodo",
    "janela_padrao",
    "resumo_de_cameras",
    "tempo_de_recuperacao",
    "tempo_indisponivel",
]
