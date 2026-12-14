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
import re
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.condominios import logo
from apps.core.paginacao import paginar_do_pedido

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

# O ícone de cada sistema (ficha) na segunda linha de chips.
ICONE_DA_FICHA = {
    Ficha.INCENDIO: "bxs-flame",
    Ficha.PREDIAL: "bx-buildings",
    Ficha.SPDA: "bx-bolt-circle",
    Ficha.GAS: "bx-gas-pump",
    Ficha.FACHADA: "bx-building",
    Ficha.GERAL: "bx-cog",
}

# Os quatro recortes da primeira linha de chips, na ordem em que aparecem.
RECORTES_DA_GRADE = (
    ("urgentes", "Urgentes", "bx-error-circle", "danger"),
    ("atencao", "Atenção", "bx-error", "warning"),
    ("resolvidos", "Resolvidos no mês", "bx-check-circle", "success"),
    ("nao_se_aplica", "Não se aplica", "bx-minus-circle", "muted"),
)

# As chaves válidas do recorte da primeira linha de chips.
CHAVES_DE_RECORTE = tuple(chave for chave, *_ in RECORTES_DA_GRADE)


@login_required
def painel(request):
    """A grade dos achados em vista: urgentes primeiro, o mais antigo na frente.

    O que a grade mostra vem do endereço: o recorte da primeira linha de chips
    (urgentes, atenção, resolvidos no mês, não se aplica), o sistema da segunda
    linha e a busca pelo texto do item. Sem recorte, mostra o que está aberto.
    """
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)
    ultima = servicos.ultima_inspecao(atual)
    ordem = ultima.ordem_ia if ultima else ()
    abertos = list(servicos.achados_abertos(atual, ordem))

    termo = (request.GET.get("q") or "").strip()
    recorte = _do_endereco(request, "filtro", CHAVES_DE_RECORTE)
    sistema = _do_endereco(request, "sistema", [valor for valor, _ in Ficha.choices])

    contadores = _contadores(atual, abertos)
    visiveis = _achados_visiveis(
        atual, abertos, recorte=recorte, sistema=sistema, termo=termo
    )
    pagina = paginar_do_pedido(visiveis, request.GET)
    rede = servicos.rede_dos_achados(atual, pagina)

    contexto = {
        "condominios": condominios,
        "condominio_atual": atual,
        "logo_do_condominio": logo.endereco(atual),
        "mostrar_seletor": condominios.count() > 1,
        "pode_gerenciar": pode_gerenciar_inspecao(request.user, atual),
        "ultima": ultima,
        "ultima_em_texto": _quando(ultima.iniciada_em) if ultima else "",
        "resumo_ia": ultima.resumo_ia if ultima else "",
        "perguntas_ia": ultima.perguntas_ia if ultima else [],
        "falha_ia": bool(ultima and ultima.erro_ia),
        "contadores": contadores,
        "chips": _chips_do_recorte(request, contadores, recorte),
        "chips_de_sistema": _chips_de_sistema(request, abertos, recorte, sistema),
        "termo": termo,
        "recorte": recorte,
        "sistema": sistema,
        "listagem_chip_limpar_url": _limpar_url(request) if (recorte or sistema) else "",
        "achados": [_achado_para_tela(achado, rede.get(achado.pk)) for achado in pagina],
        "pagina_achados": pagina,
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


def _achados_visiveis(condominio, abertos, *, recorte="", sistema="", termo=""):
    """O que a grade mostra: o recorte dos chips, o sistema e a busca, na ordem.

    Sem recorte, é o que está aberto. Com "resolvidos" ou "não se aplica", a
    fonte deixa de ser os abertos e passa a ser a própria situação. A ordem é a
    que a lista promete: urgente antes de atenção e, na mesma gravidade, o mais
    antigo primeiro — a data do achado é a referência, não o relógio de hoje.
    """
    if recorte == "resolvidos":
        base = list(_resolvidos_no_mes(condominio))
    elif recorte == "nao_se_aplica":
        base = list(
            AchadoInspecao.objects.filter(
                condominio=condominio, situacao=SituacaoAchado.NAO_SE_A_PLICA
            ).select_related("demanda")
        )
    else:
        base = list(abertos)
        if recorte == "urgentes":
            base = [achado for achado in base if achado.gravidade == Gravidade.URGENTE]
        elif recorte == "atencao":
            base = [achado for achado in base if achado.gravidade == Gravidade.ATENCAO]

    if sistema:
        base = [achado for achado in base if achado.ficha == sistema]
    if termo:
        alvo = termo.lower()
        base = [
            achado
            for achado in base
            if alvo in (achado.titulo or "").lower()
            or alvo in (achado.motivo or "").lower()
        ]
    return sorted(
        base,
        key=lambda achado: (
            regras.PESO_DA_GRAVIDADE.get(achado.gravidade, 3),
            achado.primeira_vez_em,
        ),
    )


def _resolvidos_no_mes(condominio):
    """Os achados resolvidos desde o dia 1º deste mês."""
    from django.utils import timezone

    agora = timezone.localtime()
    inicio = agora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return AchadoInspecao.objects.filter(
        condominio=condominio,
        situacao=SituacaoAchado.RESOLVIDO,
        resolvido_em__gte=inicio,
    ).select_related("demanda")


def _chips_do_recorte(request, contadores, ativo) -> list[dict]:
    """A primeira linha de chips: os quatro números, cada um clicável."""
    return [
        {
            "chave": chave,
            "titulo": titulo,
            "icone": icone,
            "tom": tom,
            "total": contadores[chave],
            "ativo": ativo == chave,
            "url": _url_com(
                request, filtro=None if ativo == chave else chave, sistema=None
            ),
        }
        for chave, titulo, icone, tom in RECORTES_DA_GRADE
    ]


def _chips_de_sistema(request, abertos, recorte, ativo) -> list[dict]:
    """A segunda linha de chips: só os sistemas que têm item, com o contador.

    O contador acompanha o recorte da primeira linha — com "Urgentes" ativo, o
    número de cada sistema é o de urgentes dele. Sobre "resolvidos" e "não se
    aplica" não há sistema a oferecer, e a linha não aparece.
    """
    if recorte in ("resolvidos", "nao_se_aplica"):
        return []
    base = abertos
    if recorte == "urgentes":
        base = [achado for achado in base if achado.gravidade == Gravidade.URGENTE]
    elif recorte == "atencao":
        base = [achado for achado in base if achado.gravidade == Gravidade.ATENCAO]

    contagem: dict[str, int] = {}
    for achado in base:
        contagem[achado.ficha] = contagem.get(achado.ficha, 0) + 1

    chips = []
    for ficha in regras.ORDEM_DAS_FICHAS:
        total = contagem.get(ficha, 0)
        if not total:
            continue
        chips.append(
            {
                "chave": ficha,
                "titulo": dict(Ficha.choices).get(ficha, ficha),
                "icone": ICONE_DA_FICHA.get(ficha, "bx-cube"),
                "tom": "muted",
                "total": total,
                "ativo": ativo == ficha,
                "url": _url_com(request, sistema=None if ativo == ficha else ficha),
            }
        )
    return chips


def _achado_para_tela(achado, rede=None) -> dict:
    """Um achado como a linha da grade o lê, com as suas ações.

    ``rede`` é o que a rede do prédio diz do achado, quando há: a frase do que
    para e a contagem de unidades, e/ou os nomes das causas prováveis. Sem
    ligação, chega vazio e a linha não muda.
    """
    titulo = achado.titulo or ""
    situacao_rotulo, tom = _situacao_do_achado(achado)
    return {
        "pk": achado.pk,
        "titulo": titulo,
        "titulo_curto": _titulo_curto(titulo),
        "motivo": achado.motivo,
        "sistema": dict(Ficha.choices).get(achado.ficha, achado.ficha),
        "situacao_rotulo": situacao_rotulo,
        "tom": tom,
        "desde": _quando(achado.primeira_vez_em, com_hora=False),
        "pode_agir": achado.situacao == SituacaoAchado.ABERTO,
        "demanda": achado.demanda_id,
        "rede": rede,
        "url_demanda": (
            reverse("demandas:detalhe", args=[achado.demanda_id])
            if achado.demanda_id
            else reverse("inspecao:abrir_demanda", args=[achado.pk])
        ),
        "url_nao_se_aplica": reverse("inspecao:nao_se_aplica", args=[achado.pk]),
        "pode_anexar": achado.objeto_tipo == "tipo_documento",
        "url_anexar": _destino_do_documento(achado),
    }


def _situacao_do_achado(achado) -> tuple[str, str]:
    """O rótulo e o tom da etiqueta de situação: a gravidade, ou o desfecho."""
    if achado.situacao == SituacaoAchado.RESOLVIDO:
        return "Resolvido", "success"
    if achado.situacao == SituacaoAchado.NAO_SE_APLICA:
        return "Não se aplica", "muted"
    return (
        dict(Gravidade.choices).get(achado.gravidade, achado.gravidade),
        TOM_POR_GRAVIDADE.get(achado.gravidade, "secondary"),
    )


# A lista comprida de locais no título de um achado de equipamento: o nome do
# item, os primeiros locais, o "e mais N" e a cauda do motivo.
_RE_DE_LOCAIS_LONGOS = re.compile(
    r"^(?P<nome>.+?)\s+—\s+(?P<lista>[^:]+?)\s+e mais\s+(?P<resto>\d+)(?P<cauda>\s*:.*)?$"
)


def _titulo_curto(titulo: str) -> str:
    """Abrevia a lista comprida de locais no item da grade.

    "Alarmes — 10º, 11º, 12º, 13º e mais 17: sem manutenção preventiva" vira
    "Alarmes — 21 andares/locais". O título inteiro continua no tooltip da
    coluna; o que a grade corta é só o que ela mostra de relance.
    """
    casado = _RE_DE_LOCAIS_LONGOS.match(titulo or "")
    if not casado:
        return titulo
    itens = [parte for parte in casado.group("lista").split(",") if parte.strip()]
    total = len(itens) + int(casado.group("resto"))
    return f"{casado.group('nome')} — {total} andares/locais"


def _do_endereco(request, nome, aceitos) -> str:
    """Um filtro do endereço, aceito só se estiver na lista prevista."""
    escolhido = (request.GET.get(nome) or "").strip()
    return escolhido if escolhido in aceitos else ""


def _url_com(request, **mudancas) -> str:
    """O endereço da tela com um filtro trocado — e sempre na primeira página.

    Trocar o recorte não pode guardar a página em que a pessoa estava: o novo
    recorte tem outro tanto de linhas, e continuar na página 4 mostraria o que
    ninguém pediu.
    """
    parametros = request.GET.copy()
    for chave, valor in mudancas.items():
        if valor is None:
            parametros.pop(chave, None)
        else:
            parametros[chave] = valor
    parametros.pop("page", None)
    consulta = parametros.urlencode()
    endereco = reverse("inspecao:painel")
    return f"{endereco}?{consulta}" if consulta else endereco


def _limpar_url(request) -> str:
    """O endereço sem recorte, sem sistema e sem busca."""
    return _url_com(request, filtro=None, sistema=None, q=None)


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
