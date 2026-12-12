"""Telas da capacidade transversal de comunicação.

A tela existe para escrever, revisar e gerar o card de um comunicado — e para
lembrar o que aconteceu com ele. Nada de regra de domínio mora aqui: a view
traduz o que a gestão decidiu, e o domínio (``services``) decide, aplica e
registra.

Toda ação que muda algo chega por POST. Só a leitura do card gerado é um GET: ela
não muda nada, apenas entrega o arquivo a quem pode ver o comunicado.
"""
from datetime import datetime, time
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db.models import F, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from apps.core import filtros as filtros_da_lista
from apps.core.paginacao import paginar_do_pedido
from apps.core.storage import ErroDeStorage
from apps.demandas.models import Demanda
from apps.manutencoes.models import Manutencao

from . import cartao, prontos, services
from .constants import (
    CATALOGO_ICONES,
    ICONE_PADRAO,
    LIMITE_DO_ITEM_DA_LISTA,
    MAXIMO_DE_ITENS_NA_LISTA,
    SUGESTOES_DE_AVISO,
    EstiloDeFechamento,
    LayoutComunicado,
    ModeloComunicado,
    OrientacaoDoCard,
    OrigemComunicado,
    PublicoComunicado,
    StatusComunicacao,
    TipoEventoComunicacao,
    TomDoSelo,
    glifo_do_icone,
    icone_do_catalogo,
    tipo_do_aviso_pela_descricao,
)
from .forms import ComunicacaoForm, FiltroDeComunicacoesForm
from .models import Comunicacao, ModeloDeComunicado
from .permissoes import (
    condominios_para_criar,
    condominios_para_ver,
    pode_editar_comunicacao,
)
from .services import (
    ErroDeComunicacao,
    acesso_temporario,
    avisar_normalizado,
    comunicados_parecidos,
    criar_comunicacao,
    data_da_origem,
    desenhar_pdf,
    desenhar_png,
    editar_comunicacao,
    gerar_card,
    gerar_foto,
    montar_da_origem,
    montar_por_texto,
    precisa_avisar_normalizacao,
    resumo_da_origem,
)

# O tom de cada situação no badge. Discreto: a lista inteira não pode gritar.
TOM_POR_STATUS = {
    StatusComunicacao.RASCUNHO: "secondary",
    StatusComunicacao.PRONTA: "success",
}


def _campos_do_predio(dados) -> dict:
    """Os campos do modelo do prédio prontos para o domínio, com os padrões.

    Todo campo é opcional: o comunicado mínimo é título e mensagem. O que não
    veio fica no padrão, para o desenho nunca receber vazio.
    """
    return {
        "layout": dados.get("layout") or LayoutComunicado.PREDIO,
        "icone_assunto": dados.get("icone_assunto") or ICONE_PADRAO,
        "selo": dados.get("selo") or "",
        "tom_do_selo": dados.get("tom_do_selo") or TomDoSelo.PADRAO,
        "icone_mensagem": dados.get("icone_mensagem") or ICONE_PADRAO,
        "bloco_apoio": dados.get("bloco_apoio") or "",
        "icone_apoio": dados.get("icone_apoio") or "info",
        "lista_titulo": dados.get("lista_titulo") or "",
        "itens_lista": dados.get("itens_lista") or [],
        "nota": dados.get("nota") or "",
        "fechamento": dados.get("fechamento") or "",
        "estilo_fechamento": dados.get("estilo_fechamento")
        or EstiloDeFechamento.PILULA,
        "valido_ate": dados.get("valido_ate"),
    }


def _guardar_foto(comunicacao, arquivo) -> None:
    """Guarda a foto enviada no bucket privado, quando houver."""
    if not arquivo:
        return
    try:
        gerar_foto(
            comunicacao,
            conteudo=arquivo.read(),
            nome=arquivo.name or "foto.png",
            mime_type=getattr(arquivo, "content_type", "") or "image/png",
        )
    except (ErroDeStorage, ImproperlyConfigured):
        # A foto é opcional: sem ela, o desenho usa o ícone. Nada quebra.
        pass


@login_required
def listagem(request):
    """Os comunicados dos condomínios que esta pessoa pode acompanhar."""
    condominios = _condominios_para_ver(request)
    return _render_listagem(request, condominios)


