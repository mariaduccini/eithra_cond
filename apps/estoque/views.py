from decimal import Decimal, InvalidOperation
"""Telas de estoque e compras operacionais.

O estoque existe para responder a duas perguntas: quanto hÃ¡ de cada item e para
onde foi o que saiu. Por isso a lista mostra o saldo ao lado do que se espera
ter, e a pÃ¡gina do item mostra os movimentos que produziram esse saldo â€” o nÃºmero
na tela sempre tem explicaÃ§Ã£o.

As compras existem para repor o material: nascem como rascunho, ganham linhas com
destino, e sÃ³ ao serem confirmadas movimentam o estoque. Confirmar Ã© o momento em
que a compra passa a valer; cancelar sÃ³ vale enquanto ela nÃ£o valeu.

A autorizaÃ§Ã£o Ã© decidida no backend, sempre a partir do vÃ­nculo ativo da pessoa
com o condomÃ­nio. Quem nÃ£o enxerga um mÃ³dulo nÃ£o Ã© avisado de que ele existe: a
resposta Ã© 404. Quem enxerga e nÃ£o pode decidir Ã© recusado com 403.
"""
import uuid
from datetime import date, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Prefetch
from django.db.models.functions import Lower
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.views.decorators.http import require_POST

from apps.cadastros.constants import TipoPessoa
from apps.cadastros.models import Fornecedor, LocalOperacional
from apps.cadastros.services import ErroDeCadastro, criar_fornecedor
from apps.condominios.models import Condominio
from apps.core import audio
from apps.core.filtros import tem_filtros
from apps.core.paginacao import paginar_do_pedido
from apps.core.storage import ErroDeStorage, obter_provider
from apps.demandas.models import Demanda
from apps.manutencoes.models import Manutencao

from .constants import (
    DestinoDoItem,
    OrigemCompra,
    SituacaoDoSaldo,
    StatusLeituraDocumentoCompra,
    StatusCompra,
    StatusReembolso,
    TipoDocumentoCompra,
    TipoMovimentacaoEstoque,
)
from .forms import (
    CadastrarItemExtraidoForm,
    CompraForm,
    FiltroDeComprasForm,
    FiltroDeItensForm,
    ImportarCompraForm,
    ItemCompraForm,
    ItemEstoqueForm,
    MarcarReembolsoCompraForm,
    MovimentacaoEstoqueForm,
    ReembolsoCompraForm,
    SaidaParaManutencaoForm,
)
from .models import Compra, DocumentoCompra, ItemCompra, ItemEstoque, MovimentacaoEstoque
from .permissoes import (
    condominios_para_criar_compras,
    condominios_para_operar_estoque,
    condominios_para_ver_compras,
    condominios_para_ver_estoque,
    manutencoes_para_retirada,
    pode_cancelar_compra,
    pode_confirmar_compra,
    pode_editar_compra,
    pode_excluir_compra,
    pode_gerenciar_estoque_em_algum,
    pode_gerenciar_itens,
    pode_marcar_reembolso,
    pode_registrar_movimento,
    pode_registrar_reembolso,
    pode_registrar_saida_para_manutencao,
    pode_ver_estoque,
    tipos_de_movimento_permitidos,
)
from .services import (
    ErroDeEstoque,
    MOTIVO_DA_RETIRADA_RAPIDA,
    abertos_do_local,
    adicionar_item_compra,
    adicionar_documento_compra,
    cancelar_compra,
    cadastrar_item_extraido,
    chips_de_material,
    confirmar_compra,
    configurar_reembolso_compra,
    contar_estoque,
    criar_compra,
    criar_compra_com_documento,
    criar_item,
    definir_item_ativo,
    editar_compra,
    editar_item,
    editar_item_compra,
    equipe_do_condominio,
    historico_de_reposicao,
    incluir_item_extraido,
    local_no_texto,
    locais_mais_usados,
    marcar_item_como_despesa,
    marcar_reembolso_compra,
    marcar_reembolso_realizado,
    pessoa_no_texto,
    registrar_material_do_trabalho,
    registrar_movimentacao,
    registrar_saida_do_trabalho,
    registrar_saida_para_manutencao,
    remover_item_compra,
    reprocessar_documento_compra,
    saidas_do_item,
    selecionar_item_extraido,
    trazer_itens_identificados,
    ultimo_local_do_usuario,
)

# Quantos movimentos a pÃ¡gina do item mostra. A pÃ¡gina do item Ã© um resumo do
# saldo, nÃ£o o arquivo: o histÃ³rico inteiro fica onde sempre ficou.
LIMITE_DE_MOVIMENTOS_NA_FICHA = 50

# Tom de cada leitura do saldo e de cada situaÃ§Ã£o de compra no badge. Discreto:
# a lista inteira nÃ£o pode gritar.
TOM_POR_SALDO = {
    SituacaoDoSaldo.NORMAL: "success",
    SituacaoDoSaldo.ABAIXO_DO_MINIMO: "warning",
    SituacaoDoSaldo.ZERADO: "danger",
}
TOM_POR_STATUS_COMPRA = {
    StatusCompra.RASCUNHO: "secondary",
    StatusCompra.CONFIRMADA: "success",
    StatusCompra.CANCELADA: "secondary",
}
TOM_POR_DESTINO = {
    DestinoDoItem.USO_IMEDIATO: "info",
    DestinoDoItem.ESTOQUE: "primary",
    DestinoDoItem.MISTO: "warning",
}


# -- Estoque: itens -------------------------------------------------------------


@login_required
def itens(request):
    """Os itens com o saldo de agora, nos condomÃ­nios que esta pessoa acompanha."""
    condominios = _condominios_para_ver_estoque(request)
    return _render_itens(request, condominios)


