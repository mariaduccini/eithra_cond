"""A tela do Inspetor do prédio.

O que as regras acharam, por ficha e por gravidade, numa lista só. A tela não
decide o que é achado nem a gravidade — isso vem das regras; ela apenas mostra,
deixa rodar a conferência de novo e tomar as três decisões possíveis sobre um
achado: abrir a demanda, anexar o documento que faltava ou dizer que aquilo não
se aplica àquele prédio.

A IA local, quando existe, escreve o resumo e as perguntas numa faixa discreta.
Ela nunca decide — o resumo é texto de apoio, e a ordem que ela propõe vale
apenas dentro da mesma gravidade.

A autorização mora no domínio (``permissoes``): quem não responde pela inspeção
recebe 403 ao tentar agir, e quem não a acompanha em condomínio nenhum recebe a
mesma recusa. Esconder o botão na tela não substitui a checagem.
"""
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.condominios import logo

from . import regras, servicos
from .models import (
    AchadoInspecao,
    Ficha,
    Gravidade,
    OrigemInspecao,
    SituacaoAchado,
)
from .permissoes import condominios_para_ver, pode_gerenciar_inspecao

# Como cada gravidade aparece na lista: o tom do selo.
TOM_POR_GRAVIDADE = {
    Gravidade.URGENTE: "danger",
    Gravidade.ATENCAO: "warning",
    Gravidade.INFO: "info",
}


@login_required
def painel(request):
    """A lista de achados do condomínio em vista, urgentes primeiro."""
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)
    ultima = servicos.ultima_inspecao(atual)
    ordem = ultima.ordem_ia if ultima else ()
    abertos = servicos.achados_abertos(atual, ordem)

    contexto = {
        "condominios": condominios,
        "condominio_atual": atual,
        "logo_do_condominio": logo.endereco(atual),
        "mostrar_seletor": condominios.count() > 1,
        "pode_gerenciar": pode_gerenciar_inspecao(request.user, atual),
        "ultima": ultima,
        "ultima_em_texto": _quando(ultima.iniciada_em) if ultima else "",
        "secoes": _secoes(abertos),
        "contadores": _contadores(atual, abertos),
        "resumo_ia": ultima.resumo_ia if ultima else "",
        "perguntas_ia": ultima.perguntas_ia if ultima else [],
        "falha_ia": bool(ultima and ultima.erro_ia),
    }
    return render(request, "pages/inspecao/painel.html", contexto)


@login_required
@require_POST
def inspecionar_agora(request):
    """Roda a conferência de novo pelas regras — sem IA, na mão."""
    atual = _condominio_para_gerenciar(request)
    servicos.inspecionar(atual, origem=OrigemInspecao.MANUAL)
    messages.success(request, "Conferência feita pelas regras.")
    return redirect(_destino(atual))


@login_required
@require_POST
def nao_se_aplica(request, pk):
    """Diz que o achado não se aplica a este prédio — com uma justificativa."""
    atual = _condominio_para_gerenciar(request)
    achado = _obter_ou_404(AchadoInspecao.objects.filter(condominio=atual), pk)

    justificativa = (request.POST.get("justificativa") or "").strip()
    if not justificativa:
        messages.error(request, "Escreva por que este achado não se aplica.")
        return redirect(_destino(atual))

    servicos.marcar_nao_se_aplica(achado=achado, justificativa=justificativa)
    messages.success(request, "Achado marcado como não se aplica.")
    return redirect(_destino(atual))


@login_required
@require_POST
def abrir_demanda(request, pk):
    """Abre uma demanda a partir do achado e leva direto a ela."""
    atual = _condominio_para_gerenciar(request)
    achado = _obter_ou_404(AchadoInspecao.objects.filter(condominio=atual), pk)

    if achado.demanda_id:
        return redirect("demandas:detalhe", pk=achado.demanda_id)

    demanda = servicos.abrir_demanda(achado=achado, usuario=request.user)
    messages.success(request, "Demanda aberta a partir do achado.")
    return redirect("demandas:detalhe", pk=demanda.pk)


# -- Montagem da tela -----------------------------------------------------------


def _secoes(achados) -> list[dict]:
    """Agrupa os achados por ficha, na ordem em que a ficha é lida.

    Dentro de cada ficha, a ordem é a da lista: urgente primeiro e, na mesma
    gravidade, a ordem que a IA propôs.
    """
    secoes = []
    for ficha in regras.ORDEM_DAS_FICHAS:
        itens = [achado for achado in achados if achado.ficha == ficha]
        if not itens:
            continue
        secoes.append(
            {
                "ficha": ficha,
                "rotulo": dict(Ficha.choices).get(ficha, ficha),
                "achados": [_achado_para_tela(achado) for achado in itens],
            }
        )
    return secoes


