"""Telas da governança.

Contrato, garantia e documento são obrigações com prazo. A tela responde a três
perguntas: o que o condomínio assumiu, o que disso está para vencer e o que cada
obrigação cobre. Nada é guardado como estado — vencido, vencendo e em vigor são
lidos do prazo na hora, e por isso a lista nunca mostra uma situação atrasada.

Os catálogos de tipos continuam ligados a quem os usa, mas a navegação até eles
agora passa por "Tipos e categorias". O tipo não ganhou vida própria; ele só
deixou de disputar atenção com a ação principal das listas de contratos e
documentos.

A autorização é decidida no backend, sempre a partir do vínculo ativo da pessoa
com o condomínio. Quem não enxerga o módulo não é avisado de que a tela existe:
a resposta é 404. Quem enxerga e não responde pelo cadastro é recusado com 403 —
a existência já é legítima para essa pessoa, a decisão não é. A regra da
garantia que precisa dizer o que cobre é do domínio, e a tela apenas mostra, em
linguagem humana, o motivo da recusa.
"""
import uuid
import json
import re
import types
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db.models import Exists, OuterRef, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.views.decorators.http import require_POST

from apps.cadastros.models import Fornecedor, LocalOperacional
from apps.comunidade.models import Pessoa, Unidade
from apps.condominios import logo
from apps.condominios.acesso import condominios_com_papel, condominios_do_usuario
from apps.core import audio
from apps.core.paginacao import paginar_do_pedido
from apps.core.storage import ErroDeStorage
from apps.demandas.constants import StatusDemanda
from apps.demandas.models import Demanda
from apps.manutencoes.models import Manutencao
from apps.balancos.normalizadores import chave_de_comparacao, sem_acento

from . import (
    acervo,
    arquivos,
    assembleia,
    assembleia_dinheiro,
    assembleia_mes,
    atas,
    convencao,
    importacao,
    leitura_validade,
    propostas_tela,
    services,
)
from .constants import (
    TOM_POR_SITUACAO_ITEM,
    DISCIPLINAS_TECNICAS,
    ClasseProjeto,
    FonteDaAprovacao,
    FonteDoValor,
    GravidadeDaOcorrencia,
    ItemDoRegimento,
    MedidaDaOcorrencia,
    OrigemDaOcorrencia,
    OrigemDoPrazo,
    RateioItemAta,
    SituacaoAta,
    SituacaoImportacaoAta,
    SituacaoItemAta,
    SituacaoVigencia,
    StatusProjeto,
    TipoAta,
    TipoItemAta,
    TipoItemProjeto,
    VotacaoItemAta,
)
from .forms import (
    AtaForm,
    ContratoForm,
    DocumentoForm,
    GarantiaForm,
    ItemAtaForm,
    PranchaForm,
    ProjetoForm,
    ProjetoItemForm,
    TipoContratoForm,
    TipoDocumentoForm,
)
from .models import (
    ArquivoDocumento,
    Ata,
    ContratoFornecedor,
    DocumentoOperacional,
    Garantia,
    HistoricoItemAta,
    ImportacaoAta,
    ItemAta,
    ItemDePauta,
    OcorrenciaRegimento,
    Projeto,
    ProjetoDemanda,
    ProjetoItem,
    ProcuracaoAssembleia,
    PropostaFornecedor,
    QuorumDaPauta,
    RegrasDaConvencao,
    TipoContrato,
    TipoDocumento,
    TipoItemDePauta,
    UnidadeEmAtraso,
    VinculoDocumentoTecnico,
    _sem_cpf,
)
from .permissoes import (
    PAPEIS_QUE_VEEM_ACERVO,
    condominios_do_acervo,
    condominios_para_operar,
    condominios_para_ver,
    pode_contratar,
    pode_editar_atas,
    pode_gerenciar_acervo,
    pode_gerenciar_tipos,
    pode_operar,
    pode_ver_acervo,
    pode_ver_governanca,
)
from .vencimentos import agrupar_por_faixa, coletar_vencimentos

# Como cada situação de vigência aparece escrita na tela.
ROTULO_POR_SITUACAO = dict(SituacaoVigencia.choices)

# Como cada situação de projeto aparece na tela: o tom do selo e o ícone do
# toque que faz a entrega andar.
TOM_POR_STATUS_PROJETO = {
    StatusProjeto.EM_ESTUDO: "info",
    StatusProjeto.EM_ANDAMENTO: "primary",
    StatusProjeto.AGUARDANDO: "warning",
    StatusProjeto.CONCLUIDO: "success",
    StatusProjeto.CANCELADO: "secondary",
}
ICONE_POR_STATUS_PROJETO = {
    StatusProjeto.AGUARDANDO: "bx-time",
    StatusProjeto.EM_ESTUDO: "bx-search",
    StatusProjeto.EM_ANDAMENTO: "bx-loader-circle",
    StatusProjeto.CONCLUIDO: "bx-check-circle",
    StatusProjeto.CANCELADO: "bx-x-circle",
}


# -- Contratos ------------------------------------------------------------------


@login_required
def contratos(request):
    """Os contratos do condomínio em vista, do prazo mais próximo ao mais distante."""
    return _render_contratos(request)