@login_required
def criar_item_view(request):
    """Cadastra um item novo. O serviÃ§o sÃ³ nasce do que a gestÃ£o decidiu."""
    if request.method != "POST":
        return redirect("estoque:itens")

    condominios = condominios_para_operar_estoque(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomÃ­nio disponÃ­vel para cadastrar item.")

    formulario = ItemEstoqueForm(request.POST, condominios=condominios)
    if not formulario.is_valid():
        return _render_itens(
            request,
            _condominios_para_ver_estoque(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        item = criar_item(
            condominio=dados["condominio"],
            criado_por=request.user,
            nome=dados["nome"],
            descricao=dados["descricao"],
            categoria_texto=dados["categoria_texto"],
            unidade=dados["unidade"],
            local_armazenamento=dados["local_armazenamento"],
            estoque_minimo=dados["estoque_minimo"],
            item_critico=dados["item_critico"],
            controla_validade=dados["controla_validade"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return _render_itens(
            request,
            _condominios_para_ver_estoque(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    messages.success(request, "Item cadastrado.")
    return redirect("estoque:item_detalhe", pk=item.pk)


@login_required
def item_detalhe(request, pk):
    """O item, quanto hÃ¡ dele agora e o que produziu esse saldo."""
    item = _item_autorizado(request, pk)
    return _render_item_detalhe(request, item, modal=request.GET.get("abrir"))


@login_required
@require_POST
def editar_item_view(request, pk):
    """Atualiza o cadastro do item. SÃ³ quem responde pelo condomÃ­nio edita."""
    item = _item_para_gerenciar(request, pk)
    formulario = ItemEstoqueForm(
        request.POST, condominio=item.condominio, item=item
    )
    if not formulario.is_valid():
        return _render_item_detalhe(
            request, item, formulario_item=formulario, modal="editar", status=400
        )

    dados = formulario.cleaned_data
    try:
        editar_item(
            item=item,
            nome=dados["nome"],
            descricao=dados["descricao"],
            categoria_texto=dados["categoria_texto"],
            unidade=dados["unidade"],
            local_armazenamento=dados["local_armazenamento"],
            estoque_minimo=dados["estoque_minimo"],
            item_critico=dados["item_critico"],
            controla_validade=dados["controla_validade"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return redirect("estoque:item_detalhe", pk=item.pk)

    messages.success(request, "Item atualizado.")
    return redirect("estoque:item_detalhe", pk=item.pk)


@login_required
@require_POST
def movimentar_item(request, pk):
    """Registra um movimento feito Ã  mÃ£o: uso, perda, vencimento ou ajuste."""
    item = _item_para_movimentar(request, pk)
    permitidos = tipos_de_movimento_permitidos(request.user, item)
    formulario = MovimentacaoEstoqueForm(request.POST, permitidos=permitidos)
    if not formulario.is_valid():
        return _render_item_detalhe(
            request, item, formulario_movimento=formulario, modal="movimentar", status=400
        )

    try:
        registrar_movimentacao(
            condominio=item.condominio,
            item=item,
            usuario=request.user,
            tipo=formulario.cleaned_data["tipo"],
            quantidade=formulario.cleaned_data["quantidade"],
            motivo=formulario.cleaned_data["motivo"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return redirect("estoque:item_detalhe", pk=item.pk)

    messages.success(request, "Movimento registrado.")
    return redirect("estoque:item_detalhe", pk=item.pk)


@login_required
@require_POST
def retirar_para_manutencao(request, pk):
    """Retira material deste item para uma manutenÃ§Ã£o que o consumiu.

    Quem responde pelo condomÃ­nio ou supervisiona retira para qualquer
    manutenÃ§Ã£o em uso; a operaÃ§Ã£o retira apenas para as suas. Ter saldo Ã©
    conferido pelo serviÃ§o, no momento da retirada.
    """
    item = _item_autorizado(request, pk)
    formulario = SaidaParaManutencaoForm(
        request.POST,
        manutencoes=manutencoes_para_retirada(request.user).filter(
            condominio=item.condominio
        ),
        itens=ItemEstoque.objects.filter(pk=item.pk),
    )
    if not formulario.is_valid():
        return _render_item_detalhe(
            request, item, formulario_retirada=formulario, modal="retirar", status=400
        )

    manutencao = formulario.cleaned_data["manutencao"]
    if not pode_registrar_saida_para_manutencao(request.user, manutencao, item):
        raise PermissionDenied("Esta pessoa nÃ£o retira material para esta manutenÃ§Ã£o.")

    try:
        registrar_saida_para_manutencao(
            manutencao=manutencao,
            item=item,
            usuario=request.user,
            quantidade=formulario.cleaned_data["quantidade"],
            motivo=formulario.cleaned_data["motivo"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return redirect("estoque:item_detalhe", pk=item.pk)

    messages.success(request, "Retirada registrada.")
    return redirect("estoque:item_detalhe", pk=item.pk)


# -- Material junto do trabalho ------------------------------------------------


def _condominio_pedido(request):
    """O condomínio pedido pela tela, resolvido no backend. Sem certeza, nada.

    Nada aqui confia no identificador que vem do navegador: ele só é aceito se o
    condomínio existir e a pessoa puder consultar o estoque dele.
    """
    chave = request.GET.get("condominio") or request.POST.get("condominio")
    if not chave:
        return None
    try:
        return Condominio.objects.filter(pk=chave).first()
    except (ValidationError, ValueError, TypeError):
        return None


@login_required
def material_do_trabalho(request):
    """Os chips de material do trabalho, para o modal de conclusão.

    A tela manda o condomínio do registro (que vem do próprio registro, nunca
    digitado) e, quando há, o texto do que foi feito — dele sai a sugestão de
    quantidade. Sem acesso ao estoque naquele condomínio, a resposta é vazia: o
    modal simplesmente não oferece material.
    """
    condominio = _condominio_pedido(request)
    if condominio is None or not pode_ver_estoque(request.user, condominio):
        return JsonResponse({"chips": [], "itens": []})

    texto = request.GET.get("texto", "")
    itens = (
        ItemEstoque.objects.do_condominio(condominio)
        .ativos()
        .order_by(Lower("nome"))
        .values_list("id", "nome")
    )
    ultimo = ultimo_local_do_usuario(request.user, condominio)
    todos_os_locais = list(
        LocalOperacional.objects.filter(condominio=condominio, ativo=True).order_by(
            Lower("nome")
        )
    )
    equipe = equipe_do_condominio(condominio)
    local_sugerido = local_no_texto(texto, todos_os_locais)
    pessoa_sugerida = pessoa_no_texto(texto, equipe)
    return JsonResponse(
        {
            "chips": chips_de_material(condominio, texto=texto),
            "itens": [{"pk": str(pk), "nome": nome} for pk, nome in itens],
            "locais": [{"pk": str(local.pk), "nome": local.nome} for local in todos_os_locais],
            "locais_chips": [
                {"pk": str(local.pk), "nome": local.nome}
                for local in locais_mais_usados(condominio)
            ],
            "equipe": [
                {"pk": usuario.pk, "nome": usuario.full_name or usuario.email}
                for usuario in equipe
            ],
            "eu": request.user.pk,
            "ultimo_local": str(ultimo.pk) if ultimo else "",
            "local_sugerido": str(local_sugerido.pk) if local_sugerido else "",
            "pessoa_sugerida": str(pessoa_sugerida.pk) if pessoa_sugerida else "",
        }
    )


@login_required
def abertos_do_local_view(request):
    """O que está aberto naquele local, para ligar a retirada a um serviço.

    A tela pergunta depois de escolher o destino. A resposta só olha o
    condomínio que a pessoa alcança e o local do mesmo condomínio: nada aqui
    confia no identificador trazido pelo navegador.
    """
    condominio = _condominio_pedido(request)
    if condominio is None or not pode_ver_estoque(request.user, condominio):
        raise PermissionDenied("Esta pessoa não consulta o estoque deste condomínio.")

    chave = request.GET.get("local", "")
    local = (
        LocalOperacional.objects.filter(
            pk=chave, condominio=condominio, ativo=True
        ).first()
        if chave
        else None
    )
    if local is None:
        return JsonResponse({"abertos": []})
    return JsonResponse({"abertos": abertos_do_local(condominio, local)})


@login_required
def historico_do_item(request):
    """O que já aconteceu com um item, em números, para orientar a reposição."""
    condominio = _condominio_pedido(request)
    chave = request.GET.get("item", "")
    if condominio is None or not pode_ver_estoque(request.user, condominio):
        return JsonResponse({"historico": None})

    item = (
        ItemEstoque.objects.filter(pk=chave, condominio=condominio).first()
        if chave
        else None
    )
    if item is None:
        return JsonResponse({"historico": None})

    dados = historico_de_reposicao(item)
    return JsonResponse(
        {
            "historico": {
                "quantidade": dados.get("quantidade", ""),
                "data": dados["data"].strftime("%d/%m/%Y") if dados.get("data") else "",
                "saidas": dados.get("saidas", ""),
                "sem_destino": dados.get("sem_destino", ""),
                "saidas_url": reverse("estoque:saidas_do_item", args=[item.pk]),
            }
        }
    )


@login_required
def saidas_do_item_view(request, pk):
    """A lista curta das saídas de um item: para onde foi e quem levou."""
    item = _item_autorizado(request, pk)
    return render(
        request,
        "pages/estoque/_saidas_do_item.html",
        {"item": item, "saidas": saidas_do_item(item)[:LIMITE_DE_MOVIMENTOS_NA_FICHA]},
    )


@login_required
@require_POST
def retirar_rapido(request):
    """Registra que alguém pegou material do estoque, num passo só.

    É a retirada sem trabalho atrelado: sabe-se de onde saiu e quem levou, não
    para qual serviço. Diferente da retirada de gestão, aqui a saída **não**
    exige saldo — o material já saiu, e negá-lo apagaria o fato. Se o saldo
    ficar negativo, a contagem corrige depois.

    Quem registra e quem pegou podem ser pessoas diferentes: na portaria, quem
    anota é o porteiro, mas quem levou foi outra pessoa — por isso o recado de
    quem pegou é obrigatório lá. Fora dela, o padrão é a própria pessoa.
    """
    condominio = _condominio_pedido(request)
    if condominio is None or not pode_ver_estoque(request.user, condominio):
        raise PermissionDenied("Esta pessoa não retira material deste condomínio.")

    local = None
    chave_local = request.POST.get("local", "")
    if chave_local:
        local = LocalOperacional.objects.filter(
            pk=chave_local, condominio=condominio, ativo=True
        ).first()

    retirado_por, retirado_por_texto = _quem_pegou(request, condominio)
    if _e_porteiro(request.user, condominio) and not retirado_por and not retirado_por_texto:
        messages.error(request, "Diga quem pegou o material.")
        return redirect(_volta_da_retirada(request))
    if not retirado_por and not retirado_por_texto:
        retirado_por = request.user

    demanda, manutencao = _vinculo_da_retirada(request, condominio)

    movimentos, negativo = registrar_material_do_trabalho(
        condominio=condominio,
        usuario=request.user,
        material=request.POST.get("material", ""),
        tipo=TipoMovimentacaoEstoque.SAIDA_USO,
        motivo=MOTIVO_DA_RETIRADA_RAPIDA,
        local=local,
        demanda=demanda,
        manutencao=manutencao,
        retirado_por=retirado_por,
        retirado_por_texto=retirado_por_texto,
    )

    if not movimentos:
        messages.error(request, "Marque ao menos um item para registrar a retirada.")
    elif negativo:
        messages.warning(
            request, "Retirada registrada. Estoque ficou negativo, confira na contagem."
        )
    else:
        messages.success(
            request,
            _recado_da_retirada(
                movimentos, local, retirado_por, retirado_por_texto, demanda, manutencao
            ),
        )

    return redirect(_volta_da_retirada(request))


def _e_porteiro(usuario, condominio) -> bool:
    """Diz se a pessoa é da portaria neste condomínio agora."""
    from apps.condominios.constants import Papel
    from apps.condominios.models import AcessoUsuarioCondominio

    return AcessoUsuarioCondominio.objects.filter(
        usuario=usuario, condominio=condominio, ativo=True, papel=Papel.PORTEIRO
    ).exists()


def _quem_pegou(request, condominio):
    """(usuário, texto) de quem pegou o material, validados contra a equipe.

    O identificador vem do navegador: só é aceito se for o próprio pedinte ou
    alguém da equipe do condomínio. O resto é ignorado — vale o que o backend
    sustenta, nunca o que a tela mandou.
    """
    chave = (request.POST.get("retirado_por") or "").strip()
    retirado_por = None
    if chave.isdigit():
        if int(chave) == request.user.pk:
            retirado_por = request.user
        else:
            retirado_por = next(
                (u for u in equipe_do_condominio(condominio) if u.pk == int(chave)), None
            )
    texto = " ".join((request.POST.get("retirado_por_texto") or "").split())[:80]
    return retirado_por, texto


def _vinculo_da_retirada(request, condominio):
    """(demanda, manutenção) a que a retirada se liga, quando a tela mandou.

    O vínculo chega como "demanda:<pk>" ou "manutencao:<pk>". Só vale se for do
    mesmo condomínio e ainda estiver aberto; qualquer outra coisa é ignorada.
    """
    vinculo = (request.POST.get("vinculo") or "").strip()
    tipo, _, chave = vinculo.partition(":")
    if not chave:
        return None, None
    try:
        if tipo == "demanda":
            return (
                Demanda.objects.filter(pk=chave, condominio=condominio)
                .abertas()
                .first(),
                None,
            )
        if tipo == "manutencao":
            manutencao = (
                Manutencao.objects.filter(pk=chave, condominio=condominio, ativo=True)
                .exclude(status__in=["concluida", "cancelada"])
                .first()
            )
            return None, manutencao
    except (ValidationError, ValueError, TypeError):
        return None, None
    return None, None


def _recado_da_retirada(movimentos, local, retirado_por, retirado_por_texto, demanda, manutencao):
    """O recado do que ficou gravado: itens, local, quem pegou e a que se liga."""
    quantos = len(movimentos)
    partes = [f"{quantos} {'itens' if quantos > 1 else 'item'}"]
    if local:
        partes.append(local.nome)
    if retirado_por is not None:
        partes.append(retirado_por.full_name or retirado_por.email)
    elif retirado_por_texto:
        partes.append(retirado_por_texto)
    titulo = ""
    if demanda is not None:
        titulo = demanda.titulo
    elif manutencao is not None:
        titulo = manutencao.titulo
    if titulo:
        partes.append(f"ligada a {titulo}")
    return " · ".join(partes)


def _volta_da_retirada(request):
    """De volta para onde a pessoa estava — a tela que pediu a retirada."""
    destino = request.POST.get("volta", "")
    if destino and destino.startswith("/") and not destino.startswith("//"):
        return destino
    return reverse("core:home")


@login_required
@require_POST
def transcrever_retirada(request):
    """A fala vira texto no relato da retirada rápida — e para aí.

    Igual às outras portas de áudio do sistema: recebe o recado falado, devolve
    a transcrição fiel e descarta o arquivo. O texto cai no mesmo campo que a
    pessoa digitaria — o "o que você pegou", que sugere a quantidade dos chips —
    e daí em diante o caminho é o de sempre.
    """
    condominio = _condominio_pedido(request)
    if condominio is None or not pode_ver_estoque(request.user, condominio):
        raise PermissionDenied("Esta pessoa não retira material deste condomínio.")

    arquivo = request.FILES.get("audio")
    resultado = audio.transcrever(
        audio.PedidoDeAudio(
            conteudo=audio.ler_conteudo(arquivo),
            nome_do_arquivo=getattr(arquivo, "name", ""),
            content_type=getattr(arquivo, "content_type", ""),
            condominio=condominio,
            usuario=request.user,
            contexto="estoque",
        )
    )
    if resultado.obtida:
        return JsonResponse({"texto": resultado.texto})
    return JsonResponse({"mensagem": resultado.erro})


@login_required
def contagem_estoque(request):
    """A contagem do estoque: o saldo do sistema ao lado do que se contou.

    Entra-se nela para dizer quanto há de verdade. Onde a contagem difere do
    saldo, o sistema lança o ajuste com o motivo datado e o nome de quem contou.
    Campo deixado em branco é item não contado — e não vira ajuste nenhum.
    """
    condominios = _condominios_para_ver_estoque(request)
    gerenciáveis = condominios.filter(
        pk__in=condominios_para_operar_estoque(request.user).values("pk")
    )
    if not gerenciáveis.exists():
        raise PermissionDenied("Esta pessoa não faz a contagem do estoque.")

    condominio = _condominio_da_contagem(request, gerenciáveis)

    if request.method == "POST":
        if condominio is None:
            raise PermissionDenied("Esta pessoa não faz a contagem deste condomínio.")
        contagens = {
            linha.get("pk"): linha.get("quantidade")
            for linha in _linhas_de_contagem(request.POST)
        }
        resultado = contar_estoque(
            condominio=condominio,
            usuario=request.user,
            contagens=contagens,
        )
        if resultado["ajustes"]:
            messages.success(
                request,
                f"Contagem salva: {resultado['ajustes']} ajuste"
                f"{'s' if resultado['ajustes'] != 1 else ''} registrado"
                f"{'s' if resultado['ajustes'] != 1 else ''}.",
            )
        else:
            messages.info(request, "Contagem salva. Nenhum ajuste foi preciso.")
        if resultado["sem_destino"]:
            messages.warning(
                request,
                f"{resultado['sem_destino']} "
                f"{'itens têm' if resultado['sem_destino'] != 1 else 'item tem'} "
                "saída sem destino registrado.",
            )
        return redirect("estoque:contagem")

    return render(
        request,
        "pages/estoque/contagem.html",
        {
            "condominios": gerenciáveis,
            "condominio_atual": condominio,
            "mostrar_seletor": gerenciáveis.count() > 1,
            "itens": _itens_para_contagem(condominio),
            # A contagem é a segunda aba do estoque; quem chega aqui já gerencia
            # o estoque em algum condomínio — a view recusa o contrário acima.
            "aba_do_estoque": "contagem",
            "pode_gerenciar_estoque": pode_gerenciar_estoque_em_algum(request.user),
            "condominio_escolhido": condominio.pk if condominio else "",
        },
    )


def _linhas_de_contagem(dados) -> list[dict]:
    """Lê os pares item/quantidade digitados na contagem, na ordem em que vieram."""
    linhas = []
    for chave in dados.getlist("item"):
        linhas.append({"pk": chave, "quantidade": dados.get(f"quantidade-{chave}", "")})
    return linhas


def _itens_para_contagem(condominio):
    """Os itens do condomínio com o saldo atual, para a tela da contagem."""
    if condominio is None:
        return []
    return (
        ItemEstoque.objects.do_condominio(condominio)
        .ativos()
        .com_saldo()
        .order_by(Lower("nome"))
    )


def _condominio_da_contagem(request, condominios):
    """O condomínio em vista na contagem, conferido contra os autorizados."""
    escolhido = request.GET.get("condominio") or request.POST.get("condominio", "")
    if escolhido:
        return next((c for c in condominios if str(c.pk) == str(escolhido)), None)
    return condominios.first()


@login_required
@require_POST
def alternar_item(request, pk):
    """Retira o item da operaÃ§Ã£o, ou o devolve, sem apagar o que jÃ¡ aconteceu."""
    item = _item_para_gerenciar(request, pk)
    novo = not item.ativo
    definir_item_ativo(item=item, ativo=novo)
    if novo:
        messages.success(request, "Item devolvido Ã  operaÃ§Ã£o.")
    else:
        messages.success(request, "Item retirado da operaÃ§Ã£o.")
    return redirect("estoque:item_detalhe", pk=item.pk)


# -- Compras --------------------------------------------------------------------


@login_required
def compras(request):
    """As compras dos condomÃ­nios que esta pessoa acompanha."""
    condominios = _condominios_para_ver_compras(request)
    return _render_compras(request, condominios)


@login_required
def criar_compra_view(request):
    """Apresenta importaÃ§Ã£o como caminho principal e mantÃ©m cadastro manual."""
    condominios = condominios_para_criar_compras(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomÃ­nio disponÃ­vel para registrar compra.")

    if request.method != "POST":
        return _render_importar_compra(request, condominios)

    arquivo = request.FILES.get("arquivo")
    if arquivo is not None:
        # O mesmo modal pode chegar sem escolher o tipo (o arquivo vem primeiro,
        # no topo): sem ele, a nota é tratada como nota fiscal, que é o padrão.
        dados_post = request.POST.copy()
        dados_post.setdefault("tipo_documento", TipoDocumentoCompra.NOTA_FISCAL)
        formulario_importacao = ImportarCompraForm(
            dados_post,
            request.FILES,
            condominios=condominios,
        )
        if not formulario_importacao.is_valid():
            return _render_importar_compra(
                request, condominios, formulario=formulario_importacao, status=400
            )
        dados = formulario_importacao.cleaned_data
        demanda_origem, manutencao_origem = _origem_informada(
            request, dados["condominio"]
        )
        try:
            compra, _documento = criar_compra_com_documento(
                condominio=dados["condominio"],
                criado_por=request.user,
                arquivo=arquivo,
                tipo_documento=dados["tipo_documento"],
                demanda_origem=demanda_origem,
                manutencao_origem=manutencao_origem,
                observacao=(request.POST.get("observacao") or "").strip(),
            )
        except (ErroDeEstoque, ErroDeStorage, ImproperlyConfigured) as erro:
            messages.error(request, str(erro))
            return _render_importar_compra(
                request,
                condominios,
                formulario=formulario_importacao,
                status=400,
            )
        messages.success(
            request,
            "Documento armazenado. Revise as sugestÃµes antes de confirmar a compra.",
        )
        return redirect("compras:detalhe", pk=compra.pk)

    formulario = CompraForm(request.POST, condominios=condominios)
    if not formulario.is_valid():
        return _render_compras(
            request,
            _condominios_para_ver_compras(request),
            formulario=formulario,
            modal="manual",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        compra = criar_compra(
            condominio=dados["condominio"],
            criado_por=request.user,
            data_compra=dados["data_compra"],
            fornecedor=dados["fornecedor"],
            forma_pagamento=dados["forma_pagamento"],
            numero_documento=dados["numero_documento"],
            observacao=dados["observacao"],
            manutencao_origem=dados["manutencao_origem"],
            demanda_origem=dados["demanda_origem"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return _render_compras(
            request,
            _condominios_para_ver_compras(request),
            formulario=formulario,
            modal="manual",
            status=400,
        )

    # Valor dito no modal: a compra já nasce com uma linha só, de uso imediato,
    # que pode ser detalhada depois. Pago no cartão de quem registrou: entra
    # direto no controle de reembolso pendente.
    try:
        if dados.get("valor_total"):
            adicionar_item_compra(
                compra=compra,
                descricao=(dados["observacao"] or "Compra")[:200],
                quantidade=1,
                valor_unitario=dados["valor_total"],
                destino=DestinoDoItem.USO_IMEDIATO,
            )
        if dados.get("pago_no_meu_cartao"):
            configurar_reembolso_compra(
                compra=compra,
                comprada_por_outra_pessoa=True,
                precisa_reembolso=True,
                reembolso_para=request.user,
                valor_reembolso=dados.get("valor_total"),
                observacao_reembolso="Pago no cartão de quem registrou.",
            )
    except ErroDeEstoque as erro:
        messages.warning(request, f"Compra aberta, mas falta um ajuste: {erro}")
        return redirect("compras:detalhe", pk=compra.pk)

    if dados.get("valor_total"):
        messages.success(request, "Compra registrada. Confira e confirme quando tiver a nota.")
    else:
        messages.success(request, "Compra aberta como rascunho. Registre os itens.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
def compra_detalhe(request, pk):
    """A compra, suas linhas e o que jÃ¡ movimentou.

    Quando a pessoa abre uma linha para editar, a mesma pÃ¡gina volta com o
    formulÃ¡rio jÃ¡ preenchido â€” nÃ£o hÃ¡ tela separada sÃ³ para mudar uma linha.
    """
    compra = _compra_autorizada(request, pk)
    linha_pk = request.GET.get("linha")
    linha = _linha_ou_404(compra, linha_pk) if linha_pk else None
    return _render_compra_detalhe(
        request,
        compra,
        linha_em_edicao=linha,
        modal=request.GET.get("abrir"),
    )


@login_required
@require_POST
def adicionar_documento_compra_view(request, pk):
    """Anexa outro documento ao rascunho autorizado.

    Responde em JSON quando o envio é automático — o arquivo é escolhido e
    enviado na mesma ação —, e redireciona quando o formulário é enviado sem
    JavaScript. O documento guardado e a leitura são idênticos nos dois caminhos:
    só muda como a resposta volta. Em qualquer caminho, uma falha não descarta o
    arquivo já recebido nem a compra em rascunho.
    """
    compra = _compra_para_editar(request, pk)
    formulario = ImportarCompraForm(
        request.POST,
        request.FILES,
        condominios=Condominio.objects.filter(pk=compra.condominio_id),
    )
    resposta_em_json = _quer_resposta_json(request)
    if not formulario.is_valid():
        return _responder_documento(
            request,
            compra,
            resposta_em_json,
            ok=False,
            recado="Escolha um PDF, recibo ou imagem válido.",
        )
    try:
        documento = adicionar_documento_compra(
            compra=compra,
            arquivo=formulario.cleaned_data["arquivo"],
            usuario=request.user,
            tipo_documento=formulario.cleaned_data["tipo_documento"],
        )
    except (ErroDeEstoque, ErroDeStorage, ImproperlyConfigured) as erro:
        return _responder_documento(
            request, compra, resposta_em_json, ok=False, recado=str(erro)
        )
    return _responder_documento(
        request,
        compra,
        resposta_em_json,
        ok=True,
        recado="Documento armazenado. Confira as sugestões de leitura.",
        documento=documento,
    )


def _quer_resposta_json(request) -> bool:
    """Se a tela pediu a resposta em JSON, e não a página redirecionada."""
    return request.headers.get("x-requested-with") == "XMLHttpRequest"


def _responder_documento(
    request, compra, resposta_em_json, *, ok, recado, documento=None
):
    """Devolve o resultado do anexo no formato que o caminho pediu."""
    if not resposta_em_json:
        if ok:
            messages.success(request, recado)
        else:
            messages.error(request, recado)
        return redirect("compras:detalhe", pk=compra.pk)

    corpo = {"ok": ok}
    if ok:
        corpo["mensagem"] = recado
        if documento is not None:
            corpo["status_leitura"] = documento.get_status_leitura_display()
    else:
        corpo["erro"] = recado
    return JsonResponse(corpo, status=200 if ok else 400)


@login_required
@require_POST
def trazer_itens_identificados_view(request, pk, documento_pk):
    """Traz de uma vez os itens que o documento identificou para a compra."""
    compra = _compra_para_editar(request, pk)
    documento = _documento_da_compra(compra, documento_pk)
    try:
        linhas = trazer_itens_identificados(compra=compra, documento=documento)
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
    else:
        messages.success(
            request,
            f"{len(linhas)} item(ns) identificado(s) trazido(s) para a compra. "
            "Revise e ajuste o destino antes de confirmar.",
        )
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def reprocessar_documento_view(request, pk, documento_pk):
    """Relê o arquivo já guardado, sem duplicar documento, item nem compra."""
    compra = _compra_para_editar(request, pk)
    documento = _documento_da_compra(compra, documento_pk)
    try:
        reprocessar_documento_compra(documento=documento, usuario=request.user)
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Documento relido. Confira as sugestões atualizadas.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
def baixar_documento_compra(request, pk, documento_pk):
    """Entrega acesso temporÃ¡rio sÃ³ depois de autorizar a compra."""
    compra = _compra_autorizada(request, pk)
    documento = _documento_da_compra(compra, documento_pk)
    try:
        provider = obter_provider(
            bucket=getattr(settings, "DOCUMENTOS_STORAGE_BUCKET", ""),
            nome_do_bucket="DOCUMENTOS_STORAGE_BUCKET",
        )
        validade = int(
            getattr(settings, "BALANCOS_URL_ACESSO_SEGUNDOS", 60) or 60
        )
        acesso = provider.url_assinada(
            key=documento.storage_key,
            validade_segundos=validade,
        )
        return redirect(acesso)
    except (ErroDeStorage, ImproperlyConfigured, OSError):
        messages.error(request, "O documento nÃ£o estÃ¡ disponÃ­vel no storage.")
        return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def selecionar_item_extraido_view(request, pk, documento_pk, indice):
    """Vincula uma proposta ao item canÃ´nico escolhido pela gestÃ£o."""
    compra = _compra_para_editar(request, pk)
    documento = _documento_da_compra(compra, documento_pk)
    item = _obter_ou_404(
        ItemEstoque.objects.filter(
            condominio_id=compra.condominio_id,
            ativo=True,
        ),
        request.POST.get("item_estoque"),
    )
    try:
        selecionar_item_extraido(
            documento=documento,
            indice=indice,
            item=item,
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Item existente selecionado.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def escolher_caso_extraido_view(request, pk, documento_pk, indice):
    """O seletor de caso de uma linha sugerida: mesmo, novo ou despesa.

    "Despesa" grava o caso na proposta — o valor fica na compra e nada é criado
    no catálogo nem movimenta o estoque. "Novo" cadastra o item e o vincula (o
    mesmo mecanismo de sempre). "Mesmo" aponta para a escolha do item existente,
    que continua logo abaixo, no documento.
    """
    compra = _compra_para_editar(request, pk)
    documento = _documento_da_compra(compra, documento_pk)
    caso = (request.POST.get("caso") or "").strip()
    try:
        if caso == "despesa":
            marcar_item_como_despesa(documento=documento, indice=indice)
            messages.success(request, "Linha marcada como despesa.")
        elif caso == "novo":
            if not pode_gerenciar_itens(request.user, compra.condominio):
                raise PermissionDenied(
                    "Você não pode cadastrar itens neste condomínio."
                )
            item = cadastrar_item_extraido(
                documento=documento,
                indice=indice,
                criado_por=request.user,
            )
            messages.success(request, f"Item «{item.nome}» cadastrado e vinculado.")
        else:
            messages.info(request, "Escolha o item existente no documento abaixo.")
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def cadastrar_item_extraido_view(request, pk, documento_pk, indice):
    """Cadastra um item canÃ´nico somente apÃ³s solicitaÃ§Ã£o explÃ­cita."""
    compra = _compra_para_editar(request, pk)
    if not pode_gerenciar_itens(request.user, compra.condominio):
        raise PermissionDenied("VocÃª nÃ£o pode cadastrar itens neste condomÃ­nio.")
    documento = _documento_da_compra(compra, documento_pk)
    propostas = (documento.dados_extraidos or {}).get("itens", [])
    proposta = propostas[indice] if 0 <= indice < len(propostas) else {}
    formulario = CadastrarItemExtraidoForm(
        request.POST,
        initial={
            "nome": proposta.get("descricao", ""),
            "categoria_texto": proposta.get("categoria_sugerida", ""),
        },
    )
    if not formulario.is_valid():
        messages.error(request, "Revise o nome e a categoria do item.")
        return redirect("compras:detalhe", pk=compra.pk)
    try:
        item = cadastrar_item_extraido(
            documento=documento,
            indice=indice,
            criado_por=request.user,
            nome=formulario.cleaned_data["nome"],
            categoria_texto=formulario.cleaned_data["categoria_texto"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, f"Item Â«{item.nome}Â» cadastrado e vinculado.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def incluir_item_extraido_view(request, pk, documento_pk, indice):
    """Transforma uma proposta revisada em linha da Compra canÃ´nica."""
    compra = _compra_para_editar(request, pk)
    documento = _documento_da_compra(compra, documento_pk)
    formulario = ItemCompraForm(request.POST, condominio=compra.condominio)
    if not formulario.is_valid():
        messages.error(request, "Confira descriÃ§Ã£o, quantidade, valores e destino.")
        return redirect("compras:detalhe", pk=compra.pk)
    dados = formulario.cleaned_data
    try:
        incluir_item_extraido(
            compra=compra,
            documento=documento,
            indice=indice,
            descricao=dados["descricao"],
            quantidade=dados["quantidade"],
            valor_unitario=dados["valor_unitario"],
            unidade=dados["unidade"],
            destino=dados["destino"],
            item_estoque=dados["item_estoque"],
            quantidade_uso_imediato=dados["quantidade_uso_imediato"],
            manutencao=dados["manutencao"],
            validade=dados["validade"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Item revisado e incluÃ­do na compra.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def editar_compra_view(request, pk):
    """Atualiza o cabeÃ§alho da compra, enquanto ela ainda Ã© rascunho."""
    compra = _compra_para_editar(request, pk)
    formulario = CompraForm(request.POST, condominio=compra.condominio, compra=compra)
    if not formulario.is_valid():
        return _render_compra_detalhe(
            request, compra, formulario_compra=formulario, modal="editar", status=400
        )

    dados = formulario.cleaned_data
    try:
        editar_compra(
            compra=compra,
            data_compra=dados["data_compra"],
            fornecedor=dados["fornecedor"],
            forma_pagamento=dados["forma_pagamento"],
            numero_documento=dados["numero_documento"],
            observacao=dados["observacao"],
            manutencao_origem=dados["manutencao_origem"],
            demanda_origem=dados["demanda_origem"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return redirect("compras:detalhe", pk=compra.pk)

    messages.success(request, "Compra atualizada.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def adicionar_linha(request, pk):
    """Acrescenta uma linha Ã  compra, com o destino jÃ¡ dito."""
    compra = _compra_para_editar(request, pk)
    formulario = ItemCompraForm(request.POST, condominio=compra.condominio)
    if not formulario.is_valid():
        return _render_compra_detalhe(
            request, compra, formulario_linha=formulario, modal="linha", status=400
        )

    dados = formulario.cleaned_data
    try:
        adicionar_item_compra(
            compra=compra,
            descricao=dados["descricao"],
            quantidade=dados["quantidade"],
            valor_unitario=dados["valor_unitario"],
            unidade=dados["unidade"],
            destino=dados["destino"],
            item_estoque=dados["item_estoque"],
            quantidade_uso_imediato=dados["quantidade_uso_imediato"],
            manutencao=dados["manutencao"],
            validade=dados["validade"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return redirect("compras:detalhe", pk=compra.pk)

    messages.success(request, "Item acrescentado Ã  compra.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def editar_linha(request, pk, linha_pk):
    """Atualiza uma linha da compra, enquanto ela ainda Ã© rascunho."""
    compra = _compra_para_editar(request, pk)
    linha = _linha_ou_404(compra, linha_pk)
    formulario = ItemCompraForm(
        request.POST, condominio=compra.condominio, linha=linha
    )
    if not formulario.is_valid():
        return _render_compra_detalhe(
            request,
            compra,
            formulario_linha=formulario,
            linha_em_edicao=linha,
            modal="linha",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        editar_item_compra(
            linha=linha,
            descricao=dados["descricao"],
            quantidade=dados["quantidade"],
            valor_unitario=dados["valor_unitario"],
            unidade=dados["unidade"],
            destino=dados["destino"],
            item_estoque=dados["item_estoque"],
            quantidade_uso_imediato=dados["quantidade_uso_imediato"],
            manutencao=dados["manutencao"],
            validade=dados["validade"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return redirect("compras:detalhe", pk=compra.pk)

    messages.success(request, "Item da compra atualizado.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def remover_linha(request, pk, linha_pk):
    """Tira uma linha do rascunho."""
    compra = _compra_para_editar(request, pk)
    linha = _linha_ou_404(compra, linha_pk)
    try:
        remover_item_compra(linha=linha)
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return redirect("compras:detalhe", pk=compra.pk)

    messages.success(request, "Item retirado da compra.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def confirmar(request, pk):
    """Faz a compra valer: aplica o destino das linhas e movimenta o estoque."""
    compra = _compra_para_confirmar(request, pk)
    dados_post = request.POST.copy()
    for campo in CompraForm.base_fields:
        nome_com_prefixo = f"confirmar-{campo}"
        if nome_com_prefixo not in dados_post and campo in dados_post:
            dados_post[nome_com_prefixo] = dados_post[campo]
    dados_post.setdefault("confirmar-condominio", str(compra.condominio_id))
    if "confirmar-data_compra" not in dados_post and compra.data_compra is not None:
        dados_post["confirmar-data_compra"] = compra.data_compra.isoformat()
    dados_post.setdefault("confirmar-fornecedor", str(compra.fornecedor_id or ""))
    dados_post.setdefault("confirmar-forma_pagamento", compra.forma_pagamento)
    dados_post.setdefault("confirmar-numero_documento", compra.numero_documento)
    dados_post.setdefault("confirmar-observacao", compra.observacao)
    dados_post.setdefault(
        "confirmar-manutencao_origem", str(compra.manutencao_origem_id or "")
    )
    # A demanda de origem não é um controle do modal; sem este padrão a
    # confirmação a perderia.
    dados_post.setdefault(
        "confirmar-demanda_origem", str(compra.demanda_origem_id or "")
    )
    formulario_confirmacao = CompraForm(
        dados_post,
        prefix="confirmar",
        condominio=compra.condominio,
        compra=compra,
    )
    formulario_reembolso = ReembolsoCompraForm(
        dados_post,
        condominio=compra.condominio,
        total=compra.total_calculado(),
    )
    if not formulario_confirmacao.is_valid() or not formulario_reembolso.is_valid():
        return _render_compra_detalhe(
            request,
            compra,
            formulario_confirmacao=formulario_confirmacao,
            formulario_reembolso=formulario_reembolso,
            modal="confirmar",
            status=400,
        )

    try:
        with transaction.atomic():
            campos = formulario_confirmacao.cleaned_data
            fornecedor = _fornecedor_da_confirmacao(
                request, compra, campos["fornecedor"]
            )
            _recusar_documento_repetido(
                compra, fornecedor, campos["numero_documento"]
            )
            editar_compra(
                compra=compra,
                data_compra=campos["data_compra"],
                fornecedor=fornecedor,
                forma_pagamento=campos["forma_pagamento"],
                numero_documento=campos["numero_documento"],
                observacao=campos["observacao"],
                manutencao_origem=campos["manutencao_origem"],
                demanda_origem=campos["demanda_origem"],
            )
            reembolso = formulario_reembolso.cleaned_data
            configurar_reembolso_compra(
                compra=compra,
                comprada_por_outra_pessoa=reembolso[
                    "comprada_por_outra_pessoa"
                ],
                precisa_reembolso=reembolso["precisa_reembolso"],
                reembolso_para=reembolso["reembolso_para"],
                valor_reembolso=reembolso["valor_reembolso"],
                observacao_reembolso=reembolso["observacao_reembolso"],
            )
            confirmar_compra(compra=compra, usuario=request.user)
    except (ErroDeEstoque, ErroDeCadastro, ValidationError) as erro:
        messages.error(request, str(erro))
        return redirect("compras:detalhe", pk=compra.pk)

    messages.success(request, "Compra confirmada.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def marcar_reembolso_realizado_view(request, pk):
    """Registra a devoluÃ§Ã£o sem criar outra compra ou uma despesa duplicada."""
    compra = _compra_autorizada(request, pk)
    if not pode_registrar_reembolso(request.user, compra):
        raise PermissionDenied("VocÃª nÃ£o pode registrar este reembolso.")
    try:
        marcar_reembolso_realizado(compra=compra)
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Reembolso marcado como realizado.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def cancelar(request, pk):
    """Cancela um rascunho que nÃ£o vai acontecer."""
    compra = _compra_para_cancelar(request, pk)
    try:
        cancelar_compra(compra=compra, usuario=request.user)
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return redirect("compras:detalhe", pk=compra.pk)

    messages.success(request, "Compra cancelada.")
    return redirect("compras:detalhe", pk=compra.pk)


@login_required
@require_POST
def excluir_rascunho(request, pk):
    """Apaga de vez um rascunho que ainda não virou nada."""
    compra = _compra_para_excluir(request, pk)
    compra.delete()
    messages.success(request, "Rascunho excluído.")
    return redirect("compras:listagem")


@login_required
@require_POST
def marcar_reembolso_compra_view(request, pk):
    """Marca a compra para reembolso direto da lista, sem passar pela edição."""
    compra = _compra_autorizada(request, pk)
    if not pode_marcar_reembolso(request.user, compra):
        raise PermissionDenied("Esta pessoa não pode marcar este reembolso.")

    formulario = MarcarReembolsoCompraForm(
        request.POST,
        condominio=compra.condominio,
        total=compra.total_calculado(),
    )
    if not formulario.is_valid():
        erros = " ".join(
            erro for lista in formulario.errors.values() for erro in lista
        )
        messages.error(request, erros or "Revise os dados do reembolso.")
        return redirect("compras:listagem")

    dados = formulario.cleaned_data
    try:
        marcar_reembolso_compra(
            compra=compra,
            reembolso_para=dados["reembolso_para"],
            valor_reembolso=dados["valor_reembolso"],
            observacao_reembolso=dados["observacao_reembolso"],
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Reembolso marcado como pendente.")
    return redirect("compras:listagem")


# -- AutorizaÃ§Ã£o ----------------------------------------------------------------
#
# Toda pergunta passa pelo domÃ­nio. Quem nÃ£o enxerga o mÃ³dulo nÃ£o descobre que o
# registro existe: a resposta Ã© 404. Quem enxerga mas nÃ£o pode decidir Ã© recusado
# com 403 â€” a existÃªncia jÃ¡ Ã© legÃ­tima, a decisÃ£o nÃ£o Ã©.


def _condominios_para_ver_estoque(request):
    """CondomÃ­nios cujo estoque esta pessoa acompanha, ou 404."""
    condominios = condominios_para_ver_estoque(request.user)
    if not condominios.exists():
        raise Http404("Nenhum estoque disponÃ­vel para consulta.")
    return condominios


def _condominios_para_ver_compras(request):
    """CondomÃ­nios cujas compras esta pessoa acompanha, ou 404."""
    condominios = condominios_para_ver_compras(request.user)
    if not condominios.exists():
        raise Http404("Nenhuma compra disponÃ­vel para consulta.")
    return condominios


def _item_autorizado(request, pk):
    """Resolve o item dentro dos condomÃ­nios que esta pessoa acompanha."""
    condominios = _condominios_para_ver_estoque(request)
    return _obter_ou_404(
        ItemEstoque.objects.com_saldo()
        .select_related("condominio", "local_armazenamento")
        .filter(condominio__in=condominios),
        pk,
    )


def _item_para_gerenciar(request, pk):
    """Resolve o item e exige, no backend, o direito de alterar o cadastro."""
    item = _item_autorizado(request, pk)
    if not pode_gerenciar_itens(request.user, item.condominio):
        raise PermissionDenied("Esta pessoa nÃ£o administra o estoque deste condomÃ­nio.")
    return item


def _item_para_movimentar(request, pk):
    """Resolve o item e exige, no backend, o direito de registrar movimento."""
    item = _item_autorizado(request, pk)
    if not pode_registrar_movimento(request.user, item):
        raise PermissionDenied("Esta pessoa nÃ£o registra movimentos neste item.")
    return item


def _compra_autorizada(request, pk):
    """Resolve a compra dentro dos condomÃ­nios que esta pessoa acompanha."""
    condominios = _condominios_para_ver_compras(request)
    return _obter_ou_404(
        Compra.objects.select_related(
            "condominio", "fornecedor", "manutencao_origem", "criado_por"
        ).filter(condominio__in=condominios),
        pk,
    )


def _compra_para_editar(request, pk):
    """Resolve a compra e exige, no backend, o direito de alterÃ¡-la."""
    compra = _compra_autorizada(request, pk)
    if not pode_editar_compra(request.user, compra):
        raise PermissionDenied("Esta pessoa nÃ£o pode alterar esta compra.")
    return compra


def _compra_para_confirmar(request, pk):
    """Resolve a compra e exige, no backend, o direito de confirmÃ¡-la."""
    compra = _compra_autorizada(request, pk)
    if not pode_confirmar_compra(request.user, compra):
        raise PermissionDenied("Esta pessoa nÃ£o pode confirmar esta compra.")
    return compra


def _compra_para_cancelar(request, pk):
    """Resolve a compra e exige, no backend, o direito de cancelÃ¡-la."""
    compra = _compra_autorizada(request, pk)
    if not pode_cancelar_compra(request.user, compra):
        raise PermissionDenied("Esta pessoa nÃ£o pode cancelar esta compra.")
    return compra


def _compra_para_excluir(request, pk):
    """Resolve a compra e exige, no backend, o direito de apagÃ¡-la."""
    compra = _compra_autorizada(request, pk)
    if not pode_excluir_compra(request.user, compra):
        raise PermissionDenied("Esta pessoa nÃ£o pode excluir esta compra.")
    return compra


def _linha_ou_404(compra, linha_pk):
    """Resolve uma linha dentro da prÃ³pria compra, ou 404."""
    return _obter_ou_404(ItemCompra.objects.filter(compra=compra), linha_pk)


def _obter_ou_404(queryset, pk):
    """Resolve um registro pela chave, ou 404 â€” inclusive se a chave vier torta."""
    try:
        return get_object_or_404(queryset, pk=pk)
    except (ValidationError, ValueError, TypeError):
        raise Http404("Registro nÃ£o encontrado.") from None


def _documento_da_compra(compra, documento_pk):
    """SÃ³ resolve documentos pertencentes Ã  compra jÃ¡ autorizada."""
    return _obter_ou_404(
        DocumentoCompra.objects.filter(compra_id=compra.pk),
        documento_pk,
    )


def _fornecedor_da_confirmacao(request, compra, fornecedor):
    """Decide o fornecedor da compra no momento de confirmar.

    A gestão pode vincular um fornecedor já cadastrado; se a nota apontou um que
    já existe — reconhecido pelo CNPJ —, ele é vinculado; se não existe e a
    gestão autorizar, o cadastro nasce aqui, nunca no upload do documento.
    """
    if fornecedor is not None:
        return fornecedor
    sugestoes = _sugestoes_da_compra(compra)
    identificado = sugestoes.get("fornecedor_identificado")
    if identificado is not None:
        return identificado
    if request.POST.get("autorizar_fornecedor_novo") != "on":
        return None
    novo = sugestoes.get("fornecedor_novo")
    if not novo:
        return None
    documento = "".join(
        caractere
        for caractere in str(novo.get("documento") or "")
        if caractere.isdigit()
    )
    return criar_fornecedor(
        condominio=compra.condominio,
        criado_por=request.user,
        dados={
            "nome_razao_social": novo.get("nome") or "Fornecedor da nota",
            "documento": documento,
            "tipo_pessoa": _tipo_de_pessoa_do_documento(documento),
        },
    )


def _tipo_de_pessoa_do_documento(documento: str) -> str:
    """O tipo de pessoa que o comprimento do documento revela."""
    if len(documento) == 14:
        return TipoPessoa.PJ
    if len(documento) == 11:
        return TipoPessoa.PF
    return TipoPessoa.NAO_INFORMADO


def _recusar_documento_repetido(compra, fornecedor, numero_documento) -> None:
    """Impede registrar duas vezes a mesma compra com o mesmo documento."""
    numero = " ".join(str(numero_documento or "").split())
    if not numero or fornecedor is None:
        return
    repetida = (
        Compra.objects.filter(
            condominio=compra.condominio,
            status=StatusCompra.CONFIRMADA,
            fornecedor=fornecedor,
            numero_documento=numero,
        )
        .exclude(pk=compra.pk)
        .exists()
    )
    if repetida:
        raise ErroDeEstoque(
            "Já existe uma compra confirmada com este documento para este "
            "fornecedor. Confira se esta compra não está sendo registrada duas vezes."
        )


def _resumo_das_linhas(itens) -> str:
    """A frase curta da confirmação: quantos itens ligados, novos e despesas."""
    ligados = sum(1 for item in itens if item.get("caso") == "mesmo")
    novos = sum(1 for item in itens if item.get("caso") == "novo")
    despesas = sum(1 for item in itens if item.get("caso") == "despesa")
    partes = []
    if ligados:
        partes.append(
            f"{ligados} " + ("item ligado" if ligados == 1 else "itens ligados")
        )
    if novos:
        partes.append(f"{novos} " + ("novo" if novos == 1 else "novos"))
    if despesas:
        partes.append(f"{despesas} " + ("despesa" if despesas == 1 else "despesas"))
    return " · ".join(partes)


def _sugestoes_da_compra(compra) -> dict:
    """A leitura mais recente da compra, pronta para o topo da tela.

    Enquanto a compra é rascunho, o topo mostra o que o documento sugeriu —
    fornecedor, data, total e itens — sem fingir que já é dado confirmado. Quando
    o CNPJ lido não corresponde a nenhum fornecedor do condomínio, a proposta de
    fornecedor novo também vem daqui: ela só vira cadastro na confirmação.
    """
    documento = compra.documentos.order_by("-criado_em").first()
    dados = dict((documento.dados_extraidos or {}) if documento else {})
    sugestoes = {
        "documento": documento,
        "fornecedor": str(dados.get("fornecedor") or "").strip(),
        "cnpj": dados.get("cnpj") or "",
        "data_compra": dados.get("data_compra") or "",
        "numero_documento": dados.get("numero_documento") or "",
        "forma_pagamento": dados.get("forma_pagamento") or "",
        "total_formatado": "",
        "itens": list(dados.get("itens", [])),
        "itens_pendentes": 0,
        "fornecedor_identificado": None,
        "fornecedor_novo": None,
    }
    total = dados.get("valor_total")
    if total not in (None, ""):
        try:
            sugestoes["total_formatado"] = _dinheiro(Decimal(str(total)))
        except (InvalidOperation, ValueError):
            sugestoes["total_formatado"] = ""
    sugestoes["itens_pendentes"] = sum(
        1 for proposta in sugestoes["itens"] if not proposta.get("item_compra_id")
    )
    # A data pode ter vindo da nota ou não. Quando não veio, a confirmação
    # sugere a data do envio do arquivo, marcada como "confira".
    sugestoes["data_da_nota"] = bool(dados.get("data_da_nota"))
    sugestoes["data_sugerida_envio"] = ""
    if (
        not sugestoes["data_compra"]
        and documento is not None
        and documento.criado_em is not None
    ):
        sugestoes["data_sugerida_envio"] = documento.criado_em.date().isoformat()
    sugestoes["conferencia_mensagem"] = dados.get("conferencia_mensagem") or ""
    sugestoes["aviso_itens"] = dados.get("aviso_itens") or ""
    # O resumo conta os casos antes de os rótulos substituírem o código: é ele
    # que a confirmação mostra ("3 itens ligados · 2 novos · 1 despesa").
    sugestoes["resumo"] = _resumo_das_linhas(sugestoes["itens"])
    # Cada linha lida ganha o "caso" dela em palavras: liga a um item do
    # estoque, propõe cadastrar item novo ou é despesa. O chip diz isso à gestão
    # na própria grade, e é trocável com um toque. O documento e o índice ficam
    # junto para a troca saber qual linha do documento está sendo revista.
    catalogo = {
        str(item.pk): item
        for item in ItemEstoque.objects.do_condominio(compra.condominio).ativos()
    }
    sugestoes["documento_pk"] = documento.pk if documento is not None else None
    for indice, proposta in enumerate(sugestoes["itens"]):
        escolhido = catalogo.get(str(proposta.get("item_estoque_sugerido") or ""))
        codigo = proposta.get("caso")
        if proposta.get("revisar"):
            rotulo, tom = "Confira esta linha", "warning"
        elif codigo == "despesa":
            rotulo, tom = "Sem item (despesa)", "secondary"
        elif codigo == "mesmo" and escolhido is not None:
            rotulo, tom = f"É o mesmo que {escolhido.nome}", "success"
        elif codigo == "novo":
            rotulo, tom = "Cadastrar item novo", "primary"
        elif escolhido is not None:
            rotulo, tom = f"Repõe {escolhido.nome}", "success"
        else:
            rotulo, tom = "Item novo", "secondary"
        proposta["caso_codigo"] = codigo
        proposta["caso"] = rotulo
        proposta["caso_tom"] = tom
        proposta["indice"] = indice

    cnpj = "".join(
        caractere for caractere in str(sugestoes["cnpj"]) if caractere.isdigit()
    )
    if cnpj:
        sugestoes["fornecedor_identificado"] = next(
            (
                candidato
                for candidato in Fornecedor.objects.filter(
                    condominio=compra.condominio, ativo=True
                )
                if candidato.documento == cnpj
            ),
            None,
        )
    if (
        compra.fornecedor_id is None
        and cnpj
        and sugestoes["fornecedor"]
        and sugestoes["fornecedor_identificado"] is None
    ):
        sugestoes["fornecedor_novo"] = {
            "nome": sugestoes["fornecedor"],
            "documento": cnpj,
        }
    return sugestoes


# -- Montagem das telas ---------------------------------------------------------


def _render_itens(request, condominios, *, formulario=None, modal=None, status=200):
    """Monta a lista de itens com os filtros aplicados e o formulÃ¡rio de cadastro."""
    filtros = FiltroDeItensForm(request.GET or None, condominios=condominios)
    consulta_itens = _itens_filtrados(condominios, filtros)
    chip_ativo = _chip_dos_itens(request)
    pagina_itens = paginar_do_pedido(_recorte_do_item(consulta_itens, chip_ativo), request.GET)
    pode_criar = condominios_para_operar_estoque(request.user).exists()

    if formulario is None and pode_criar:
        formulario = ItemEstoqueForm(
            condominios=condominios_para_operar_estoque(request.user)
        )

    contexto = {
        "itens": [_item_para_linha(item) for item in pagina_itens],
        "pagina_itens": pagina_itens,
        "chips": _chips_dos_itens(request, consulta_itens, chip_ativo),
        "chip_ativo": chip_ativo,
        "filtros": filtros,
        "filtros_ativos": tem_filtros(filtros),
        "total": pagina_itens.paginator.count,
        "pode_criar": pode_criar,
        "formulario_item": formulario,
        "modal_aberto": modal,
        "mostrar_condominio": condominios.count() > 1,
        # As abas do estoque: a lista é a primeira; a contagem só se oferece a
        # quem gerencia o estoque em algum condomínio, como já dizia o menu.
        "aba_do_estoque": "itens",
        "pode_gerenciar_estoque": pode_gerenciar_estoque_em_algum(request.user),
        "condominio_escolhido": filtros["condominio"].value() or "",
    }
    return render(request, "pages/estoque/itens.html", contexto, status=status)


def _render_item_detalhe(
    request,
    item,
    *,
    formulario_item=None,
    formulario_movimento=None,
    formulario_retirada=None,
    modal=None,
    status=200,
):
    """Monta a pÃ¡gina do item com o que esta pessoa pode fazer com ele."""
    pode_gerenciar = pode_gerenciar_itens(request.user, item.condominio)
    tipos_permitidos = tipos_de_movimento_permitidos(request.user, item)
    manutencoes = manutencoes_para_retirada(request.user).filter(
        condominio=item.condominio
    )
    pode_retirar = _pode_retirar_para_alguma(request.user, manutencoes, item)

    if (
        (modal == "editar" and not pode_gerenciar)
        or (modal == "movimentar" and not tipos_permitidos)
        or (modal == "retirar" and not pode_retirar)
    ):
        modal = None

    contexto = {
        "item": _item_para_detalhe(item),
        "movimentos": _movimentos_para_tela(item),
        # A reposição se decide com o passado à vista: quanto veio na última
        # compra, quanto já saiu e quanto saiu sem que se saiba para onde foi.
        "historico": historico_de_reposicao(item),
        "saidas": saidas_do_item(item)[:LIMITE_DE_MOVIMENTOS_NA_FICHA],
        "pode_gerenciar": pode_gerenciar,
        "pode_movimentar": bool(tipos_permitidos),
        "pode_retirar": pode_retirar,
        "formulario_item": formulario_item
        or ItemEstoqueForm(
            condominio=item.condominio, item=item, initial=_iniciais_do_item(item)
        ),
        "formulario_movimento": formulario_movimento
        or MovimentacaoEstoqueForm(permitidos=tipos_permitidos),
        "formulario_retirada": formulario_retirada
        or SaidaParaManutencaoForm(
            manutencoes=manutencoes,
            itens=ItemEstoque.objects.filter(pk=item.pk),
        ),
        "modal_aberto": modal,
    }
    return render(request, "pages/estoque/item_detalhe.html", contexto, status=status)


def _render_importar_compra(request, condominios, *, formulario=None, status=200):
    """PÃ¡gina principal de captura, com alternativa manual preservada."""
    return render(
        request,
        "pages/compras/criar.html",
        {
            "formulario_importacao": formulario
            or ImportarCompraForm(condominios=condominios),
            "mostrar_condominio": condominios.count() > 1,
        },
        status=status,
    )


def _iniciais_compra_da_origem(request):
    """O formulário de compra já aberto a partir de uma demanda ou manutenção.

    Quando o pedido vem de ``?demanda=<pk>`` ou ``?manutencao=<pk>``, o
    condomínio, a observação e a origem chegam preenchidos — a compra nasce
    sabendo de onde veio. O alvo só vale se esta pessoa pode registrar compras
    no condomínio dele; qualquer outra coisa é ignorada.
    """
    permitidos = condominios_para_criar_compras(request.user)
    for parametro, modelo, campo in (
        ("demanda", Demanda, "demanda_origem"),
        ("manutencao", Manutencao, "manutencao_origem"),
    ):
        bruto = request.GET.get(parametro)
        if not bruto:
            continue
        try:
            chave = uuid.UUID(str(bruto))
        except (ValueError, TypeError, AttributeError):
            continue
        alvo = modelo.objects.filter(pk=chave, condominio__in=permitidos).first()
        if alvo is None:
            continue
        return {
            "condominio": alvo.condominio_id,
            "observacao": alvo.titulo,
            campo: alvo.pk,
        }
    return None


def _origem_informada(request, condominio):
    """A demanda e a manutenção de origem ditas no POST, presas ao condomínio.

    Isto é o par do ``_iniciais_compra_da_origem`` para quem chega por POST: o
    mesmo modal manual já leva a origem em campos escondidos, e a nota anexada
    no topo não pode perder esse vínculo. Qualquer alvo que não seja deste
    condomínio é ignorado.
    """
    return (
        _alvo_do_post(Demanda, request.POST.get("demanda_origem"), condominio),
        _alvo_do_post(Manutencao, request.POST.get("manutencao_origem"), condominio),
    )


def _alvo_do_post(modelo, valor, condominio):
    """O registro do condomínio apontado por um id vindo do POST, ou nada."""
    try:
        chave = uuid.UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return None
    return modelo.objects.filter(pk=chave, condominio=condominio).first()


def _render_compras(request, condominios, *, formulario=None, modal=None, status=200):
    """Monta a lista de compras com os filtros aplicados."""
    filtros = FiltroDeComprasForm(
        request.GET or None,
        condominios=condominios,
        fornecedores=Fornecedor.objects.filter(condominio__in=condominios, ativo=True),
    )
    chip = _chip_da_listagem(request)
    chips, aba_canceladas = _chips_da_listagem(request, condominios, chip)
    recorte = _compras_do_chip(
        _compras_filtradas(condominios, filtros, chip), chip
    )
    pagina_compras = paginar_do_pedido(recorte, request.GET)
    pode_criar = condominios_para_criar_compras(request.user).exists()

    if formulario is None and pode_criar:
        iniciais = {"data_compra": timezone.localdate()}
        iniciais.update(_iniciais_compra_da_origem(request) or {})
        formulario = CompraForm(
            condominios=condominios_para_criar_compras(request.user),
            initial=iniciais,
        )
    # A origem aparece como etiqueta no modal, não como campo para escolher.
    origem_da_compra = None
    origem_da_compra_tipo = ""
    if formulario is not None:
        demanda_pk = formulario.initial.get("demanda_origem") or (
            formulario.data.get("demanda_origem") if formulario.is_bound else None
        )
        manutencao_pk = formulario.initial.get("manutencao_origem") or (
            formulario.data.get("manutencao_origem") if formulario.is_bound else None
        )
        if demanda_pk:
            origem_da_compra = (
                Demanda.objects.filter(pk=demanda_pk).values_list("titulo", flat=True).first()
            )
            origem_da_compra_tipo = "demanda"
        elif manutencao_pk:
            origem_da_compra = (
                Manutencao.objects.filter(pk=manutencao_pk)
                .values_list("titulo", flat=True)
                .first()
            )
            origem_da_compra_tipo = "manutencao"
    # Os fornecedores que mais aparecem nas compras: um toque para escolher.
    fornecedores_frequentes = list(
        Fornecedor.objects.filter(
            condominio__in=condominios, ativo=True, compras__isnull=False
        )
        .annotate(vezes=Count("compras"))
        .order_by("-vezes", "nome_razao_social")[:3]
    )

    contexto = {
        "origem_da_compra": origem_da_compra,
        "origem_da_compra_tipo": origem_da_compra_tipo,
        "fornecedores_frequentes": fornecedores_frequentes,
        "compras": [
            _compra_para_linha(compra, request.user) for compra in pagina_compras
        ],
        "pagina_compras": pagina_compras,
        "filtros": filtros,
        "filtros_ativos": tem_filtros(filtros),
        "total": pagina_compras.paginator.count,
        "pode_criar": pode_criar,
        "formulario_compra": formulario,
        "modal_aberto": modal or request.GET.get("abrir"),
        "mostrar_condominio": condominios.count() > 1,
        "chips": chips,
        "aba_canceladas": aba_canceladas,
        "chip_ativo": chip,
        "pessoas_reembolso": (
            get_user_model()
            .objects.filter(
                is_active=True,
                acessos_condominio__condominio__in=condominios,
                acessos_condominio__ativo=True,
            )
            .distinct()
            .order_by("full_name", "email")
        ),
    }
    return render(request, "pages/compras/listagem.html", contexto, status=status)


def _render_compra_detalhe(
    request,
    compra,
    *,
    formulario_compra=None,
    formulario_confirmacao=None,
    formulario_linha=None,
    formulario_reembolso=None,
    linha_em_edicao=None,
    modal=None,
    status=200,
):
    """Monta a pÃ¡gina da compra com o que esta pessoa pode fazer com ela."""
    pode_editar = pode_editar_compra(request.user, compra)
    pode_confirmar = pode_confirmar_compra(request.user, compra)
    pode_cancelar = pode_cancelar_compra(request.user, compra)

    if (
        (modal == "editar" and not pode_editar)
        or (modal == "linha" and not pode_editar)
        or (modal == "confirmar" and not pode_confirmar)
        or (modal == "cancelar" and not pode_cancelar)
    ):
        modal = None

    contexto = {
        "compra": _compra_para_detalhe(compra),
        "linhas": [_linha_para_tela(linha) for linha in compra.itens.all()],
        "documentos_compra": _documentos_para_tela(compra),
        "sugestoes_compra": _sugestoes_da_compra(compra),
        "itens_estoque_disponiveis": list(
            ItemEstoque.objects.do_condominio(compra.condominio).ativos()
        ),
        "movimentos": _movimentos_da_compra(compra),
        "pode_editar": pode_editar,
        "pode_confirmar": pode_confirmar,
        "pode_cancelar": pode_cancelar,
        "formulario_compra": formulario_compra
        or CompraForm(
            condominio=compra.condominio,
            compra=compra,
            initial=_iniciais_revisao_compra(compra),
        ),
        "formulario_confirmacao": formulario_confirmacao
        or CompraForm(
            condominio=compra.condominio,
            compra=compra,
            initial=_iniciais_revisao_compra(compra),
            prefix="confirmar",
        ),
        "formulario_reembolso": formulario_reembolso
        or ReembolsoCompraForm(
            condominio=compra.condominio,
            total=compra.total_calculado(),
            initial={
                "paguei_com_meu_dinheiro": compra.precisa_reembolso,
                "reembolso_para": compra.reembolso_para_id,
                "valor_reembolso": (
                    compra.valor_reembolso if compra.precisa_reembolso else ""
                ),
                "observacao_reembolso": compra.observacao_reembolso,
            },
        ),
        "total_compra_bruto": compra.total_calculado(),
        "formulario_documento": ImportarCompraForm(
            condominios=Condominio.objects.filter(pk=compra.condominio_id)
        ),
        "pode_registrar_reembolso": pode_registrar_reembolso(
            request.user, compra
        ),
        "formulario_linha": formulario_linha
        or ItemCompraForm(
            condominio=compra.condominio,
            linha=linha_em_edicao,
            initial=_iniciais_da_linha(linha_em_edicao),
        ),
        "linha_em_edicao": linha_em_edicao,
        "modal_aberto": modal,
    }
    return render(request, "pages/compras/detalhe.html", contexto, status=status)


def _iniciais_revisao_compra(compra):
    """Prioriza valores jÃ¡ revisados; senÃ£o oferece sugestÃµes sem gravÃ¡-las."""
    iniciais = _iniciais_da_compra(compra)
    documento = compra.documentos.order_by("-criado_em").first()
    sugestoes = (documento.dados_extraidos or {}) if documento else {}
    if compra.data_compra is None and sugestoes.get("data_compra"):
        iniciais["data_compra"] = sugestoes.get("data_compra") or ""
    # A nota não trouxe data: a sugestão passa a ser a do envio do arquivo, e o
    # rótulo "confira" avisa que essa data não saiu do documento.
    if (
        compra.data_compra is None
        and not iniciais.get("data_compra")
        and documento is not None
        and documento.criado_em is not None
    ):
        iniciais["data_compra"] = documento.criado_em.date().isoformat()
    if compra.fornecedor_id is None:
        cnpj = "".join(
            caractere
            for caractere in str(sugestoes.get("cnpj") or "")
            if caractere.isdigit()
        )
        fornecedor = next(
            (
                candidato
                for candidato in Fornecedor.objects.filter(
                    condominio=compra.condominio,
                    ativo=True,
                )
                if candidato.documento == cnpj and cnpj
            ),
            None,
        )
        if fornecedor:
            iniciais["fornecedor"] = fornecedor.pk
    if not iniciais["forma_pagamento"]:
        iniciais["forma_pagamento"] = sugestoes.get("forma_pagamento") or ""
    if not iniciais["numero_documento"] and sugestoes.get("numero_documento"):
        iniciais["numero_documento"] = sugestoes.get("numero_documento") or ""
    # O valor lido da nota chega no formato em que se lê no Brasil; sem a
    # leitura, o campo fica em branco para a gestão digitar.
    if not iniciais.get("valor_total"):
        total = sugestoes.get("valor_total")
        if total not in (None, ""):
            try:
                iniciais["valor_total"] = number_format(
                    Decimal(str(total)), decimal_pos=2, force_grouping=True
                )
            except (InvalidOperation, ValueError):
                iniciais["valor_total"] = ""
    # A observação da compra nascida de uma demanda é o título dela.
    if compra.demanda_origem_id and not iniciais.get("observacao"):
        iniciais["observacao"] = compra.demanda_origem.titulo
    return iniciais


def _documentos_para_tela(compra):
    """Monta as sugestÃµes com opÃ§Ãµes reais do catÃ¡logo do mesmo condomÃ­nio."""
    documentos = []
    itens_catalogo = list(
        ItemEstoque.objects.do_condominio(compra.condominio).ativos()
    )
    for documento in compra.documentos.all():
        dados = documento.dados_extraidos or {}
        propostas = []
        for indice, proposta_original in enumerate(dados.get("itens", [])):
            proposta = dict(proposta_original)
            escolhido_id = proposta.get("item_estoque_sugerido")
            escolhido = next(
                (
                    item
                    for item in itens_catalogo
                    if str(item.pk) == str(escolhido_id)
                ),
                None,
            )
            candidatos_ids = set(proposta.get("item_estoque_candidatos", []))
            formulario_linha = ItemCompraForm(
                condominio=compra.condominio,
                initial={
                    "descricao": proposta.get("descricao", ""),
                    "quantidade": proposta.get("quantidade") or "1",
                    "valor_unitario": proposta.get("valor_unitario") or "",
                    "unidade": proposta.get("unidade") or "unidade",
                    "destino": DestinoDoItem.ESTOQUE,
                    "item_estoque": escolhido.pk if escolhido else "",
                },
            )
            propostas.append(
                {
                    **proposta,
                    "indice": indice,
                    "item_escolhido": escolhido,
                    "formulario_linha": formulario_linha,
                    "candidatos": [
                        item
                        for item in itens_catalogo
                        if str(item.pk) in candidatos_ids
                    ],
                    "quantidade_inicial": proposta.get("quantidade") or "1",
                    "unitario_inicial": proposta.get("valor_unitario") or "",
                    "ja_incluido": bool(proposta.get("item_compra_id")),
                }
            )
        total = dados.get("valor_total")
        documentos.append(
            {
                "registro": documento,
                "sugestoes": dados,
                "itens": propostas,
                "pendentes": sum(
                    1 for proposta in propostas if not proposta["ja_incluido"]
                ),
                "erro": documento.erro_leitura,
                "total_sugerido": (
                    _dinheiro(Decimal(str(total))) if total not in (None, "") else ""
                ),
            }
        )
    return documentos


def _itens_filtrados(condominios, filtros):
    """Aplica os filtros essenciais e devolve os itens com o saldo anotado."""
    queryset = ItemEstoque.objects.filter(condominio__in=condominios).com_saldo()
    ordenacao = ["nome"]

    if filtros.is_valid():
        dados = filtros.cleaned_data
        if dados["condominio"]:
            queryset = queryset.filter(condominio=dados["condominio"])
        if dados["busca"]:
            queryset = queryset.buscar(dados["busca"])

        situacao = dados["situacao"]
        if situacao == "abaixo":
            queryset = queryset.abaixo_do_minimo()
        elif situacao == "zerados":
            queryset = queryset.zerados()
        elif situacao == "criticos":
            queryset = queryset.criticos()
        elif situacao == "sem_minimo":
            queryset = queryset.sem_minimo()
            # O crítico ainda sem mínimo é o que mais pede decisão: fica no topo.
            ordenacao = ["-item_critico", "nome"]

    return queryset.filter(ativo=True).order_by(*ordenacao)


def _compras_filtradas(condominios, filtros, chip=""):
    """Aplica os filtros essenciais e devolve as compras com o total anotado.

    Fornecedor, condomínio, itens e documentos vêm já carregados: o título de
    cada linha usa a leitura guardada e o resumo usa o primeiro item, e nenhum
    dos dois pode virar uma consulta por compra na lista.

    A lista principal não mostra as canceladas: elas vivem na aba própria. Só o
    recorte "canceladas" as traz de volta.
    """
    from apps.balancos.models import VinculoDePagamento

    queryset = (
        Compra.objects.filter(condominio__in=condominios)
        .com_total()
        .select_related("fornecedor", "condominio")
        .prefetch_related(
            Prefetch(
                "documentos",
                queryset=DocumentoCompra.objects.order_by("-criado_em"),
                to_attr="documentos_ordenados",
            ),
            Prefetch(
                "vinculos_de_pagamento",
                queryset=VinculoDePagamento.objects.select_related("balanco"),
                to_attr="vinculos_de_balancete",
            ),
            "itens",
        )
    )

    if chip == "canceladas":
        queryset = queryset.filter(status=StatusCompra.CANCELADA)
    else:
        queryset = queryset.exclude(status=StatusCompra.CANCELADA)

    if filtros.is_valid():
        dados = filtros.cleaned_data
        if dados["condominio"]:
            queryset = queryset.filter(condominio=dados["condominio"])
        if dados["status"]:
            queryset = queryset.filter(status=dados["status"])
        if dados["fornecedor"]:
            queryset = queryset.filter(fornecedor=dados["fornecedor"])
        if dados["busca"]:
            queryset = queryset.buscar(dados["busca"])

    return queryset.recentes()


# Os recortes que a gestão olha primeiro na lista de compras.
CHIPS_DE_COMPRAS = ("revisao", "balancete", "lancadas", "canceladas")


def _chip_da_listagem(request) -> str:
    """O chip ativo, só se ele existir. Um valor estranho não muda a lista."""
    chip = request.GET.get("chip")
    return chip if chip in CHIPS_DE_COMPRAS else ""


def _compras_do_chip(queryset, chip):
    """Aplica o recorte do chip escolhido sobre a lista já filtrada."""
    if chip == "revisao":
        return queryset.filter(status=StatusCompra.RASCUNHO)
    if chip == "balancete":
        return queryset.filter(origem=OrigemCompra.BALANCETE)
    if chip == "lancadas":
        return queryset.filter(origem__in=(OrigemCompra.TELA, OrigemCompra.NOTA))
    return queryset


def _chips_da_listagem(request, condominios, chip_ativo):
    """Os recortes da lista, com o total de cada um e o link que os aplica.

    "Em revisão" vem primeiro e só aparece quando há o que revisar. "Canceladas"
    é a aba à parte: sai da lista principal, mas continua a um toque de distância.
    """
    base = Compra.objects.filter(condominio__in=condominios)
    # A lista principal não mostra as canceladas: os contadores dela também não
    # as contam. Só a aba "Canceladas" olha para elas.
    ativas = base.exclude(status=StatusCompra.CANCELADA)
    definicao = (
        (
            "revisao",
            "Em revisão",
            "bx-edit",
            "muted",
            ativas.filter(status=StatusCompra.RASCUNHO).count(),
            True,
        ),
        (
            "balancete",
            "Do balancete",
            "bx-spreadsheet",
            "primary",
            ativas.filter(origem=OrigemCompra.BALANCETE).count(),
            True,
        ),
        (
            "lancadas",
            "Lançadas",
            "bx-receipt",
            "success",
            ativas.filter(origem__in=(OrigemCompra.TELA, OrigemCompra.NOTA)).count(),
            True,
        ),
        (
            "canceladas",
            "Canceladas",
            "bx-x-circle",
            "danger",
            base.filter(status=StatusCompra.CANCELADA).count(),
            False,
        ),
    )

    def montar(chave, titulo, icone, tom, total):
        return {
            "chave": chave,
            "titulo": titulo,
            "icone": icone,
            "tom": tom,
            "total": total,
            "ativo": chave == chip_ativo,
            "url": _url_do_chip(request, chave, chip_ativo),
        }

    chips = []
    aba_canceladas = None
    for chave, titulo, icone, tom, total, na_lista in definicao:
        item = montar(chave, titulo, icone, tom, total)
        if not na_lista:
            aba_canceladas = item
        elif chave != "revisao" or total:
            chips.append(item)
    return chips, aba_canceladas


def _url_do_chip(request, chave, chip_ativo) -> str:
    """O link do chip, preservando os filtros já aplicados na lista."""
    parametros = request.GET.copy()
    parametros.pop("page", None)
    if chave == chip_ativo:
        parametros.pop("chip", None)
    else:
        parametros["chip"] = chave
    consulta = parametros.urlencode()
    return f"?{consulta}" if consulta else "?"


# Os recortes que a gestão olha primeiro na lista de itens.
CHIPS_DE_ITENS = ("abaixo", "zerados", "sem_contagem")

ITENS_NA_TELA = (
    ("abaixo", {"titulo": "Abaixo do mínimo", "icone": "bx-error-circle", "tom": "warning"}),
    ("zerados", {"titulo": "Zerados", "icone": "bx-package", "tom": "danger"}),
    ("sem_contagem", {"titulo": "Sem contagem há 90 dias", "icone": "bx-time-five", "tom": "muted"}),
)


def _chip_dos_itens(request) -> str:
    """O chip ativo, só se ele existir. Um valor estranho não muda a lista."""
    chip = (request.GET.get("chip") or "").strip().lower()
    return chip if chip in CHIPS_DE_ITENS else ""


def _recorte_do_item(queryset, chip):
    """Aplica o recorte do chip escolhido sobre a lista já filtrada.

    O saldo já vem anotado por ``_itens_filtrados`` — o recorte lê o mesmo
    número que a linha mostra. "Sem contagem" é o item que não recebeu ajuste de
    contagem nos últimos 90 dias.
    """
    if chip == "abaixo":
        return queryset.filter(estoque_minimo__gt=0, saldo__lt=F("estoque_minimo"))
    if chip == "zerados":
        return queryset.filter(saldo__lte=0)
    if chip == "sem_contagem":
        limite = timezone.now() - timedelta(days=90)
        return queryset.filter(
            ~Exists(
                MovimentacaoEstoque.objects.filter(
                    item=OuterRef("pk"),
                    tipo__in=(
                        TipoMovimentacaoEstoque.AJUSTE_ENTRADA,
                        TipoMovimentacaoEstoque.AJUSTE_SAIDA,
                    ),
                    criado_em__gte=limite,
                )
            )
        )
    return queryset


def _chips_dos_itens(request, base, chip_ativo) -> list[dict]:
    """Os três recortes dos itens, com o total de cada um e o link que os aplica."""
    chips = []
    for chave, tela in ITENS_NA_TELA:
        ativo = chave == chip_ativo
        chips.append(
            {
                "chave": chave,
                "titulo": tela["titulo"],
                "icone": tela["icone"],
                "tom": tela["tom"],
                "total": _recorte_do_item(base, chave).count(),
                "ativo": ativo,
                "url": _url_do_chip(request, chave, chip_ativo),
            }
        )
    return chips


def _pode_retirar_para_alguma(usuario, manutencoes, item) -> bool:
    """Diz se hÃ¡ alguma manutenÃ§Ã£o alcanÃ§Ã¡vel para a retirada deste item."""
    return any(
        pode_registrar_saida_para_manutencao(usuario, manutencao, item)
        for manutencao in manutencoes[:20]
    )


# -- TraduÃ§Ã£o para a tela -------------------------------------------------------


def _iniciais_do_item(item) -> dict:
    """O que o formulÃ¡rio jÃ¡ deve trazer quando o item Ã© aberto para ediÃ§Ã£o."""
    return {
        "nome": item.nome,
        "categoria_texto": item.categoria_texto,
        "unidade": item.unidade,
        "local_armazenamento": item.local_armazenamento_id,
        "estoque_minimo": item.estoque_minimo,
        "item_critico": item.item_critico,
        "controla_validade": item.controla_validade,
        "descricao": item.descricao,
    }


def _iniciais_da_compra(compra) -> dict:
    """O que o formulÃ¡rio jÃ¡ deve trazer quando a compra Ã© aberta para ediÃ§Ã£o."""
    return {
        "data_compra": compra.data_compra,
        "fornecedor": compra.fornecedor_id,
        "forma_pagamento": compra.forma_pagamento,
        "numero_documento": compra.numero_documento,
        "manutencao_origem": compra.manutencao_origem_id,
        "demanda_origem": compra.demanda_origem_id,
        "observacao": compra.observacao,
    }


def _iniciais_da_linha(linha) -> dict:
    """O que o formulÃ¡rio jÃ¡ deve trazer quando uma linha Ã© aberta para ediÃ§Ã£o."""
    if linha is None:
        return {}
    return {
        "descricao": linha.descricao,
        "unidade": linha.unidade,
        "quantidade": linha.quantidade,
        "valor_unitario": linha.valor_unitario,
        "destino": linha.destino,
        "item_estoque": linha.item_estoque_id,
        "quantidade_uso_imediato": linha.quantidade_uso_imediato,
        "manutencao": linha.manutencao_id,
        "validade": linha.validade,
    }


def _nome_de(usuario) -> str:
    """O nome pelo qual a pessoa Ã© reconhecida na tela."""
    return (
        getattr(usuario, "full_name", "")
        or getattr(usuario, "email", "")
        or "Sem responsÃ¡vel"
    )


def _dinheiro(valor) -> str:
    """O dinheiro como a gestÃ£o o lÃª, ou a ausÃªncia dele."""
    if valor is None:
        return "Sem valor"
    return f"R$ {number_format(valor, decimal_pos=2, force_grouping=True)}"


def _quantidade(valor, unidade: str = "") -> str:
    """A quantidade como a gestÃ£o a lÃª, sem zeros Ã  direita sem sentido."""
    if valor is None:
        return ""
    numero = number_format(valor, decimal_pos=3, force_grouping=False)
    numero = numero.rstrip("0").rstrip(",") if "," in numero else numero
    return f"{numero} {unidade}".strip()


def _data_por_extenso(valor) -> str:
    """A data como a gestÃ£o a lÃª, ou a ausÃªncia dela."""
    return valor.strftime("%d/%m/%Y") if valor else "Sem data"


def _data_da_leitura(valor) -> str:
    """A data lida da nota (texto ISO ou date) como dd/mm/aaaa; vazio se ilegível."""
    if not valor:
        return ""
    if isinstance(valor, date):
        return valor.strftime("%d/%m/%Y")
    try:
        return date.fromisoformat(str(valor)).strftime("%d/%m/%Y")
    except ValueError:
        return ""


def _momento_por_extenso(momento) -> str:
    """O momento como a gestÃ£o o lÃª: hoje, ontem ou a data, com a hora."""
    if momento is None:
        return ""
    local = timezone.localtime(momento)
    hoje = timezone.localdate()
    dia = local.date()
    if dia == hoje:
        prefixo = "Hoje"
    elif dia == hoje - timezone.timedelta(days=1):
        prefixo = "Ontem"
    else:
        prefixo = local.strftime("%d/%m/%Y")
    return f"{prefixo} {local.strftime('%H:%M')}"


def _item_para_linha(item) -> dict:
    """O item como a linha da lista precisa dele: ao lado do que se espera ter."""
    return {
        "pk": item.pk,
        "nome": item.nome,
        "condominio": item.condominio.nome,
        "categoria": item.categoria_texto,
        "local": item.local_armazenamento.nome if item.local_armazenamento else "",
        "saldo": _quantidade(item.saldo, item.get_unidade_display().lower()),
        "saldo_bruto": item.saldo,
        "minimo": _quantidade(item.estoque_minimo, "") if item.estoque_minimo else "",
        "minimo_bruto": item.estoque_minimo,
        "situacao": SituacaoDoSaldo(item.situacao_do_saldo).label
        if item.situacao_do_saldo
        else "",
        "situacao_tom": TOM_POR_SALDO.get(item.situacao_do_saldo, "secondary"),
        "critico": item.item_critico,
        # Item ativo que ainda nasceu sem mínimo: a etiqueta amarela avisa que a
        # gestão precisa definir.
        "definir_minimo": item.ativo and not item.estoque_minimo,
        "unidade": item.get_unidade_display(),
        "ativo": item.ativo,
    }


def _ultima_compra_confirmada(item):
    """A linha da compra confirmada mais recente que repÃ´s este item.

    Responde quanto se pagou da Ãºltima vez. Ã‰ leitura derivada: o item nÃ£o
    guarda preÃ§o, e a compra ainda rascunho nÃ£o conta como fato.
    """
    return (
        ItemCompra.objects.filter(
            item_estoque=item, compra__status=StatusCompra.CONFIRMADA
        )
        .select_related("compra", "compra__fornecedor")
        .order_by("-compra__data_compra", "-criado_em")
        .first()
    )


def _item_para_detalhe(item) -> dict:
    """O item como a pÃ¡gina dele precisa: o cadastro, a leitura do saldo e o
    que se pagou por ele da Ãºltima vez."""
    dados = _item_para_linha(item)
    ultima = _ultima_compra_confirmada(item)
    dados.update(
        {
            "descricao": item.descricao,
            "controla_validade": item.controla_validade,
            "criado_por": _nome_de(item.criado_por),
            "criado_em": _momento_por_extenso(item.criado_em),
            "ultima_compra": _data_por_extenso(ultima.compra.data_compra)
            if ultima
            else "",
            "ultimo_fornecedor": (
                ultima.compra.fornecedor.nome_razao_social
                if ultima and ultima.compra.fornecedor
                else ""
            ),
            "ultimo_custo": _dinheiro(ultima.valor_unitario) if ultima else "",
        }
    )
    return dados


def _movimentos_para_tela(item) -> list[dict]:
    """Os movimentos do item, do mais recente para o mais antigo."""
    movimentos = (
        item.movimentacoes.select_related("usuario", "manutencao", "compra_item__compra")
        .order_by("-criado_em")[:LIMITE_DE_MOVIMENTOS_NA_FICHA]
    )
    return [_movimento_para_tela(movimento, item) for movimento in movimentos]


def _movimento_para_tela(movimento, item) -> dict:
    """O movimento como a tela o lÃª: o que aconteceu, quanto e por quÃª."""
    origem = ""
    if movimento.manutencao_id:
        origem = f"ManutenÃ§Ã£o Â· {movimento.manutencao.titulo}"
    elif movimento.compra_item_id:
        origem = f"Compra Â· {_data_por_extenso(movimento.compra_item.compra.data_compra)}"

    return {
        "quando": _momento_por_extenso(movimento.criado_em),
        "tipo": movimento.get_tipo_display(),
        "entrada": movimento.soma_ao_saldo,
        "quantidade": _quantidade(
            movimento.quantidade, item.get_unidade_display().lower()
        ),
        "origem": origem,
        "motivo": movimento.motivo,
        "quem": _nome_de(movimento.usuario),
    }


def _resumo_da_compra(compra) -> str:
    """O que a compra é, em uma linha: fornecedor, primeiro item ou observação."""
    if compra.fornecedor_id:
        return compra.fornecedor.nome_razao_social
    itens = list(compra.itens.all())
    if itens:
        return itens[0].descricao
    observacao = (compra.observacao or "").strip()
    if observacao:
        return observacao
    return "Rascunho sem dados"


def _leitura_guardada(compra) -> dict:
    """A leitura mais recente da compra, sem consultar de novo quando já veio.

    A lista carrega os documentos num prefetch (``documentos_ordenados``). Onde
    não há prefetch — a página da compra —, a busca é a de sempre.
    """
    documentos = getattr(compra, "documentos_ordenados", None)
    if documentos is None:
        documentos = list(compra.documentos.order_by("-criado_em"))
    documento = documentos[0] if documentos else None
    return dict((documento.dados_extraidos or {}) if documento else {})


def _titulo_da_compra(compra, total=None) -> str:
    """O título da compra em uma linha: quem, quanto e quando.

    Enquanto é rascunho, vale o que a nota leu: o título mostra fornecedor,
    total e data lidos em vez de "Compra de Sem data" — a tela não parece vazia
    depois de uma leitura que já achou esses dados. Sem leitura, ele fica só
    "Compra · sem data". Nada aqui consulta por linha: os dados vêm da própria
    compra (já com fornecedor carregado) e da leitura guardada.
    """
    fornecedor = compra.fornecedor.nome_razao_social if compra.fornecedor_id else ""
    if total is None:
        total = getattr(compra, "total", None)
    if total is None:
        total = compra.total_calculado()
    total = _dinheiro(total) if total else ""
    if compra.origem == OrigemCompra.BALANCETE and compra.competencia_balancete:
        # O dia do balancete é sempre o primeiro do mês: um dia deduzido. A
        # tela mostra o mês, sem fingir um dia de pagamento que ninguém disse.
        data = f"{compra.competencia_balancete:%m/%Y} (mês do balancete)"
    else:
        data = compra.data_compra.strftime("%d/%m/%Y") if compra.data_compra else ""

    if compra.status == StatusCompra.RASCUNHO and not (fornecedor and total and data):
        leitura = _leitura_guardada(compra)
        fornecedor = fornecedor or str(leitura.get("fornecedor") or "").strip()
        if not total:
            bruto = leitura.get("valor_total")
            if bruto not in (None, ""):
                total = _dinheiro(Decimal(str(bruto)))
        data = data or _data_da_leitura(leitura.get("data_compra"))

    partes = [fornecedor or "Compra"]
    if total:
        partes.append(total)
    partes.append(data or "sem data")
    return " · ".join(partes)


def _data_da_compra_na_tela(compra) -> str:
    """A data da compra como a tela a lê.

    Quando a compra veio do balancete, o dia é sempre o primeiro do mês — um
    dia que não foi informado, e sim deduzido. Nesse caso a tela mostra o mês do
    balancete, sem fingir um dia de pagamento que ninguém disse.
    """
    if compra.origem == OrigemCompra.BALANCETE and compra.competencia_balancete:
        return f"{compra.competencia_balancete:%m/%Y} (mês do balancete)"
    return _data_por_extenso(compra.data_compra)


def _origem_da_compra_na_tela(compra) -> dict:
    """Como a lista explica de onde a compra veio.

    "Do balancete" aponta para a tela do balancete, quando ela existe; "lida da
    nota" fica só na palavra. A compra lançada na tela não ganha etiqueta: é o
    caso comum e não precisa se explicar.
    """
    if compra.origem == OrigemCompra.BALANCETE:
        competencia = compra.competencia_balancete
        texto = (
            f"Do balancete de {competencia:%m/%Y}" if competencia else "Do balancete"
        )
        vinculo = _vinculo_de_balancete(compra)
        url = (
            reverse("balancos:balanco", args=[vinculo.balanco_id]) if vinculo else ""
        )
        return {"origem_texto": texto, "origem_icone": "bx-spreadsheet", "origem_url": url}
    if compra.origem == OrigemCompra.NOTA:
        return {"origem_texto": "Lida da nota", "origem_icone": "bx-receipt", "origem_url": ""}
    return {"origem_texto": "", "origem_icone": "", "origem_url": ""}


def _vinculo_de_balancete(compra):
    """O vínculo com a linha do balancete, usando o que já veio carregado."""
    vinculos = getattr(compra, "vinculos_de_balancete", None)
    if vinculos is not None:
        return vinculos[0] if vinculos else None
    return compra.vinculo_de_balancete


def _compra_para_linha(compra, usuario=None) -> dict:
    """A compra como a linha da lista precisa dela."""
    total = getattr(compra, "total", None)
    if total is None:
        total = compra.total_calculado()
    return {
        "pk": compra.pk,
        "data": _data_da_compra_na_tela(compra),
        "data_tooltip": (
            "Data do pagamento não informada no balancete"
            if compra.origem == OrigemCompra.BALANCETE and compra.competencia_balancete
            else ""
        ),
        "resumo": _resumo_da_compra(compra),
        "titulo": _titulo_da_compra(compra, total),
        "condominio": compra.condominio.nome,
        "fornecedor": (
            compra.fornecedor.nome_razao_social if compra.fornecedor else "Sem fornecedor"
        ),
        "documento": compra.numero_documento,
        "total": _dinheiro(total),
        "status": compra.get_status_display(),
        "status_valor": compra.status,
        "status_tom": TOM_POR_STATUS_COMPRA.get(compra.status, "secondary"),
        "origem": compra.origem,
        **_origem_da_compra_na_tela(compra),
        "pode_cancelar": usuario is not None and pode_cancelar_compra(usuario, compra),
        "pode_excluir": usuario is not None and pode_excluir_compra(usuario, compra),
        "pode_marcar_reembolso": usuario is not None
        and pode_marcar_reembolso(usuario, compra),
        "pode_pagar_reembolso": usuario is not None
        and pode_registrar_reembolso(usuario, compra),
    }


def _compra_para_detalhe(compra) -> dict:
    """A compra como a pÃ¡gina dela precisa: o cabeÃ§alho e o total."""
    dados = _compra_para_linha(compra)
    dados.update(
        {
            "observacao": compra.observacao,
            "manutencao_origem": (
                compra.manutencao_origem.titulo if compra.manutencao_origem_id else ""
            ),
            "manutencao_origem_pk": compra.manutencao_origem_id,
            "demanda_origem": (
                compra.demanda_origem.titulo if compra.demanda_origem_id else ""
            ),
            "demanda_origem_pk": compra.demanda_origem_id,
            "origem_arquivo": _arquivo_da_nota(compra),
            "confirmada_em": _momento_por_extenso(compra.confirmada_em),
            "criado_por": _nome_de(compra.criado_por),
            "criado_em": _momento_por_extenso(compra.criado_em),
            "forma_pagamento": compra.forma_pagamento,
            "comprada_por_outra_pessoa": compra.comprada_por_outra_pessoa,
            "precisa_reembolso": compra.precisa_reembolso,
            "reembolso_para": (
                _nome_de(compra.reembolso_para) if compra.reembolso_para_id else ""
            ),
            "valor_reembolso": (
                _dinheiro(compra.valor_reembolso) if compra.valor_reembolso else ""
            ),
            "observacao_reembolso": compra.observacao_reembolso,
            "status_reembolso": compra.get_status_reembolso_display()
            if compra.status_reembolso
            else "",
            "reembolsado_em": _momento_por_extenso(compra.reembolsado_em),
            "tem_fornecedor": compra.fornecedor_id is not None,
            "tem_data": compra.data_compra is not None,
            "tem_total": bool(compra.total_calculado()),
        }
    )
    return dados


def _arquivo_da_nota(compra) -> str:
    """O nome do arquivo da nota, quando a compra veio dela.

    A compra "lida da nota" tem o arquivo anexado; o nome dele é o que diz de
    qual documento a compra nasceu. Lançada na tela ou vinda do balancete, não
    há arquivo de nota a citar.
    """
    if compra.origem != OrigemCompra.NOTA:
        return ""
    documento = compra.documentos.order_by("-criado_em").first()
    return documento.nome_original if documento else ""


def _linha_para_tela(linha) -> dict:
    """A linha da compra como a tela a lÃª: o que Ã©, quanto e para onde vai."""
    return {
        "pk": linha.pk,
        "descricao": linha.descricao,
        "item": linha.item_estoque.nome if linha.item_estoque else "",
        "unidade": linha.get_unidade_display(),
        "quantidade": _quantidade(linha.quantidade),
        "valor_unitario": _dinheiro(linha.valor_unitario),
        "valor_total": _dinheiro(linha.valor_total),
        "destino": linha.get_destino_display(),
        "destino_tom": TOM_POR_DESTINO.get(linha.destino, "secondary"),
        "vai_para_estoque": _quantidade(linha.quantidade_que_vai_para_o_estoque),
        "consumo_imediato": _quantidade(linha.quantidade_uso_imediato),
        "manutencao": linha.manutencao.titulo if linha.manutencao_id else "",
        "validade": _data_por_extenso(linha.validade) if linha.validade else "",
    }


def _movimentos_da_compra(compra) -> list[dict]:
    """O que esta compra movimentou, quando jÃ¡ foi confirmada."""
    movimentos = []
    for linha in compra.itens.select_related("item_estoque"):
        for movimento in linha.movimentacoes.select_related("usuario", "item"):
            movimentos.append(
                {
                    "quando": _momento_por_extenso(movimento.criado_em),
                    "item": movimento.item.nome,
                    "quantidade": _quantidade(
                        movimento.quantidade,
                        movimento.item.get_unidade_display().lower(),
                    ),
                    "quem": _nome_de(movimento.usuario),
                }
            )
    return movimentos

