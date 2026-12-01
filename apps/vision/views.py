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

from .constants import EstadoCamera
from .models import ConfiguracaoCamera, ConfiguracaoGravador
from .permissoes import (
    condominios_para_ver,
    pode_alterar_camera,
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