@login_required
@require_POST
def criar_contrato(request):
    """Registra um contrato e o que ele cobre. Só quem opera o módulo cadastra."""
    atual = _condominio_para_operar(request)
    formulario = ContratoForm(request.POST, condominio=atual)
    if not formulario.is_valid():
        return _render_contratos(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    dados = formulario.cleaned_data
    try:
        services.criar_contrato(
            condominio=atual,
            criado_por=request.user,
            dados=_campos_do_modelo(ContratoFornecedor, dados),
            equipamentos=dados.get("equipamentos", ()),
            locais=dados.get("locais", ()),
            rotinas=dados.get("rotinas", ()),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_contratos(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    messages.success(request, "Contrato registrado.")
    return redirect(_destino("governanca:contratos", atual))


@login_required
@require_POST
def editar_contrato(request, pk):
    """Corrige um contrato e os objetos que ele cobre."""
    atual = _condominio_para_operar(request)
    contrato = _obter_ou_404(ContratoFornecedor.objects.filter(condominio=atual), pk)
    formulario = ContratoForm(request.POST, instance=contrato, condominio=atual)
    if not formulario.is_valid():
        return _render_contratos(
            request,
            formulario_edicao=formulario,
            item_edicao=contrato,
            modal="editar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        services.editar_contrato(
            contrato=contrato,
            dados=_campos_do_modelo(ContratoFornecedor, dados),
            equipamentos=dados.get("equipamentos", ()),
            locais=dados.get("locais", ()),
            rotinas=dados.get("rotinas", ()),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_contratos(
            request,
            formulario_edicao=formulario,
            item_edicao=contrato,
            modal="editar",
            status=400,
        )

    messages.success(request, "Contrato atualizado.")
    return redirect(_destino("governanca:contratos", atual))


@login_required
@require_POST
def alternar_contrato(request, pk):
    """Encerra a vigência de um contrato, ou a devolve, sem apagar o registro."""
    atual = _condominio_para_operar(request)
    contrato = _obter_ou_404(ContratoFornecedor.objects.filter(condominio=atual), pk)
    novo = not contrato.ativo
    services.definir_ativo_contrato(contrato=contrato, ativo=novo)
    messages.success(request, "Contrato ativado." if novo else "Contrato desativado.")
    return redirect(_destino("governanca:contratos", atual))


# -- Filtros rápidos das listas -------------------------------------------------

# As chaves dos chips de cada lista, na ordem em que aparecem. O título, o ícone
# e o tom moram ao lado da chave porque a mesma chave muda de texto entre as
# telas: o contrato vence em 60 dias, o documento em 30.
CONTRATOS_NA_TELA = (
    ("vencidos", {"titulo": "Vencidos", "icone": "bx-error-circle", "tom": "danger"}),
    ("vencem", {"titulo": "Vencem em 60 dias", "icone": "bx-time-five", "tom": "warning"}),
    ("sem_documento", {"titulo": "Sem documento", "icone": "bx-file-blank", "tom": "muted"}),
)

DOCUMENTOS_NA_TELA = (
    ("vencidos", {"titulo": "Vencidos", "icone": "bx-error-circle", "tom": "danger"}),
    ("vencem", {"titulo": "Vencem em 30 dias", "icone": "bx-time-five", "tom": "warning"}),
    ("sem_arquivo", {"titulo": "Sem arquivo", "icone": "bx-paperclip", "tom": "muted"}),
)


def _chip_da_listagem(request, definicao) -> str:
    """O filtro rápido pedido no endereço, validado — ou vazio, sem nenhum."""
    chip = (request.GET.get("chip") or "").strip().lower()
    return chip if chip in dict(definicao) else ""


def _url_com(request, **trocas) -> str:
    """O endereço atual com alguns parâmetros trocados, o resto preservado.

    É o que mantém busca e condomínio juntos: mexer em um não apaga os outros.
    Um valor ``None`` remove o parâmetro — é assim que voltar à primeira página
    não deixa ``page`` para trás.
    """
    parametros = request.GET.copy()
    for chave, valor in trocas.items():
        if valor is None:
            parametros.pop(chave, None)
        else:
            parametros[chave] = valor
    consulta = parametros.urlencode()
    return f"{request.path}?{consulta}" if consulta else request.path


def _chips_da_listagem(request, base, definicao, chip_ativo, recorte) -> list[dict]:
    """Os filtros rápidos com o número exato de linhas que cada um mostra.

    Cada contador sai da mesma base que a lista usa, com o mesmo recorte que o
    chip aplica — por isso o número nunca discorda do que aparece ao clicar. O
    chip ativo fica marcado e, clicado de novo, limpa o filtro.
    """
    chips = []
    for chave, tela in definicao:
        ativo = chave == chip_ativo
        chips.append(
            {
                "chave": chave,
                "titulo": tela["titulo"],
                "icone": tela["icone"],
                "tom": tela["tom"],
                "total": recorte(base, chave).count(),
                "ativo": ativo,
                # O ativo aponta para a própria limpeza: clicar de novo tira o
                # filtro. Os demais aplicam o recorte.
                "url": _url_com(request, chip=None if ativo else chave, page=None),
            }
        )
    return chips


def _recorte_do_documento(queryset, chave):
    """O recorte que um filtro rápido aplica sobre os documentos visíveis.

    Vencido é a validade já passada; vencendo é a que cai nos próximos 30 dias;
    sem arquivo é o documento a que nenhum arquivo está ligado. Nada nasce aqui —
    só a escolha de qual leitura mostrar.
    """
    hoje = timezone.localdate()
    if chave == "vencidos":
        return queryset.filter(data_validade__lt=hoje)
    if chave == "vencem":
        return queryset.filter(
            data_validade__gte=hoje, data_validade__lte=hoje + timedelta(days=30)
        )
    if chave == "sem_arquivo":
        return queryset.filter(
            ~Exists(ArquivoDocumento.objects.filter(documento=OuterRef("pk")))
        )
    return queryset


def _recorte_do_contrato(queryset, chave):
    """O recorte que um filtro rápido aplica sobre os contratos visíveis.

    Vencido é o fim da vigência já passado; vencendo é o que cai nos próximos 60
    dias; sem documento é o contrato a que nenhum documento está ligado.
    """
    hoje = timezone.localdate()
    if chave == "vencidos":
        return queryset.filter(data_fim__lt=hoje)
    if chave == "vencem":
        return queryset.filter(
            data_fim__gte=hoje, data_fim__lte=hoje + timedelta(days=60)
        )
    if chave == "sem_documento":
        return queryset.filter(documentos__isnull=True)
    return queryset


def _render_contratos(
    request,
    *,
    formulario_criacao=None,
    formulario_edicao=None,
    item_edicao=None,
    modal=None,
    status=200,
):
    """Monta a lista de contratos com o formulário que a tela pediu."""
    base = _base_da_pagina(request)
    atual = base["condominio_atual"]
    pode_operar_aqui = pode_operar(request.user, atual)

    if item_edicao is None and pode_operar_aqui:
        item_edicao = _item_em_edicao(request, ContratoFornecedor, base["condominios"])
    if item_edicao is None:
        if modal == "editar":
            modal = None
    elif modal is None:
        modal = "editar"

    # O atalho de uma proposta mensal abre o cadastro já preenchido. Isto não
    # dispensa a validação: o formulário continua conferindo contra o condomínio.
    iniciais_do_contrato = _iniciais_do_contrato(request)
    if modal is None and iniciais_do_contrato:
        modal = "criar"

    consulta_contratos = _contratos_do_condominio(atual, base["termo"])
    chip_ativo = _chip_da_listagem(request, CONTRATOS_NA_TELA)
    pagina_contratos = paginar_do_pedido(
        _recorte_do_contrato(consulta_contratos, chip_ativo), request.GET
    )

    contexto = {
        **base,
        "pode_operar": pode_operar_aqui,
        "contratos": [_contrato_para_tela(item) for item in pagina_contratos],
        "pagina_contratos": pagina_contratos,
        "chips": _chips_da_listagem(
            request, consulta_contratos, CONTRATOS_NA_TELA, chip_ativo, _recorte_do_contrato
        ),
        "chip_ativo": chip_ativo,
        "formulario_contrato": formulario_criacao
        or ContratoForm(condominio=atual, initial=iniciais_do_contrato),
        "formulario_edicao": formulario_edicao
        or (ContratoForm(instance=item_edicao, condominio=atual) if item_edicao else None),
        "item_edicao": item_edicao,
        "modal_aberto": modal,
    }
    return render(request, "pages/governanca/contratos.html", contexto, status=status)


def _iniciais_do_contrato(request) -> dict:
    """O contrato que o atalho de uma proposta mensal deixa já preenchido.

    Vem do endereço: o fornecedor, o valor e o objeto da proposta. Nada é
    aceito pelo que diz — o formulário continua conferindo contra o condomínio.
    """
    if request.GET.get("abrir") != "criar":
        return {}
    iniciais = {}
    fornecedor = request.GET.get("fornecedor")
    if fornecedor and _eh_uuid(fornecedor):
        iniciais["fornecedor"] = fornecedor
    valor = (request.GET.get("valor") or "").strip()
    if valor:
        iniciais["valor"] = valor
    objeto = (request.GET.get("objeto") or "").strip()
    if objeto:
        iniciais["objeto"] = objeto[:120]
    return iniciais


# -- Tipos de contrato ----------------------------------------------------------


@login_required
def tipos_de_contrato(request):
    """O vocabulário com que o condomínio classifica seus contratos."""
    return _render_tipos_de_contrato(request)


@login_required
@require_POST
def criar_tipo_contrato(request):
    """Registra um tipo novo. O catálogo é de quem responde pelo condomínio."""
    atual = _condominio_para_gerenciar(request)
    formulario = TipoContratoForm(request.POST)
    if not formulario.is_valid():
        return _render_tipos_de_contrato(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    try:
        services.criar_tipo_contrato(
            condominio=atual, criado_por=request.user, dados=formulario.cleaned_data
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_tipos_de_contrato(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    messages.success(request, "Tipo de contrato cadastrado.")
    return redirect(_destino("governanca:tipos_de_contrato", atual))


@login_required
@require_POST
def editar_tipo_contrato(request, pk):
    """Corrige o nome e a descrição de um tipo de contrato."""
    atual = _condominio_para_gerenciar(request)
    tipo = _obter_ou_404(TipoContrato.objects.filter(condominio=atual), pk)
    formulario = TipoContratoForm(request.POST, instance=tipo)
    if not formulario.is_valid():
        return _render_tipos_de_contrato(
            request,
            formulario_edicao=formulario,
            item_edicao=tipo,
            modal="editar",
            status=400,
        )

    try:
        services.editar_tipo_contrato(tipo=tipo, dados=formulario.cleaned_data)
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_tipos_de_contrato(
            request,
            formulario_edicao=formulario,
            item_edicao=tipo,
            modal="editar",
            status=400,
        )

    messages.success(request, "Tipo de contrato atualizado.")
    return redirect(_destino("governanca:tipos_de_contrato", atual))


@login_required
@require_POST
def alternar_tipo_contrato(request, pk):
    """Tira um tipo de circulação, ou o devolve, sem apagar o que já o usa."""
    atual = _condominio_para_gerenciar(request)
    tipo = _obter_ou_404(TipoContrato.objects.filter(condominio=atual), pk)
    return _alternar(
        request, tipo, destino="governanca:tipos_de_contrato", nome="Tipo de contrato"
    )


def _render_tipos_de_contrato(
    request,
    *,
    formulario_criacao=None,
    formulario_edicao=None,
    item_edicao=None,
    modal=None,
    status=200,
):
    """Monta a lista de tipos com o formulário que a tela pediu."""
    base = _base_da_pagina(request)
    atual = base["condominio_atual"]
    pode_gerenciar = pode_gerenciar_tipos(request.user, atual)

    if item_edicao is None and pode_gerenciar:
        item_edicao = _item_em_edicao(request, TipoContrato, base["condominios"])
    if item_edicao is None:
        if modal == "editar":
            modal = None
    elif modal is None:
        modal = "editar"

    contexto = {
        **base,
        "pode_gerenciar": pode_gerenciar,
        "tipos": _tipos_para_tela(TipoContrato.objects.do_condominio(atual)),
        "formulario_tipo": formulario_criacao or TipoContratoForm(),
        "formulario_edicao": formulario_edicao
        or (TipoContratoForm(instance=item_edicao) if item_edicao else None),
        "item_edicao": item_edicao,
        "modal_aberto": modal,
    }
    return render(
        request, "pages/governanca/tipos_de_contrato.html", contexto, status=status
    )


# -- Garantias ------------------------------------------------------------------


@login_required
def garantias(request):
    """As garantias do condomínio em vista, do prazo mais próximo ao mais distante."""
    return _render_garantias(request)


@login_required
@require_POST
def criar_garantia(request):
    """Registra uma garantia e o que ela cobre, numa transação só."""
    atual = _condominio_para_operar(request)
    formulario = GarantiaForm(request.POST, condominio=atual)
    if not formulario.is_valid():
        return _render_garantias(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    dados = formulario.cleaned_data
    try:
        services.criar_garantia(
            condominio=atual,
            criado_por=request.user,
            dados=_campos_do_modelo(Garantia, dados),
            equipamentos=dados.get("equipamentos", ()),
            manutencoes=dados.get("manutencoes", ()),
            itens_de_compra=dados.get("itens_de_compra", ()),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_garantias(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    messages.success(request, "Garantia registrada.")
    return redirect(_destino("governanca:garantias", atual))


@login_required
@require_POST
def editar_garantia(request, pk):
    """Corrige uma garantia e o que ela cobre."""
    atual = _condominio_para_operar(request)
    garantia = _obter_ou_404(Garantia.objects.filter(condominio=atual), pk)
    formulario = GarantiaForm(request.POST, instance=garantia, condominio=atual)
    if not formulario.is_valid():
        return _render_garantias(
            request,
            formulario_edicao=formulario,
            item_edicao=garantia,
            modal="editar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        services.editar_garantia(
            garantia=garantia,
            dados=_campos_do_modelo(Garantia, dados),
            equipamentos=dados.get("equipamentos", ()),
            manutencoes=dados.get("manutencoes", ()),
            itens_de_compra=dados.get("itens_de_compra", ()),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_garantias(
            request,
            formulario_edicao=formulario,
            item_edicao=garantia,
            modal="editar",
            status=400,
        )

    messages.success(request, "Garantia atualizada.")
    return redirect(_destino("governanca:garantias", atual))


@login_required
@require_POST
def alternar_garantia(request, pk):
    """Devolve a garantia ao uso, ou a retira — desde que ela diga o que cobre."""
    atual = _condominio_para_operar(request)
    garantia = _obter_ou_404(Garantia.objects.filter(condominio=atual), pk)
    novo = not garantia.ativo
    try:
        services.definir_ativo_garantia(garantia=garantia, ativo=novo)
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect(_destino("governanca:garantias", atual))

    messages.success(request, "Garantia ativada." if novo else "Garantia desativada.")
    return redirect(_destino("governanca:garantias", atual))


def _render_garantias(
    request,
    *,
    formulario_criacao=None,
    formulario_edicao=None,
    item_edicao=None,
    modal=None,
    status=200,
):
    """Monta a lista de garantias com o formulário que a tela pediu."""
    base = _base_da_pagina(request)
    atual = base["condominio_atual"]
    pode_operar_aqui = pode_operar(request.user, atual)

    if item_edicao is None and pode_operar_aqui:
        item_edicao = _item_em_edicao(request, Garantia, base["condominios"])
    if item_edicao is None:
        if modal == "editar":
            modal = None
    elif modal is None:
        modal = "editar"

    pagina_garantias = paginar_do_pedido(
        _garantias_do_condominio(atual, base["termo"]), request.GET
    )

    contexto = {
        **base,
        "pode_operar": pode_operar_aqui,
        "garantias": [_garantia_para_tela(item) for item in pagina_garantias],
        "pagina_garantias": pagina_garantias,
        "formulario_garantia": formulario_criacao or GarantiaForm(condominio=atual),
        "formulario_edicao": formulario_edicao
        or (GarantiaForm(instance=item_edicao, condominio=atual) if item_edicao else None),
        "item_edicao": item_edicao,
        "modal_aberto": modal,
    }
    return render(request, "pages/governanca/garantias.html", contexto, status=status)


# -- Documentos -----------------------------------------------------------------


@login_required
def documentos(request):
    """Os documentos do condomínio em vista, do que vence antes ao que não vence."""
    return _render_documentos(request)


@login_required
@require_POST
def criar_documento(request):
    """Registra um documento e os contextos em que ele vale."""
    atual = _condominio_para_operar(request)
    formulario = DocumentoForm(request.POST, condominio=atual)
    if not formulario.is_valid():
        return _render_documentos(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    dados = formulario.cleaned_data
    try:
        services.criar_documento(
            condominio=atual,
            criado_por=request.user,
            dados=_campos_do_modelo(DocumentoOperacional, dados),
            fornecedores=dados.get("fornecedores", ()),
            contratos=dados.get("contratos", ()),
            equipamentos=dados.get("equipamentos", ()),
            garantias=dados.get("garantias", ()),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_documentos(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    messages.success(request, "Documento registrado.")
    return redirect(_destino("governanca:documentos", atual))


@login_required
@require_POST
def editar_documento(request, pk):
    """Corrige um documento e os contextos em que ele vale."""
    atual = _condominio_para_operar(request)
    documento = _obter_ou_404(DocumentoOperacional.objects.filter(condominio=atual), pk)
    formulario = DocumentoForm(request.POST, instance=documento, condominio=atual)
    if not formulario.is_valid():
        return _render_documentos(
            request,
            formulario_edicao=formulario,
            item_edicao=documento,
            modal="editar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        services.editar_documento(
            documento=documento,
            dados=_campos_do_modelo(DocumentoOperacional, dados),
            fornecedores=dados.get("fornecedores", ()),
            contratos=dados.get("contratos", ()),
            equipamentos=dados.get("equipamentos", ()),
            garantias=dados.get("garantias", ()),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_documentos(
            request,
            formulario_edicao=formulario,
            item_edicao=documento,
            modal="editar",
            status=400,
        )

    messages.success(request, "Documento atualizado.")
    return redirect(_destino("governanca:documentos", atual))


@login_required
@require_POST
def alternar_documento(request, pk):
    """Tira um documento de circulação, ou o devolve, sem apagar o registro."""
    atual = _condominio_para_operar(request)
    documento = _obter_ou_404(DocumentoOperacional.objects.filter(condominio=atual), pk)
    return _alternar(
        request, documento, destino="governanca:documentos", nome="Documento"
    )


@login_required
@require_POST
def anexar_arquivo(request, pk):
    """Guarda o arquivo que comprova um documento deste condomínio.

    O arquivo não altera o documento: ele sustenta o que já está registrado. Por
    isso o erro do domínio volta como frase, no próprio modal, e o documento
    continua como a gestão o deixou.
    """
    atual = _condominio_para_operar(request)
    documento = _obter_ou_404(DocumentoOperacional.objects.filter(condominio=atual), pk)

    try:
        arquivos.anexar_arquivo(
            documento=documento,
            arquivo=request.FILES.get("arquivo"),
            usuario=request.user,
        )
    except (arquivos.ErroDeArquivo, ErroDeStorage) as erro:
        return _render_documentos(
            request,
            item_arquivos=documento,
            erro_arquivo=str(erro),
            modal="arquivos",
            status=400,
        )

    messages.success(request, "Arquivo anexado.")
    return redirect(_destino_dos_arquivos(atual, documento))


@login_required
@require_POST
def ler_validade_arquivo(request):
    """Lê o arquivo de um documento e devolve o que ele registra, sem guardar.

    Atende às duas conferências do documento: o arquivo recém-escolhido, que
    ainda não tem registro, e o arquivo já guardado de um documento sem
    validade. A resposta é só uma proposta — quem grava é a síndica, no botão
    de salvar. Por isso nada aqui toca o banco.
    """
    atual = _condominio_para_operar(request)

    try:
        conteudo, mime = _conteudo_a_ler(
            atual, request.FILES.get("arquivo"), request.POST.get("documento", "")
        )
    except (arquivos.ErroDeArquivo, ErroDeStorage) as erro:
        return JsonResponse({"erro": str(erro)}, status=400)

    leitura = leitura_validade.ler_arquivo(
        conteudo, mime, **leitura_validade.configuracao_do_inspetor()
    )
    tipos = [
        (str(tipo.pk), tipo.nome)
        for tipo in TipoDocumento.objects.do_condominio(atual).filter(ativo=True)
    ]
    leitura["tipo"] = leitura_validade.tipo_no_catalogo(leitura.get("tipo", ""), tipos)
    return JsonResponse(leitura)


def _conteudo_a_ler(condominio, arquivo, documento_id):
    """O conteúdo a ler: o arquivo recém-escolhido ou o que já está guardado.

    O arquivo enviado pela tela passa pela mesma conferência do anexo — o que
    vale é a assinatura real, nunca a extensão. Sem arquivo novo, a leitura cai
    no primeiro arquivo do documento indicado, buscado no bucket privado.
    """
    if arquivo is not None:
        conteudo, mime, _extensao, _nome = arquivos.validar_arquivo(arquivo)
        return conteudo, mime

    if not _eh_uuid(documento_id):
        raise arquivos.ErroDeArquivo(
            "Escolha o arquivo que acompanha este documento."
        )

    documento = _obter_ou_404(
        DocumentoOperacional.objects.filter(condominio=condominio), documento_id
    )
    registro = documento.arquivos.order_by("enviado_em").first()
    if registro is None or not registro.storage_key:
        raise arquivos.ErroDeArquivo("Este documento ainda não tem arquivo para ler.")

    conteudo = arquivos.provedor_dos_documentos().baixar(key=registro.storage_key)
    return conteudo, registro.mime_type


def _render_documentos(
    request,
    *,
    formulario_criacao=None,
    formulario_edicao=None,
    item_edicao=None,
    item_arquivos=None,
    erro_arquivo="",
    formulario_prancha=None,
    item_prancha=None,
    modal=None,
    status=200,
):
    """Monta a lista de documentos com o formulário que a tela pediu."""
    # A aba vem antes da base: é ela que diz se a lista de condomínios abre para
    # quem só enxerga a prancha técnica (o operacional, na aba do acervo).
    aba = request.GET.get("aba") or "documentos"
    base = _base_da_pagina(request, acervo=(aba == "acervo"))
    atual = base["condominio_atual"]
    pode_operar_aqui = pode_operar(request.user, atual)
    pode_gerenciar_aqui = pode_gerenciar_acervo(request.user, atual)

    # O Inspetor manda abrir o cadastro já com o tipo do achado escolhido
    # (?abrir=criar&tipo=...); a tela comum continua abrindo sem nada.
    if modal is None and request.GET.get("abrir") == "criar":
        modal = "criar"
    tipo_inicial = _tipo_do_novo_documento(request, atual)

    if item_edicao is None and pode_operar_aqui:
        item_edicao = _item_pedido(
            request, DocumentoOperacional, base["condominios"], abrir="editar"
        )
    if item_edicao is None:
        if modal == "editar":
            modal = None
    elif modal is None:
        modal = "editar"

    if item_arquivos is None and pode_operar_aqui:
        item_arquivos = _item_pedido(
            request, DocumentoOperacional, base["condominios"], abrir="arquivos"
        )
    if item_arquivos is None:
        if modal == "arquivos":
            modal = None
    elif modal is None:
        modal = "arquivos"

    # A prancha do acervo tem o seu próprio formulário curto: abre pelo botão
    # "Nova prancha" (?abrir=prancha) ou pelo lápis de uma linha (editar).
    if modal is None and request.GET.get("abrir") == "prancha":
        modal = "prancha"
    if item_prancha is None and pode_gerenciar_aqui:
        item_prancha = _item_pedido(
            request, DocumentoOperacional, base["condominios"], abrir="editar-prancha"
        )
    if item_prancha is None:
        if modal == "editar-prancha":
            modal = None
    elif modal is None:
        modal = "editar-prancha"

    consulta_documentos = _documentos_do_condominio(atual, base["termo"])
    chip_ativo = _chip_da_listagem(request, DOCUMENTOS_NA_TELA)
    pagina_documentos = paginar_do_pedido(
        _recorte_do_documento(consulta_documentos, chip_ativo), request.GET
    )

    disciplina = (request.GET.get("disciplina") or "").strip()
    prancha_criacao = formulario_prancha or PranchaForm(condominio=atual)

    # O acervo é uma grade só: as pranchas em uso, na ordem da disciplina, do
    # prédio e do título; as substituídas ficam numa linha discreta abaixo dela.
    linhas_do_acervo, antigas_do_acervo = _linhas_do_acervo(
        _documentos_do_acervo(atual, termo=base["termo"], disciplina=disciplina),
        atual,
    )
    pagina_acervo = paginar_do_pedido(linhas_do_acervo, request.GET)

    contexto = {
        **base,
        "pode_operar": pode_operar_aqui,
        "documentos": [_documento_para_tela(item) for item in pagina_documentos],
        "pagina_documentos": pagina_documentos,
        "chips": _chips_da_listagem(
            request, consulta_documentos, DOCUMENTOS_NA_TELA, chip_ativo, _recorte_do_documento
        ),
        "chip_ativo": chip_ativo,
        "formulario_documento": formulario_criacao
        or DocumentoForm(
            condominio=atual,
            initial={"tipo_documento": tipo_inicial} if tipo_inicial else None,
        ),
        "formulario_edicao": formulario_edicao
        or (DocumentoForm(instance=item_edicao, condominio=atual) if item_edicao else None),
        "item_edicao": item_edicao,
        "item_arquivos": item_arquivos,
        "arquivos_do_documento": (
            [arquivos.resumo_do_arquivo(item) for item in item_arquivos.arquivos.all()]
            if item_arquivos
            else []
        ),
        "limite_de_arquivo": arquivos.limite_legivel(),
        "erro_arquivo": erro_arquivo,
        "modal_aberto": modal,
        # -- Acervo técnico --
        "aba": aba,
        "pode_gerenciar_acervo": pode_gerenciar_aqui,
        "acervo_linhas": list(pagina_acervo),
        "acervo_antigas": antigas_do_acervo,
        "pagina_acervo": pagina_acervo,
        "acervo_disciplinas": _chips_do_acervo(request, atual, disciplina),
        "disciplina_filtrada": disciplina,
        "formulario_prancha": prancha_criacao,
        "formulario_prancha_edicao": (
            PranchaForm(instance=item_prancha, condominio=atual) if item_prancha else None
        ),
        "item_prancha": item_prancha,
        "atalhos_do_acervo": prancha_criacao.atalhos_de_repetir(),
    }
    return render(request, "pages/governanca/documentos.html", contexto, status=status)


# -- Acervo técnico -------------------------------------------------------------


def _documentos_do_acervo(condominio, *, termo="", disciplina="") -> list:
    """As peças do acervo que a grade mostra, já filtradas pela busca e disciplina."""
    consulta = acervo.do_acervo().filter(condominio=condominio)
    if disciplina:
        consulta = consulta.filter(disciplina=disciplina)
    if termo:
        consulta = consulta.filter(
            Q(titulo__icontains=termo) | Q(ficha__icontains=termo)
        )
    return list(
        consulta.select_related("tipo_documento", "substituido_por").prefetch_related(
            "locais", "arquivos"
        )
    )


# A posição da disciplina na grade é a ordem fixa dos chips, não a da chegada.
_ORDEM_DA_DISCIPLINA = {
    valor: indice for indice, valor in enumerate(DISCIPLINAS_TECNICAS)
}


def _chave_da_linha(documento) -> tuple:
    """A posição de uma prancha na grade: disciplina, ordem do prédio e título."""
    return (
        _ORDEM_DA_DISCIPLINA.get(documento.disciplina, len(DISCIPLINAS_TECNICAS)),
        acervo.chave_do_documento(documento),
        documento.titulo or "",
    )


def _linhas_do_acervo(documentos, condominio) -> tuple[list, list]:
    """Reparte o acervo em uso e substituído, ambos na ordem da grade.

    Sem cabeçalhos de seção: a disciplina é uma coluna, e a grade segue a ordem
    dos chips. O que foi substituído sai da grade e espera na linha das antigas.
    """
    em_uso = [documento for documento in documentos if not documento.substituido_por_id]
    antigas = [documento for documento in documentos if documento.substituido_por_id]
    return (
        [_linha_do_acervo(item, condominio) for item in sorted(em_uso, key=_chave_da_linha)],
        [_linha_do_acervo(item, condominio) for item in sorted(antigas, key=_chave_da_linha)],
    )


def _linha_do_acervo(documento, condominio) -> dict:
    """Uma linha da grade: o que a prancha é, onde se aplica e como abrir."""
    locais = [local.nome for local in documento.locais.all()]
    return {
        "pk": documento.pk,
        "titulo": documento.titulo,
        "ficha": documento.ficha,
        "prancha": documento.prancha,
        "revisao": documento.revisao,
        "disciplina": acervo.rotulo_da_disciplina(documento.disciplina),
        "disciplina_icone": acervo.icone_da_disciplina(documento.disciplina),
        "locais": locais[:2],
        "locais_restantes": max(len(locais) - 2, 0),
        "locais_titulo": ", ".join(locais),
        "tem_arquivo": bool(documento.arquivos.all()),
        "inativo": not documento.ativo,
    }


def _chips_do_acervo(request, condominio, selecionada="") -> list[dict]:
    """Os chips de disciplina: "Todas" e cada uma com a contagem do que há nela.

    Sem prancha nenhuma não há o que filtrar, e a lista de chips vem vazia — a
    tela mostra o estado vazio em vez de um chip "Todas 0".
    """
    contagens = {}
    for valor in acervo.do_acervo().filter(condominio=condominio).values_list(
        "disciplina", flat=True
    ):
        contagens[valor] = contagens.get(valor, 0) + 1

    if not contagens:
        return []

    chips = [
        {
            "titulo": "Todas",
            "icone": "bx-category",
            "tom": "muted",
            "total": sum(contagens.values()),
            "ativo": not selecionada,
            "url": _url_do_acervo(request, disciplina=None),
        }
    ]
    chips.extend(
        {
            "titulo": acervo.rotulo_da_disciplina(valor),
            "icone": acervo.icone_da_disciplina(valor),
            "tom": "muted",
            "total": contagens[valor],
            "ativo": valor == selecionada,
            "url": _url_do_acervo(request, disciplina=valor),
        }
        for valor in acervo.disciplinas_na_ordem(contagens)
    )
    return chips


def _url_do_acervo(request, **mudancas) -> str:
    """Um endereço do acervo com o filtro trocado, sem perder a busca nem a aba."""
    parametros = request.GET.copy()
    parametros["aba"] = "acervo"
    for chave, valor in mudancas.items():
        if valor:
            parametros[chave] = valor
        else:
            parametros.pop(chave, None)
    parametros.pop("page", None)
    return f"{reverse('governanca:documentos')}?{parametros.urlencode()}"


def _condominio_para_gerenciar_acervo(request):
    """O condomínio cujo acervo esta pessoa mantém agora, ou a recusa devida."""
    visualizaveis = _condominios_para_ver(request)
    atual = _condominio_atual(request, visualizaveis)
    if not pode_gerenciar_acervo(request.user, atual):
        raise PermissionDenied("Esta pessoa não mantém o acervo técnico deste condomínio.")
    return atual


def _destino_do_acervo(condominio) -> str:
    """Volta para a aba do acervo, preservando o condomínio em vista."""
    return f"{_destino('governanca:documentos', condominio)}&aba=acervo"


@login_required
@require_POST
def criar_prancha(request):
    """Registra uma prancha do acervo e as ligações que a situam."""
    atual = _condominio_para_gerenciar_acervo(request)
    formulario = PranchaForm(request.POST, condominio=atual)
    if not formulario.is_valid():
        return _render_documentos(
            request,
            aba="acervo",
            formulario_prancha=formulario,
            modal="prancha",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        services.criar_prancha(
            condominio=atual,
            criado_por=request.user,
            dados=_campos_do_modelo(DocumentoOperacional, dados),
            locais=dados.get("locais", ()),
            equipamentos=dados.get("equipamentos", ()),
            substitui=dados.get("substitui"),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_documentos(
            request,
            aba="acervo",
            formulario_prancha=formulario,
            modal="prancha",
            status=400,
        )

    messages.success(request, "Prancha registrada.")
    return redirect(_destino_do_acervo(atual))


@login_required
@require_POST
def editar_prancha(request, pk):
    """Corrige uma prancha do acervo e as ligações dela."""
    atual = _condominio_para_gerenciar_acervo(request)
    documento = _obter_ou_404(DocumentoOperacional.objects.filter(condominio=atual), pk)
    formulario = PranchaForm(request.POST, instance=documento, condominio=atual)
    if not formulario.is_valid():
        return _render_documentos(
            request,
            aba="acervo",
            item_prancha=documento,
            modal="editar-prancha",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        services.editar_prancha(
            documento=documento,
            dados=_campos_do_modelo(DocumentoOperacional, dados),
            locais=dados.get("locais", ()),
            equipamentos=dados.get("equipamentos", ()),
            substitui=dados.get("substitui"),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_documentos(
            request,
            aba="acervo",
            item_prancha=documento,
            modal="editar-prancha",
            status=400,
        )

    messages.success(request, "Prancha atualizada.")
    return redirect(_destino_do_acervo(atual))


def _locais_do_pedido(request, condominio) -> list[LocalOperacional]:
    """Os locais marcados no formulário da prancha, presos ao condomínio."""
    ids = [pk for pk in request.GET.getlist("locais") if pk]
    if not ids:
        return []
    return list(LocalOperacional.objects.filter(condominio=condominio, pk__in=ids))


@login_required
def sugerir_equipamentos_da_prancha(request):
    """Os equipamentos que a disciplina e o local da prancha alcançam.

    Antes de salvar a prancha, a tela pergunta quem ela cobriria; a resposta é a
    mesma regra determinística do acervo, aplicada a um objeto simples — a
    prancha ainda não existe. A tela marca o que veio e nunca desmarca o que a
    pessoa já escolheu.
    """
    atual = _condominio_para_gerenciar_acervo(request)

    from apps.cadastros.ligacoes import equipamentos_para_prancha

    prancha = types.SimpleNamespace(
        disciplina=(request.GET.get("disciplina") or "").strip(),
        titulo=(request.GET.get("titulo") or "").strip(),
        ficha="",
        texto_extraido="",
        condominio=atual,
    )
    sugeridos = equipamentos_para_prancha(
        prancha, locais=_locais_do_pedido(request, atual)
    )
    return JsonResponse({"equipamentos": [str(item.pk) for item in sugeridos]})


@login_required
def abrir_documento_tecnico(request, pk):
    """Abre o arquivo de uma prancha, com um acesso curto e conferido.

    Quem enxerga o acervo — a gestão e o operacional — abre o desenho pelo seu
    próprio link. O morador nunca chega aqui.
    """
    condominios = condominios_do_usuario(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível.")
    documento = _obter_ou_404(
        DocumentoOperacional.objects.filter(condominio__in=condominios), pk
    )
    if not pode_ver_acervo(request.user, documento.condominio):
        raise PermissionDenied("Esta pessoa não enxerga o acervo técnico deste condomínio.")

    registro = documento.arquivos.order_by("enviado_em").first()
    if registro is None or not registro.storage_key:
        raise Http404("Esta prancha ainda não tem arquivo para abrir.")

    try:
        acesso = arquivos.acesso_temporario(registro)
    except (ErroDeStorage, ImproperlyConfigured):
        raise Http404("O arquivo desta prancha não está acessível agora.") from None
    return redirect(acesso)


@login_required
@require_POST
def ligar_documento_tecnico(request, pk):
    """Liga uma prancha a uma demanda, manutenção ou projeto."""
    vinculado = _condominio_do_alvo_tecnico(request)
    if not pode_gerenciar_acervo(request.user, vinculado):
        raise PermissionDenied("Esta pessoa não mantém o acervo técnico deste condomínio.")

    documento = _obter_ou_404(
        DocumentoOperacional.objects.filter(condominio=vinculado), pk
    )
    alvo = _alvo_tecnico_do_pedido(request, vinculado)
    try:
        services.ligar_documento_tecnico(
            documento=documento, criado_por=request.user, **alvo
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))

    return redirect(_destino_do_fato(request, vinculado))


@login_required
@require_POST
def remover_documento_tecnico(request, pk):
    """Desfaz a ligação de uma prancha com uma demanda, manutenção ou projeto."""
    vinculado = _condominio_do_alvo_tecnico(request)
    if not pode_gerenciar_acervo(request.user, vinculado):
        raise PermissionDenied("Esta pessoa não mantém o acervo técnico deste condomínio.")

    documento = _obter_ou_404(
        DocumentoOperacional.objects.filter(condominio=vinculado), pk
    )
    alvo = _alvo_tecnico_do_pedido(request, vinculado)
    services.remover_documento_tecnico(documento=documento, **alvo)
    return redirect(_destino_do_fato(request, vinculado))


def _condominio_do_alvo_tecnico(request):
    """O condomínio do fato que está recebendo o vínculo técnico.

    O pedido diz a que fato a prancha se liga — uma demanda, uma manutenção ou
    um projeto —, e é esse fato que define o condomínio: o vínculo mora nele.
    """
    tipo = request.POST.get("alvo", "")
    pk = request.POST.get("alvo_id", "")
    if not _eh_uuid(pk):
        raise Http404("Fato não encontrado.")

    visualizaveis = condominios_do_usuario(request.user)
    if not visualizaveis.exists():
        raise Http404("Nenhum condomínio disponível.")

    modelos = {"demanda": Demanda, "manutencao": Manutencao, "projeto": Projeto}
    modelo = modelos.get(tipo)
    if modelo is None:
        raise Http404("Fato não encontrado.")
    objeto = _obter_ou_404(modelo.objects.filter(condominio__in=visualizaveis), pk)
    return objeto.condominio


def _alvo_tecnico_do_pedido(request, condominio) -> dict:
    """O alvo do vínculo, resolvido no condomínio — nunca aceito pelo navegador."""
    tipo = request.POST.get("alvo", "")
    pk = request.POST.get("alvo_id", "")
    if tipo == "demanda":
        return {"demanda": _obter_ou_404(Demanda.objects.filter(condominio=condominio), pk)}
    if tipo == "manutencao":
        return {"manutencao": _obter_ou_404(Manutencao.objects.filter(condominio=condominio), pk)}
    if tipo == "projeto":
        return {"projeto": _obter_ou_404(Projeto.objects.filter(condominio=condominio), pk)}
    raise Http404("Fato não encontrado.")


def _destino_do_fato(request, condominio) -> str:
    """Volta para a tela de onde a ligação foi pedida, quando ela a informou."""
    destino = request.POST.get("voltar") or ""
    if destino.startswith("/"):
        return destino
    return _destino("governanca:documentos", condominio)


# -- Tipos de documento ---------------------------------------------------------


@login_required
def tipos_de_documento(request):
    """O vocabulário dos documentos, com a regra de validade de cada tipo."""
    return _render_tipos_de_documento(request)


@login_required
@require_POST
def criar_tipo_documento(request):
    """Registra um tipo de documento novo no condomínio."""
    atual = _condominio_para_gerenciar(request)
    formulario = TipoDocumentoForm(request.POST)
    if not formulario.is_valid():
        return _render_tipos_de_documento(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    try:
        services.criar_tipo_documento(
            condominio=atual, criado_por=request.user, dados=formulario.cleaned_data
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_tipos_de_documento(
            request, formulario_criacao=formulario, modal="criar", status=400
        )

    messages.success(request, "Tipo de documento cadastrado.")
    return redirect(_destino("governanca:tipos_de_documento", atual))


@login_required
@require_POST
def editar_tipo_documento(request, pk):
    """Corrige um tipo de documento, inclusive a sua regra de validade."""
    atual = _condominio_para_gerenciar(request)
    tipo = _obter_ou_404(TipoDocumento.objects.filter(condominio=atual), pk)
    formulario = TipoDocumentoForm(request.POST, instance=tipo)
    if not formulario.is_valid():
        return _render_tipos_de_documento(
            request,
            formulario_edicao=formulario,
            item_edicao=tipo,
            modal="editar",
            status=400,
        )

    try:
        services.editar_tipo_documento(tipo=tipo, dados=formulario.cleaned_data)
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_tipos_de_documento(
            request,
            formulario_edicao=formulario,
            item_edicao=tipo,
            modal="editar",
            status=400,
        )

    messages.success(request, "Tipo de documento atualizado.")
    return redirect(_destino("governanca:tipos_de_documento", atual))


@login_required
@require_POST
def alternar_tipo_documento(request, pk):
    """Tira um tipo de circulação, ou o devolve, sem apagar o que já o usa."""
    atual = _condominio_para_gerenciar(request)
    tipo = _obter_ou_404(TipoDocumento.objects.filter(condominio=atual), pk)
    return _alternar(
        request, tipo, destino="governanca:tipos_de_documento", nome="Tipo de documento"
    )


def _render_tipos_de_documento(
    request,
    *,
    formulario_criacao=None,
    formulario_edicao=None,
    item_edicao=None,
    modal=None,
    status=200,
):
    """Monta a lista de tipos de documento com o formulário que a tela pediu."""
    base = _base_da_pagina(request)
    atual = base["condominio_atual"]
    pode_gerenciar = pode_gerenciar_tipos(request.user, atual)

    if item_edicao is None and pode_gerenciar:
        item_edicao = _item_em_edicao(request, TipoDocumento, base["condominios"])
    if item_edicao is None:
        if modal == "editar":
            modal = None
    elif modal is None:
        modal = "editar"

    tipos = TipoDocumento.objects.do_condominio(atual)
    contexto = {
        **base,
        "pode_gerenciar": pode_gerenciar,
        "tipos": [
            {
                "pk": tipo.pk,
                "nome": tipo.nome,
                "exige_validade": tipo.exige_validade,
                "antecedencia": tipo.antecedencia_alerta_padrao_dias,
                "descricao": tipo.descricao,
                **_situacao_do_cadastro(tipo.ativo),
            }
            for tipo in tipos
        ],
        "formulario_tipo": formulario_criacao or TipoDocumentoForm(),
        "formulario_edicao": formulario_edicao
        or (TipoDocumentoForm(instance=item_edicao) if item_edicao else None),
        "item_edicao": item_edicao,
        "modal_aberto": modal,
    }
    return render(
        request, "pages/governanca/tipos_de_documento.html", contexto, status=status
    )


# -- Vencimentos ----------------------------------------------------------------


@login_required
def vencimentos(request):
    """Tudo o que vence neste condomínio, contrato, garantia e documento juntos.

    A tela não decide a urgência: pede ao domínio de vencimentos a leitura já
    classificada e apenas apresenta. Quem enxerga a governança consulta — a
    leitura é a mesma para quem responde e para quem supervisiona.
    """
    base = _base_da_pagina(request)
    itens = coletar_vencimentos(base["condominio_atual"])
    contexto = {
        **base,
        "faixas": agrupar_por_faixa(itens),
        "total": len(itens),
    }
    return render(request, "pages/governanca/vencimentos.html", contexto)


# -- Projetos -------------------------------------------------------------------
#
# A obra tocada aos poucos: o AVCB, a troca de bombas, a reforma do hall. A tela
# responde a duas perguntas — quanto já se pensou gastar e quanto falta —, e
# deixa a linha da entrega ser corrigida no lugar onde ela é lida. O progresso e
# os totais não são guardados: são lidos do que as entregas dizem agora.


@login_required
def projetos(request):
    """Os projetos do condomínio em vista."""
    visiveis = _condominios_dos_projetos(request)
    atual = _condominio_atual(request, visiveis)
    return _render_projetos(request, visiveis, atual)


@login_required
def projeto(request, pk):
    """Um projeto, suas etapas, as entregas de cada uma e as demandas ligadas."""
    visiveis = _condominios_dos_projetos(request)
    alvo = _obter_ou_404(Projeto.objects.filter(condominio__in=visiveis), pk)
    return _render_projeto(request, visiveis, alvo)


@login_required
@require_POST
def avancar_item(request, pk, item_pk):
    """O toque que faz a entrega andar um passo no ciclo do andamento."""
    alvo, item = _item_para_operar(request, pk, item_pk)
    services.avancar_status_item(item=item)
    messages.success(request, "Situação da entrega atualizada.")
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def cancelar_item(request, pk, item_pk):
    """Tira a entrega do ciclo, sem apagar a linha."""
    alvo, item = _item_para_operar(request, pk, item_pk)
    services.cancelar_item(item=item)
    messages.success(request, "Entrega cancelada.")
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def editar_valores_item(request, pk, item_pk):
    """Grava, na própria linha, o previsto, o contratado e o fornecedor."""
    alvo, item = _item_para_operar(request, pk, item_pk)
    try:
        services.definir_valores_item(
            item=item,
            valor_previsto=_decimal_ou_none(request.POST.get("valor_previsto")),
            valor_contratado=_decimal_ou_none(request.POST.get("valor_contratado")),
            fornecedor=_fornecedor_do_projeto(request.POST.get("fornecedor"), alvo),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect("projetos:detalhe", pk=alvo.pk)
    messages.success(request, "Valores da entrega atualizados.")
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def abrir_demanda(request, pk, item_pk):
    """Abre, nesta etapa, uma demanda já ligada ao projeto."""
    alvo, item = _item_para_operar(request, pk, item_pk)
    try:
        demanda = services.abrir_demanda_na_etapa(
            projeto=alvo,
            etapa=item,
            criado_por=request.user,
            titulo=request.POST.get("titulo", ""),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect("projetos:detalhe", pk=alvo.pk)
    messages.success(request, "Demanda aberta e ligada ao projeto.")
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def criar_projeto(request):
    """Abre um projeto pela própria tela e leva direto ao detalhe dele."""
    visiveis = _condominios_dos_projetos(request)
    condominio = _condominio_atual(request, visiveis)
    formulario = ProjetoForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect(_destino("projetos:lista", condominio))
    dados = formulario.cleaned_data
    try:
        projeto = services.criar_projeto(
            condominio=condominio,
            criado_por=request.user,
            nome=dados["nome"],
            descricao=dados.get("descricao") or "",
            data_inicio=dados.get("data_inicio"),
            data_prevista_fim=dados.get("data_prevista_fim"),
            classe=dados.get("classe"),
            fonte_do_valor=dados.get("fonte_do_valor"),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect(_destino("projetos:lista", condominio))
    messages.success(request, f"Projeto {projeto.identificacao} aberto.")
    return redirect("projetos:detalhe", pk=projeto.pk)


@login_required
@require_POST
def editar_projeto(request, pk):
    """Corrige os detalhes do projeto: nome, descrição e prazos."""
    alvo = _projeto_para_operar(request, pk)
    formulario = ProjetoForm(request.POST, instance=alvo)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect("projetos:detalhe", pk=alvo.pk)
    try:
        services.editar_projeto(projeto=alvo, dados=formulario.cleaned_data)
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect("projetos:detalhe", pk=alvo.pk)
    messages.success(request, "Detalhes do projeto atualizados.")
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def concluir_projeto(request, pk):
    """Declara o projeto concluído."""
    alvo = _projeto_para_operar(request, pk)
    services.definir_status_projeto(projeto=alvo, status=StatusProjeto.CONCLUIDO)
    messages.success(request, "Projeto concluído.")
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def cancelar_projeto(request, pk):
    """Tira o projeto da operação sem apagar nada do que ele reúne."""
    alvo = _projeto_para_operar(request, pk)
    services.definir_status_projeto(projeto=alvo, status=StatusProjeto.CANCELADO)
    messages.success(request, "Projeto cancelado.")
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def reabrir_projeto(request, pk):
    """Devolve à operação um projeto concluído ou cancelado, para voltar a editar."""
    alvo = _projeto_para_operar(request, pk)
    services.definir_status_projeto(projeto=alvo, status=StatusProjeto.EM_ANDAMENTO)
    messages.success(request, "Projeto reaberto.")
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def juntar_projetos(request, pk):
    """Move o trabalho deste projeto para outro e cancela este."""
    origem = _projeto_para_operar(request, pk)
    destino = _obter_ou_404(
        Projeto.objects.filter(condominio=origem.condominio),
        request.POST.get("destino"),
    )
    if not pode_operar(request.user, destino.condominio):
        raise PermissionDenied("Esta pessoa não mantém os projetos deste condomínio.")
    try:
        services.juntar_projetos(origem=origem, destino=destino)
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect("projetos:detalhe", pk=origem.pk)
    messages.success(request, f"Trabalho movido para {destino.nome}.")
    return redirect("projetos:detalhe", pk=destino.pk)


@login_required
@require_POST
def criar_etapa(request, pk):
    """Abre uma etapa nova no fim do projeto, escrita na própria linha."""
    alvo = _projeto_para_operar(request, pk)
    formulario = ProjetoItemForm(request.POST)
    if not formulario.is_valid() or not formulario.cleaned_data["nome"].strip():
        messages.error(request, "Dê um nome à etapa.")
        return redirect("projetos:detalhe", pk=alvo.pk)
    try:
        services.criar_etapa(projeto=alvo, nome=formulario.cleaned_data["nome"])
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def criar_entrega(request, pk, item_pk):
    """Abre uma entrega nova no fim de uma etapa."""
    alvo, etapa = _item_para_operar(request, pk, item_pk)
    if etapa.tipo != TipoItemProjeto.ETAPA:
        raise Http404("Etapa não encontrada.")
    formulario = ProjetoItemForm(request.POST)
    if not formulario.is_valid() or not formulario.cleaned_data["nome"].strip():
        messages.error(request, "Dê um nome à entrega.")
        return redirect("projetos:detalhe", pk=alvo.pk)
    try:
        services.criar_entrega(
            projeto=alvo,
            etapa=etapa,
            nome=formulario.cleaned_data["nome"],
            valor_previsto=_decimal_ou_none(request.POST.get("valor_previsto")),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    return redirect("projetos:detalhe", pk=alvo.pk)


@login_required
@require_POST
def renomear_item(request, pk, item_pk):
    """Renomeia uma etapa ou entrega pelo toque no nome dela."""
    alvo, item = _item_para_operar(request, pk, item_pk)
    formulario = ProjetoItemForm(request.POST, instance=item)
    if not formulario.is_valid() or not formulario.cleaned_data["nome"].strip():
        messages.error(request, "O nome não pode ficar em branco.")
        return redirect("projetos:detalhe", pk=alvo.pk)
    try:
        services.renomear_item(item=item, nome=formulario.cleaned_data["nome"])
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    return redirect("projetos:detalhe", pk=alvo.pk)


# -- Propostas de fornecedor ----------------------------------------------------
#
# A proposta chega em arquivo para uma entrega do projeto ou uma demanda. Ela é
# lida por regras — sem IA —, conferida e comparada com as demais. A tela só
# mostra a leitura; escolher é a decisão de um toque, e é o item que passa a
# valer o valor contratado.


def _propostas_do_item(item):
    """As propostas que respondem a uma entrega ou etapa, do mais recente."""
    return list(
        PropostaFornecedor.objects.filter(projeto_item=item)
        .select_related("fornecedor")
        .order_by("-criado_em")
    )


def _propostas_da_demanda(demanda):
    """As propostas que respondem a uma demanda, do mais recente."""
    return list(
        PropostaFornecedor.objects.filter(demanda=demanda)
        .select_related("fornecedor")
        .order_by("-criado_em")
    )


def _bloco_propostas_item(request, projeto, item) -> dict:
    """O bloco de propostas de uma entrega ou etapa do projeto."""
    return propostas_tela.bloco_do_item(request, projeto, item)


def _propostas_da_manutencao(manutencao):
    """As propostas que respondem a uma ocorrência de manutenção."""
    return list(
        PropostaFornecedor.objects.filter(manutencao=manutencao)
        .select_related("fornecedor")
        .order_by("-criado_em")
    )


def _bloco_pagamentos_item(request, projeto, item) -> dict:
    """A seção "Pagamentos" de uma entrega ou etapa do projeto.

    Traz as linhas do balanço já ligadas à entrega/etapa e o atalho para ligar
    uma nova. A montagem é a mesma em toda tela: uma lista curta e o ícone.
    """
    from apps.balancos import vinculos
    from apps.balancos.permissoes import pode_corrigir_balanco

    return {
        "itens": vinculos.pagamentos_para_tela(item, "projeto_item"),
        "ligar_url": reverse("balancos:escolher_linha"),
        "pode_ligar": pode_corrigir_balanco(request.user, projeto.condominio),
    }


def _bloco_propostas_demanda(request, demanda) -> dict:
    """O bloco de propostas de uma demanda."""
    return propostas_tela.bloco_da_demanda(request, demanda)


def _demanda_para_propostas(request, pk):
    """A demanda cujas propostas esta pessoa mantém, ou a recusa devida."""
    visiveis = _condominios_para_ver(request)
    demanda = _obter_ou_404(Demanda.objects.filter(condominio__in=visiveis), pk)
    if not pode_operar(request.user, demanda.condominio):
        raise PermissionDenied(
            "Esta pessoa não mantém as propostas deste condomínio."
        )
    return demanda


def _manutencao_para_propostas(request, pk):
    """A ocorrência cujas propostas esta pessoa mantém, ou a recusa devida."""
    visiveis = _condominios_para_ver(request)
    manutencao = _obter_ou_404(
        Manutencao.objects.filter(condominio__in=visiveis), pk
    )
    if not pode_operar(request.user, manutencao.condominio):
        raise PermissionDenied(
            "Esta pessoa não mantém as propostas deste condomínio."
        )
    return manutencao


def _voltar_para_orcamentos(manutencao) -> str:
    """O endereço do detalhe da ocorrência, na altura da seção de orçamentos."""
    return reverse("manutencoes:detalhe", args=[manutencao.pk]) + "#orcamentos"


def _render_propostas(request, *, titulo, url_voltar, bloco, base):
    """A tela das propostas de um destino: o envio, a lista e a comparação."""
    contexto = {
        **base,
        "titulo": titulo,
        "url_voltar": url_voltar,
        "bloco": bloco,
    }
    return render(request, "pages/governanca/propostas.html", contexto)


def _render_comparacao(request, propostas_baixadas, *, titulo, url_voltar, base):
    """A comparação lado a lado das propostas de um destino."""
    contexto = {
        **base,
        "titulo": titulo,
        "url_voltar": url_voltar,
        "comparacao": propostas_tela.comparacao_para_tela(propostas_baixadas),
    }
    return render(request, "pages/governanca/propostas_comparar.html", contexto)


@login_required
def propostas_item(request, pk, item_pk):
    """As propostas de uma entrega ou etapa, abertas para ler e escolher."""
    projeto_em_vista, item = _item_para_operar(request, pk, item_pk)
    base = _base_dos_projetos(
        _condominios_dos_projetos(request), projeto_em_vista.condominio
    )
    return _render_propostas(
        request,
        titulo=f"Propostas — {item.nome}",
        url_voltar=reverse("projetos:detalhe", args=[projeto_em_vista.pk]),
        bloco=_bloco_propostas_item(request, projeto_em_vista, item),
        base=base,
    )


@login_required
@require_POST
def anexar_proposta(request, pk, item_pk):
    """Lê uma proposta que chegou em arquivo para uma entrega ou etapa."""
    projeto_em_vista, item = _item_para_operar(request, pk, item_pk)
    destino = reverse("projetos:propostas_item", args=[projeto_em_vista.pk, item.pk])
    arquivo = request.FILES.get("arquivo")
    if arquivo is None:
        messages.error(request, "Escolha o arquivo da proposta.")
        return redirect(destino)
    try:
        services.importar_proposta_do_arquivo(
            condominio=projeto_em_vista.condominio,
            criado_por=request.user,
            arquivo=arquivo,
            projeto_item=item,
        )
    except (arquivos.ErroDeArquivo, ErroDeStorage, services.ErroDeGovernanca) as erro:
        messages.error(request, str(erro))
        return redirect(destino)
    messages.success(request, "Proposta lida. Confira as contas e o que falta.")
    return redirect(destino)


@login_required
def comparar_propostas(request, pk, item_pk):
    """As propostas da entrega, lado a lado."""
    projeto_em_vista, item = _item_para_operar(request, pk, item_pk)
    base = _base_dos_projetos(
        _condominios_dos_projetos(request), projeto_em_vista.condominio
    )
    return _render_comparacao(
        request,
        _propostas_do_item(item),
        titulo=f"Comparar propostas — {item.nome}",
        url_voltar=reverse("projetos:propostas_item", args=[projeto_em_vista.pk, item.pk]),
        base=base,
    )


@login_required
@require_POST
def escolher_proposta(request, pk, item_pk, proposta_pk):
    """Adota a proposta para a entrega e descarta as demais do mesmo destino."""
    projeto_em_vista, item = _item_para_operar(request, pk, item_pk)
    proposta = _obter_ou_404(
        PropostaFornecedor.objects.filter(projeto_item=item), proposta_pk
    )
    try:
        services.escolher_proposta(proposta=proposta, usuario=request.user)
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Proposta escolhida para a entrega.")
    return redirect("projetos:propostas_item", pk=projeto_em_vista.pk, item_pk=item.pk)


@login_required
@require_POST
def descartar_proposta(request, pk, item_pk, proposta_pk):
    """Tira a proposta da comparação sem apagá-la, guardando o motivo."""
    projeto_em_vista, item = _item_para_operar(request, pk, item_pk)
    proposta = _obter_ou_404(
        PropostaFornecedor.objects.filter(projeto_item=item), proposta_pk
    )
    try:
        services.descartar_proposta(
            proposta=proposta, motivo=request.POST.get("motivo", "")
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Proposta descartada.")
    return redirect("projetos:propostas_item", pk=projeto_em_vista.pk, item_pk=item.pk)


@login_required
def propostas_demanda(request, pk):
    """As propostas de uma demanda, abertas para ler e escolher."""
    demanda = _demanda_para_propostas(request, pk)
    return _render_propostas(
        request,
        titulo=f"Propostas — {demanda.titulo}",
        url_voltar=reverse("demandas:detalhe", args=[demanda.pk]),
        bloco=_bloco_propostas_demanda(request, demanda),
        base=_base_da_pagina(request),
    )


@login_required
@require_POST
def anexar_proposta_demanda(request, pk):
    """Lê as propostas que chegaram em arquivo para uma demanda.

    Vários arquivos de uma vez: cada um é lido por conta própria. O erro de um
    não impede os outros — a mensagem diz de qual arquivo foi o problema.
    """
    demanda = _demanda_para_propostas(request, pk)
    destino = reverse("governanca:propostas_demanda", args=[demanda.pk])
    arquivos = [arquivo for arquivo in request.FILES.getlist("arquivo") if arquivo]
    if not arquivos:
        messages.error(request, "Escolha o arquivo da proposta.")
        return redirect(destino)
    lidas = 0
    for arquivo in arquivos:
        try:
            services.importar_proposta_do_arquivo(
                condominio=demanda.condominio,
                criado_por=request.user,
                arquivo=arquivo,
                demanda=demanda,
            )
        except (arquivos.ErroDeArquivo, ErroDeStorage, services.ErroDeGovernanca) as erro:
            messages.error(request, f"{arquivo.name}: {erro}")
            continue
        lidas += 1
    if lidas:
        messages.success(
            request,
            f"{lidas} proposta(s) lida(s). Confira as contas e o que falta.",
        )
    return redirect(destino)


@login_required
def comparar_propostas_demanda(request, pk):
    """As propostas da demanda, lado a lado."""
    demanda = _demanda_para_propostas(request, pk)
    return _render_comparacao(
        request,
        _propostas_da_demanda(demanda),
        titulo=f"Comparar propostas — {demanda.titulo}",
        url_voltar=reverse("governanca:propostas_demanda", args=[demanda.pk]),
        base=_base_da_pagina(request),
    )


@login_required
@require_POST
def escolher_proposta_demanda(request, pk, proposta_pk):
    """Adota a proposta para a demanda e descarta as demais do mesmo destino."""
    demanda = _demanda_para_propostas(request, pk)
    proposta = _obter_ou_404(
        PropostaFornecedor.objects.filter(demanda=demanda), proposta_pk
    )
    try:
        services.escolher_proposta(proposta=proposta, usuario=request.user)
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Proposta escolhida para a demanda.")
    return redirect("governanca:propostas_demanda", pk=demanda.pk)


@login_required
@require_POST
def descartar_proposta_demanda(request, pk, proposta_pk):
    """Tira a proposta da demanda da comparação sem apagá-la, guardando o motivo."""
    demanda = _demanda_para_propostas(request, pk)
    proposta = _obter_ou_404(
        PropostaFornecedor.objects.filter(demanda=demanda), proposta_pk
    )
    try:
        services.descartar_proposta(
            proposta=proposta, motivo=request.POST.get("motivo", "")
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Proposta descartada.")
    return redirect("governanca:propostas_demanda", pk=demanda.pk)


@login_required
@require_POST
def contratar_proposta_demanda(request, pk, proposta_pk):
    """Transforma a proposta escolhida em serviço, lembrando a alçada."""
    demanda = _demanda_para_propostas(request, pk)
    if not pode_contratar(request.user, demanda.condominio):
        raise PermissionDenied("Só a síndica ou a administradora contratam.")
    proposta = _obter_ou_404(
        PropostaFornecedor.objects.filter(demanda=demanda), proposta_pk
    )
    necessario = request.POST.get("necessario", "1") == "1"
    try:
        services.contratar_proposta(
            proposta=proposta, usuario=request.user, necessario=necessario
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect("demandas:detalhe", pk=demanda.pk)
    messages.success(request, "Contratado. O serviço já está na demanda.")
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def registrar_aprovacao_demanda(request, pk):
    """Guarda no histórico quem aprovou o gasto, com o comprovante se houver."""
    demanda = _demanda_para_propostas(request, pk)
    if not pode_contratar(request.user, demanda.condominio):
        raise PermissionDenied(
            "Só a síndica ou a administradora registram a aprovação."
        )
    try:
        data = date.fromisoformat(request.POST.get("data") or "")
    except ValueError:
        data = timezone.localdate()
    services.registrar_aprovacao_da_demanda(
        demanda=demanda,
        usuario=request.user,
        quem=request.POST.get("quem", "conselho"),
        data=data,
        conselheiros=request.POST.get("conselheiros", ""),
        arquivo=request.FILES.get("comprovante"),
    )
    messages.success(request, "Aprovação registrada no histórico.")
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def anexar_proposta_manutencao(request, pk):
    """Lê as propostas que chegaram em arquivo para uma ocorrência de manutenção.

    Vários arquivos de uma vez: cada um é lido por conta própria. O erro de um
    não impede os outros — a mensagem diz de qual arquivo foi o problema.
    """
    manutencao = _manutencao_para_propostas(request, pk)
    destino = _voltar_para_orcamentos(manutencao)
    arquivos = [arquivo for arquivo in request.FILES.getlist("arquivo") if arquivo]
    if not arquivos:
        messages.error(request, "Escolha o arquivo da proposta.")
        return redirect(destino)
    lidas = 0
    for arquivo in arquivos:
        try:
            services.importar_proposta_do_arquivo(
                condominio=manutencao.condominio,
                criado_por=request.user,
                arquivo=arquivo,
                manutencao=manutencao,
            )
        except (arquivos.ErroDeArquivo, ErroDeStorage, services.ErroDeGovernanca) as erro:
            messages.error(request, f"{arquivo.name}: {erro}")
            continue
        lidas += 1
    if lidas:
        messages.success(
            request,
            f"{lidas} proposta(s) lida(s). Confira as contas e o que falta.",
        )
    return redirect(destino)


@login_required
def comparar_propostas_manutencao(request, pk):
    """As propostas da ocorrência, lado a lado."""
    manutencao = _manutencao_para_propostas(request, pk)
    return _render_comparacao(
        request,
        _propostas_da_manutencao(manutencao),
        titulo=f"Comparar propostas — {manutencao.titulo}",
        url_voltar=_voltar_para_orcamentos(manutencao),
        base=_base_da_pagina(request),
    )


@login_required
@require_POST
def escolher_proposta_manutencao(request, pk, proposta_pk):
    """Adota a proposta para a ocorrência e descarta as demais do mesmo destino."""
    manutencao = _manutencao_para_propostas(request, pk)
    proposta = _obter_ou_404(
        PropostaFornecedor.objects.filter(manutencao=manutencao), proposta_pk
    )
    usar_nas_proximas = request.POST.get("usar_nas_proximas") == "1"
    try:
        services.escolher_proposta(
            proposta=proposta,
            usuario=request.user,
            usar_nas_proximas=usar_nas_proximas,
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Proposta escolhida para esta ocorrência.")
    return redirect(_voltar_para_orcamentos(manutencao))


@login_required
@require_POST
def descartar_proposta_manutencao(request, pk, proposta_pk):
    """Tira a proposta da ocorrência da comparação sem apagá-la."""
    manutencao = _manutencao_para_propostas(request, pk)
    proposta = _obter_ou_404(
        PropostaFornecedor.objects.filter(manutencao=manutencao), proposta_pk
    )
    try:
        services.descartar_proposta(
            proposta=proposta, motivo=request.POST.get("motivo", "")
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Proposta descartada.")
    return redirect(_voltar_para_orcamentos(manutencao))


@login_required
@require_POST
def projeto_da_proposta(request, pk, proposta_pk):
    """Abre um projeto a partir da proposta escolhida para uma demanda."""
    demanda = _demanda_para_propostas(request, pk)
    proposta = _obter_ou_404(
        PropostaFornecedor.objects.filter(demanda=demanda), proposta_pk
    )
    try:
        projeto = services.abrir_projeto_da_proposta(
            proposta=proposta, usuario=request.user
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect("governanca:propostas_demanda", pk=demanda.pk)
    messages.success(request, f"Projeto {projeto.identificacao} aberto a partir da proposta.")
    return redirect("projetos:detalhe", pk=projeto.pk)


def _condominio_das_propostas(request):
    """O condomínio em vista, para quem mantém as propostas dele."""
    visiveis = _condominios_para_ver(request)
    atual = _condominio_atual(request, visiveis)
    if not pode_operar(request.user, atual):
        raise PermissionDenied("Esta pessoa não mantém as propostas deste condomínio.")
    return atual


def _destino_das_recebidas(atual) -> str:
    return reverse("governanca:propostas_recebidas") + f"?condominio={atual.pk}"


@login_required
def propostas_recebidas(request):
    """P2 — "Recebi uma proposta": o envio e as propostas que esperam destino."""
    from . import propostas_recebidas as recebidas

    atual = _condominio_das_propostas(request)
    demandas = list(recebidas.demandas_abertas(atual))
    etapas = list(recebidas.etapas_de_obras_abertas(atual))
    itens = []
    for proposta in recebidas.sem_destino(atual):
        tela = propostas_tela.proposta_para_tela(
            proposta, escolher_url=lambda p: "", descartar_url=lambda p: ""
        )
        tela["sugestoes"] = recebidas.destinos_sugeridos(proposta, demandas=demandas, etapas=etapas)
        itens.append(tela)
    contexto = {
        **_base_da_pagina(request),
        "itens": itens,
        "demandas": demandas,
        "etapas": etapas,
    }
    return render(request, "pages/governanca/propostas_recebidas.html", contexto)


@login_required
@require_POST
def receber_proposta(request):
    """P2 — Lê os arquivos que chegaram; cada proposta fica esperando destino."""
    atual = _condominio_das_propostas(request)
    destino = _destino_das_recebidas(atual)
    enviados = [arquivo for arquivo in request.FILES.getlist("arquivo") if arquivo]
    if not enviados:
        messages.error(request, "Escolha o arquivo da proposta.")
        return redirect(destino)
    lidas = 0
    for arquivo in enviados:
        try:
            services.importar_proposta_do_arquivo(
                condominio=atual, criado_por=request.user, arquivo=arquivo, sem_destino=True
            )
        except (arquivos.ErroDeArquivo, ErroDeStorage, services.ErroDeGovernanca) as erro:
            messages.error(request, f"{arquivo.name}: {erro}")
            continue
        lidas += 1
    if lidas:
        messages.success(request, f"{lidas} proposta(s) lida(s). Agora diga para onde cada uma vai.")
    return redirect(destino)


@login_required
@require_POST
def destinar_proposta(request, proposta_pk):
    """P2 — Leva a proposta para a demanda ou a etapa escolhida."""
    from . import propostas_recebidas as recebidas

    atual = _condominio_das_propostas(request)
    proposta = _obter_ou_404(recebidas.sem_destino(atual), proposta_pk)
    escolha = (request.POST.get("destino") or "").strip()
    tipo, _, pk = escolha.partition(":")
    demanda = etapa = None
    try:
        if tipo == "demanda":
            demanda = _obter_ou_404(recebidas.demandas_abertas(atual), pk)
        elif tipo == "etapa":
            etapa = _obter_ou_404(recebidas.etapas_de_obras_abertas(atual), pk)
        else:
            raise services.ErroDeGovernanca("Escolha para onde a proposta vai.")
        services.destinar_proposta(
            proposta=proposta, usuario=request.user, demanda=demanda, projeto_item=etapa
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect(_destino_das_recebidas(atual))
    messages.success(request, "Proposta levada. Confira e compare com as outras.")
    if demanda is not None:
        return redirect(reverse("governanca:propostas_demanda", args=[demanda.pk]))
    return redirect(reverse("projetos:propostas_item", args=[etapa.projeto_id, etapa.pk]))


@login_required
@require_POST
def descartar_proposta_recebida(request, proposta_pk):
    """P2 — Descarta a proposta que chegou e não vai para lugar nenhum."""
    from . import propostas_recebidas as recebidas

    atual = _condominio_das_propostas(request)
    proposta = _obter_ou_404(recebidas.sem_destino(atual), proposta_pk)
    services.descartar_proposta(proposta=proposta, motivo=(request.POST.get("motivo") or "").strip()[:200])
    messages.success(request, "Proposta descartada.")
    return redirect(_destino_das_recebidas(atual))


@login_required
@require_POST
def transcrever_audio(request):
    """Transforma a fala em texto do nome do projeto — e para aí.

    É a mesma porta de áudio das Demandas, com a permissão do módulo: quem cria
    projeto, dita. O texto cai no campo que a pessoa digitaria e nada mais
    acontece — interpretar segue sendo trabalho de quem recebeu o texto.
    """
    condominio = _condominio_para_ditar(request)
    arquivo = request.FILES.get("audio")
    resultado = audio.transcrever(
        audio.PedidoDeAudio(
            conteudo=audio.ler_conteudo(arquivo),
            nome_do_arquivo=getattr(arquivo, "name", ""),
            content_type=getattr(arquivo, "content_type", ""),
            condominio=condominio,
            usuario=request.user,
            contexto="governanca",
        )
    )
    if resultado.obtida:
        return JsonResponse({"texto": resultado.texto})
    return JsonResponse({"mensagem": resultado.erro})


def _condominio_para_ditar(request):
    """O condomínio em que esta pessoa pode ditar o nome de um projeto.

    Ditar é escrever, então quem dita é quem cria: a permissão é a mesma de
    operar os projetos do condomínio. O condomínio vem do formulário, conferido
    contra os que a pessoa mantém; com um só, ele é a resposta. Fora da lista,
    não existe para esta pessoa.
    """
    autorizados = condominios_para_operar(request.user)
    if not autorizados.exists():
        raise Http404("Nenhum condomínio disponível.")
    escolhido = (request.POST.get("condominio") or "").strip()
    if escolhido:
        condominio = (
            autorizados.filter(pk=escolhido).first() if _eh_uuid(escolhido) else None
        )
        if condominio is None:
            raise Http404("Condomínio não autorizado.")
        return condominio
    if autorizados.count() == 1:
        return autorizados.first()
    raise Http404("Informe o condomínio do projeto.")


def _primeiro_erro(formulario) -> str:
    """A primeira frase humana de um formulário recusado."""
    for erros in formulario.errors.values():
        if erros:
            return erros[0]
    return "Não foi possível guardar o registro."


def _render_projetos(request, visiveis, atual):
    """A lista: nome, situação, progresso e os dois totais de cada projeto."""
    projetos = list(Projeto.objects.do_condominio(atual).ativos())
    linhas = [_projeto_para_tela(projeto) for projeto in projetos]
    # Os em andamento primeiro; concluídos e cancelados ao fim, em tom apagado.
    ordem = {
        StatusProjeto.EM_ANDAMENTO: 0,
        StatusProjeto.AGUARDANDO: 1,
        StatusProjeto.EM_ESTUDO: 2,
        StatusProjeto.CONCLUIDO: 3,
        StatusProjeto.CANCELADO: 4,
    }
    linhas.sort(key=lambda linha: ordem.get(linha["status_valor"], 9))
    abertos = [p for p in projetos if p.status not in STATUS_SO_LEITURA]
    numeros = {
        "abertos": len(abertos),
        "previsto": _moeda_se_houver(sum((p.previsto_total or Decimal("0") for p in abertos), Decimal("0"))),
        "contratado": _moeda_se_houver(sum((p.contratado_total or Decimal("0") for p in abertos), Decimal("0"))),
        "pendentes": sum(p.total_de_entregas - p.entregas_concluidas for p in abertos),
    }
    contexto = {
        **_base_dos_projetos(visiveis, atual),
        "projetos": linhas,
        "numeros": numeros,
        "pode_operar": pode_operar(request.user, atual),
        "formulario_projeto": ProjetoForm(),
        "voz_disponivel": audio.disponivel(),
    }
    return render(request, "pages/governanca/projetos.html", contexto)


def _render_projeto(request, visiveis, alvo):
    """O detalhe: o topo com os totais, as etapas e as demandas ligadas."""
    etapas = _etapas_para_tela(alvo)
    # As propostas de cada etapa e entrega, montadas uma vez e penduradas na
    # própria linha — a lista aparece no lugar, sem uma tela a mais.
    blocos = {
        item.pk: _bloco_propostas_item(request, alvo, item)
        for item in alvo.itens.all()
    }
    # A seção "Pagamentos" segue o mesmo caminho: o que os balanços já ligaram.
    pagamentos = {
        item.pk: _bloco_pagamentos_item(request, alvo, item)
        for item in alvo.itens.all()
    }
    for etapa in etapas:
        etapa["propostas"] = blocos.get(etapa["pk"])
        etapa["pagamentos"] = pagamentos.get(etapa["pk"])
        for entrega in etapa["entregas"]:
            entrega["propostas"] = blocos.get(entrega["pk"])
            entrega["pagamentos"] = pagamentos.get(entrega["pk"])
    contexto = {
        **_base_dos_projetos(visiveis, alvo.condominio),
        "projeto": _projeto_para_tela(alvo),
        "etapas": etapas,
        "demandas": _demandas_do_projeto(alvo),
        "fornecedores": Fornecedor.objects.filter(
            condominio=alvo.condominio
        ).order_by("nome_razao_social"),
        "pode_operar": pode_operar(request.user, alvo.condominio),
        "formulario_projeto": ProjetoForm(instance=alvo),
        "projetos_para_juntar": Projeto.objects.do_condominio(alvo.condominio)
        .ativos()
        .exclude(pk=alvo.pk),
        "voz_disponivel": audio.disponivel(),
        # As pranchas do acervo ligadas a este projeto e as que a disciplina das
        # etapas sugere. Vem da Governança por leitura, sem vínculo novo aqui.
        **acervo.bloco_do_fato(
            condominio=alvo.condominio,
            documentos=acervo.documentos_do_projeto(alvo),
            ligados_ids=[
                vinculo.documento_id
                for vinculo in acervo.vinculos_do_fato(projeto=alvo)
            ],
            texto=" ".join(alvo.itens.values_list("nome", flat=True)),
            alvo_tipo="projeto",
            alvo_id=alvo.pk,
            voltar=request.get_full_path(),
            pode_ligar=pode_gerenciar_acervo(request.user, alvo.condominio),
        ),
    }
    return render(request, "pages/governanca/projeto.html", contexto)


def _base_dos_projetos(visiveis, atual) -> dict:
    """O que as telas de projeto precisam: o condomínio em vista e o seletor."""
    return {
        "condominios": visiveis,
        "condominio_atual": atual,
        "logo_do_condominio": logo.endereco(atual),
        "mostrar_seletor": visiveis.count() > 1,
    }


# -- Assembleia -----------------------------------------------------------------
#
# A tela que a síndica mostra na reunião. Não guarda número nenhum: tudo sai do
# módulo ``assembleia`` na hora — balanços confirmados, projetos em aberto e a
# convenção do prédio. Aqui só entra a tradução para a tela.


@login_required
def tela_assembleia(request):
    """As contas, o plano e o aumento mínimo, para mostrar na assembleia.

    A autorização é a mesma dos projetos: quem responde pelo condomínio e quem
    supervisiona leem; o morador não entra. Quem acessa o condomínio e não
    responde por ele recebe 403 — a tela existe para essa pessoa, a decisão de
    gastar não é dela.
    """
    visiveis = _condominios_dos_projetos(request)
    atual = _condominio_atual(request, visiveis)
    return _render_assembleia(request, visiveis, atual)


@login_required
@require_POST
def levar_para_o_plano(request):
    """Leva um assunto sugerido pelos moradores ao plano, como um projeto só.

    A assembleia nunca mostra o texto da demanda: o que chega aqui é o assunto
    curto e os ids do grupo. O projeto nasce como pedido, em estudo, com o nome
    do assunto — sem valor, porque ainda não se sabe quanto custa. Levar é
    escrever, e por isso é de quem mantém os projetos do condomínio.
    """
    visiveis = _condominios_dos_projetos(request)
    atual = _condominio_atual(request, visiveis)
    if not pode_operar(request.user, atual):
        raise PermissionDenied("Esta pessoa não mantém os projetos deste condomínio.")
    ids = [valor for valor in request.POST.getlist("ids") if _eh_uuid(valor)]
    demandas = list(
        Demanda.objects.filter(condominio=atual, pk__in=ids).exclude(
            status__in=(StatusDemanda.CONCLUIDA, StatusDemanda.CANCELADA)
        )
    )
    if not demandas:
        messages.error(request, "Nenhum pedido para levar ao plano.")
        return redirect(_destino("governanca:assembleia", atual))
    assunto = (request.POST.get("assunto") or "").strip()
    if not assunto:
        assunto = demandas[0].assunto_curto_do_plano or "Pedido dos moradores"
    try:
        projeto = services.criar_projeto(
            condominio=atual,
            criado_por=request.user,
            nome=assunto,
            classe=ClasseProjeto.PEDIDO,
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return redirect(_destino("governanca:assembleia", atual))
    for demanda in demandas:
        ProjetoDemanda.objects.create(projeto=projeto, demanda=demanda)
    messages.success(request, "Assunto levado para o plano.")
    return redirect(_destino("governanca:assembleia", atual))


@login_required
@require_POST
def registrar_procuracao(request):
    """Registra quem vota no lugar de quem, na assembleia em vista.

    A recusa é do domínio: a convenção limita quantas procurações uma pessoa
    recebe (Art. 7) e impede que quem responde pela gestão vote por procuração.
    Aqui só se lê o motivo e o devolve à tela. Registrar é escrever, e por isso
    é de quem mantém o condomínio.
    """
    visiveis = _condominios_dos_projetos(request)
    atual = _condominio_atual(request, visiveis)
    if not pode_operar(request.user, atual):
        raise PermissionDenied("Esta pessoa não mantém a assembleia deste condomínio.")

    regras = getattr(atual, "regras_da_convencao", None)
    if regras is None:
        messages.error(
            request, "Antes de registrar procurações, preencha as regras da convenção."
        )
        return redirect(_destino("governanca:assembleia", atual))

    pessoas = Pessoa.objects.filter(condominio=atual, ativa=True)
    outorgante = _obter_ou_404(pessoas, request.POST.get("outorgante"))
    procurador = _obter_ou_404(pessoas, request.POST.get("procurador"))
    quantas_recebidas = ProcuracaoAssembleia.objects.filter(
        condominio=atual, procurador=procurador
    ).count()
    recusa = convencao.validar_procuracao(
        regras, outorgante, procurador, quantas_recebidas=quantas_recebidas
    )
    if recusa:
        messages.error(request, recusa)
        return redirect(_destino("governanca:assembleia", atual))

    ProcuracaoAssembleia.objects.create(
        condominio=atual,
        outorgante=outorgante,
        procurador=procurador,
        criado_por=request.user,
    )
    messages.success(request, "Procuração registrada.")
    return redirect(_destino("governanca:assembleia", atual))


def _render_assembleia(request, visiveis, atual):
    """Monta os números da assembleia: contas, plano, pedidos e a taxa.

    Nada é recalculado aqui: os números vêm do módulo ``assembleia``. Esta
    função só traduz — diz quanto entra e sai, de onde vem a falta, quais
    projetos pesam e o que cada plano cobra — para a tela mostrar sem pensar.
    """
    base = assembleia.base_financeira(atual)
    blocos = assembleia.projetos_do_plano(atual)
    pedidos = assembleia.pedidos_sem_plano(atual)
    fracoes = assembleia.fracoes_conferidas(atual)
    arrecadacao = assembleia.arrecadacao_efetiva(atual)

    total_por_classe = {bloco.classe: bloco.total for bloco in blocos}
    criticas = total_por_classe.get(ClasseProjeto.CRITICA, Decimal("0"))
    necessarias = total_por_classe.get(ClasseProjeto.NECESSARIA, Decimal("0"))
    melhorias_e_pedidos = total_por_classe.get(
        ClasseProjeto.MELHORIA, Decimal("0")
    ) + total_por_classe.get(ClasseProjeto.PEDIDO, Decimal("0"))
    sem_valor = sum(bloco.sem_valor for bloco in blocos)
    total_com_valor = criticas + necessarias + melhorias_e_pedidos

    prazo = _prazo_do_pedido(request)
    degraus = assembleia.escada(
        base=base,
        criticas=criticas,
        necessarias=necessarias,
        melhorias_e_pedidos=melhorias_e_pedidos,
        arrecadacao=arrecadacao,
        prazo=prazo,
    )
    tipos_por_degrau = [
        assembleia.aumento_por_tipo(
            atual,
            degrau.valor_mensal,
            taxa_extra_media=base.taxa_extra_recente,
            arrecadacao_efetiva=arrecadacao,
            arrecadacao=atual.arrecadacao_ordinaria_mensal,
        )
        for degrau in degraus
    ]
    faltas_por_degrau = _faltas_por_degrau(blocos)
    degraus_para_tela = [
        _degrau_para_tela(degrau, faltas_por_degrau.get(degrau.numero, ""))
        for degrau in degraus
    ]
    linhas_do_rateio = _linhas_do_rateio(degraus, tipos_por_degrau)

    from apps.governanca import assembleia_tela

    linhas_do_plano = _plano_para_tela(blocos)
    detalhes_dos_projetos = _detalhes_dos_projetos(blocos)
    for detalhe in detalhes_dos_projetos.values():
        detalhe["descricao"] = assembleia_tela.sem_unidade(detalhe.get("descricao") or "")
        detalhe["observacao"] = assembleia_tela.sem_unidade(detalhe.get("observacao") or "")
    for linha in linhas_do_plano:
        linha["nome"] = assembleia_tela.sem_unidade(linha["nome"])
        descricao = (detalhes_dos_projetos.get(str(linha["id"])) or {}).get("descricao") or ""
        linha["dica"] = descricao[:160]
    from apps.demandas.constants import OrigemDemanda

    ids_dos_pedidos = [pk for pedido in pedidos for pk in pedido.ids]
    de_morador = {
        str(pk)
        for pk in Demanda.objects.filter(pk__in=ids_dos_pedidos)
        .filter(Q(origem=OrigemDemanda.MORADOR) | Q(solicitante__isnull=False))
        .values_list("pk", flat=True)
    }
    pedidos_para_tela = [
        {
            "assunto": pedido.assunto,
            "assunto_tela": assembleia_tela.sem_unidade(pedido.assunto),
            "quantidade": pedido.quantidade,
            "de_moradores": sum(1 for pk in pedido.ids if str(pk) in de_morador),
            "ids": pedido.ids,
        }
        for pedido in pedidos
    ]
    try:
        predio_hoje = assembleia_tela.predio_para_assembleia(atual)
    except Exception:  # a seção do prédio nunca derruba a assembleia
        import logging

        logging.getLogger(__name__).exception("assembleia: prédio hoje falhou")
        predio_hoje = None

    try:
        mes_a_mes = assembleia_mes.visao(atual, request.GET.get("mes"))
    except Exception:  # o mês a mês nunca derruba a assembleia
        import logging

        logging.getLogger(__name__).exception("assembleia: mês a mês falhou")
        mes_a_mes = None

    try:
        from apps.governanca import assembleia_projeto

        obras_no_predio = assembleia_projeto.obras_no_predio(atual)
    except Exception:  # a camada de obras nunca derruba a assembleia
        import logging

        logging.getLogger(__name__).exception("assembleia: obras no prédio falhou")
        obras_no_predio = []

    projetos_para_escolher, locais_do_predio = [], []
    if pode_operar(request.user, atual):
        try:
            from apps.governanca import assembleia_projeto

            projetos_para_escolher = assembleia_projeto.projetos_para_escolher(atual)
            locais_do_predio = assembleia_projeto.locais_do_desenho()
        except Exception:
            import logging

            logging.getLogger(__name__).exception("assembleia: escolher obras falhou")

    contexto = {
        **_base_dos_projetos(visiveis, atual),
        "pode_operar": pode_operar(request.user, atual),
        "base": base,
        "dinheiro": assembleia_tela.separar_saldos(assembleia_dinheiro.onde_esta_o_dinheiro(atual)),
        "mes_a_mes": mes_a_mes,
        "obras_no_predio": obras_no_predio,
        "obras_json": [{"id": obra["id"], "locais": obra["locais"], "discreta": obra.get("discreta", False)} for obra in obras_no_predio],
        "projetos_para_escolher": projetos_para_escolher,
        "locais_do_predio": locais_do_predio,
        "pauta": list(ItemDePauta.objects.filter(condominio=atual, ativo=True).order_by("ordem", "criado_em")),
        "pauta_fora": list(ItemDePauta.objects.filter(condominio=atual, ativo=False).order_by("-atualizado_em")),
        "contas": _contas_para_tela(base),
        "barras_da_falta": _barras_para_tela(base),
        "aviso_taxa_extra": _aviso_taxa_para_tela(atual, base),
        "balancos_usados": _balancos_para_tela(atual),
        # As frases antigas da seção 1 seguem calculadas: os testes que leem a
        # taxa extra da seção 1 dependem delas. A tela mostra os números.
        "frases_das_contas": _frases_das_contas(atual, base),
        "linhas_do_plano": linhas_do_plano,
        "plano_em_grupos": assembleia_tela.plano_em_grupos(linhas_do_plano),
        "detalhes_dos_projetos": detalhes_dos_projetos,
        "blocos": _blocos_para_tela(blocos),
        "resumo_do_plano": {
            "total": _moeda(total_com_valor) if total_com_valor else "",
            "sem_valor": sem_valor,
        },
        "pedidos_sem_plano": pedidos_para_tela,
        "predio_hoje": predio_hoje,
        "aviso_de_fracoes": _aviso_de_fracoes(fracoes),
        "aviso_sem_valor": (
            f"Total no plano: {_moeda(total_com_valor)} · {sem_valor} itens ainda "
            "sem valor — o aumento real será maior."
            if sem_valor
            else ""
        ),
        "prazo": prazo,
        "prazos": assembleia.PRAZOS,
        "degraus": degraus_para_tela,
        "degraus_da_taxa": _degraus_para_taxa(degraus_para_tela, linhas_do_rateio),
        "frase_do_degrau_2": _frase_do_degrau_2(degraus_para_tela),
        "linhas_do_rateio": linhas_do_rateio,
        "tem_boleto_de_hoje": any(linha["boleto_hoje"] for linha in linhas_do_rateio),
        "decisoes_em_aberto": _decisoes_em_aberto(atual),
        "ratificacoes": _pagamentos_a_ratificar(atual),
        "convocacao": _convocacao_para_tela(request, atual),
        "para_ratificar": convencao.projetos_para_ratificar(atual),
    }
    return render(request, "pages/governanca/assembleia.html", contexto)


# -- Ocorrências do regimento ---------------------------------------------------
#
# A infração que vira advertência ou multa. A ocorrência nasce de um relato — a
# portaria, uma demanda, a síndica — e só se aplica depois de o conselho ser
# consultado. O morador nunca vê a ocorrência de outra unidade: quem entra aqui
# é a gestão. Quem não enxerga a governança não descobre que a tela existe.


@login_required
def tela_ocorrencias(request):
    """As ocorrências do regimento e o que a reincidência sugere aplicar."""
    atual = _condominio_para_operar(request)
    return _render_ocorrencias(request, _condominios_para_ver(request), atual)


def _ocorrencia_para_tela(ocorrencia) -> dict:
    """Uma ocorrência com a medida que a reincidência sugere agora."""
    sugestao = convencao.sugerir_medida(
        ocorrencia.condominio,
        ocorrencia.unidade,
        ocorrencia.item,
        ocorrencia.gravidade,
        data_ocorrencia=ocorrencia.data,
    )
    return {
        "pk": ocorrencia.pk,
        "unidade": getattr(ocorrencia.unidade, "rotulo", None) or str(ocorrencia.unidade),
        "data": ocorrencia.data,
        "item": ocorrencia.get_item_display(),
        "item_valor": ocorrencia.item,
        "gravidade": ocorrencia.get_gravidade_display(),
        "descricao": ocorrencia.descricao,
        "origem": ocorrencia.get_origem_display(),
        "medida": ocorrencia.get_medida_display() if ocorrencia.medida else "",
        "aplicada": ocorrencia.aplicada,
        "conselho_consultado": ocorrencia.conselho_consultado,
        "texto": ocorrencia.texto,
        "recurso_decisao": ocorrencia.recurso_decisao,
        "sugestao": sugestao,
    }


def _novo_do_pedido(request) -> dict:
    """A ocorrência que a tela já abre preenchida, quando a portaria manda."""
    if request.GET.get("abrir") != "criar":
        return {}
    item = (request.GET.get("item") or "").strip()
    if item not in ItemDoRegimento.values:
        item = ""
    return {
        "item": item,
        "descricao": (request.GET.get("descricao") or "").strip(),
    }


def _render_ocorrencias(request, visiveis, atual):
    """A lista de ocorrências com a sugestão de medida lida na hora."""
    ocorrencias = (
        OcorrenciaRegimento.objects.filter(condominio=atual)
        .select_related("unidade")
        .order_by("-data", "-criado_em")
    )
    contexto = {
        **_base_dos_projetos(visiveis, atual),
        "ocorrencias": [_ocorrencia_para_tela(o) for o in ocorrencias],
        "regras": getattr(atual, "regras_da_convencao", None),
        "unidades": Unidade.objects.do_condominio(atual).ativas(),
        "itens": ItemDoRegimento.choices,
        "gravidades": GravidadeDaOcorrencia.choices,
        "novo": _novo_do_pedido(request),
    }
    return render(request, "pages/governanca/ocorrencias.html", contexto)


@login_required
@require_POST
def registrar_ocorrencia(request):
    """Registra uma ocorrência do regimento a partir do relato da gestão."""
    atual = _condominio_para_operar(request)
    unidade = _obter_ou_404(
        Unidade.objects.do_condominio(atual).ativas(), request.POST.get("unidade")
    )
    item = (request.POST.get("item") or "").strip()
    if item not in ItemDoRegimento.values:
        messages.error(request, "Escolha o item do regimento.")
        return redirect(_destino("governanca:ocorrencias", atual))
    data = _data_do_post(request.POST.get("data")) or timezone.localdate()
    gravidade = (request.POST.get("gravidade") or "").strip()
    if gravidade not in GravidadeDaOcorrencia.values:
        gravidade = convencao.gravidade_sugerida(item)
    origem = (request.POST.get("origem") or "").strip()
    if origem not in OrigemDaOcorrencia.values:
        origem = OrigemDaOcorrencia.SINDICA
    OcorrenciaRegimento.objects.create(
        condominio=atual,
        unidade=unidade,
        data=data,
        item=item,
        gravidade=gravidade,
        descricao=(request.POST.get("descricao") or "").strip(),
        origem=origem,
        registrada_por=request.user,
    )
    messages.success(request, "Ocorrência registrada.")
    return redirect(_destino("governanca:ocorrencias", atual))


@login_required
@require_POST
def aplicar_ocorrencia(request, pk):
    """Aplica a advertência ou a multa, depois de o conselho ser consultado.

    A medida é a que a reincidência sugere, salvo se a gestão escolher outra. O
    texto sai da convenção, citando o item, a data e o prazo de recurso.
    """
    atual = _condominio_para_operar(request)
    ocorrencia = _obter_ou_404(
        OcorrenciaRegimento.objects.filter(condominio=atual), pk
    )
    regras = getattr(atual, "regras_da_convencao", None)
    if regras is None:
        messages.error(
            request, "Preencha as regras da convenção antes de aplicar a medida."
        )
        return redirect(_destino("governanca:ocorrencias", atual))
    medida = (request.POST.get("medida") or "").strip()
    if medida not in MedidaDaOcorrencia.values:
        medida = convencao.sugerir_medida(
            atual,
            ocorrencia.unidade,
            ocorrencia.item,
            ocorrencia.gravidade,
            data_ocorrencia=ocorrencia.data,
        ).medida
    ocorrencia.medida = medida
    ocorrencia.conselho_consultado = request.POST.get("conselho_consultado") == "on"
    ocorrencia.texto = convencao.texto_da_notificacao(regras, ocorrencia)
    ocorrencia.aplicada_em = timezone.now()
    ocorrencia.save()
    messages.success(request, "Medida aplicada.")
    return redirect(_destino("governanca:ocorrencias", atual))


@login_required
@require_POST
def registrar_recurso(request, pk):
    """Registra a decisão do recurso, tomada com o conselho."""
    atual = _condominio_para_operar(request)
    ocorrencia = _obter_ou_404(
        OcorrenciaRegimento.objects.filter(condominio=atual), pk
    )
    ocorrencia.recurso_decisao = (request.POST.get("decisao") or "").strip()
    ocorrencia.save()
    messages.success(request, "Recurso registrado.")
    return redirect(_destino("governanca:ocorrencias", atual))


# -- Regras do prédio -----------------------------------------------------------


@login_required
def regras_do_predio(request):
    """As regras mais pedidas, em linguagem simples, cada uma com o artigo.

    É leitura institucional, sem dado de morador: a mesma resposta que o
    "Pergunte ao prédio" consulta antes de responder.
    """
    atual = _condominio_para_operar(request)
    termo = (request.GET.get("q") or "").strip()
    contexto = {
        **_base_dos_projetos(_condominios_para_ver(request), atual),
        "regras": convencao.regras_sobre(termo),
        "termo": termo,
    }
    return render(request, "pages/governanca/regras.html", contexto)


# Tom da borda de cada classe na grade do plano. Crítica pede ação agora;
# necessária pede decisão; o resto não ganha destaque.
BORDA_POR_CLASSE = {
    ClasseProjeto.CRITICA: "danger",
    ClasseProjeto.NECESSARIA: "warning",
}

# Como cada classe aparece no chip da grade, em uma palavra.
CHIP_POR_CLASSE = {
    ClasseProjeto.CRITICA: "Crítica",
    ClasseProjeto.NECESSARIA: "Necessária",
    ClasseProjeto.MELHORIA: "Melhoria",
    ClasseProjeto.PEDIDO: "Pedido",
}


def _percentual_barra(parte, todo) -> int:
    """A largura de uma barra em %, de 0 a 100. Sem todo, zero."""
    if todo is None or todo <= 0:
        return 0
    return max(0, min(100, int(parte / todo * 100)))


def _contas_para_tela(base) -> dict:
    """Os quatro números da seção 1, com as barras que os comparam."""
    if not base.meses_usados:
        return {}
    return {
        "meses": base.meses_usados,
        "entra": _moeda(base.receita_media),
        "sai": _moeda(base.despesa_media),
        "resultado": _moeda(base.resultado_medio),
        "resultado_negativo": base.resultado_medio < 0,
        "resultado_abs": _moeda(abs(base.resultado_medio)),
        "caixa": _moeda(base.caixa_atual),
        "reserva": _moeda(base.reserva_minima),
        "caixa_percentual": _percentual_barra(base.caixa_atual, base.reserva_minima),
        "caixa_abaixo_da_reserva": base.caixa_atual < base.reserva_minima,
    }


def _barras_para_tela(base) -> list[dict]:
    """As barras de "de onde vem a falta", com a largura relativa à maior."""
    barras = assembleia.onde_vem_a_falta(base)
    if not barras:
        return []
    maior = max((abs(barra.valor) for barra in barras), default=Decimal("0"))
    linhas = []
    for barra in barras:
        linhas.append(
            {
                "rotulo": barra.rotulo,
                "valor": _moeda(barra.valor),
                "sinal": barra.sinal,
                "positivo": barra.valor >= 0,
                "largura": _percentual_barra(abs(barra.valor), maior),
            }
        )
    return linhas


def _aviso_taxa_para_tela(condominio, base) -> dict:
    """O aviso âmbar quando a taxa extra acaba em até seis meses."""
    aviso = assembleia.aviso_da_taxa_extra(condominio, base)
    if aviso is None:
        return {}
    return {"mes_ano": aviso.mes_ano, "falta": _moeda(aviso.falta)}


def _balancos_para_tela(condominio) -> list[dict]:
    """Os balanços que a base usou, para abrir no toque da seção 1."""
    return [
        {
            "mes": f"{linha['competencia']:%m/%Y}",
            "receita": _moeda(linha["receita"]),
            "despesa": _moeda(linha["despesa"]),
            "pk": linha["balanco_pk"],
        }
        for linha in assembleia.balancos_usados(condominio)
    ]


def _plano_para_tela(blocos) -> list[dict]:
    """A grade única do plano: os blocos do domínio achatados em linhas.

    A ordem já vem pronta — crítica, necessária, melhoria, pedido e, no fim,
    quem está sem classe. Cada linha carrega a borda que a destaca.
    """
    linhas = []
    for bloco in blocos:
        for item in bloco.itens:
            linhas.append(
                {
                    "id": item.id,
                    "nome": item.nome,
                    "classe": item.classe,
                    "classe_titulo": bloco.titulo,
                    "classe_chip": CHIP_POR_CLASSE.get(item.classe, ""),
                    "falta_pagar": "" if item.sem_valor else _moeda(item.valor),
                    "valor_bruto": "" if item.sem_valor else f"{item.valor:.2f}",
                    "sem_valor": item.sem_valor,
                    "sem_classe": item.sem_classe,
                    "fonte_rotulo": item.fonte_rotulo,
                    "fonte_estimada": item.fonte_do_valor == FonteDoValor.ESTIMATIVA,
                    "pedidos": item.pedidos_de_moradores,
                    "borda": BORDA_POR_CLASSE.get(item.classe, ""),
                }
            )
    return linhas


def _detalhes_dos_projetos(blocos) -> dict:
    """O que a tela do projeto mostra quando o item é tocado na grade.

    Lê o previsto e o contratado do próprio projeto — as duas somas das suas
    etapas — e a origem do valor: de qual orçamento ou estimativa ele veio. Não
    recalcula nada: só apresenta o que já está no cadastro.
    """
    ids = [item.id for bloco in blocos for item in bloco.itens]
    if not ids:
        return {}
    detalhes = {}
    for projeto in Projeto.objects.filter(pk__in=ids).select_related("criado_por"):
        detalhes[str(projeto.pk)] = {
            "situacao": projeto.get_status_display(),
            "classe": projeto.get_classe_display() or "Ainda sem classe",
            "fonte": projeto.get_fonte_do_valor_display(),
            "previsto": _moeda_se_houver(projeto.previsto_total),
            "contratado": _moeda_se_houver(projeto.contratado_total),
            "identificacao": projeto.identificacao,
            "descricao": projeto.descricao,
            "observacao": projeto.observacao,
        }
    return detalhes


def _degraus_para_taxa(degraus, linhas_do_rateio) -> list[dict]:
    """Cada degrau com o reajuste, o boleto por tipo e o que ele cobre.

    A seção 5 lê o degrau na horizontal: quanto sobe, quanto isso vira de boleto
    em cada tipo de unidade e o que o degrau cobre. O degrau que não fecha
    mostra, na própria linha, o que falta.
    """
    resultado = []
    for degrau in degraus:
        tipos = []
        for linha in linhas_do_rateio:
            for aumento in linha["aumentos"]:
                if aumento["numero"] == degrau["numero"]:
                    tipos.append({"rotulo": linha["rotulo"], "valor": aumento["valor"]})
        resultado.append(
            {
                "numero": degrau["numero"],
                "titulo": degrau["titulo"],
                "reajuste": degrau["valor_mensal"],
                "percentual": degrau["percentual"],
                "cobre": degrau["titulo"].lstrip("+ ").strip(),
                "tipos": tipos,
                "falta": degrau["falta"],
            }
        )
    return resultado


def _faltas_por_degrau(blocos) -> dict[int, str]:
    """O que falta para cada degrau poder ser calculado.

    Um degrau só fecha quando todo projeto que ele cobre tem valor. Faltando
    valor num projeto da classe, a linha do degrau diz qual é — em vez de
    mostrar um total que não é o total.
    """
    from apps.governanca import assembleia_tela

    sem_valor = {
        bloco.classe: [
            assembleia_tela.sem_unidade(item.nome)
            for item in bloco.itens
            if item.sem_valor
        ]
        for bloco in blocos
    }
    criticas = sem_valor.get(ClasseProjeto.CRITICA, [])
    necessarias = sem_valor.get(ClasseProjeto.NECESSARIA, [])
    resto = sem_valor.get(ClasseProjeto.MELHORIA, []) + sem_valor.get(
        ClasseProjeto.PEDIDO, []
    )

    def falta(nomes):
        return "Falta o valor de: " + "; ".join(nomes) + "." if nomes else ""

    faltas = {}
    if criticas:
        faltas[2] = falta(criticas)
    if criticas or necessarias:
        faltas[3] = falta(criticas + necessarias)
    if criticas or necessarias or resto:
        faltas[4] = falta(criticas + necessarias + resto)
    return faltas


# Itens de ata com mais de um ano não entram: a decisão perdeu a atualidade.
MESES_DA_ATA_NA_ASSEMBLEIA = 12


def _decisoes_em_aberto(condominio) -> list[dict]:
    """O que uma ata já decidiu e continua pendente, para a assembleia.

    A assembleia lê o item financeiro aberto com os seus três números —
    aprovado, arrecadado e pago — e o que abre cada um no toque. Nomes de
    pessoas e unidades ficam de fora: a tela é mostrada em voz alta.
    """
    corte = date.today() - timedelta(days=365)
    itens = (
        ItemAta.objects.filter(
            ata__condominio=condominio,
            ata__data__gte=corte,
            situacao__in=(SituacaoItemAta.ABERTO, SituacaoItemAta.AGUARDANDO),
        )
        .select_related("ata", "ata__documento", "substitui", "ata_citada")
        .order_by("prazo", "numero")
    )
    linhas = []
    for item in itens:
        linha = {
            "pk": str(item.pk),
            "resumo": item.resumo,
            "situacao_texto": item.get_situacao_display(),
            "tom": TOM_POR_SITUACAO_ITEM.get(item.situacao, "secondary"),
            "ata": f"{item.ata.get_tipo_display()} de {item.ata.data:%d/%m/%Y}",
            "trecho": item.trecho,
            "pagina": item.pagina,
            "link_ata": _link_da_ata(item),
            "citada": _texto_da_citada(item),
            "financeira": item.eh_financeira,
            "dinheiro": None,
            "acima_do_aprovado": False,
        }
        if item.eh_financeira:
            dados = atas.dinheiro_do_item(item)
            aprovado = dados["aprovado"] or Decimal("0")
            linha["dinheiro"] = {
                "aprovado": _moeda_se_houver(dados["aprovado"]),
                "arrecadado": _moeda(dados["arrecadado"]),
                "pago": _moeda(dados["pago"]),
                "percentual_arrecadado": _percentual_barra(dados["arrecadado"], aprovado)
                if dados["aprovado"]
                else 0,
                "percentual_pago": _percentual_barra(dados["pago"], aprovado)
                if dados["aprovado"]
                else 0,
                "receitas": _linhas_de_receita(dados["linhas_arrecadadas"]),
                "despesas": _linhas_de_pagamento(item),
            }
            if dados["aprovado"] is not None and dados["pago"] > aprovado:
                linha["acima_do_aprovado"] = True
        linhas.append(linha)
    return linhas


def _link_da_ata(item) -> str:
    """O link para abrir a ata na página do item, quando há PDF e página."""
    acesso = _acesso_do_pdf_da_ata(item.ata)
    if not acesso:
        return ""
    if item.pagina:
        return f"{acesso}#page={item.pagina}"
    return acesso


def _texto_da_citada(item) -> str:
    """O que o item substitui ou cita, em uma linha — quando há."""
    if item.substitui_id:
        return f"Substitui: {item.substitui.resumo}"
    if item.ata_citada_id:
        return (
            f"Citada: {item.ata_citada.get_tipo_display()} de "
            f"{item.ata_citada.data:%d/%m/%Y}"
        )
    if item.ata_citada_texto:
        return f"Citada: {item.ata_citada_texto}"
    return ""


def _linhas_de_receita(linhas) -> list[dict]:
    """As receitas mês a mês que formam o arrecadado de um item."""
    return [
        {
            "mes": f"{linha['competencia']:%m/%Y}",
            "descricao": linha["descricao"],
            "valor": _moeda(linha["valor"]),
            "balanco_pk": linha.get("balanco_pk"),
            "estimado": linha.get("estimado", False),
        }
        for linha in linhas
    ]


def _linhas_de_pagamento(item) -> list[dict]:
    """As despesas mês a mês ligadas a um item, com o balanço de origem."""
    return [
        {
            "mes": f"{vinculo.competencia:%m/%Y}",
            "descricao": vinculo.descricao,
            "valor": _moeda(vinculo.definido),
            "balanco_pk": vinculo.balanco_id,
        }
        for vinculo in item.vinculos_de_pagamento.all()
    ]


def _pagamentos_a_ratificar(condominio) -> list[dict]:
    """Pagamentos ligados a itens que a assembleia não está mostrando.

    Quando o dinheiro saiu por um item que saiu da lista — concluído, antigo —
    a assembleia mostra a ligação para a gestão confirmar, com o selo
    "Ratificar". Nunca um número a menos sem aviso.
    """
    from apps.balancos.models import VinculoDePagamento

    corte = date.today() - timedelta(days=365)
    pendentes = ItemAta.objects.filter(
        ata__condominio=condominio,
        ata__data__gte=corte,
        situacao__in=(SituacaoItemAta.ABERTO, SituacaoItemAta.AGUARDANDO),
    ).values_list("pk", flat=True)
    orfaos = (
        VinculoDePagamento.objects.filter(item_ata__ata__condominio=condominio)
        .exclude(item_ata_id__in=list(pendentes))
        .select_related("item_ata")
        .order_by("competencia", "descricao")
    )
    return [
        {
            "item": vinculo.item_ata.resumo,
            "descricao": vinculo.descricao,
            "valor": _moeda(vinculo.definido),
            "mes": f"{vinculo.competencia:%m/%Y}",
            "balanco_pk": vinculo.balanco_id,
        }
        for vinculo in orfaos
    ]


def _prazo_do_pedido(request) -> int:
    """O prazo em meses escolhido na tela. Fora da lista, volta ao padrão."""
    escolhido = (request.GET.get("prazo") or "").strip()
    if escolhido.isdigit() and int(escolhido) in assembleia.PRAZOS:
        return int(escolhido)
    return assembleia.PRAZO_PADRAO


# A hora de referência da reunião, quando a tela não diz outra: é dela que sai o
# "30 minutos depois" da segunda convocação. O número é da convenção; o horário
# é só o ponto de partida da apresentação.
HORA_PADRAO_DA_REUNIAO = time(19, 0)


def _data_do_pedido(request, chave):
    """Uma data escolhida na tela (``AAAA-MM-DD``), ou nada."""
    return _data_do_post(request.GET.get(chave))


def _convocacao_para_tela(request, condominio) -> dict:
    """A convocação lida para a tela: checklist, aptos, procurações e quórum.

    Nada aqui grava nada. O checklist sai da convenção e da data da reunião; a
    lista de aptos diz quem vota e quem está em atraso — nunca o valor devido,
    que é dado de cobrança e não da apresentação. O quórum é lido do número de
    presentes informado na tela.
    """
    regras = getattr(condominio, "regras_da_convencao", None)
    linhas = convencao.unidades_aptas(condominio)
    total_aptos = sum(1 for linha in linhas if linha.vota)
    reuniao = _data_do_pedido(request, "reuniao")
    passos = []
    segunda = None
    if regras is not None and reuniao is not None:
        passos = convencao.checklist_da_convocacao(regras, reuniao)
        segunda = convencao.segunda_convocacao(reuniao, HORA_PADRAO_DA_REUNIAO)
    presentes = _inteiro_do_post(request.GET.get("presentes")) or 0
    minimo = convencao.minimo_para_quorum(regras, total_aptos) if regras else 0
    atingido = (
        convencao.quorum_atingido(regras, presentes, total_aptos)
        if regras is not None
        else False
    )
    return {
        "regras": regras,
        "reuniao": reuniao,
        "passos": passos,
        "segunda": segunda,
        "aptos": linhas,
        "total_aptos": total_aptos,
        "em_atraso": sum(1 for linha in linhas if not linha.vota),
        "presentes": presentes,
        "minimo": minimo,
        "faltam": max(0, minimo - presentes),
        "quorum_percentual": (
            (regras.quorum_primeira_convocacao * Decimal("100")).quantize(
                Decimal("0.01")
            )
            if regras is not None
            else None
        ),
        "atingido": atingido,
        "procuracoes": ProcuracaoAssembleia.objects.filter(
            condominio=condominio
        ).select_related("outorgante", "procurador"),
        "pessoas": Pessoa.objects.filter(condominio=condominio, ativa=True),
    }


def _frases_das_contas(condominio, base) -> list:
    """As frases da primeira seção, na ordem em que se lê em voz alta.

    A taxa extra ganha sua própria frase porque é receita que acaba: o que a
    assembleia mostra é o que fecha sem ela e sem as obras.
    """
    if not base.meses_usados:
        return []
    frases = [
        f"Entra {_moeda(base.receita_media)} e sai {_moeda(base.despesa_media)} "
        f"por mês, na média dos últimos {base.meses_usados} meses."
    ]
    if base.resultado_medio >= 0:
        frases.append(f"Sobra {_moeda(base.resultado_medio)} por mês.")
    else:
        frases.append(f"Falta {_moeda(-base.resultado_medio)} por mês.")
    frases.append(f"O caixa hoje é de {_moeda(base.caixa_atual)}.")
    if base.despesa_extraordinaria_media > 0:
        frases.append(
            f"Fora do dia a dia, há {_moeda(base.despesa_extraordinaria_media)} "
            "por mês em obras e serviços extraordinários."
        )
    if base.taxa_extra_media > 0:
        frase = f"A taxa extra traz {_moeda(base.taxa_extra_media)} por mês"
        termina = getattr(condominio, "taxa_extra_termina_em", None)
        if termina:
            frase += f" e termina em {termina.strftime('%d/%m/%Y')}"
        if base.taxa_extra_estimada:
            frase += " (estimado pelo saldo do grupo)"
        frases.append(frase + ".")
    if base.resultado_recorrente >= 0:
        frases.append(
            f"Sem a taxa extra e sem as obras, sobra "
            f"{_moeda(base.resultado_recorrente)} por mês."
        )
    else:
        frases.append(
            f"Sem a taxa extra e sem as obras, falta "
            f"{_moeda(-base.resultado_recorrente)} por mês."
        )
    frases.append(
        f"A folga recomendada é de {_moeda(base.reserva_minima)}: um mês de despesa do dia a dia, sem obras. É um parâmetro do sistema, não uma regra da convenção."
    )
    return frases


def _aviso_de_fracoes(fracoes) -> str:
    """O aviso laranja quando as frações não fecham o rateio da assembleia."""
    if fracoes.completa:
        return ""
    return (
        f"Frações ideais incompletas ({fracoes.com_fracao} de "
        f"{fracoes.unidades_ativas} unidades, soma "
        f"{number_format(fracoes.soma, decimal_pos=5, force_grouping=True)}): "
        "o cálculo abaixo está em rateio igual e não vale para a assembleia."
    )


def _degrau_para_tela(degrau, falta: str = "") -> dict:
    """Um degrau com os valores já formatados para a tabela.

    ``falta`` é o que impede o degrau de fechar — um projeto sem valor na
    classe que ele cobre. A linha mostra isso em vez de um total enganoso.
    """
    return {
        "numero": degrau.numero,
        "titulo": degrau.titulo,
        "total_do_plano": _moeda(degrau.total_do_plano) if degrau.total_do_plano else "—",
        "valor_mensal": _moeda(degrau.valor_mensal),
        "percentual": (
            f"{number_format(degrau.percentual, decimal_pos=2, force_grouping=True)}%"
            if degrau.percentual is not None
            else ""
        ),
        "falta": falta,
    }


def _frase_do_degrau_2(degraus) -> str:
    """A frase que fecha a seção: o mínimo para as contas fecharem e as críticas."""
    if len(degraus) < 2:
        return ""
    segundo = degraus[1]
    frase = (
        f"No mínimo, a taxa precisa subir {segundo['valor_mensal']} por mês para "
        "as contas fecharem e as críticas serem feitas"
    )
    if segundo["percentual"]:
        frase += f" — {segundo['percentual']} da arrecadação"
    return frase + "."


def _blocos_para_tela(blocos) -> list:
    """Os blocos do plano com valores e totais já formatados."""
    return [
        {
            "classe": bloco.classe,
            "titulo": bloco.titulo,
            "total": _moeda(bloco.total) if bloco.itens else "",
            "itens": [
                {
                    "id": item.id,
                    "nome": item.nome,
                    "valor": "" if item.sem_valor else _moeda(item.valor),
                    "sem_valor": item.sem_valor,
                    "fonte_rotulo": item.fonte_rotulo,
                    "situacao": item.situacao,
                    "pedidos_de_moradores": item.pedidos_de_moradores,
                }
                for item in bloco.itens
            ],
        }
        for bloco in blocos
    ]


def _linhas_do_rateio(degraus, tipos_por_degrau) -> list:
    """Uma linha por tipo de apartamento, com o aumento em cada degrau.

    O grupo de cada tipo é o mesmo em todos os degraus — só o valor muda. O
    boleto comparado ao de hoje vem do degrau do mínimo: é o que a pessoa paga
    depois do reajuste, já sem a taxa extra que sai.
    """
    if not tipos_por_degrau or not tipos_por_degrau[0]:
        return []
    primeira = tipos_por_degrau[0]
    comparacao = tipos_por_degrau[1] if len(tipos_por_degrau) > 1 else primeira
    linhas = []
    for indice, tipo in enumerate(primeira):
        boleto = comparacao[indice].boleto_hoje
        linhas.append(
            {
                "rotulo": tipo.rotulo,
                "unidades": tipo.unidades,
                "fracao": (
                    f"{number_format(tipo.fracao * 100, decimal_pos=4, force_grouping=True)}%"
                    if tipo.fracao is not None
                    else ""
                ),
                "aumentos": [
                    {
                        "numero": degraus[i].numero,
                        "valor": _moeda(tipos_por_degrau[i][indice].aumento_mensal),
                    }
                    for i in range(len(degraus))
                ],
                "boleto_hoje": _moeda(boleto) if boleto is not None else "",
            }
        )
    return linhas


# -- Autorização e contexto -----------------------------------------------------
#
# Toda pergunta passa pelo domínio. Quem não enxerga o módulo recebe 404 — não
# descobre que a tela existe. Quem enxerga e não responde pelo cadastro recebe
# 403 ao tentar alterar. Esconder o botão na tela não substitui estas checagens.


def _condominios_para_ver(request, *, acervo=False):
    """Condomínios cujas obrigações esta pessoa consulta, ou 404.

    Na aba do acervo, quem apenas enxerga a prancha — o operacional — também
    entra: ele lê a grade e abre o PDF do arquivo, sem editar nem cadastrar.
    Fora dela, a lista continua sendo só de quem responde pelo módulo: quem não
    o enxerga recebe 404 sem descobrir que a tela existe.
    """
    if acervo:
        condominios = condominios_com_papel(request.user, PAPEIS_QUE_VEEM_ACERVO)
    else:
        condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível.")
    return condominios


def _condominio_atual(request, condominios):
    """Qual condomínio a tela mostra agora.

    Com um só, é ele. Com vários, vale o escolhido no endereço — sempre
    conferido contra a lista autorizada, nunca aceito pelo que diz. Sem escolha,
    o primeiro da lista, e a tela oferece o seletor para trocar.
    """
    escolhido = request.POST.get("condominio") or request.GET.get("condominio")
    if not escolhido:
        return condominios.first()
    if not _eh_uuid(escolhido):
        raise Http404("Condomínio não encontrado.")
    return _obter_ou_404(condominios, escolhido)


def _condominio_para_operar(request):
    """O condomínio em que esta pessoa mantém obrigações agora.

    Quem não enxerga o módulo recebe 404 — não descobre que a tela existe. Quem
    enxerga e não responde pelo registro recebe 403 — a existência já é
    legítima para essa pessoa, a decisão não é.
    """
    visualizaveis = _condominios_para_ver(request)
    atual = _condominio_atual(request, visualizaveis)
    if not pode_operar(request.user, atual):
        raise PermissionDenied(
            "Esta pessoa não mantém contratos, garantias ou documentos deste condomínio."
        )
    return atual


def _condominio_para_gerenciar(request):
    """O condomínio cujo catálogo de tipos esta pessoa mantém agora."""
    visualizaveis = _condominios_para_ver(request)
    atual = _condominio_atual(request, visualizaveis)
    if not pode_gerenciar_tipos(request.user, atual):
        raise PermissionDenied(
            "Esta pessoa não mantém o catálogo de tipos deste condomínio."
        )
    return atual


def _base_da_pagina(request, *, acervo=False):
    """O que toda tela da governança precisa: os condomínios, qual está em vista
    e o termo já procurado, quando houver.

    ``acervo`` abre a lista para quem só enxerga a prancha técnica (a aba
    "Acervo técnico"); nas demais telas a regra do módulo continua valendo.
    """
    condominios = _condominios_para_ver(request, acervo=acervo)
    atual = _condominio_atual(request, condominios)
    return {
        "condominios": condominios,
        "condominio_atual": atual,
        "logo_do_condominio": logo.endereco(atual),
        "mostrar_seletor": condominios.count() > 1,
        "termo": (request.GET.get("q") or "").strip(),
    }


def _item_pedido(request, modelo, condominios, *, abrir: str):
    """O registro que um modal deve abrir, quando a tela pede um."""
    if request.GET.get("abrir") != abrir:
        return None
    pk = request.GET.get("item")
    if not pk or not _eh_uuid(pk):
        return None
    return _obter_ou_404(modelo.objects.filter(condominio__in=condominios), pk)


def _item_em_edicao(request, modelo, condominios):
    """O registro que o modal de edição deve abrir, quando a tela pede um."""
    return _item_pedido(request, modelo, condominios, abrir="editar")


def _tipo_do_novo_documento(request, condominio):
    """O tipo que o cadastro já deve vir escolhido, quando o Inspetor pede.

    A tela do Inspetor manda `?abrir=criar&tipo=<pk>`; qualquer coisa fora
    disso — sem tipo, chave torta ou tipo de outro condomínio — vira nada, e a
    tela comum abre como sempre abriu."""
    if request.GET.get("abrir") != "criar":
        return None
    pk = request.GET.get("tipo")
    if not pk or not _eh_uuid(pk):
        return None
    return TipoDocumento.objects.do_condominio(condominio).filter(pk=pk).first()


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


def _condominios_dos_projetos(request):
    """Os condomínios cujos projetos esta pessoa acompanha, ou a recusa devida.

    Quem responde pelo condomínio e quem supervisiona acompanham a obra; o
    morador acessa o prédio, mas não os projetos. Por isso a fronteira aqui não
    é o acesso: quem acessa o condomínio e não responde por ele recebe 403 — a
    tela existe para essa pessoa, a decisão não é dela. Quem não acessa
    condomínio nenhum recebe 404.
    """
    if not condominios_do_usuario(request.user).exists():
        raise Http404("Nenhum condomínio disponível.")
    visiveis = condominios_para_ver(request.user)
    if not visiveis.exists():
        raise PermissionDenied(
            "Esta pessoa não acompanha os projetos deste condomínio."
        )
    return visiveis


def _projeto_para_operar(request, pk):
    """O projeto que esta pessoa mantém agora, ou a recusa devida."""
    visiveis = _condominios_dos_projetos(request)
    alvo = _obter_ou_404(Projeto.objects.filter(condominio__in=visiveis), pk)
    if not pode_operar(request.user, alvo.condominio):
        raise PermissionDenied("Esta pessoa não mantém os projetos deste condomínio.")
    return alvo


def _item_para_operar(request, pk, item_pk):
    """A entrega ou etapa que esta pessoa mantém, dentro de um projeto que mantém."""
    alvo = _projeto_para_operar(request, pk)
    item = _obter_ou_404(ProjetoItem.objects.filter(projeto=alvo), item_pk)
    return alvo, item


def _decimal_ou_none(valor):
    """Lê um valor digitado na linha. Vazio é vazio; a vírgula vira ponto."""
    texto = (valor or "").strip()
    if not texto:
        return None
    normalizado = texto.replace(".", "").replace(",", ".") if "," in texto else texto
    try:
        return Decimal(normalizado)
    except (InvalidOperation, ValueError) as erro:
        raise services.ErroDeGovernanca("O valor informado não é um número.") from erro


def _fornecedor_do_projeto(valor, projeto):
    """O fornecedor escolhido na linha, se houver; recusa o de outro prédio."""
    if not valor:
        return None
    fornecedor = None
    if _eh_uuid(valor):
        fornecedor = Fornecedor.objects.filter(
            condominio=projeto.condominio, pk=valor
        ).first()
    if fornecedor is None:
        raise services.ErroDeGovernanca(
            "O fornecedor escolhido não é deste condomínio."
        )
    return fornecedor


def _destino(view_name, condominio) -> str:
    """Volta para a tela preservando o condomínio em vista."""
    return f"{reverse(view_name)}?condominio={condominio.pk}"


def _destino_dos_arquivos(condominio, documento) -> str:
    """Volta para a lista com os arquivos deste documento abertos."""
    return (
        f"{_destino('governanca:documentos', condominio)}"
        f"&abrir=arquivos&item={documento.pk}"
    )


def _alternar(request, objeto, *, destino, nome):
    """Ativa ou desativa um cadastro e volta para a lista."""
    novo = not objeto.ativo
    services.definir_ativo_tipo(tipo=objeto, ativo=novo)
    messages.success(request, f"{nome} ativado." if novo else f"{nome} desativado.")
    return redirect(_destino(destino, objeto.condominio))


def _campos_do_modelo(modelo, dados: dict) -> dict:
    """O que o formulário validou que é campo do modelo.

    Os campos de escolha múltipla — equipamentos cobertos, contextos do
    documento — não são colunas: eles viram linhas de vínculo, e por isso são
    entregues ao domínio à parte, nunca como atributo do registro.
    """
    nomes = {campo.name for campo in modelo._meta.fields}
    return {campo: valor for campo, valor in dados.items() if campo in nomes}


# -- Tradução para a tela -------------------------------------------------------


def _situacao_do_cadastro(ativo: bool) -> dict:
    """Como o estado de um cadastro deve ser lido e usado na lista."""
    return {
        "ativo": ativo,
        "texto": "Ativo" if ativo else "Inativo",
        "tom": "success" if ativo else "secondary",
    }


def _situacao_para_tela(objeto) -> dict:
    """A vigência do registro em palavras humanas, com o tom do badge."""
    situacao = objeto.situacao
    return {
        "situacao": situacao,
        "texto": ROTULO_POR_SITUACAO.get(situacao, ""),
        "tom": objeto.tom,
    }


def _periodo(inicio, fim) -> str:
    """O prazo do registro como a lista o mostra, em uma linha.

    Prazo indeterminado é uma resposta legítima, e não um dado faltando: a
    lista diz que não há término informado em vez de deixar a célula pela
    metade.
    """
    if not inicio:
        return ""
    if fim is None:
        return f"Desde {inicio.strftime('%d/%m/%Y')} · sem término informado"
    return f"{inicio.strftime('%d/%m/%Y')} → {fim.strftime('%d/%m/%Y')}"


def _moeda(valor) -> str:
    """O valor operacional como a lista o mostra. Sem valor, nada aparece."""
    if valor is None:
        return ""
    return f"R$ {number_format(valor, decimal_pos=2, force_grouping=True)}"


def _moeda_se_houver(valor) -> str:
    """O valor só quando existe: zero também não aparece na tela de leitura."""
    if not valor:
        return ""
    return _moeda(valor)


# Situações em que o projeto é só leitura: para mexer, reabre-se pelo menu.
STATUS_SO_LEITURA = (StatusProjeto.CONCLUIDO, StatusProjeto.CANCELADO)


# -- Projetos na tela -----------------------------------------------------------


def _projeto_para_tela(projeto) -> dict:
    """O projeto como a lista e o topo do detalhe o leem."""
    from apps.balancos import vinculos

    pago = vinculos.pago_do_projeto(projeto)
    return {
        "pk": projeto.pk,
        "nome": projeto.nome,
        "identificacao": projeto.identificacao,
        "descricao": projeto.descricao,
        "status": projeto.get_status_display(),
        "status_valor": projeto.status,
        "status_tom": TOM_POR_STATUS_PROJETO.get(projeto.status, "secondary"),
        "aprovacao": convencao.aprovacao_do_projeto(projeto),
        "progresso": projeto.progresso,
        "previsto_total": _moeda(projeto.previsto_total),
        "contratado_total": _moeda(projeto.contratado_total),
        "previsto_texto": _moeda_se_houver(projeto.previsto_total),
        "contratado_texto": _moeda_se_houver(projeto.contratado_total),
        "pago_texto": _moeda_se_houver(pago),
        "so_leitura": projeto.status in STATUS_SO_LEITURA,
        "pendentes": projeto.total_de_entregas - projeto.entregas_concluidas,
        "entregas_concluidas": projeto.entregas_concluidas,
        "total_de_entregas": projeto.total_de_entregas,
    }


def _soma_de_valores(itens, campo) -> Decimal:
    """Soma um valor nas linhas, ignorando o que ainda não tem resposta."""
    return sum(
        (getattr(item, campo) or Decimal("0") for item in itens), Decimal("0")
    )


def _valor_editavel(valor) -> str:
    """O valor como o campo de edição o recebe. Vazio continua vazio."""
    if valor is None:
        return ""
    return f"{valor:.2f}"


def _entrega_para_tela(entrega) -> dict:
    """Uma entrega: o nome, o selo do andamento e o que se edita na linha."""
    from apps.balancos import vinculos

    return {
        "pk": entrega.pk,
        "nome": entrega.nome,
        "descricao": entrega.descricao,
        "status": entrega.get_status_display(),
        "status_valor": entrega.status,
        "icone": ICONE_POR_STATUS_PROJETO.get(entrega.status, "bx-circle"),
        "tom": TOM_POR_STATUS_PROJETO.get(entrega.status, "secondary"),
        "valor_previsto": _valor_editavel(entrega.valor_previsto),
        "valor_contratado": _valor_editavel(entrega.valor_contratado),
        "previsto_texto": _moeda_se_houver(entrega.valor_previsto),
        "contratado_texto": _moeda_se_houver(entrega.valor_contratado),
        "pago_texto": _moeda_se_houver(vinculos.pago_do_projeto_item(entrega)),
        "fornecedor": entrega.fornecedor_id,
        "fornecedor_nome": str(entrega.fornecedor) if entrega.fornecedor_id else "",
        "cancelada": entrega.status == StatusProjeto.CANCELADO,
        "projeto_pk": entrega.projeto_id,
        "url_avancar": reverse(
            "projetos:avancar_item", args=[entrega.projeto_id, entrega.pk]
        ),
        "url_cancelar": reverse(
            "projetos:cancelar_item", args=[entrega.projeto_id, entrega.pk]
        ),
        "url_valores": reverse(
            "projetos:editar_valores_item", args=[entrega.projeto_id, entrega.pk]
        ),
    }


def _etapa_para_tela(etapa, entregas) -> dict:
    """Uma etapa: o nome, o subtotal dos valores e as suas entregas."""
    from apps.balancos import vinculos

    concluidas = sum(1 for e in entregas if e.status == StatusProjeto.CONCLUIDO)
    previsto = _soma_de_valores(entregas, "valor_previsto") + (
        etapa.valor_previsto or Decimal("0")
    )
    contratado = _soma_de_valores(entregas, "valor_contratado") + (
        etapa.valor_contratado or Decimal("0")
    )
    return {
        "pk": etapa.pk,
        "nome": etapa.nome,
        "descricao": etapa.descricao,
        "aberta": concluidas < len(entregas),
        # Etapa sem entregas fala por si: mostra a própria situação e anda sozinha.
        "status": etapa.get_status_display(),
        "tom": TOM_POR_STATUS_PROJETO.get(etapa.status, "secondary"),
        "url_avancar": reverse(
            "projetos:avancar_item", args=[etapa.projeto_id, etapa.pk]
        ),
        "entregas": [_entrega_para_tela(entrega) for entrega in entregas],
        "total": len(entregas),
        "concluidas": concluidas,
        "previsto_subtotal": _moeda(previsto),
        "contratado_subtotal": _moeda(contratado),
        "previsto_texto": _moeda_se_houver(previsto),
        "contratado_texto": _moeda_se_houver(contratado),
        # O pago da etapa já soma as entregas dela.
        "pago_texto": _moeda_se_houver(vinculos.pago_do_projeto_item(etapa)),
        "url_demanda": reverse(
            "projetos:abrir_demanda", args=[etapa.projeto_id, etapa.pk]
        ),
    }


def _etapas_para_tela(projeto) -> list[dict]:
    """As etapas do projeto, cada uma com as suas entregas e o subtotal."""
    itens = list(
        projeto.itens.select_related("fornecedor").order_by("ordem", "nome")
    )
    entregas_por_etapa = {}
    etapas = []
    for item in itens:
        if item.tipo == TipoItemProjeto.ETAPA:
            etapas.append(item)
        elif item.parent_id:
            entregas_por_etapa.setdefault(item.parent_id, []).append(item)
    return [
        _etapa_para_tela(etapa, entregas_por_etapa.get(etapa.pk, []))
        for etapa in etapas
    ]


def _demandas_do_projeto(projeto) -> list[dict]:
    """As demandas ligadas ao projeto, com o link para cada uma."""
    return [
        {
            "pk": vinculo.demanda_id,
            "titulo": vinculo.demanda.titulo,
            "status": vinculo.demanda.get_status_display(),
            "url": reverse("demandas:detalhe", args=[vinculo.demanda_id]),
        }
        for vinculo in projeto.demandas_vinculadas.select_related("demanda")
    ]


def _classificacao_do_contrato(contrato) -> str:
    """Como o contrato se identifica além do objeto: tipo e número, se houver.

    Os dois são informação de apoio da linha, e não colunas: o tipo sozinho
    raramente decide algo na lista, e o número serve para achar o documento
    quando alguém já sabe qual procura.
    """
    partes = []
    if contrato.tipo_contrato_id:
        partes.append(contrato.tipo_contrato.nome)
    if contrato.numero_referencia:
        partes.append(f"Ref. {contrato.numero_referencia}")
    return " · ".join(partes)


def _contagem(quantidade: int, singular: str, plural: str) -> str:
    """Uma contagem em linguagem humana: "2 equipamentos", "1 manutenção"."""
    return f"{quantidade} {singular if quantidade == 1 else plural}"


def _descricao_da_cobertura(equipamentos: int, locais: int, rotinas: int) -> str:
    """O que uma obrigação cobre, em uma linha. Vazio quando não cobre nada."""
    partes = []
    if equipamentos:
        partes.append(_contagem(equipamentos, "equipamento", "equipamentos"))
    if locais:
        partes.append(_contagem(locais, "local", "locais"))
    if rotinas:
        partes.append(_contagem(rotinas, "preventiva", "preventivas"))
    return ", ".join(partes)


def _contratos_do_condominio(condominio, termo=""):
    """Os contratos do condomínio, na ordem em que a atenção é pedida.

    O termo estreita o conjunto antes de ordenar e paginar: o que a pessoa
    procurou vale para o que ela vê, e não para uma página já recortada.
    """
    return (
        ContratoFornecedor.objects.filter(condominio=condominio)
        .buscar(termo)
        .select_related("fornecedor", "tipo_contrato")
        .prefetch_related(
            "equipamentos_vinculados", "locais_vinculados", "rotinas_vinculadas"
        )
        .na_ordem_de_atencao()
    )


def _contrato_para_tela(contrato) -> dict:
    """O contrato como a lista o lê: o que foi contratado, com quem e até quando."""
    return {
        "pk": contrato.pk,
        "objeto": contrato.objeto,
        "fornecedor": contrato.fornecedor.nome_razao_social,
        "classificacao": _classificacao_do_contrato(contrato),
        "vigencia": _periodo(contrato.data_inicio, contrato.data_fim),
        "valor": _moeda(contrato.valor),
        "periodicidade": (
            contrato.get_periodicidade_cobranca_display()
            if contrato.periodicidade_cobranca
            else ""
        ),
        "cobre": _descricao_da_cobertura(
            len(contrato.equipamentos_vinculados.all()),
            len(contrato.locais_vinculados.all()),
            len(contrato.rotinas_vinculadas.all()),
        ),
        "decisao_proxima": contrato.prazo_de_decisao_proximo,
        "ativo": contrato.ativo,
        **_situacao_para_tela(contrato),
    }


def _garantias_do_condominio(condominio, termo=""):
    """As garantias do condomínio, da que vence antes à que vence depois."""
    return (
        Garantia.objects.filter(condominio=condominio)
        .buscar(termo)
        .select_related("fornecedor")
        .prefetch_related("equipamentos", "manutencoes", "itens_de_compra")
        .order_by("data_fim")
    )


def _garantia_para_tela(garantia) -> dict:
    """A garantia como a lista a lê: o que ela assegura e por quanto tempo."""
    return {
        "pk": garantia.pk,
        "descricao": garantia.descricao,
        "fornecedor": (
            garantia.fornecedor.nome_razao_social
            if garantia.fornecedor_id
            else "Sem fornecedor definido"
        ),
        "vigencia": _periodo(garantia.data_inicio, garantia.data_fim),
        "cobre": _cobertura_da_garantia_para_tela(garantia),
        "ativo": garantia.ativo,
        **_situacao_para_tela(garantia),
    }


def _cobertura_da_garantia_para_tela(garantia) -> str:
    """O que a garantia cobre, somando os três tipos de vínculo."""
    equipamentos = len(garantia.equipamentos.all())
    manutencoes = len(garantia.manutencoes.all())
    itens = len(garantia.itens_de_compra.all())

    partes = []
    if equipamentos:
        partes.append(_contagem(equipamentos, "equipamento", "equipamentos"))
    if manutencoes:
        partes.append(_contagem(manutencoes, "manutenção", "manutenções"))
    if itens:
        partes.append(_contagem(itens, "item de compra", "itens de compra"))
    if not partes:
        return "Ainda não diz o que cobre"
    return ", ".join(partes)


def _documentos_do_condominio(condominio, termo=""):
    """Os documentos do condomínio, do que vence antes ao que não vence."""
    return (
        DocumentoOperacional.objects.filter(condominio=condominio)
        .buscar(termo)
        .select_related("tipo_documento")
        .prefetch_related(
            "contratos_vinculados",
            "equipamentos_vinculados",
            "garantias_vinculadas",
            "fornecedores_vinculados",
        )
        .order_by("data_validade")
    )


def _documento_para_tela(documento) -> dict:
    """O documento como a lista o lê: o que é, de que tipo e até quando vale."""
    return {
        "pk": documento.pk,
        "titulo": documento.titulo,
        "tipo": documento.tipo_documento.nome,
        "relacionado": documento.relacionado_a,
        "validade": (
            documento.data_validade.strftime("%d/%m/%Y")
            if documento.data_validade
            else "Sem validade"
        ),
        "ativo": documento.ativo,
        **_situacao_para_tela(documento),
    }


def _tipos_para_tela(tipos) -> list[dict]:
    """O vocabulário de um catálogo, como a lista precisa dele."""
    return [
        {
            "pk": tipo.pk,
            "nome": tipo.nome,
            "descricao": tipo.descricao,
            **_situacao_do_cadastro(tipo.ativo),
        }
        for tipo in tipos
    ]


# -- Atas -----------------------------------------------------------------------


# As abas do acompanhamento, na ordem em que se lê. Cada uma é uma pergunta: o
# que ainda está em aberto, o que passou do prazo, o que espera terceiro, o que
# já foi feito, as regras que continuam valendo e as atas citadas que ninguém
# achou. São seis, e cabem nos botões.
ABAS_DAS_DECISOES = (
    ("aberto", "Em aberto"),
    ("vencidos", "Vencidos"),
    ("aguardando", "Aguardando retorno"),
    ("concluidos", "Concluídos"),
    ("regras", "Regras vigentes"),
    ("citadas", "Citadas não localizadas"),
)


@login_required
def tela_atas(request):
    """A lista das atas do condomínio, da mais recente para a mais antiga."""
    return _render_atas(request)


@login_required
@require_POST
def criar_ata(request):
    """Registra uma ata nova. Só quem responde pelo condomínio escreve."""
    atual = _condominio_para_editar_atas(request)
    formulario = AtaForm(request.POST, condominio=atual)
    if not formulario.is_valid():
        return _render_atas(request, formulario_ata=formulario, modal="criar", status=400)
    try:
        nova = services.criar_ata(
            condominio=atual,
            criado_por=request.user,
            dados=_campos_do_modelo(Ata, formulario.cleaned_data),
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_atas(request, formulario_ata=formulario, modal="criar", status=400)
    messages.success(request, "Ata registrada.")
    return redirect(_destino_da_ata(nova))


@login_required
def conferir_ata(request, pk):
    """A ata aberta para conferência: o PDF de um lado, os itens do outro."""
    return _render_conferir_ata(request, pk)


@login_required
@require_POST
def marcar_ata_conferida(request, pk):
    """Marca a ata como relida, quando alguém já registrou os itens dela."""
    ata = _ata_para_editar(request, pk)
    services.marcar_ata_conferida(ata=ata)
    messages.success(request, "Ata marcada como conferida.")
    return redirect(_destino_da_ata(ata))


@login_required
@require_POST
def adicionar_item(request, pk):
    """Acrescenta um item à ata, com a ordem calculada pelo domínio."""
    ata = _ata_para_editar(request, pk)
    formulario = ItemAtaForm(request.POST, condominio=ata.condominio, ata=ata)
    if not formulario.is_valid():
        return _render_conferir_ata(request, pk, formulario_item=formulario, status=400)
    try:
        services.adicionar_item(
            ata=ata,
            dados=_campos_do_modelo(ItemAta, formulario.cleaned_data),
            usuario=request.user,
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_conferir_ata(request, pk, formulario_item=formulario, status=400)
    messages.success(request, "Item registrado.")
    return redirect(_destino_da_ata(ata))


@login_required
@require_POST
def importar_ata(request):
    """Lê as atas que chegaram em arquivo e abre a primeira para conferência.

    O modal aceita vários arquivos de uma vez; cada um vira uma importação
    própria. Um arquivo recusado não derruba os outros — cada um é lido por si.
    """
    atual = _condominio_para_editar_atas(request)
    enviados = request.FILES.getlist("arquivos")
    if not enviados:
        messages.error(request, "Escolha pelo menos um arquivo de ata.")
        return _render_atas(request, modal="importar", status=400)

    criadas = []
    for arquivo in enviados:
        try:
            criadas.append(
                services.importar_ata_do_arquivo(
                    condominio=atual, criado_por=request.user, arquivo=arquivo
                )
            )
        except (
            arquivos.ErroDeArquivo,
            ErroDeStorage,
            services.ErroDeGovernanca,
        ) as erro:
            messages.error(request, f"{getattr(arquivo, 'name', 'arquivo')}: {erro}")
    if not criadas:
        return _render_atas(request, modal="importar", status=400)

    messages.success(request, _frase_das_importacoes(criadas))
    return redirect(_destino_da_importacao(criadas[0]))


@login_required
def conferir_importacao(request, pk):
    """A ata lida do arquivo, aberta para a síndica conferir e corrigir."""
    return _render_importacao(request, _importacao_para_ver(request, pk))


@login_required
@require_POST
def gravar_importacao(request, pk):
    """Grava a ata com o que a síndica conferiu — pelos serviços de sempre."""
    atual = _condominio_para_editar_atas(request)
    importacao_em_vista = _importacao_para_editar(request, pk, atual)
    dados = _dados_da_importacao(request.POST)
    itens = _itens_do_formulario(request.POST.get("itens"), condominio=atual)
    try:
        ata = services.gravar_importacao(
            importacao=importacao_em_vista,
            usuario=request.user,
            dados=dados,
            itens=itens,
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
        return _render_importacao(request, importacao_em_vista, status=400)
    messages.success(request, "Ata gravada.")
    return redirect(_destino_da_ata(ata))


@login_required
@require_POST
def descartar_importacao(request, pk):
    """Descarta o rascunho: ele não vira ata."""
    atual = _condominio_para_editar_atas(request)
    importacao_em_vista = _importacao_para_editar(request, pk, atual)
    services.descartar_importacao(importacao=importacao_em_vista)
    messages.success(request, "Importação descartada.")
    return redirect(_destino("governanca:atas", atual))


@login_required
def decisoes(request):
    """As decisões registradas nas atas, para acompanhar o que ficou em aberto."""
    visiveis = _condominios_para_ver(request)
    atual = _condominio_atual(request, visiveis)
    return _render_decisoes(request, visiveis, atual)


@login_required
@require_POST
def concluir_item(request, pk):
    """Dá por concluído um item em acompanhamento."""
    item = _item_de_ata_para_editar(request, pk)
    services.mudar_situacao_item(
        item=item, situacao=SituacaoItemAta.CONCLUIDO, usuario=request.user
    )
    messages.success(request, "Item concluído.")
    return redirect(_destino_das_decisoes(item.ata))


@login_required
@require_POST
def aguardar_item(request, pk):
    """Põe o item à espera de um retorno de terceiro."""
    item = _item_de_ata_para_editar(request, pk)
    services.mudar_situacao_item(
        item=item, situacao=SituacaoItemAta.AGUARDANDO, usuario=request.user
    )
    messages.success(request, "Item aguardando retorno.")
    return redirect(_destino_das_decisoes(item.ata))


@login_required
@require_POST
def contar_novidade(request, pk):
    """Acrescenta ao histórico do item o que a gestão ficou sabendo."""
    item = _item_de_ata_para_editar(request, pk)
    texto = (request.POST.get("texto") or "").strip()
    documento = None
    escolhido = request.POST.get("arquivo")
    if escolhido and _eh_uuid(escolhido):
        documento = _obter_ou_404(
            DocumentoOperacional.objects.filter(condominio=item.ata.condominio), escolhido
        )
    try:
        services.contar_novidade(
            item=item, usuario=request.user, texto=texto, arquivo=documento
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    return redirect(_destino_das_decisoes(item.ata))


@login_required
@require_POST
def criar_demanda_do_item(request, pk):
    """Cria uma demanda administrativa a partir do item e liga as duas pontas."""
    item = _item_de_ata_para_editar(request, pk)
    try:
        services.criar_demanda_do_item(item=item, criado_por=request.user)
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    messages.success(request, "Demanda criada a partir do item.")
    return redirect(_destino_das_decisoes(item.ata))


@login_required
@require_POST
def ligar_item_a_projeto(request, pk):
    """Liga o item a um projeto do mesmo condomínio."""
    item = _item_de_ata_para_editar(request, pk)
    projeto = None
    escolhido = request.POST.get("projeto")
    if escolhido and _eh_uuid(escolhido):
        projeto = _obter_ou_404(
            Projeto.objects.filter(condominio=item.ata.condominio), escolhido
        )
    try:
        services.ligar_item_a_projeto(
            item=item, projeto=projeto, usuario=request.user
        )
        messages.success(request, "Item ligado ao projeto.")
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    return redirect(_destino_das_decisoes(item.ata))


@login_required
@require_POST
def ligar_pagamentos(request, pk):
    """Liga ao item as linhas de despesa do balanço escolhidas na tela."""
    item = _item_de_ata_para_editar(request, pk)
    selecionados = request.POST.getlist("linhas")
    try:
        criados = services.ligar_pagamentos(
            item=item, selecionados=selecionados, usuario=request.user
        )
    except services.ErroDeGovernanca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(
            request,
            f"{len(criados)} pagamento(s) ligado(s)." if criados else "Nada a ligar.",
        )
    return redirect(f"{_destino_das_decisoes(item.ata)}&item={item.pk}")


# -- Atas: montagem da tela -----------------------------------------------------


def _render_atas(request, *, formulario_ata=None, modal=None, status=200):
    """A lista de atas com os contadores do topo e os filtros em botões."""
    base = _base_da_pagina(request)
    atual = base["condominio_atual"]
    editavel = pode_editar_atas(request.user, atual)

    tipo = (request.GET.get("tipo") or "").strip()
    if tipo not in dict(TipoAta.choices):
        tipo = ""
    ano = (request.GET.get("ano") or "").strip()
    termo = base["termo"]

    consulta = Ata.objects.filter(condominio=atual)
    if tipo:
        consulta = consulta.filter(tipo=tipo)
    if ano.isdigit():
        consulta = consulta.filter(data__year=int(ano))

    anos = sorted(
        {
            dia.year
            for dia in Ata.objects.filter(condominio=atual).values_list("data", flat=True)
        },
        reverse=True,
    )

    contexto = {
        **base,
        "pode_editar": editavel,
        "contadores": atas.contadores(atual),
        "atas": [_ata_para_tela(ata) for ata in consulta],
        "tipos_ata": TipoAta.choices,
        "filtro_tipo": tipo,
        "filtro_ano": ano,
        "anos": anos,
        "rascunhos": _rascunhos_do_condominio(atual) if editavel else [],
        "resultados": _buscar_nas_atas(atual, termo),
        "resultados_no_texto": _buscar_no_texto_das_atas(atual, termo),
        "busca_no_texto_ativa": _busca_no_texto_ativa(termo),
        "termo": termo,
        "limite_arquivo": arquivos.limite_legivel(),
        "formulario_ata": formulario_ata or AtaForm(condominio=atual),
        "modal_aberto": modal,
    }
    return render(request, "pages/governanca/atas.html", contexto, status=status)


def _render_importacao(request, importacao_em_vista, *, status=200):
    """A conferência da ata importada: cabeçalho, arquivo e itens em grade."""
    base = _base_da_pagina(request)
    leitura = importacao_em_vista.leitura or {}
    itens = [
        _item_importado_para_tela(bruto, indice)
        for indice, bruto in enumerate(leitura.get("itens") or [])
    ]
    duplicada = services.ata_duplicada(
        condominio=importacao_em_vista.condominio,
        tipo=leitura.get("tipo") or TipoAta.AGO,
        data=_data_iso(leitura.get("data")),
    )
    contexto = {
        **base,
        "condominio_atual": importacao_em_vista.condominio,
        "logo_do_condominio": logo.endereco(importacao_em_vista.condominio),
        "pode_editar": pode_editar_atas(
            request.user, importacao_em_vista.condominio
        ),
        "importacao": _importacao_para_tela(importacao_em_vista),
        "leitura": leitura,
        "itens": itens,
        "duplicada": duplicada,
        "tipos_item": TipoItemAta.choices,
        "votacoes": VotacaoItemAta.choices,
        "tipos_ata": TipoAta.choices,
    }
    return render(
        request, "pages/governanca/importar_ata.html", contexto, status=status
    )


# -- Ata importada: tradução para a tela ----------------------------------------


def _frase_das_importacoes(importacoes) -> str:
    """O que dizer depois de ler os arquivos, no singular ou no plural."""
    if len(importacoes) == 1:
        return "Ata lida. Confira antes de gravar."
    return f"{len(importacoes)} atas lidas. Confira uma por uma antes de gravar."


def _importacao_para_tela(importacao_em_vista) -> dict:
    """A importação como a lista de rascunhos e o cabeçalho a leem."""
    leitura = importacao_em_vista.leitura or {}
    data = _data_iso(leitura.get("data"))
    arquivo = (
        importacao_em_vista.documento.arquivos.filter(ativo=True).first()
        if importacao_em_vista.documento_id
        else None
    )
    return {
        "pk": importacao_em_vista.pk,
        "situacao": importacao_em_vista.situacao,
        "situacao_texto": importacao_em_vista.get_situacao_display(),
        "arquivo_nome": importacao_em_vista.nome_do_arquivo,
        "arquivo": arquivos.resumo_do_arquivo(arquivo) if arquivo else None,
        "tem_texto": bool((importacao_em_vista.texto_extraido or "").strip()),
        "tipo": leitura.get("tipo") or "",
        "tipo_texto": dict(TipoAta.choices).get(leitura.get("tipo") or "", ""),
        "data": data.isoformat() if data else "",
        "data_texto": data.strftime("%d/%m/%Y") if data else "Data não identificada",
        "data_para_campo": data.isoformat() if data else "",
        "assunto": leitura.get("assunto") or "",
        "presentes": leitura.get("presentes") or "",
        "itens_total": len(leitura.get("itens") or []),
        "usou_ia": bool(leitura.get("usou_ia")),
        "avisos": leitura.get("avisos") or [],
    }


def _item_importado_para_tela(bruto: dict, indice: int) -> dict:
    """O item proposto pela leitura, com os chips do que ainda falta."""
    tipo = str(bruto.get("tipo") or "")
    valor = str(bruto.get("valor_aprovado") or "")
    parcelas = str(bruto.get("parcelas") or "")
    faltando = []
    if not tipo:
        faltando.append("+ tipo")
    if tipo == TipoItemAta.FINANCEIRA:
        if not valor:
            faltando.append("+ valor")
        if not parcelas:
            faltando.append("+ parcelas")
    votacao = str(bruto.get("votacao") or "")
    return {
        "indice": indice,
        "tipo": tipo,
        "tipo_texto": dict(TipoItemAta.choices).get(tipo, "A confirmar"),
        "resumo": bruto.get("resumo") or "",
        "trecho": bruto.get("trecho") or "",
        "pagina": bruto.get("pagina") or "",
        "pauta_numero": bruto.get("pauta_numero") or "",
        "votacao": votacao,
        "votacao_texto": dict(VotacaoItemAta.choices).get(votacao, ""),
        "valor": valor,
        "parcelas": parcelas,
        "primeira_competencia": bruto.get("primeira_competencia") or "",
        "responsavel_ata": bruto.get("responsavel_ata") or "",
        "chave_receita": bruto.get("chave_receita") or "",
        "ata_citada_texto": bruto.get("ata_citada_texto") or "",
        "faltando": faltando,
    }


def _rascunhos_do_condominio(condominio) -> list[dict]:
    """As importações ainda em andamento, da reunião mais antiga para a mais nova."""
    pendentes = ImportacaoAta.objects.filter(
        condominio=condominio,
        situacao__in=(
            SituacaoImportacaoAta.LENDO,
            SituacaoImportacaoAta.PARA_CONFERIR,
        ),
    )
    rascunhos = [_importacao_para_tela(imp) for imp in pendentes]
    rascunhos.sort(key=lambda rascunho: rascunho["data"] or "9999-12-31")
    return rascunhos


def _buscar_nas_atas(condominio, termo: str) -> list[dict]:
    """Os itens de todas as atas que casam com a busca, de todos os anos.

    A busca olha o resumo e o trecho do item — o que a ata disse e como ela
    disse. Ata antiga entra como qualquer outra.
    """
    if not termo or not condominio:
        return []
    itens = (
        ItemAta.objects.filter(ata__condominio=condominio)
        .filter(Q(resumo__icontains=termo) | Q(trecho__icontains=termo))
        .select_related("ata")
        .order_by("-ata__data", "numero")
    )
    return [
        {
            "pk": item.pk,
            "rotulo": f"{item.ata.get_tipo_display()} {item.ata.data:%d/%m/%Y} · item {item.numero}",
            "resumo": item.resumo,
            "valor": _moeda(item.valor_aprovado) if item.valor_aprovado is not None else "",
            "votacao": item.get_votacao_display() if item.votacao else "",
            "situacao_texto": item.get_situacao_display(),
            "destino": _destino_da_ata(item.ata),
        }
        for item in itens
    ]


# -- A busca no texto inteiro das atas ------------------------------------------
#
# A busca de itens acha o que virou item; mas a pergunta da síndica quase nunca
# é sobre um item — é sobre uma frase no meio da ata ("onde ficou o saquinho de
# gelo?"). O texto lido por OCR de cada ata gravada é guardado no importação,
# marcado por "=== Página N ==="; é nele que esta busca olha. Nada de índice novo
# nem migração: são textos do condomínio, buscados em memória.

# Quantos trechos se mostram por ata antes de resumir o resto em "+ N ocorrências".
TRECHOS_POR_ATA = 3
# Quantos caracteres se abrem para cada lado do termo encontrado.
JANELA_DO_TRECHO = 80
# Abaixo disto o termo é curto demais para o texto: fica só nos itens.
LETRAS_MINIMAS_PARA_O_TEXTO = 3

_RE_MARCADOR_DE_PAGINA = re.compile(
    r"^\s*===\s*P[áa]gina\s+(\d+)\s*===\s*$", re.MULTILINE
)
# RG e número de documento são uma corrida de dígitos solta no texto; o CPF tem
# máscara própria, em ``_sem_cpf``. Nenhum dos dois sai na tela.
_RE_DOCUMENTO_LONGO = re.compile(r"\b\d{6,}\b")


def _termo_do_texto(termo: str) -> list[str]:
    """As palavras do termo, sem acento e em minúsculas, para casar com o texto."""
    return chave_de_comparacao(termo or "").split()


def _busca_no_texto_ativa(termo: str) -> bool:
    """Diz se o termo tem tamanho para valer uma busca no texto inteiro."""
    letras = "".join(_termo_do_texto(termo))
    return len(letras) >= LETRAS_MINIMAS_PARA_O_TEXTO


def _texto_dobrado(texto: str) -> tuple[str, list[int]]:
    """O texto sem acento e em minúsculas, com a origem de cada letra guardada.

    Compara o termo e o texto do mesmo jeito — acento e caixa não contam — e, ao
    mesmo tempo, guarda de qual posição do texto original cada letra dobrada
    saiu. É o que permite recortar o trecho no texto de verdade, com seus
    acentos, e não no texto dobrado.
    """
    dobrado = []
    origem = []
    for indice, caractere in enumerate(texto):
        for letra in sem_acento(caractere).lower():
            dobrado.append(letra)
            origem.append(indice)
    return "".join(dobrado), origem


def _paginas_do_texto(texto: str) -> list[tuple[int | None, str]]:
    """O texto da ata em páginas, pelo marcador "=== Página N ===".

    Sem marcador — a ata lida do PDF, que não veio paginada —, o texto inteiro é
    uma página só, sem número, e nem por isso deixa de ser buscável.
    """
    marcas = list(_RE_MARCADOR_DE_PAGINA.finditer(texto or ""))
    if not marcas:
        return [(None, texto or "")]
    paginas = []
    for ordem, marca in enumerate(marcas):
        inicio = marca.end()
        fim = marcas[ordem + 1].start() if ordem + 1 < len(marcas) else len(texto)
        paginas.append((int(marca.group(1)), texto[inicio:fim]))
    return paginas


def _sem_documentos(texto: str) -> str:
    """Tira o CPF e os números longos de RG/documento do que vai para a tela."""
    return _RE_DOCUMENTO_LONGO.sub("***", _sem_cpf(texto or ""))


def _destacar(recorte: str, palavras: list[str]) -> list[dict]:
    """O trecho em pedaços, marcando os que são o termo procurado.

    Devolve os pedaços na ordem em que aparecem, cada um dizendo se é o termo —
    a tela põe em negrito sem o código montar HTML.
    """
    dobrado, origem = _texto_dobrado(recorte)
    faixas = []
    for palavra in palavras:
        inicio = dobrado.find(palavra)
        while inicio != -1:
            fim = inicio + len(palavra)
            faixas.append((origem[inicio], origem[fim - 1] + 1))
            inicio = dobrado.find(palavra, inicio + 1)
    if not faixas:
        return [{"texto": recorte, "marca": False}]
    faixas.sort()
    unidas: list[tuple[int, int]] = []
    for inicio, fim in faixas:
        if unidas and inicio <= unidas[-1][1]:
            unidas[-1] = (unidas[-1][0], max(unidas[-1][1], fim))
        else:
            unidas.append((inicio, fim))
    partes = []
    cursor = 0
    for inicio, fim in unidas:
        if inicio > cursor:
            partes.append({"texto": recorte[cursor:inicio], "marca": False})
        partes.append({"texto": recorte[inicio:fim], "marca": True})
        cursor = fim
    if cursor < len(recorte):
        partes.append({"texto": recorte[cursor:], "marca": False})
    return partes


def _trecho_em_volta(texto: str, posicao: int, palavras: list[str]) -> list[dict]:
    """O trecho de ~160 caracteres em volta do termo, já sem CPF nem documento."""
    inicio = max(0, posicao - JANELA_DO_TRECHO)
    fim = min(len(texto), posicao + JANELA_DO_TRECHO)
    recorte = _sem_documentos(texto[inicio:fim])
    partes = _destacar(recorte, palavras)
    if inicio > 0:
        partes.insert(0, {"texto": "…", "marca": False})
    if fim < len(texto):
        partes.append({"texto": "…", "marca": False})
    return partes


def _trechos_da_ata(texto: str, palavras: list[str]) -> list[dict]:
    """As páginas da ata que trazem todas as palavras, com o trecho em volta.

    Mais de uma palavra só acha quando todas estão na mesma página — quem
    procura "guarda-corpo aprovado" não quer a página que fala de um e a que
    fala do outro.
    """
    trechos = []
    for numero, pagina in _paginas_do_texto(texto):
        dobrado, origem = _texto_dobrado(pagina)
        if not all(palavra in dobrado for palavra in palavras):
            continue
        posicao = min(dobrado.find(palavra) for palavra in palavras)
        trechos.append(
            {
                "pagina": numero,
                "partes": _trecho_em_volta(pagina, origem[posicao], palavras),
            }
        )
    return trechos


def _destino_do_trecho(ata, pagina) -> str:
    """Abre a ata em conferência já apontada para a página do trecho."""
    destino = _destino_da_ata(ata)
    if pagina:
        return f"{destino}&pagina={pagina}"
    return destino


def _buscar_no_texto_das_atas(condominio, termo: str) -> list[dict]:
    """Os trechos do texto lido das atas que casam com a busca, da ata nova à velha.

    Só a ata gravada a partir de uma importação tem texto para procurar; a ata
    sem importação continua aparecendo no bloco de itens, nunca aqui.
    """
    if not condominio or not _busca_no_texto_ativa(termo):
        return []
    palavras = _termo_do_texto(termo)

    atas = list(
        Ata.objects.filter(condominio=condominio, documento__isnull=False)
        .select_related("documento")
        .order_by("-data", "-criado_em")
    )
    if not atas:
        return []
    importacoes = {}
    for importacao in ImportacaoAta.objects.filter(
        condominio=condominio,
        situacao=SituacaoImportacaoAta.GRAVADA,
        documento_id__in=[ata.documento_id for ata in atas],
    ).order_by("criado_em"):
        importacoes.setdefault(importacao.documento_id, importacao)

    resultados = []
    for ata in atas:
        importacao = importacoes.get(ata.documento_id)
        if importacao is None:
            continue
        achados = _trechos_da_ata(importacao.texto_extraido or "", palavras)
        if not achados:
            continue
        mostrados = achados[:TRECHOS_POR_ATA]
        for achado in mostrados:
            achado["destino"] = _destino_do_trecho(ata, achado["pagina"])
        resultados.append(
            {
                "pk": ata.pk,
                "rotulo": f"{ata.get_tipo_display()} {ata.data:%d/%m/%Y}",
                "trechos": mostrados,
                "restantes": max(0, len(achados) - TRECHOS_POR_ATA),
                "destino": mostrados[0]["destino"],
            }
        )
    return resultados


def _dados_da_importacao(post) -> dict:
    """O cabeçalho da ata como a síndica o deixou na conferência."""
    return {
        "tipo": post.get("tipo") or TipoAta.AGO,
        "data": _data_do_post(post.get("data")),
        "assunto": (post.get("assunto") or "").strip(),
        "presentes": _inteiro_do_post(post.get("presentes")),
    }


def _itens_do_formulario(texto, *, condominio):
    """Os itens que a conferência enviou, já no formato que o serviço espera."""
    if not texto:
        return []
    try:
        bruto = json.loads(texto)
    except (TypeError, ValueError):
        return []
    if not isinstance(bruto, list):
        return []
    itens = []
    for item in bruto:
        if not isinstance(item, dict):
            continue
        campos = _item_importado_do_formulario(item)
        campos["substitui"] = _item_substituido(item.get("substitui"), condominio)
        itens.append(campos)
    return itens


def _item_importado_do_formulario(bruto: dict) -> dict:
    """Um item conferido, com os tipos certos para virar item de ata."""
    tipo = bruto.get("tipo") or TipoItemAta.DECISAO
    trecho = (bruto.get("trecho") or "").strip()[:300]
    campos = {
        "tipo": tipo,
        "resumo": (bruto.get("resumo") or "").strip()[:300],
        "trecho": trecho,
        "pagina": _inteiro_do_post(bruto.get("pagina")),
        "pauta_numero": _inteiro_do_post(bruto.get("pauta_numero")),
        "votacao": bruto.get("votacao") or VotacaoItemAta.NAO_INFORMADO,
        "responsavel_ata": (bruto.get("responsavel_ata") or "").strip()[:120],
        "valor_aprovado": _decimal_do_post(bruto.get("valor_aprovado")),
        "parcelas": _inteiro_do_post(bruto.get("parcelas")),
        "primeira_competencia": _data_do_post(bruto.get("primeira_competencia")),
        "chave_receita": (bruto.get("chave_receita") or "").strip()[:120],
        "fonte": bruto.get("fonte") or "",
        "rateio": bruto.get("rateio") or "",
        "ainda_vale": bool(bruto.get("ainda_vale")),
    }
    if tipo == TipoItemAta.REFERENCIA and not bruto.get("ata_citada_texto"):
        campos["ata_citada_texto"] = trecho[:200]
    else:
        campos["ata_citada_texto"] = (bruto.get("ata_citada_texto") or "").strip()[:200]
    return campos


def _item_substituido(valor, condominio):
    """O item que este substitui, quando ele é deste condomínio."""
    if not valor or not _eh_uuid(valor):
        return None
    return ItemAta.objects.filter(ata__condominio=condominio, pk=valor).first()


def _data_do_post(valor):
    """A data de um campo do formulário, ou nada quando vier vazia ou torta."""
    texto = str(valor or "").strip()
    if not texto:
        return None
    try:
        return date.fromisoformat(texto)
    except ValueError:
        return None


def _data_iso(valor):
    """A data guardada na leitura (``AAAA-MM-DD``), ou nada."""
    return _data_do_post(valor)


def _inteiro_do_post(valor):
    """Um inteiro de um campo do formulário, ou nada quando não houver."""
    texto = str(valor or "").strip()
    if not texto:
        return None
    try:
        return int(texto)
    except (TypeError, ValueError):
        return None


def _decimal_do_post(valor):
    """Um valor em reais de um campo do formulário, ou nada quando não houver."""
    texto = str(valor or "").strip()
    if not texto:
        return None
    if "," in texto:
        texto = texto.replace(".", "").replace(",", ".")
    try:
        return Decimal(texto)
    except InvalidOperation:
        return None


def _render_conferir_ata(request, pk, *, formulario_item=None, status=200):
    """A ata em conferência: cabeçalho, PDF e a lista de itens."""
    visiveis = _condominios_para_ver(request)
    ata = _obter_ou_404(Ata.objects.filter(condominio__in=visiveis), pk)
    editavel = pode_editar_atas(request.user, ata.condominio)
    itens = list(ata.itens.select_related("responsavel", "projeto", "demanda"))

    # A busca no texto manda a página do trecho; o PDF abre nela e o topo diz
    # qual é, para quando o visualizador não honrar o "#page=".
    pagina_em_foco = _pagina_do_pedido(request.GET.get("pagina"))
    pdf_acesso = _acesso_do_pdf_da_ata(ata)
    pdf_acesso_na_pagina = (
        f"{pdf_acesso}#page={pagina_em_foco}"
        if pdf_acesso and pagina_em_foco
        else pdf_acesso
    )

    por_pauta: dict[int, list] = {}
    for item in itens:
        if item.pauta_numero:
            por_pauta.setdefault(item.pauta_numero, []).append(item)

    linhas_da_pauta = [
        {
            "numero": numero,
            "texto": texto,
            "itens": [_item_de_ata_para_tela(item) for item in por_pauta.get(numero, [])],
        }
        for numero, texto in enumerate(ata.linhas_da_pauta, start=1)
    ]

    contexto = {
        "condominios": visiveis,
        "condominio_atual": ata.condominio,
        "logo_do_condominio": logo.endereco(ata.condominio),
        "mostrar_seletor": visiveis.count() > 1,
        "pode_editar": editavel,
        "ata": _ata_para_tela(ata),
        "pdf_acesso": pdf_acesso,
        "pdf_acesso_na_pagina": pdf_acesso_na_pagina,
        "pagina_em_foco": pagina_em_foco,
        "linhas_da_pauta": linhas_da_pauta,
        "itens": [_item_de_ata_para_tela(item) for item in itens],
        "formulario_item": formulario_item or ItemAtaForm(
            condominio=ata.condominio, ata=ata
        ),
        "tipos_item": TipoItemAta.choices,
        "pautas": list(enumerate(ata.linhas_da_pauta, start=1)),
        "votacoes": VotacaoItemAta.choices,
        "fontes": FonteDaAprovacao.choices,
        "rateios": RateioItemAta.choices,
        "origens_prazo": OrigemDoPrazo.choices,
        "documentos_disponiveis": DocumentoOperacional.objects.do_condominio(
            ata.condominio
        ).filter(ativo=True),
        "erro_item": bool(formulario_item and formulario_item.errors),
    }
    return render(request, "pages/governanca/ata.html", contexto, status=status)


def _render_decisoes(request, visiveis, atual):
    """O acompanhamento: as abas com contador e a lista de itens."""
    termo = (request.GET.get("q") or "").strip()
    aba = (request.GET.get("aba") or "aberto").strip()
    if aba not in dict(ABAS_DAS_DECISOES):
        aba = "aberto"

    itens = _itens_da_aba(atual, aba, termo)
    busca_pagamento = (request.GET.get("pagamento") or "").strip()
    item_focado = (request.GET.get("item") or "").strip()

    para_tela = []
    for item in itens:
        dados = _item_de_ata_para_tela(item)
        dados["dinheiro"] = _dinheiro_para_tela(item) if item.eh_financeira else None
        para_tela.append(dados)

    contexto = {
        "condominios": visiveis,
        "condominio_atual": atual,
        "logo_do_condominio": logo.endereco(atual),
        "mostrar_seletor": visiveis.count() > 1,
        "pode_editar": pode_editar_atas(request.user, atual),
        "abas": [
            {"chave": chave, "rotulo": rotulo, "total": _total_da_aba(atual, chave, termo)}
            for chave, rotulo in ABAS_DAS_DECISOES
        ],
        "aba": aba,
        "termo": termo,
        "itens": para_tela,
        "projetos": Projeto.objects.do_condominio(atual).ativos(),
        "documentos_disponiveis": DocumentoOperacional.objects.do_condominio(atual).filter(
            ativo=True
        ),
        "busca_pagamento": busca_pagamento,
        "despesas_para_ligar": _despesas_para_ligar(
            atas.despesas_para_ligar(atual, termo=busca_pagamento)
        ),
        "item_focado": item_focado,
    }
    return render(request, "pages/governanca/decisoes.html", contexto)


def _despesas_para_ligar(linhas) -> list[dict]:
    """As linhas de despesa prontas para a lista de marcação."""
    return [
        {
            "chave": f"{linha['balanco_id']}|{linha['linha_id']}",
            "descricao": linha["descricao"],
            "fornecedor": linha["fornecedor"],
            "valor": _moeda(linha["valor"]),
            "competencia": linha["competencia"].strftime("%m/%Y"),
            "ligada_a": linha["ligada_a"],
            "ligada_a_pk": linha["ligada_a_pk"],
        }
        for linha in linhas
    ]


def _itens_da_aba(condominio, aba: str, termo: str = ""):
    """Os itens que a aba mostra, já filtrados pela busca em texto."""
    consulta = ItemAta.objects.filter(ata__condominio=condominio)
    if termo:
        consulta = consulta.filter(
            Q(resumo__icontains=termo)
            | Q(trecho__icontains=termo)
            | Q(chave_receita__icontains=termo)
            | Q(ata_citada_texto__icontains=termo)
        )
    if aba == "aberto":
        consulta = consulta.filter(situacao=SituacaoItemAta.ABERTO)
    elif aba == "vencidos":
        consulta = consulta.filter(
            situacao=SituacaoItemAta.ABERTO, prazo__lt=timezone.localdate()
        )
    elif aba == "aguardando":
        consulta = consulta.filter(situacao=SituacaoItemAta.AGUARDANDO)
    elif aba == "concluidos":
        consulta = consulta.filter(situacao=SituacaoItemAta.CONCLUIDO)
    elif aba == "regras":
        consulta = consulta.filter(tipo=TipoItemAta.REGRA).exclude(
            situacao=SituacaoItemAta.SUBSTITUIDO
        )
    elif aba == "citadas":
        consulta = consulta.filter(tipo=TipoItemAta.REFERENCIA, ata_citada__isnull=True)
    return consulta.select_related("ata", "responsavel", "projeto", "demanda").order_by(
        "prazo", "numero"
    )


def _total_da_aba(condominio, aba: str, termo: str = "") -> int:
    """Quantos itens a aba mostraria agora — o número que vai no botão."""
    return _itens_da_aba(condominio, aba, termo).count()


def _acesso_do_pdf_da_ata(ata) -> str:
    """O acesso curto ao PDF da ata, ou nada quando não há como abri-lo agora."""
    if ata.documento_id is None:
        return ""
    arquivo = ata.documento.arquivos.filter(ativo=True).first()
    if arquivo is None:
        return ""
    return arquivos.resumo_do_arquivo(arquivo).get("acesso", "")


def _pagina_do_pedido(valor) -> int | None:
    """A página que a busca pediu, quando é mesmo um número positivo."""
    texto = (valor or "").strip()
    if not texto.isdigit():
        return None
    numero = int(texto)
    return numero if numero > 0 else None


# -- Atas: tradução para a tela -------------------------------------------------


def _ata_para_tela(ata) -> dict:
    """A ata como a lista e o cabeçalho a leem."""
    itens = list(ata.itens.all())
    em_aberto = sum(1 for item in itens if item.em_acompanhamento)
    return {
        "pk": ata.pk,
        "data": ata.data.strftime("%d/%m/%Y"),
        "ano": ata.data.year,
        "tipo": ata.tipo,
        "tipo_texto": ata.get_tipo_display(),
        "assunto": ata.assunto,
        "pauta": ata.linhas_da_pauta,
        "presentes": ata.presentes,
        "registrada": ata.registrada,
        "registro_cartorio": ata.registro_cartorio,
        "observacao": ata.observacao,
        "situacao": ata.situacao,
        "situacao_texto": ata.get_situacao_display(),
        "conferida": ata.conferida,
        "total_itens": len(itens),
        "itens_em_aberto": em_aberto,
        "tem_documento": ata.documento_id is not None,
    }


def _item_de_ata_para_tela(item) -> dict:
    """O item da ata como a conferência e o acompanhamento o leem.

    Campo vazio aparece como vazio — a tela mostra "não informado", nunca um
    valor suposto.
    """
    return {
        "pk": item.pk,
        "numero": item.numero,
        "tipo": item.tipo,
        "tipo_texto": item.get_tipo_display(),
        "resumo": item.resumo,
        "trecho": item.trecho,
        "pagina": item.pagina,
        "pauta_numero": item.pauta_numero,
        "votacao": item.get_votacao_display(),
        "responsavel_ata": item.responsavel_ata,
        "responsavel_nome": _nome_do_usuario(item.responsavel),
        "prazo": item.prazo.strftime("%d/%m/%Y") if item.prazo else "",
        "prazo_origem": item.get_prazo_origem_display(),
        "situacao": item.situacao,
        "situacao_texto": item.get_situacao_display(),
        "tom": TOM_POR_SITUACAO_ITEM.get(item.situacao, "secondary"),
        "vencido": item.vencido(),
        "em_acompanhamento": item.em_acompanhamento,
        "ata": {"pk": item.ata.pk, "tipo": item.ata.get_tipo_display(), "data": item.ata.data.strftime("%d/%m/%Y")},
        "substitui": _resumo_de(item.substitui),
        "substituido_por": _resumo_de(item.substituido_por.first()),
        "ata_citada": (
            {
                "pk": item.ata_citada.pk,
                "texto": f"{item.ata_citada.get_tipo_display()} de {item.ata_citada.data:%d/%m/%Y}",
            }
            if item.ata_citada_id
            else None
        ),
        "ata_citada_texto": item.ata_citada_texto,
        "projeto": _resumo_de(item.projeto),
        "demanda": (
            {"pk": item.demanda.pk, "titulo": item.demanda.titulo}
            if item.demanda_id
            else None
        ),
        "historico": [
            {
                "data_hora": timezone.localtime(linha.data_hora).strftime("%d/%m/%Y %H:%M"),
                "usuario": _nome_do_usuario(linha.usuario),
                "texto": linha.texto,
                "arquivo": linha.arquivo.titulo if linha.arquivo_id else "",
            }
            for linha in item.historico.all()
        ],
        "financeira": item.eh_financeira,
        "valor_aprovado": _moeda(item.valor_aprovado) if item.valor_aprovado is not None else "",
        "parcelas": item.parcelas,
        "fonte": item.get_fonte_display() if item.fonte else "",
        "chave_receita": item.chave_receita,
        "rateio": item.get_rateio_display() if item.rateio else "",
        "primeira_competencia": (
            item.primeira_competencia.strftime("%m/%Y") if item.primeira_competencia else ""
        ),
    }


def _dinheiro_para_tela(item) -> dict:
    """O quadro de dinheiro de uma aprovação, pronto para a tela."""
    dados = atas.dinheiro_do_item(item)
    return {
        "aprovado": _moeda(dados["aprovado"]) if dados["aprovado"] is not None else "",
        "arrecadado": _moeda(dados["arrecadado"]),
        "arrecadado_ultimo_mes": (
            dados["arrecadado_ultimo_mes"].strftime("%m/%Y")
            if dados["arrecadado_ultimo_mes"]
            else ""
        ),
        "pago": _moeda(dados["pago"]),
        "falta_arrecadar": _moeda(dados["falta_arrecadar"]),
        "tem_falta_arrecadar": dados["falta_arrecadar"] > 0,
        "pago_alem": _moeda(dados["pago_alem"]),
        "pagou_alem": dados["pago_alem"] > 0,
        "ainda_nao_usado": _moeda(dados["ainda_nao_usado"]),
        "arrecadado_nao_gasto": _moeda(dados["arrecadado_nao_gasto"]),
        "linhas_arrecadadas": [
            {
                "competencia": linha["competencia"].strftime("%m/%Y"),
                "descricao": linha["descricao"],
                "valor": _moeda(linha["valor"]),
            }
            for linha in dados["linhas_arrecadadas"]
        ],
        "pagamentos": [
            {
                "pk": vinculo.pk,
                "descricao": vinculo.descricao,
                "valor": _moeda(vinculo.definido),
                "competencia": vinculo.competencia.strftime("%m/%Y"),
            }
            for vinculo in item.vinculos_de_pagamento.all()
        ],
    }


def _resumo_de(objeto) -> dict | None:
    """O resumo de outro registro, quando ele existe."""
    if objeto is None:
        return None
    return {"pk": objeto.pk, "nome": str(objeto)}


def _nome_do_usuario(usuario) -> str:
    """O nome pelo qual a pessoa é reconhecida na tela, ou vazio."""
    if usuario is None:
        return ""
    return (
        getattr(usuario, "full_name", "")
        or getattr(usuario, "short_name", "")
        or getattr(usuario, "email", "")
    )


# -- Atas: resolução e autorização ----------------------------------------------


def _condominio_para_editar_atas(request):
    """O condomínio em que esta pessoa mantém atas agora, ou a recusa devida.

    Quem não acessa condomínio nenhum recebe 404 — não descobre que a tela
    existe. Quem acessa o condomínio, mas não responde pela governança (o
    morador) nem escreve a ata (a supervisão), recebe 403: a ata é legítima para
    essa pessoa, mexer nela não é.
    """
    if not condominios_do_usuario(request.user).exists():
        raise Http404("Nenhum condomínio disponível.")
    visualizaveis = condominios_para_ver(request.user)
    if not visualizaveis.exists():
        raise PermissionDenied("Esta pessoa não mantém as atas deste condomínio.")
    atual = _condominio_atual(request, visualizaveis)
    if not pode_editar_atas(request.user, atual):
        raise PermissionDenied("Esta pessoa não mantém as atas deste condomínio.")
    return atual


def _ata_para_editar(request, pk):
    """A ata que esta pessoa mantém agora, dentro dos condomínios que ela vê."""
    visiveis = _condominios_para_ver(request)
    ata = _obter_ou_404(Ata.objects.filter(condominio__in=visiveis), pk)
    if not pode_editar_atas(request.user, ata.condominio):
        raise PermissionDenied("Esta pessoa não mantém as atas deste condomínio.")
    return ata


def _item_de_ata_para_editar(request, pk):
    """O item de ata que esta pessoa mantém agora."""
    visiveis = _condominios_para_ver(request)
    item = _obter_ou_404(
        ItemAta.objects.filter(ata__condominio__in=visiveis).select_related("ata"),
        pk,
    )
    if not pode_editar_atas(request.user, item.ata.condominio):
        raise PermissionDenied("Esta pessoa não mantém as decisões deste condomínio.")
    return item


def _destino_da_ata(ata) -> str:
    """Volta para a ata em conferência, preservando o condomínio em vista."""
    return (
        f"{reverse('governanca:conferir_ata', args=[ata.pk])}"
        f"?condominio={ata.condominio_id}"
    )


def _importacao_para_ver(request, pk):
    """A importação de ata que esta pessoa enxerga agora."""
    visiveis = _condominios_para_ver(request)
    return _obter_ou_404(
        ImportacaoAta.objects.filter(condominio__in=visiveis).select_related("documento"),
        pk,
    )


def _importacao_para_editar(request, pk, condominio):
    """A importação de ata que esta pessoa mantém no condomínio em vista."""
    return _obter_ou_404(
        ImportacaoAta.objects.filter(condominio=condominio).select_related("documento"),
        pk,
    )


def _destino_da_importacao(importacao_em_vista) -> str:
    """Abre a conferência da importação recém-lida."""
    return (
        f"{reverse('governanca:conferir_importacao', args=[importacao_em_vista.pk])}"
        f"?condominio={importacao_em_vista.condominio_id}"
    )


def _destino_das_decisoes(ata) -> str:
    """Volta para o acompanhamento, no condomínio da ata."""
    return _destino("governanca:decisoes", ata.condominio)


def _pauta_para_operar(request):
    visiveis = _condominios_dos_projetos(request)
    atual = _condominio_atual(request, visiveis)
    if not pode_operar(request.user, atual):
        raise PermissionDenied("Esta pessoa não mantém a pauta deste condomínio.")
    return atual


def _dados_da_pauta(request):
    titulo = (request.POST.get("titulo") or "").strip()[:160]
    proposta = (request.POST.get("proposta") or "").strip()
    tipo = request.POST.get("tipo") or TipoItemDePauta.VOTACAO
    quorum = request.POST.get("quorum") or QuorumDaPauta.SIMPLES
    if tipo not in TipoItemDePauta.values:
        tipo = TipoItemDePauta.VOTACAO
    if quorum not in QuorumDaPauta.values:
        quorum = QuorumDaPauta.SIMPLES
    return titulo, proposta, tipo, quorum


@login_required
@require_POST
def criar_item_de_pauta(request):
    """Põe um assunto na pauta. Vai para o fim da lista."""
    atual = _pauta_para_operar(request)
    titulo, proposta, tipo, quorum = _dados_da_pauta(request)
    if not titulo:
        messages.error(request, "Escreva o assunto.")
        return redirect(_destino("governanca:assembleia", atual) + "#assembleia-pauta")
    ultima = ItemDePauta.objects.filter(condominio=atual).order_by("-ordem").values_list("ordem", flat=True).first()
    ItemDePauta.objects.create(
        condominio=atual, titulo=titulo, proposta=proposta, tipo=tipo, quorum=quorum,
        ordem=(ultima or 0) + 1, criado_por=request.user,
    )
    messages.success(request, "Assunto incluído na pauta.")
    return redirect(_destino("governanca:assembleia", atual) + "#assembleia-pauta")


@login_required
@require_POST
def editar_item_de_pauta(request, pk):
    atual = _pauta_para_operar(request)
    item = get_object_or_404(ItemDePauta, pk=pk, condominio=atual)
    titulo, proposta, tipo, quorum = _dados_da_pauta(request)
    if titulo:
        item.titulo, item.proposta, item.tipo, item.quorum = titulo, proposta, tipo, quorum
        item.save(update_fields=["titulo", "proposta", "tipo", "quorum", "atualizado_em"])
        messages.success(request, "Assunto atualizado.")
    return redirect(_destino("governanca:assembleia", atual) + "#assembleia-pauta")


@login_required
@require_POST
def alternar_item_de_pauta(request, pk):
    """Tira da pauta (ou devolve). Nada se apaga."""
    atual = _pauta_para_operar(request)
    item = get_object_or_404(ItemDePauta, pk=pk, condominio=atual)
    item.ativo = not item.ativo
    item.save(update_fields=["ativo", "atualizado_em"])
    messages.success(request, "Assunto devolvido à pauta." if item.ativo else "Assunto tirado da pauta.")
    return redirect(_destino("governanca:assembleia", atual) + "#assembleia-pauta")


@login_required
@require_POST
def mover_item_de_pauta(request, pk):
    """Sobe ou desce um assunto na ordem (direcao=subir|descer)."""
    atual = _pauta_para_operar(request)
    itens = list(ItemDePauta.objects.filter(condominio=atual, ativo=True).order_by("ordem", "criado_em"))
    indice = next((i for i, it in enumerate(itens) if str(it.pk) == str(pk)), None)
    if indice is not None:
        alvo = indice - 1 if request.POST.get("direcao") == "subir" else indice + 1
        if 0 <= alvo < len(itens):
            itens[indice], itens[alvo] = itens[alvo], itens[indice]
            for posicao, it in enumerate(itens, start=1):
                if it.ordem != posicao:
                    it.ordem = posicao
                    it.save(update_fields=["ordem", "atualizado_em"])
    return redirect(_destino("governanca:assembleia", atual) + "#assembleia-pauta")


@login_required
@require_POST
def obra_no_predio(request):
    """89 — Escolhe em que local do desenho da assembleia uma obra abre (ou tira)."""
    from apps.governanca import assembleia_projeto

    atual = _pauta_para_operar(request)
    projeto = get_object_or_404(Projeto, pk=request.POST.get("projeto"), condominio=atual)
    local = (request.POST.get("local") or "").strip()
    conhecido = local in assembleia_projeto.locais_marcados(projeto)
    if local and not conhecido and local not in assembleia_projeto.locais_do_desenho():
        messages.error(request, "Escolha um lugar do desenho.")
        return redirect(_destino("governanca:assembleia", atual) + "#assembleia-plano")
    discreta = request.POST.get("discreta") == "1"
    assembleia_projeto.definir_local_no_predio(projeto, local, discreta=discreta)
    if local and discreta:
        messages.success(request, f"{projeto.nome} abre em {local}, sem destaque: só se você clicar ali.")
    elif local:
        messages.success(request, f"{projeto.nome} abre no desenho em: {local}.")
    else:
        messages.success(request, f"{projeto.nome} não aparece mais no desenho.")
    return redirect(_destino("governanca:assembleia", atual) + "#assembleia-plano")