def _achado_para_tela(achado) -> dict:
    """Um achado como a linha da lista o lê, com as suas ações."""
    return {
        "pk": achado.pk,
        "titulo": achado.titulo,
        "motivo": achado.motivo,
        "gravidade": achado.gravidade,
        "gravidade_rotulo": dict(Gravidade.choices).get(achado.gravidade, achado.gravidade),
        "tom": TOM_POR_GRAVIDADE.get(achado.gravidade, "secondary"),
        "desde": _quando(achado.primeira_vez_em, com_hora=False),
        "demanda": achado.demanda_id,
        "url_demanda": (
            reverse("demandas:detalhe", args=[achado.demanda_id])
            if achado.demanda_id
            else reverse("inspecao:abrir_demanda", args=[achado.pk])
        ),
        "url_nao_se_aplica": reverse("inspecao:nao_se_aplica", args=[achado.pk]),
        "pode_anexar": achado.objeto_tipo == "tipo_documento",
        "url_anexar": _destino_do_documento(achado),
    }


def _destino_do_documento(achado) -> str:
    """Onde o cadastro de documento abre já com o tipo do achado escolhido."""
    if achado.objeto_tipo != "tipo_documento":
        return reverse("governanca:documentos")
    return (
        f"{reverse('governanca:documentos')}"
        f"?condominio={achado.condominio_id}&abrir=criar&tipo={achado.objeto_id}"
    )


def _contadores(condominio, abertos) -> dict:
    """Os números dos chips: urgentes, atenção, resolvidos no mês e não se aplica."""
    from django.utils import timezone

    agora = timezone.localtime()
    inicio_do_mes = agora.replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    return {
        "urgentes": sum(1 for a in abertos if a.gravidade == Gravidade.URGENTE),
        "atencao": sum(1 for a in abertos if a.gravidade == Gravidade.ATENCAO),
        "resolvidos": AchadoInspecao.objects.filter(
            condominio=condominio,
            situacao=SituacaoAchado.RESOLVIDO,
            resolvido_em__gte=inicio_do_mes,
        ).count(),
        "nao_se_aplica": AchadoInspecao.objects.filter(
            condominio=condominio, situacao=SituacaoAchado.NAO_SE_APLICA
        ).count(),
    }


def _quando(momento, *, com_hora: bool = True) -> str:
    """Uma data do sistema como a tela a mostra, no fuso local."""
    from django.utils import timezone

    if momento is None:
        return ""
    local = timezone.localtime(momento)
    return f"{local:%d/%m às %H:%M}" if com_hora else f"{local:%d/%m}"


# -- Autorização e contexto -----------------------------------------------------


def _condominios_para_ver(request):
    """Condomínios cuja inspeção esta pessoa acompanha, ou a recusa devida.

    Quem não acompanha a inspeção em condomínio nenhum recebe 403 — a tela não
    é oferecida a morador nem a porteiro.
    """
    condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise PermissionDenied(
            "Esta pessoa não acompanha a inspeção do prédio."
        )
    return condominios


def _condominio_atual(request, condominios):
    """Qual condomínio a tela mostra agora.

    Com um só, é ele. Com vários, vale o escolhido no endereço — sempre
    conferido contra a lista autorizada, nunca aceito pelo que diz. Sem escolha,
    o primeiro da lista.
    """
    escolhido = request.POST.get("condominio") or request.GET.get("condominio")
    if not escolhido:
        return condominios.first()
    if not _eh_uuid(escolhido):
        raise Http404("Condomínio não encontrado.")
    return _obter_ou_404(condominios, escolhido)


def _condominio_para_gerenciar(request):
    """O condomínio em que esta pessoa responde pela inspeção, ou a recusa devida."""
    visualizaveis = _condominios_para_ver(request)
    atual = _condominio_atual(request, visualizaveis)
    if not pode_gerenciar_inspecao(request.user, atual):
        raise PermissionDenied(
            "Esta pessoa não responde pela inspeção deste condomínio."
        )
    return atual


def _obter_ou_404(queryset, pk):
    """Resolve um registro pela chave, ou 404 — inclusive se a chave vier torta."""
    try:
        return get_object_or_404(queryset, pk=pk)
    except (ValidationError, ValueError, TypeError):
        raise Http404("Registro não encontrado.") from None


def _eh_uuid(valor) -> bool:
    """Diz se o valor recebido pode ser uma chave de registro."""
    try:
        uuid.UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return False
    return True


def _destino(condominio) -> str:
    """Volta para a tela preservando o condomínio em vista."""
    return f"{reverse('inspecao:painel')}?condominio={condominio.pk}"