@login_required
def criar(request):
    """Escreve um comunicado novo — com ou sem uma origem.

    A origem chega pelo endereço (``?demanda=`` ou ``?manutencao=``), resolvida
    no backend dentro dos condomínios que esta pessoa pode comunicar. Ela é
    referência: a demanda ou a manutenção continua dona daqueles dados, e o texto
    do comunicado começa a partir do que a pessoa escrever.
    """
    condominios = condominios_para_criar(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para escrever comunicado.")

    origem = _origem_do_pedido(request, condominios)

    if request.method != "POST":
        # Um modelo pronto escolhido chega antes de tudo: a tela pergunta só as
        # lacunas, e o texto já escrito espera atrás.
        pronto = _pronto_do_pedido(request, condominios)
        if pronto is not None:
            return _render_formulario(
                request, condominios=condominios, origem=origem, pronto=pronto
            )
        # Vindo de uma demanda ou de uma manutenção, a tela já chega montada: a
        # síndica revisa em vez de digitar. O aviso programado continua com o
        # formulário próprio dele.
        if origem and not origem.get("aviso"):
            return _montar_da_origem(request, condominios=condominios, origem=origem)
        return _render_formulario(request, condominios=condominios, origem=origem)

    # "Preencher": o modelo pronto vira o comunicado inteiro, com as lacunas
    # trocadas pelo que a síndica informou. A tela volta preenchida para revisão.
    acao = request.POST.get("acao")
    if acao == "usar-pronto":
        return _usar_pronto(request, condominios=condominios, origem=origem)

    # "Montar comunicado": o texto único vira o comunicado inteiro, e a tela
    # volta preenchida para a síndica revisar. Nada é registrado ainda. O
    # "Montar assim mesmo" é a mesma montagem, para o assunto que parecia
    # interno: a decisão de avisar os moradores vence a marca sem_impacto.
    if acao in {"montar", "montar-assim-mesmo"}:
        return _montar_na_tela(
            request,
            condominios=condominios,
            origem=origem,
            mesmo_assim=acao == "montar-assim-mesmo",
        )

    condominio_da_origem = origem["condominio"] if origem else None
    formulario = ComunicacaoForm(
        request.POST, condominios=condominios, condominio=condominio_da_origem
    )
    if not formulario.is_valid():
        return _render_formulario(
            request, condominios=condominios, origem=origem, formulario=formulario, status=400
        )

    dados = formulario.cleaned_data
    condominio = dados.get("condominio") or condominio_da_origem
    if condominio is None:
        formulario.add_error("condominio", "Escolha o condomínio do comunicado.")
        return _render_formulario(
            request, condominios=condominios, origem=origem, formulario=formulario, status=400
        )

    comunicacao = criar_comunicacao(
        condominio=condominio,
        criado_por=request.user,
        titulo=dados["titulo"],
        mensagem=dados["mensagem"],
        local=dados["local"],
        periodo=dados["periodo"],
        publico=dados["publico"],
        publico_descricao=dados["publico_descricao"],
        modelo=dados["modelo"],
        orientacao=dados["orientacao"],
        tipo_do_aviso=dados["tipo_do_aviso"],
        evento_inicio=dados["evento_inicio"],
        evento_fim=dados["evento_fim"],
        areas_afetadas=dados["areas_afetadas"],
        o_que_fazer=dados["o_que_fazer"],
        origem_tipo=origem["origem_tipo"] if origem else OrigemComunicado.AVULSO,
        origem_demanda=origem.get("origem_demanda") if origem else None,
        origem_manutencao=origem.get("origem_manutencao") if origem else None,
        **_campos_do_predio(dados),
    )
    _guardar_foto(comunicacao, dados.get("foto"))
    modelo_pronto = _modelo_pronto_do_post(request, condominio)
    if modelo_pronto is not None:
        # O vínculo com o modelo é o que faz a volta ao normal achar o par.
        comunicacao.modelo_pronto = modelo_pronto
        comunicacao.save(update_fields=["modelo_pronto"])
    messages.success(request, "Comunicado registrado. Revise o texto e gere o card.")
    return redirect("comunicacao:detalhe", pk=comunicacao.pk)


def _montar_na_tela(request, *, condominios, origem, mesmo_assim=False):
    """Monta o comunicado a partir do texto único e devolve o formulário cheio.

    A montagem não toca no banco: ela só preenche a tela para a revisão. Um
    texto com dado pessoal é recusado aqui, antes de qualquer chamada à
    inteligência, com a mensagem na tela. ``mesmo_assim`` avisa os moradores
    apesar de o assunto parecer interno.
    """
    texto = (request.POST.get("texto_do_aviso") or "").strip()
    condominio = origem["condominio"] if origem else condominios.first()

    try:
        campos = montar_por_texto(
            condominio=condominio,
            texto=texto,
            origem=origem,
            mesmo_assim=mesmo_assim,
        )
    except ErroDeComunicacao as erro:
        formulario = ComunicacaoForm(
            condominios=condominios,
            condominio=condominio,
            initial={"texto_do_aviso": texto, **_iniciais_da_origem(origem)},
        )
        formulario.add_error("texto_do_aviso", str(erro))
        return _render_formulario(
            request, condominios=condominios, origem=origem, formulario=formulario, status=400
        )

    iniciais = {"texto_do_aviso": texto, "layout": LayoutComunicado.PREDIO}
    iniciais.update(_iniciais_da_origem(origem))
    iniciais.update(campos)
    formulario = ComunicacaoForm(
        condominios=condominios, condominio=condominio, initial=iniciais
    )
    messages.success(request, "Comunicado montado. Revise e ajuste o que quiser.")
    return _render_formulario(
        request,
        condominios=condominios,
        origem=origem,
        formulario=formulario,
        sem_impacto=campos.get("sem_impacto", False),
    )


def _montar_da_origem(request, *, condominios, origem):
    """Abre a tela já montada a partir do que a origem traz.

    A síndica não digita: a montagem lê o título e a descrição da origem, o
    local, a situação, o fornecedor, a previsão e as últimas atualizações, e
    devolve o comunicado pronto para revisão. Um assunto interno volta como
    pergunta — e nada é montado sozinho nesse caso.
    """
    condominio = origem["condominio"]
    campos = montar_da_origem(condominio=condominio, origem=origem)
    iniciais = {
        "layout": LayoutComunicado.PREDIO,
        "texto_do_aviso": resumo_da_origem(origem),
    }
    # A data do comunicado vem da previsão da origem: a síndica confirma ou troca.
    data = data_da_origem(origem)
    if data is not None:
        iniciais["periodo"] = data
    iniciais.update(campos)
    formulario = ComunicacaoForm(
        condominios=condominios, condominio=condominio, initial=iniciais
    )
    return _render_formulario(
        request,
        condominios=condominios,
        origem=origem,
        formulario=formulario,
        sem_impacto=campos.get("sem_impacto", False),
    )


def _pronto_do_pedido(request, condominios):
    """O modelo pronto pedido no endereço, dentro dos condomínios desta pessoa.

    Um identificador que não pertence a eles não é encontrado — quem não pode
    escrever neste condomínio não descobre que o modelo existe.
    """
    pronto_id = request.GET.get("pronto") or request.POST.get("pronto")
    if not pronto_id:
        return None
    try:
        return ModeloDeComunicado.objects.filter(
            condominio__in=condominios, ativo=True, pk=pronto_id
        ).first()
    except (ValidationError, ValueError):
        return None


def _modelo_pronto_do_post(request, condominio):
    """O modelo pronto que o formulário carrega escondido, quando ainda vale."""
    if condominio is None:
        return None
    pronto_id = request.POST.get("modelo_pronto")
    if not pronto_id:
        return None
    try:
        return ModeloDeComunicado.objects.filter(
            condominio=condominio, pk=pronto_id
        ).first()
    except (ValidationError, ValueError):
        return None


def _usar_pronto(request, *, condominios, origem):
    """Preenche o comunicado a partir do modelo pronto e devolve a tela cheia.

    A montagem não toca no banco: ela troca as lacunas do texto pelo que a
    síndica informou e devolve o formulário pronto para revisão. Lacuna em
    branco é recusada com o rótulo dela, antes de qualquer gravação.
    """
    pronto = _pronto_do_pedido(request, condominios)
    if pronto is None:
        raise Http404("Modelo pronto não encontrado.")

    valores = {
        lacuna.get("chave"): request.POST.get(lacuna.get("chave"))
        for lacuna in (pronto.lacunas or [])
    }
    try:
        campos = prontos.preencher(pronto, valores)
    except ValueError as erro:
        formulario = ComunicacaoForm(
            condominios=condominios, condominio=pronto.condominio
        )
        messages.error(request, str(erro))
        return _render_formulario(
            request,
            condominios=condominios,
            origem=origem,
            formulario=formulario,
            pronto=pronto,
            status=400,
        )

    iniciais = {"layout": LayoutComunicado.PREDIO, **_itens_para_a_tela(campos)}
    iniciais.update(campos)
    formulario = ComunicacaoForm(
        condominios=condominios, condominio=pronto.condominio, initial=iniciais
    )
    ModeloDeComunicado.objects.filter(pk=pronto.pk).update(usos=F("usos") + 1)
    messages.success(request, f"Comunicado pronto “{pronto.nome}” carregado. Revise e ajuste.")
    return _render_formulario(
        request, condominios=condominios, origem=origem, formulario=formulario, pronto=pronto
    )


def _itens_para_a_tela(campos) -> dict:
    """A lista do modelo nos campos que o formulário mostra, um par por item."""
    itens = (campos.get("itens_lista") if isinstance(campos, dict) else None) or []
    saida: dict = {}
    for indice, item in enumerate(list(itens)[:MAXIMO_DE_ITENS_NA_LISTA], start=1):
        saida[f"item_lista_{indice}_icone"] = item.get("icone", "")
        saida[f"item_lista_{indice}_texto"] = item.get("texto", "")
    return saida


@login_required
def detalhe(request, pk):
    """O comunicado, o card que ele produz e o que já aconteceu com ele."""
    comunicacao = _comunicacao_autorizada(request, pk)
    return _render_detalhe(request, comunicacao)


@login_required
@require_POST
def editar(request, pk):
    """Revisa o texto do comunicado. Só quem responde pelo condomínio revisa."""
    comunicacao = _comunicacao_para_editar(request, pk)
    formulario = ComunicacaoForm(
        request.POST, condominio=comunicacao.condominio, instancia=comunicacao
    )
    if not formulario.is_valid():
        return _render_detalhe(request, comunicacao, formulario=formulario, status=400)

    dados = formulario.cleaned_data
    editar_comunicacao(
        comunicacao,
        usuario=request.user,
        titulo=dados["titulo"],
        mensagem=dados["mensagem"],
        local=dados["local"],
        periodo=dados["periodo"],
        publico=dados["publico"],
        publico_descricao=dados["publico_descricao"],
        modelo=dados["modelo"],
        orientacao=dados["orientacao"],
        tipo_do_aviso=dados["tipo_do_aviso"],
        evento_inicio=dados["evento_inicio"],
        evento_fim=dados["evento_fim"],
        areas_afetadas=dados["areas_afetadas"],
        o_que_fazer=dados["o_que_fazer"],
        **_campos_do_predio(dados),
    )
    _guardar_foto(comunicacao, dados.get("foto"))
    messages.success(request, "Comunicado revisado. Gere o card para atualizar a arte.")
    return redirect("comunicacao:detalhe", pk=comunicacao.pk)


@login_required
@require_POST
def gerar(request, pk):
    """Desenha e guarda o card do comunicado.

    Quem pode revisar é quem pode gerar: publicar o que foi escrito aos moradores
    pede a mesma responsabilidade de responder pelo condomínio. Uma falha de
    armazenamento vira aviso, e não um comunicado apontando para um card que não
    subiu.
    """
    comunicacao = _comunicacao_para_editar(request, pk)
    try:
        gerar_card(comunicacao, usuario=request.user)
    except (ErroDeStorage, ImproperlyConfigured):
        messages.error(
            request,
            "Não foi possível guardar o card agora. Tente novamente em instantes.",
        )
        return redirect("comunicacao:detalhe", pk=comunicacao.pk)

    messages.success(request, "Card gerado e pronto para compartilhar.")
    return redirect("comunicacao:detalhe", pk=comunicacao.pk)


@login_required
def arquivo(request, pk):
    """Entrega o card gerado a quem pode ver o comunicado.

    A autorização é a do próprio comunicado: quem não o acompanha não descobre
    que o card existe — a resposta é 404. O endereço é temporário, gerado na
    hora: nunca fica guardado nem circula.
    """
    comunicacao = _comunicacao_autorizada(request, pk)
    try:
        destino = acesso_temporario(comunicacao)
    except (ErroDeStorage, ImproperlyConfigured) as erro:
        raise Http404("O card deste comunicado não está disponível.") from erro
    return redirect(destino)


@login_required
def pdf(request, pk):
    """Entrega o PDF A4 do comunicado, para imprimir e afixar.

    Vale só para o modelo do prédio: o card simples não tem versão de imprimir.
    O desenho é o mesmo do PNG, no fundo creme. A autorização é a do próprio
    comunicado — quem não o acompanha recebe 404.
    """
    comunicacao = _comunicacao_autorizada(request, pk)
    if not comunicacao.e_do_predio:
        raise Http404("Este comunicado não tem versão para imprimir.")
    try:
        conteudo = desenhar_pdf(comunicacao)
    except (ErroDeStorage, ImproperlyConfigured) as erro:
        raise Http404("O PDF deste comunicado não está disponível.") from erro

    resposta = HttpResponse(conteudo, content_type="application/pdf")
    resposta["Content-Disposition"] = (
        f'inline; filename="comunicado-{comunicacao.pk}.pdf"'
    )
    return resposta


@login_required
def imagem(request, pk):
    """A imagem do comunicado, servida daqui mesmo.

    O botão de compartilhar precisa dos bytes no mesmo domínio: o endereço
    temporário do armazenamento vive em outro domínio, e o fetch do navegador
    pode recusá-lo. O desenho é o mesmo do card gerado. Só quando
    ``?registrar=1`` o compartilhamento entra no histórico do comunicado — um
    simples abrir a imagem não é um evento.
    """
    comunicacao = _comunicacao_autorizada(request, pk)
    try:
        conteudo = desenhar_png(comunicacao)
    except (ErroDeStorage, ImproperlyConfigured) as erro:
        raise Http404("A imagem deste comunicado não está disponível.") from erro

    if request.GET.get("registrar") == "1":
        services._registrar(
            comunicacao,
            request.user,
            TipoEventoComunicacao.COMPARTILHADA,
            f"Compartilhado por {_nome_de(request.user)}",
        )

    resposta = HttpResponse(conteudo, content_type="image/png")
    nome = slugify(comunicacao.titulo) or "comunicado"
    resposta["Content-Disposition"] = f'inline; filename="{nome}.png"'
    return resposta


@login_required
def previa(request):
    """Desenha, em miniatura, o comunicado que está na tela.

    A prévia é a imagem real — o mesmo A4 do arquivo final, com a logo do
    condomínio — e não um desenho à parte que poderia divergir do que sai. A tela
    pede este endereço a cada pausa da digitação. Nada é gravado: o comunicado
    existe só na memória, o tempo do desenho.
    """
    condominios = condominios_para_criar(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para escrever comunicado.")

    condominio = None
    condominio_id = request.GET.get("condominio")
    if condominio_id:
        condominio = condominios.filter(pk=condominio_id).first()
    if condominio is None:
        condominio = condominios.first()

    comunicacao = _comunicacao_da_previa(request.GET, condominio=condominio)
    try:
        conteudo = desenhar_png(comunicacao)
    except (ErroDeStorage, ImproperlyConfigured) as erro:
        raise Http404("A prévia não pôde ser desenhada.") from erro

    resposta = HttpResponse(conteudo, content_type="image/png")
    resposta["Cache-Control"] = "no-store"
    return resposta


def _comunicacao_da_previa(dados, *, condominio) -> Comunicacao:
    """Uma comunicação em memória — nunca salva — só para desenhar a miniatura.

    Os valores vêm do que está na tela; o que faltar cai no padrão do desenho,
    para a prévia nunca receber vazio.
    """
    itens: list[dict] = []
    for indice in range(1, MAXIMO_DE_ITENS_NA_LISTA + 1):
        texto = (dados.get(f"item_lista_{indice}_texto") or "").strip()
        if texto:
            itens.append(
                {
                    "icone": icone_do_catalogo(dados.get(f"item_lista_{indice}_icone")),
                    "texto": texto[:LIMITE_DO_ITEM_DA_LISTA],
                }
            )

    def valor(nome, padrao=""):
        return dados.get(nome) or padrao

    return Comunicacao(
        condominio=condominio,
        layout=valor("layout", LayoutComunicado.PREDIO),
        modelo=valor("modelo", ModeloComunicado.AVISO),
        orientacao=valor("orientacao", OrientacaoDoCard.VERTICAL),
        titulo=valor("titulo"),
        mensagem=valor("mensagem"),
        local=valor("local"),
        publico=valor("publico", PublicoComunicado.TODOS),
        publico_descricao=valor("publico_descricao"),
        icone_assunto=icone_do_catalogo(valor("icone_assunto")),
        selo=valor("selo"),
        tom_do_selo=valor("tom_do_selo", TomDoSelo.PADRAO),
        icone_mensagem=icone_do_catalogo(valor("icone_mensagem")),
        bloco_apoio=valor("bloco_apoio"),
        icone_apoio=icone_do_catalogo(valor("icone_apoio")),
        lista_titulo=valor("lista_titulo"),
        itens_lista=itens,
        nota=valor("nota"),
        fechamento=valor("fechamento"),
        estilo_fechamento=valor("estilo_fechamento", EstiloDeFechamento.PILULA),
    )


@login_required
@require_POST
def normalizar(request, pk):
    """Cria, em um toque, o comunicado que avisa que tudo voltou ao normal.

    Quando o comunicado nasceu de um modelo pronto e o modelo tem par, a volta
    ao normal já vem escrita — "Piscina liberada" em vez de um aviso genérico.
    Sem par, vale a normalização de sempre. Quem pode revisar é quem pode
    normalizar.
    """
    comunicacao = _comunicacao_para_editar(request, pk)
    novo = _normalizar_pelo_par(comunicacao, usuario=request.user) or avisar_normalizado(
        comunicacao, usuario=request.user
    )
    messages.success(
        request, "Comunicado de normalização criado. Revise o texto e gere o card."
    )
    return redirect("comunicacao:detalhe", pk=novo.pk)


def _normalizar_pelo_par(comunicacao, *, usuario):
    """A volta ao normal escrita pelo par do modelo pronto, quando ele existe.

    Devolve nada — e a normalização segue pelo caminho de sempre — quando não há
    modelo, quando o modelo não tem par, ou quando o par traz lacuna sem valor.
    """
    par = comunicacao.modelo_pronto.par if comunicacao.modelo_pronto_id else None
    if par is None:
        return None
    try:
        campos = prontos.preencher(par, {})
    except ValueError:
        return None
    return criar_comunicacao(
        condominio=comunicacao.condominio,
        criado_por=usuario,
        titulo=campos["titulo"],
        mensagem=campos["mensagem"],
        local=comunicacao.local,
        publico=comunicacao.publico,
        publico_descricao=comunicacao.publico_descricao,
        comunicado_anterior=comunicacao,
        **_campos_do_predio(campos),
    )


@login_required
@require_POST
def salvar_como_modelo(request, pk):
    """Guarda este comunicado como modelo pronto, para reaproveitar depois.

    O nome vem do formulário; sem ele, vale o título. Guardar de novo com o
    mesmo nome atualiza o texto em vez de criar um modelo repetido.
    """
    comunicacao = _comunicacao_para_editar(request, pk)
    nome = (request.POST.get("nome") or comunicacao.titulo).strip()[:120]
    modelo, _criado = ModeloDeComunicado.objects.update_or_create(
        condominio=comunicacao.condominio,
        nome=nome,
        defaults={
            "icone_assunto": comunicacao.icone_assunto,
            "titulo": comunicacao.titulo,
            "selo": comunicacao.selo,
            "tom_do_selo": comunicacao.tom_do_selo,
            "mensagem": comunicacao.mensagem,
            "bloco_apoio": comunicacao.bloco_apoio,
            "itens_lista": comunicacao.itens_lista,
            "nota": comunicacao.nota,
            "fechamento": comunicacao.fechamento,
            "lacunas": [],
        },
    )
    comunicacao.modelo_pronto = modelo
    comunicacao.save(update_fields=["modelo_pronto"])
    messages.success(request, "Comunicado guardado como modelo pronto.")
    return redirect("comunicacao:detalhe", pk=comunicacao.pk)


# -- Autorização ----------------------------------------------------------------
#
# Toda pergunta passa pelo domínio. Quem não enxerga o módulo não descobre que o
# comunicado existe: a resposta é 404. Quem enxerga mas não responde pelo
# condomínio é recusado com 403 — a existência já é legítima, a decisão não é.


def _condominios_para_ver(request):
    """Condomínios cujos comunicados esta pessoa acompanha, ou 404."""
    condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise Http404("Nenhum comunicado disponível para consulta.")
    return condominios


def _comunicacao_autorizada(request, pk):
    """Resolve o comunicado dentro dos condomínios que esta pessoa acompanha."""
    condominios = _condominios_para_ver(request)
    return get_object_or_404(
        Comunicacao.objects.select_related(
            "condominio",
            "criado_por",
            "origem_demanda",
            "origem_manutencao",
        ).filter(condominio__in=condominios),
        pk=pk,
    )


def _comunicacao_para_editar(request, pk):
    """Resolve o comunicado e exige, no backend, o direito de revisá-lo."""
    comunicacao = _comunicacao_autorizada(request, pk)
    if not pode_editar_comunicacao(request.user, comunicacao):
        raise PermissionDenied("Esta pessoa não responde por este condomínio.")
    return comunicacao


def _origem_do_pedido(request, condominios):
    """Resolve a origem pedida para o comunicado, ou nada.

    A origem é a demanda ou a manutenção que motivou o aviso — resolvida dentro
    dos condomínios em que esta pessoa pode escrever. Um identificador que não
    pertence a eles é recusado com 404: quem não pode comunicar naquele
    condomínio não descobre que o registro de origem existe.
    """
    # O pedido pode chegar já pedindo um aviso programado: é o que a manutenção
    # que gera parada oferece com um toque.
    quer_aviso = bool(request.GET.get("aviso") or request.POST.get("aviso"))

    demanda_id = request.GET.get("demanda") or request.POST.get("demanda")
    if demanda_id:
        demanda = get_object_or_404(
            Demanda.objects.filter(condominio__in=condominios), pk=demanda_id
        )
        return {
            "origem_tipo": OrigemComunicado.DEMANDA,
            "origem_demanda": demanda,
            "condominio": demanda.condominio,
            "rotulo": f"Demanda · {demanda.titulo}",
            "titulo_sugerido": demanda.titulo,
            "aviso": quer_aviso,
        }

    manutencao_id = request.GET.get("manutencao") or request.POST.get("manutencao")
    if manutencao_id:
        manutencao = get_object_or_404(
            Manutencao.objects.filter(condominio__in=condominios), pk=manutencao_id
        )
        return {
            "origem_tipo": OrigemComunicado.MANUTENCAO,
            "origem_manutencao": manutencao,
            "condominio": manutencao.condominio,
            "rotulo": f"Manutenção · {manutencao.titulo}",
            "titulo_sugerido": manutencao.titulo,
            "aviso": quer_aviso,
        }

    return None


# -- Telas ----------------------------------------------------------------------


def _render_listagem(request, condominios, *, status=200):
    """Monta a lista de comunicados com os filtros aplicados."""
    filtros = FiltroDeComunicacoesForm(request.GET or None, condominios=condominios)
    base = _comunicacoes_filtradas(condominios, filtros)
    chip_ativo = _chip_das_comunicacoes(request)
    pagina = paginar_do_pedido(_recorte_da_comunicacao(base, chip_ativo), request.GET)
    pode_criar_condominios = condominios_para_criar(request.user)

    contexto = {
        "comunicacoes": [
            {
                **_comunicacao_para_lista(item),
                "pode_editar": pode_editar_comunicacao(request.user, item),
            }
            for item in pagina
        ],
        "chips": _chips_das_comunicacoes(request, base, chip_ativo),
        "chip_ativo": chip_ativo,
        "pagina_comunicacoes": pagina,
        "filtros": filtros,
        "filtros_ativos": filtros_da_lista.tem_filtros(filtros),
        "total": pagina.paginator.count,
        "pode_criar": pode_criar_condominios.exists(),
        "mostrar_condominio": condominios.count() > 1,
    }
    return render(request, "pages/comunicacao/listagem.html", contexto, status=status)


def _render_formulario(
    request,
    *,
    condominios,
    origem=None,
    formulario=None,
    status=200,
    sem_impacto=False,
    pronto=None,
):
    """Monta a tela de escrita de um comunicado, com a prévia do card.

    ``pronto`` é o modelo que a pessoa escolheu: quando ele vem, a tela abre só
    com as lacunas dele à frente e o texto já escrito esperando atrás.
    """
    if formulario is None:
        formulario = ComunicacaoForm(
            condominios=condominios,
            condominio=origem["condominio"] if origem else None,
            initial=_iniciais_da_origem(origem),
        )

    modelo_sugerido = None
    if pronto is None and origem is not None:
        modelo_sugerido = prontos.sugerir_para_origem(origem.get("condominio"), origem)

    contexto = {
        "formulario": formulario,
        "origem": origem,
        "previa": _previa_do_formulario(formulario),
        "previa_url": reverse("comunicacao:previa"),
        "sem_impacto": sem_impacto,
        "catalogo_icones": _catalogo_para_tela(),
        "sugestoes_de_aviso": _sugestoes_de_aviso(),
        "precisa_normalizar": _origem_precisa_normalizar(origem),
        "prontos": ModeloDeComunicado.objects.filter(
            condominio__in=condominios, ativo=True
        ),
        "pronto": pronto,
        "pronto_sugerido": modelo_sugerido,
    }
    return render(request, "pages/comunicacao/novo.html", contexto, status=status)


def _origem_precisa_normalizar(origem) -> bool:
    """Diz se a origem que motivou este comunicado ainda pede a volta ao normal.

    Quando a demanda ou a manutenção já tem um comunicado em aberto e nada foi
    dito de volta, a tela lembra de avisar que tudo voltou ao funcionamento.
    """
    if not origem:
        return False
    referencia = origem.get("origem_manutencao") or origem.get("origem_demanda")
    return precisa_avisar_normalizacao(referencia) if referencia is not None else False


def _catalogo_para_tela() -> list[dict]:
    """O catálogo de ícones em ordem alfabética, para a grade da tela."""
    return [
        {"nome": nome, "glifo": glifo} for nome, glifo in sorted(CATALOGO_ICONES.items())
    ]


def _render_detalhe(request, comunicacao, *, formulario=None, status=200):
    """Monta a tela do comunicado com o que esta pessoa pode fazer com ele."""
    pode_editar = pode_editar_comunicacao(request.user, comunicacao)
    # A repetição do mesmo aviso: só interessa num rascunho, antes de publicar.
    parecidos = (
        comunicados_parecidos(comunicacao, condominio=comunicacao.condominio)
        if comunicacao.status == StatusComunicacao.RASCUNHO
        else []
    )
    contexto = {
        "comunicacao": comunicacao,
        "previa": _previa_da_comunicacao(comunicacao),
        "compartilhar": _compartilhamento(comunicacao),
        "historico": _historico_para_tela(comunicacao),
        "pode_editar": pode_editar,
        "pode_normalizar": pode_editar
        and comunicacao.tom_do_selo != TomDoSelo.RESOLVIDO,
        "parecidos": parecidos,
        "catalogo_icones": _catalogo_para_tela(),
        "sugestoes_de_aviso": _sugestoes_de_aviso(),
        "formulario": formulario
        or ComunicacaoForm(
            condominio=comunicacao.condominio,
            instancia=comunicacao,
            initial=_iniciais_da_comunicacao(comunicacao),
        ),
    }
    return render(request, "pages/comunicacao/detalhe.html", contexto, status=status)


# -- Dados para a tela ----------------------------------------------------------


def _iniciais_da_origem(origem) -> dict:
    """O que a tela já deve trazer quando o comunicado parte de uma origem."""
    if not origem:
        return {}
    if origem.get("aviso"):
        return _iniciais_do_aviso(origem)
    iniciais = {"titulo": origem.get("titulo_sugerido", "")}
    # A data do comunicado vem da previsão da origem, quando ela existe.
    data = data_da_origem(origem)
    if data is not None:
        iniciais["periodo"] = data
    return iniciais


def _iniciais_do_aviso(origem) -> dict:
    """O aviso programado já preenchido a partir de quem o motivou.

    O tipo sai do que a origem descreve, a data da previsão dela e o local do
    lugar apontado. Tudo é ponto de partida — quem escreve confirma ou troca.
    Vale tanto para a manutenção quanto para a demanda que gera parada.
    """
    iniciais = {"modelo": ModeloComunicado.AVISO_PROGRAMADO, "titulo": ""}
    referencia = origem.get("origem_manutencao") or origem.get("origem_demanda")
    if referencia is None:
        return iniciais

    local = getattr(referencia, "local", None)
    nome_local = getattr(local, "nome", "") if local is not None else ""
    equipamento = getattr(referencia, "equipamento", None)
    pistas = " ".join(
        filter(
            None,
            [
                getattr(referencia, "titulo", ""),
                getattr(referencia, "descricao", ""),
                getattr(equipamento, "nome", "") if equipamento is not None else "",
                nome_local,
            ],
        )
    )
    tipo = tipo_do_aviso_pela_descricao(pistas)

    iniciais.update(
        {
            "tipo_do_aviso": tipo,
            "local": nome_local,
            "areas_afetadas": nome_local,
            "o_que_fazer": SUGESTOES_DE_AVISO.get(tipo, ""),
        }
    )

    data_prevista = getattr(referencia, "data_prevista", None)
    if data_prevista is not None:
        iniciais["evento_inicio"] = timezone.make_aware(
            datetime.combine(data_prevista, time(8, 0))
        )
    return iniciais


def _iniciais_da_comunicacao(comunicacao) -> dict:
    """O que a tela de revisão já deve trazer quando é aberta."""
    itens = list(comunicacao.itens_lista or [])
    iniciais = {
        "condominio": comunicacao.condominio_id,
        "modelo": comunicacao.modelo,
        "orientacao": comunicacao.orientacao,
        "titulo": comunicacao.titulo,
        "mensagem": comunicacao.mensagem,
        "local": comunicacao.local,
        "periodo": comunicacao.periodo,
        "publico": comunicacao.publico,
        "publico_descricao": comunicacao.publico_descricao,
        "tipo_do_aviso": comunicacao.tipo_do_aviso,
        "evento_inicio": comunicacao.evento_inicio,
        "evento_fim": comunicacao.evento_fim,
        "areas_afetadas": comunicacao.areas_afetadas,
        "o_que_fazer": comunicacao.o_que_fazer,
        "layout": comunicacao.layout,
        "icone_assunto": comunicacao.icone_assunto,
        "selo": comunicacao.selo,
        "tom_do_selo": comunicacao.tom_do_selo,
        "icone_mensagem": comunicacao.icone_mensagem,
        "bloco_apoio": comunicacao.bloco_apoio,
        "icone_apoio": comunicacao.icone_apoio,
        "lista_titulo": comunicacao.lista_titulo,
        "nota": comunicacao.nota,
        "fechamento": comunicacao.fechamento,
        "estilo_fechamento": comunicacao.estilo_fechamento,
        "valido_ate": comunicacao.valido_ate,
    }
    # Os três pares da lista: o que existe preenche, o que não existe fica vazio.
    for indice in range(3):
        item = itens[indice] if indice < len(itens) else {}
        iniciais[f"item_lista_{indice + 1}_icone"] = item.get("icone", "")
        iniciais[f"item_lista_{indice + 1}_texto"] = item.get("texto", "")
    return iniciais


def _previa_do_formulario(formulario) -> dict:
    """A prévia do card a partir do que está na tela, gerada ou não o arquivo.

    Lê o que o formulário mostra hoje — inclusive o valor que a pessoa enviou —,
    para que a arte na tela acompanhe o texto antes de o card existir. A mesma
    paleta do PNG alimenta esta prévia, para que o que se vê antes de gerar seja
    o que sai depois.
    """
    modelo = formulario["modelo"].value() or ModeloComunicado.AVISO
    condominio = formulario.condominio_efetivo
    previa = {
        "cores": cartao.cores_do_modelo(modelo, condominio=condominio),
        "condominio": getattr(condominio, "nome", "") or "",
        "titulo": formulario["titulo"].value() or "Título do comunicado",
        "mensagem": formulario["mensagem"].value() or "",
        "local": formulario["local"].value() or "",
        "periodo": formulario["periodo"].value() or "",
        "modelo": ModeloComunicado(modelo).label,
        "orientacao": formulario["orientacao"].value() or "",
        "aviso_programado": modelo == ModeloComunicado.AVISO_PROGRAMADO,
        "periodo_do_evento": formulario["evento_inicio"].value() or "",
        "areas_afetadas": formulario["areas_afetadas"].value() or "",
        "o_que_fazer": formulario["o_que_fazer"].value() or "",
    }
    previa.update(
        _previa_do_predio(
            lambda nome: formulario[nome].value(), condominio=condominio
        )
    )
    return previa


def _previa_da_comunicacao(comunicacao) -> dict:
    """A prévia do card de um comunicado já escrito."""
    previa = {
        "cores": cartao.cores_do_modelo(
            comunicacao.modelo, condominio=comunicacao.condominio
        ),
        "condominio": comunicacao.condominio.nome,
        "titulo": comunicacao.titulo,
        "mensagem": comunicacao.mensagem,
        "local": comunicacao.local,
        "periodo": comunicacao.periodo_por_extenso,
        "modelo": comunicacao.get_modelo_display(),
        "orientacao": comunicacao.orientacao,
        "aviso_programado": comunicacao.e_aviso_programado,
        "periodo_do_evento": comunicacao.periodo_do_evento,
        "areas_afetadas": comunicacao.areas_afetadas,
        "o_que_fazer": comunicacao.o_que_fazer,
    }
    previa.update(
        _previa_do_predio(
            lambda nome: getattr(comunicacao, nome, ""),
            condominio=comunicacao.condominio,
            itens=comunicacao.itens_da_lista_para_tela,
        )
    )
    return previa


def _previa_do_predio(valor, *, condominio, itens=None) -> dict:
    """Os campos do modelo do prédio prontos para a prévia na tela.

    ``valor`` é o leitor de um campo pelo nome — funciona tanto para o
    formulário quanto para um comunicado já salvo. O glifo já vem resolvido: a
    prévia nunca depende de o navegador ter a fonte de ícones.
    """
    lista: list[dict] = []
    if itens is not None:
        lista = [
            {"glifo": item.get("glifo") or glifo_do_icone(item.get("icone")), "texto": item["texto"]}
            for item in itens
        ]
    else:
        for indice in range(1, 4):
            texto = (valor(f"item_lista_{indice}_texto") or "").strip()
            if texto:
                lista.append(
                    {
                        "glifo": glifo_do_icone(valor(f"item_lista_{indice}_icone")),
                        "texto": texto,
                    }
                )
    return {
        "do_predio": (valor("layout") or LayoutComunicado.PREDIO)
        == LayoutComunicado.PREDIO,
        "nome_condominio": getattr(condominio, "nome", "") or "",
        "glifo_assunto": glifo_do_icone(valor("icone_assunto")),
        "selo": valor("selo") or "",
        "tom_do_selo": valor("tom_do_selo") or TomDoSelo.PADRAO,
        "glifo_mensagem": glifo_do_icone(valor("icone_mensagem")),
        "bloco_apoio": valor("bloco_apoio") or "",
        "glifo_apoio": glifo_do_icone(valor("icone_apoio")),
        "lista_titulo": valor("lista_titulo") or "",
        "itens": itens,
        "nota": valor("nota") or "",
        "fechamento": valor("fechamento") or "",
        "estilo_fechamento": valor("estilo_fechamento")
        or EstiloDeFechamento.PILULA,
        "valido_ate": valor("valido_ate") or "",
    }


def _comunicacao_para_lista(comunicacao) -> dict:
    """O que a linha da lista precisa mostrar, já resolvido."""
    return {
        "id": comunicacao.pk,
        "titulo": comunicacao.titulo,
        "modelo": comunicacao.get_modelo_display(),
        "publico": comunicacao.publico_para_exibir,
        "local": comunicacao.local,
        "periodo": comunicacao.periodo_por_extenso,
        "origem": comunicacao.descricao_da_origem,
        "status": comunicacao.get_status_display(),
        "status_tom": TOM_POR_STATUS.get(comunicacao.status, "secondary"),
        "pronta": comunicacao.esta_pronta,
        "aviso_programado": comunicacao.e_aviso_programado,
        "periodo_do_evento": comunicacao.periodo_do_evento,
        "selo": comunicacao.selo_do_periodo,
        "icone": comunicacao.icone_do_aviso,
    }


def _sugestoes_de_aviso() -> list[str]:
    """As sugestões prontas do "o que fazer", sem repetição e sem vazias."""
    vistas: list[str] = []
    for sugestao in SUGESTOES_DE_AVISO.values():
        if sugestao and sugestao not in vistas:
            vistas.append(sugestao)
    return vistas


def _compartilhamento(comunicacao) -> dict:
    """O texto e o endereço para levar o comunicado ao grupo de moradores.

    O ``wa.me`` vai sem número de propósito: quem escolhe o grupo é a síndica.
    A imagem é compartilhada pelo próprio aparelho, e o botão só aparece quando
    o card já existe.
    """
    texto = comunicacao.titulo
    if comunicacao.mensagem:
        texto = f"{texto}\n\n{comunicacao.mensagem}"
    return {
        "texto": texto,
        "whatsapp": f"https://wa.me/?text={quote(texto)}",
    }


def _historico_para_tela(comunicacao) -> list[dict]:
    """O histórico do comunicado, do mais recente para o mais antigo."""
    return [
        {
            "tipo": evento.get_tipo_evento_display(),
            "descricao": evento.descricao,
            "quem": _nome_de(evento.usuario),
            "momento": evento.data_hora.strftime("%d/%m/%Y %H:%M"),
        }
        for evento in comunicacao.historico.select_related("usuario")
    ]


# -- Filtros rápidos da lista de comunicados ------------------------------------
COMUNICACOES_NA_TELA = (
    ("rascunhos", {"titulo": "Rascunhos", "icone": "bx-edit", "tom": "warning"}),
    ("prontos", {"titulo": "Prontos", "icone": "bx-check-circle", "tom": "success"}),
    (
        "avisos_ativos",
        {"titulo": "Avisos ativos", "icone": "bx-calendar-check", "tom": "primary"},
    ),
)


def _chip_das_comunicacoes(request) -> str:
    chip = (request.GET.get("chip") or "").strip().lower()
    return chip if chip in dict(COMUNICACOES_NA_TELA) else ""


def _url_com(request, **trocas) -> str:
    parametros = request.GET.copy()
    for chave, valor in trocas.items():
        if valor is None:
            parametros.pop(chave, None)
        else:
            parametros[chave] = valor
    consulta = parametros.urlencode()
    return f"{request.path}?{consulta}" if consulta else request.path


def _recorte_da_comunicacao(queryset, chip):
    if chip == "rascunhos":
        return queryset.filter(status=StatusComunicacao.RASCUNHO)
    if chip == "prontos":
        return queryset.filter(status=StatusComunicacao.PRONTA)
    if chip == "avisos_ativos":
        return queryset.filter(
            Q(valido_ate__gte=timezone.localdate()) | Q(evento_fim__gte=timezone.now())
        )
    return queryset


def _chips_das_comunicacoes(request, base, chip_ativo) -> list[dict]:
    chips = []
    for chave, tela in COMUNICACOES_NA_TELA:
        ativo = chave == chip_ativo
        chips.append(
            {
                "chave": chave,
                "titulo": tela["titulo"],
                "icone": tela["icone"],
                "tom": tela["tom"],
                "total": _recorte_da_comunicacao(base, chave).count(),
                "ativo": ativo,
                "url": _url_com(request, chip=None if ativo else chave, page=None),
            }
        )
    return chips


def _comunicacoes_filtradas(condominios, filtros):
    """Aplica os filtros essenciais e devolve a lista mais recente primeiro."""
    # Um aviso programado que já terminou sai sozinho da lista de ativos: a
    # lista calcula pela data, sem tarefa agendada.
    queryset = (
        Comunicacao.objects.filter(condominio__in=condominios, ativo=True)
        .vigentes()
        .select_related("condominio", "criado_por", "origem_demanda", "origem_manutencao")
    )

    if not filtros.is_valid():
        return queryset.order_by("-criado_em")

    dados = filtros.cleaned_data
    if dados.get("condominio"):
        queryset = queryset.filter(condominio=dados["condominio"])
    if dados.get("status"):
        queryset = queryset.filter(status=dados["status"])
    if dados.get("modelo"):
        queryset = queryset.filter(modelo=dados["modelo"])
    if dados.get("publico"):
        queryset = queryset.filter(publico=dados["publico"])
    if dados.get("busca"):
        termo = dados["busca"]
        queryset = queryset.filter(
            Q(titulo__icontains=termo)
            | Q(mensagem__icontains=termo)
            | Q(local__icontains=termo)
        )
    return queryset.order_by("-criado_em")


def _nome_de(usuario) -> str:
    """O nome pelo qual a pessoa é reconhecida no histórico."""
    if usuario is None:
        return "Sem responsável"
    return (
        getattr(usuario, "full_name", "")
        or getattr(usuario, "short_name", "")
        or getattr(usuario, "email", "")
        or "Sem responsável"
    )
