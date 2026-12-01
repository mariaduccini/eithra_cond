"""A tela do Eithra Vision: as câmeras e o estado delas.

É uma tela de leitura com duas decisões pequenas — em que local cada câmera
está e se ela é crítica —, e nada de vídeo nesta fase. O que a síndica precisa
ver de relance é se a imagem está chegando; o resto (a imagem em si, a análise
com IA) vem depois.

A autorização é decidida no backend pelo vínculo ativo: quem não enxerga o
Vision em nenhum condomínio recebe 403 — inclusive o morador. Esconder o item
de menu não substitui a checagem da view.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.cadastros.models import LocalOperacional
from apps.condominios.models import Condominio

from . import indicadores as medidas
from .constants import EstadoCamera
from .eventos import (
    ErroDeEvento,
    confirmar_sugestao,
    descartar_sugestao,
    listar_atencao,
)
from .forms import FormularioDeCamera, FormularioDeRegra
from .models import (
    ConfiguracaoCamera,
    ConfiguracaoGravador,
    EventoDeDisponibilidade,
    EventoVision,
    RegraOperacional,
)
from .permissoes import (
    condominios_para_ver,
    pode_alterar_camera,
    pode_decidir_evento,
)


def _condominios_para_ver(request):
    """Condomínios cujas câmeras esta pessoa consulta, ou 403.

    Diferente dos cadastros, aqui a resposta é 403 e não 404: a visão é
    infraestrutura do condomínio, e não há versão recortada dela para o morador.
    """
    condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise PermissionDenied("Esta pessoa não acompanha as câmeras deste condomínio.")
    return condominios


def _condominio_atual(request, condominios) -> Condominio:
    """Qual condomínio a tela mostra agora, sempre conferido contra os autorizados."""
    escolhido = request.POST.get("condominio") or request.GET.get("condominio")
    if not escolhido:
        return condominios.first()
    try:
        return condominios.get(pk=escolhido)
    except (Condominio.DoesNotExist, ValueError, TypeError):
        raise Http404("Condomínio não encontrado.")


@login_required
def visao_geral(request):
    """A porta de entrada do Vision: o que está bem, o que pede olhar e onde ir.

    Reúne num só lugar o resumo das câmeras, o que está na atenção e as últimas
    mudanças de estado. Não é menu novo: é a área que organiza as demais, com
    atalhos para câmeras, atenção, regras e histórico.
    """
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)

    lista = list(
        ConfiguracaoCamera.objects.filter(gravador__equipamento__condominio=atual)
    )
    total = len(lista)
    ok = sum(1 for camera in lista if camera.estado == EstadoCamera.OK)
    atencao = listar_atencao(atual)
    historico = (
        EventoDeDisponibilidade.objects.filter(condominio=atual)
        .select_related("camera__equipamento", "gravador__equipamento")
        .order_by("-criado_em")[:8]
    )
    contexto = {
        "condominios": condominios,
        "condominio_atual": atual,
        "mostrar_seletor": condominios.count() > 1,
        "resumo": {
            "total": total,
            "ok": ok,
            "com_problema": total - ok,
            "atencao": atencao.count(),
            "regras": RegraOperacional.objects.filter(condominio=atual).count(),
        },
        "historico": historico,
    }
    return render(request, "pages/vision/visao_geral.html", contexto)


@login_required
def historico(request):
    """O que mudou no tempo: as transições de estado de gravadores e câmeras."""
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)

    eventos = (
        EventoDeDisponibilidade.objects.filter(condominio=atual)
        .select_related("camera__equipamento", "gravador__equipamento")
        .order_by("-criado_em")[:200]
    )
    contexto = {
        "condominios": condominios,
        "condominio_atual": atual,
        "mostrar_seletor": condominios.count() > 1,
        "eventos": list(eventos),
        "endereco_volta": _endereco_de_volta(atual),
    }
    return render(request, "pages/vision/historico.html", contexto)


@login_required
def indicadores(request):
    """Os números do Vision, com a fórmula e o denominador à vista.

    Nada é medido por fora: tudo sai das tabelas que o próprio Vision mantém. O
    cuidado central é o "sem avaliação" — a câmera que o Vision não chegou a
    olhar não entra na conta como se estivesse bem; ela aparece à parte, e a
    disponibilidade fica "não confirmada" em vez de 100%.
    """
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)
    desde, agora = medidas.janela_padrao()
    tempo = medidas.tempo_indisponivel(atual, desde, agora)
    recuperacao = medidas.tempo_de_recuperacao(atual, desde, agora)

    contexto = {
        "condominios": condominios,
        "condominio_atual": atual,
        "mostrar_seletor": condominios.count() > 1,
        "resumo": medidas.resumo_de_cameras(atual),
        "por_gravador": medidas.disponibilidade_por_gravador(atual),
        "por_local": medidas.disponibilidade_por_local(atual),
        "sem_avaliacao": medidas.cameras_sem_avaliacao(atual),
        "tempo": tempo,
        "recuperacao": recuperacao,
        "falhas": medidas.falhas_no_periodo(atual, desde, agora),
        "degradadas": medidas.degradacao_persistente(atual, agora=agora),
        "pendentes": medidas.eventos_pendentes(atual),
        "decisoes": medidas.decisoes_sobre_sugestoes(atual),
        "janela_dias": medidas.JANELA_PADRAO_DIAS,
        "indisponivel_texto": _duracao(tempo["segundos_indisponivel"]),
        "recuperacao_texto": _duracao(recuperacao["media_segundos"]),
        "endereco_voltando": _endereco_de_volta(atual),
    }
    return render(request, "pages/vision/indicadores.html", contexto)


def _duracao(segundos):
    """Segundos em texto curto — "3 h 12 min", "45 min", "12 s". Sem valor, vazio."""
    if segundos is None:
        return None
    segundos = int(round(segundos))
    horas, resto = divmod(segundos, 3600)
    minutos = resto // 60
    if horas:
        return f"{horas} h {minutos} min"
    if minutos:
        return f"{minutos} min"
    return f"{segundos} s"


@login_required
def cameras(request):
    """Lista as câmeras do condomínio em vista, com o estado de cada uma."""
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)

    gravadores = list(
        ConfiguracaoGravador.objects.filter(equipamento__condominio=atual)
        .select_related("equipamento")
        .order_by("equipamento__nome")
    )
    lista = list(
        ConfiguracaoCamera.objects.filter(gravador__in=gravadores)
        .select_related(
            "equipamento",
            "equipamento__local",
            "gravador",
            "gravador__equipamento",
        )
        .order_by("gravador__equipamento__nome", "canal")
    )

    total = len(lista)
    ok = sum(1 for camera in lista if camera.estado == EstadoCamera.OK)

    por_gravador = {}
    for camera in lista:
        por_gravador.setdefault(camera.gravador_id, []).append(camera)
    grupos = [
        {"gravador": gravador, "cameras": por_gravador.get(gravador.pk, [])}
        for gravador in gravadores
    ]

    contexto = {
        "condominios": condominios,
        "condominio_atual": atual,
        "mostrar_seletor": condominios.count() > 1,
        "grupos": grupos,
        "locais": LocalOperacional.objects.filter(
            condominio=atual, ativo=True
        ).order_by("nome"),
        "resumo": {
            "total": total,
            "ok": ok,
            "com_problema": total - ok,
        },
        "endereco_voltando": _endereco_de_volta(atual),
    }
    return render(request, "pages/vision/cameras.html", contexto)


@login_required
def atencao(request):
    """O que a análise viu e ainda pede o olhar da gestão.

    Alertas e sugestões abertos do condomínio em vista, do mais recente para o
    mais antigo. Cada linha oferece a decisão — confirmar, o que cria a demanda
    pelo caminho de sempre, ou descartar. Nada aqui acontece sozinho: o Vision
    propõe, a pessoa decide.
    """
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)

    lista = list(listar_atencao(atual)[:100])
    contexto = {
        "condominios": condominios,
        "condominio_atual": atual,
        "mostrar_seletor": condominios.count() > 1,
        "eventos": lista,
        "endereco_voltando": _endereco_de_volta(atual),
    }
    return render(request, "pages/vision/atencao.html", contexto)


@login_required
def configurar_camera(request, pk):
    """Configura uma câmera já descoberta — nome, local, finalidade e vigia.

    Não cria nem apaga equipamento: só ajusta o que é próprio da visão. A
    validação é do formulário, no backend; uma configuração incoerente — como
    análise ligada sem finalidade — é recusada e nada começa a analisar.
    """
    camera = _camera_autorizada(request, pk)

    if request.method == "POST":
        formulario = FormularioDeCamera(request.POST, camera=camera)
        if formulario.is_valid():
            formulario.salvar(camera)
            messages.success(request, "Configuração da câmera atualizada.")
            return redirect(_endereco_de_volta(camera.condominio))
    else:
        formulario = FormularioDeCamera(camera=camera)

    contexto = {
        "condominio_atual": camera.condominio,
        "camera": camera,
        "formulario": formulario,
        "regras": _regras_que_valem_para(camera),
        "endereco_voltando": _endereco_de_volta(camera.condominio),
    }
    return render(request, "pages/vision/camera.html", contexto)


def _regras_que_valem_para(camera):
    """As regras do condomínio que podem valer para esta câmera, para leitura."""
    return list(RegraOperacional.objects.filter(condominio=camera.condominio))


@login_required
def regras(request):
    """As regras operacionais do condomínio: criar, ajustar e ligar.

    A regra diz quando o que foi visto vira algo que a gestão precisa olhar.
    Quem cria não liga de uma vez: a regra nasce desligada, e a ativação é uma
    decisão à parte. É o que impede uma regra experimental de passar a valer sem
    revisão. A associação às câmeras é pela finalidade delas, não por lista.
    """
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)

    editando = None
    escolhida = request.GET.get("regra")
    if escolhida:
        editando = get_object_or_404(
            RegraOperacional, pk=escolhida, condominio=atual
        )

    contexto = _contexto_de_regras(atual, condominios, FormularioDeRegra(regra=editando), editando)
    return render(request, "pages/vision/regras.html", contexto)


@require_POST
def salvar_regra(request, pk=None):
    """Cria ou ajusta uma regra. Na criação ela continua desligada."""
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)

    regra = None
    if pk is not None:
        regra = get_object_or_404(RegraOperacional, pk=pk, condominio=atual)

    formulario = FormularioDeRegra(request.POST, regra=regra)
    if formulario.is_valid():
        formulario.salvar(atual, request.user)
        messages.success(
            request,
            "Regra salva. Ela continua desligada até ser ativada na lista.",
        )
        return redirect(_endereco_de_regras(atual))

    contexto = _contexto_de_regras(atual, condominios, formulario, regra)
    return render(request, "pages/vision/regras.html", contexto)


@require_POST
def alternar_regra(request, pk):
    """Liga ou desliga a regra. É a decisão que faz a regra valer de verdade."""
    condominios = _condominios_para_ver(request)
    regra = get_object_or_404(
        RegraOperacional, pk=pk, condominio__in=condominios
    )
    regra.ativa = not regra.ativa
    regra.atualizado_por = request.user
    regra.save(update_fields=["ativa", "atualizado_por", "atualizado_em"])
    messages.success(
        request, "Regra ativada." if regra.ativa else "Regra desligada."
    )
    return redirect(_endereco_de_regras(regra.condominio))


def _contexto_de_regras(condominio, condominios, formulario, editando):
    """O contexto da tela de regras, tanto na lista quanto depois de um erro."""
    return {
        "condominios": condominios,
        "condominio_atual": condominio,
        "mostrar_seletor": condominios.count() > 1,
        "regras": list(RegraOperacional.objects.filter(condominio=condominio)),
        "formulario": formulario,
        "editando": editando,
        "endereco_voltando": _endereco_de_volta(condominio),
    }


@require_POST
def definir_local(request, pk):
    """Liga a câmera a um local operacional, ou desliga de todos.

    É a decisão que a síndica toma depois da descoberta: o canal descoberto não
    sabe onde fica a câmera, e é ela quem diz. O local pertence ao condomínio da
    câmera; escolher o de outro condomínio é recusado pelo próprio filtro.
    """
    camera = _camera_autorizada(request, pk)
    escolhido = (request.POST.get("local") or "").strip()

    if escolhido:
        local = LocalOperacional.objects.filter(
            condominio=camera.condominio, pk=escolhido
        ).first()
        if local is None:
            raise Http404("Local não encontrado.")
    else:
        local = None

    equipamento = camera.equipamento
    equipamento.local = local
    equipamento.save()
    messages.success(request, "Local atualizado.")
    return redirect(_endereco_de_volta(camera.condominio))


@require_POST
def alternar_critica(request, pk):
    """Liga e desliga a marca "crítica" da câmera, no toque."""
    camera = _camera_autorizada(request, pk)
    camera.critica = not camera.critica
    camera.save(update_fields=["critica", "atualizado_em"])
    return redirect(_endereco_de_volta(camera.condominio))


@require_POST
def confirmar_evento(request, pk):
    """A gestão confirmou: a sugestão vira demanda pelo fluxo de sempre."""
    evento = _evento_autorizado(request, pk)
    try:
        confirmar_sugestao(evento, request.user)
    except ErroDeEvento as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Demanda criada a partir da sugestão.")
    return redirect(_endereco_de_volta(evento.condominio))


@require_POST
def descartar_evento(request, pk):
    """A gestão olhou e não é chamado: o evento sai da lista, sem demanda."""
    evento = _evento_autorizado(request, pk)
    try:
        descartar_sugestao(evento, request.user)
    except ErroDeEvento as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Evento descartado.")
    return redirect(_endereco_de_volta(evento.condominio))


def _evento_autorizado(request, pk) -> EventoVision:
    """O evento pedido, se a pessoa pode decidir sobre ele. Sem permissão, 403."""
    evento = get_object_or_404(
        EventoVision.objects.select_related(
            "camera",
            "camera__equipamento",
            "gravador",
            "gravador__equipamento",
        ),
        pk=pk,
    )
    if not pode_decidir_evento(request.user, evento):
        raise PermissionDenied(
            "Esta pessoa não decide sobre os eventos deste condomínio."
        )
    return evento


def _camera_autorizada(request, pk) -> ConfiguracaoCamera:
    """A câmera pedida, se a pessoa pode alterá-la. Sem permissão, 403."""
    camera = get_object_or_404(
        ConfiguracaoCamera.objects.select_related(
            "equipamento", "gravador", "gravador__equipamento"
        ),
        pk=pk,
    )
    if not pode_alterar_camera(request.user, camera):
        raise PermissionDenied("Esta pessoa não altera as câmeras deste condomínio.")
    return camera


def _endereco_de_volta(condominio) -> str:
    endereco = reverse("vision:cameras")
    if condominio is None:
        return endereco
    return f"{endereco}?condominio={condominio.pk}"


def _endereco_de_regras(condominio) -> str:
    endereco = reverse("vision:regras")
    if condominio is None:
        return endereco
    return f"{endereco}?condominio={condominio.pk}"
