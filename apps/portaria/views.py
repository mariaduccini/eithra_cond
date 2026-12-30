"""Tela operacional da Portaria."""
import base64
import uuid
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import NON_FIELD_ERRORS, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.html import format_html
from django.views.decorators.http import require_POST

from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
from apps.comunidade import foto_morador
from apps.comunidade.models import (
    Pessoa,
    Unidade,
    Veiculo,
    VinculoPessoaUnidade,
)
from apps.condominios import logo
from apps.core import audio, texto
from apps.core.imagem import validar_imagem
from apps.core.paginacao import paginar_do_pedido
from apps.core.predio import fora_de_uso, sinais_acesos
from apps.demandas.models import Demanda
from apps.estoque.permissoes import pode_ver_estoque
from apps.governanca.constants import ItemDoRegimento
from apps.manutencoes.constants import TipoManutencao
from apps.manutencoes.models import Manutencao

from . import etiqueta, interpretacao, lista_impressa, numero_falado
from . import avisos
from . import leitura_print
from .predio_agora import leitura_do_predio
from .constants import (
    DIAS_DE_LEMBRETE_DA_ENCOMENDA,
    HORA_DE_ABERTURA,
    HORA_DE_FECHAMENTO,
    MINUTOS_DE_LEMBRETE_DO_DELIVERY,
    TIPOS_DE_ENTREGA,
    TRANSPORTADORA_CORREIOS,
    TRANSPORTADORA_DELIVERY,
    TRANSPORTADORA_OUTRA,
    TRANSPORTADORAS_DE_ENTREGA,
    ContextoAcessoPortaria,
    EventoAcessoPortaria,
    InstrucaoEntrega,
    IntencaoPortaria,
    MeioAutorizacaoPortaria,
    OrigemPortaria,
    StatusAutorizacaoPortaria,
    TipoAcessoPortaria,
    ValidadeAvisoPortaria,
)
from .ficha import ficha_da_unidade, liberacao_por_nome
from .forms import (
    TIPOS_DE_RESIDENTE,
    AutorizacaoPortariaForm,
    ChegadaNaoPrevistaForm,
    VerificarAutorizacaoForm,
)
from .fotos import (
    ErroDeFoto,
    guardar_foto,
    guardar_foto_da_retirada,
    limite_da_foto,
    validar_foto,
)
from .models import (
    AcessoPortaria,
    AutorizacaoPortaria,
    ConsultaDaPortaria,
    HistoricoAcessoPortaria,
    LiberacaoPermanente,
    PassagemDeTurno,
    PedidoDeEntradaPorEmail,
)
from .pedido_de_entrada import confirmar_pedido, recusar_pedido
from .permissoes import (
    condominios_para_ver,
    pode_avisar_a_portaria,
    pode_imprimir_a_lista,
    pode_operar_portaria,
    pode_ver_consultas,
    pode_ver_passagens,
    pode_ver_pedidos_por_email,
    pode_ver_portaria,
)
from .services import (
    ErroDePortaria,
    avisar_portaria,
    buscar_na_portaria,
    copia_offline,
    empresas_conhecidas,
    entregar_turno,
    ha_quantos_dias,
    inicio_do_resumo,
    passagem_pendente,
    receber_turno,
    registrar_aviso_de_servico,
    registrar_aviso_whatsapp,
    registrar_chegada,
    registrar_chegada_com_resultado,
    registrar_consulta,
    registrar_esperado,
    registrar_retirada,
    registrar_saida,
    resumo_da_portaria,
    resumo_do_turno,
    sugestao_de_aviso,
    unidades_para_a_lista,
    verificar_autorizacao,
)

# O que faz a linha do acesso dizer "Avisado às HH:MM": o aviso de encomenda e o
# de chegada de um serviço agendado — os dois abertos na entrada. O de saída é
# contado à parte, porque a linha já saiu de "Aqui agora".
EVENTOS_DE_AVISO_ABERTO = (
    EventoAcessoPortaria.AVISO_WHATSAPP,
    EventoAcessoPortaria.AVISO_ENTRADA,
)


@login_required
def painel(request):
    return _render_painel(request)


@login_required
def predio_agora(request):
    """O prédio agora: quem está dentro, quem se espera e o que está parado.

    A aba da Portaria pede o JSON (``?formato=json``) e se refaz por conta
    própria a cada minuto; sem o parâmetro, a mesma leitura volta em HTML, para
    quem abrir o endereço direto. Quem opera a portaria e quem gerencia o
    condomínio leem; morador e operacional não têm este desenho.
    """
    condominio = _condominio_para_operar(request)
    leitura = leitura_do_predio(condominio)
    if request.GET.get("formato") == "json":
        return JsonResponse(leitura, json_dumps_params={"ensure_ascii": False})
    parados = leitura["resumo"]["fora_de_uso"]
    return render(
        request,
        "pages/portaria/_predio_agora.html",
        {
            **_base_da_pagina(request),
            "leitura": leitura,
            "fora_de_uso": parados,
            "sinais_acesos": {item["sinal"] for item in parados},
            "locais_do_desenho": _locais_do_desenho(condominio),
        },
    )


@login_required
def buscar_autorizador(request):
    """Quem pode autorizar uma entrada, procurado pelo nome ou pelo apartamento.

    A portaria não escolhe entre procurar pessoa ou unidade: quem responde por
    uma unidade responde pelo apartamento dela, e é o mesmo par nos dois
    sentidos. A tela só precisa de uma pergunta.
    """
    condominio = _condominio_para_operar(request)
    termo = (request.GET.get("q") or "").strip()
    unidades, pessoas, sugestao = _autorizadores(condominio, termo)
    return render(
        request,
        "pages/portaria/_autorizador.html",
        {
            "termo": termo,
            "unidades": unidades,
            "pessoas": pessoas,
            "sugestao": sugestao,
        },
    )


@login_required
def buscar_portaria(request):
    """A busca da portaria: o condomínio responde numa lista só.

    Quem opera não escolhe entre procurar pessoa, apartamento, placa ou
    empresa: digita o que sabe e a tela diz o que existe. É a mesma pergunta do
    registro de chegada, com tudo o que o condomínio guarda como resposta.
    """
    condominio = _condominio_para_operar(request)
    termo = (request.GET.get("q") or "").strip()
    return render(
        request,
        "pages/portaria/_busca.html",
        {"termo": termo, "resultados": _resultados_da_portaria(condominio, termo)},
    )


# -- A tela da portaria no celular -------------------------------------------


@login_required
def tela(request):
    """A consulta da guarita, num celular só, com tudo o que a portaria precisa.

    Quem opera a portaria entra direto aqui: digita o que sabe, a tela responde
    enquanto digita e, abaixo, mostra o que muda o turno — os avisos, quem
    chega, o que está parado, as obras, os recados aos moradores e os telefones.
    As telas de registro (registrar chegada, Aqui agora) continuam à mão, pelos
    ícones do alto. Nada disto autoriza: a permissão é conferida a cada
    requisição, e os dados mostrados são só os que a portaria pode ver.
    """
    condominio = _condominio_para_operar(request)
    base = _base_da_pagina(request)
    return render(
        request,
        "pages/portaria/tela.html",
        {
            **base,
            "resumo": resumo_da_portaria(condominio, base["agora"]),
            "pode_avisar": pode_avisar_a_portaria(request.user, condominio),
            "pode_imprimir": pode_imprimir_a_lista(request.user, condominio),
            "pode_ver_consultas": pode_ver_consultas(request.user, condominio),
            "pode_ver_pedidos_email": pode_ver_pedidos_por_email(
                request.user, condominio
            ),
            "url_busca": reverse("portaria:buscar_celular"),
            "url_resumo": reverse("portaria:resumo"),
            "url_offline": reverse("portaria:copia_offline"),
            "url_painel": reverse("portaria:painel"),
            "url_predio": reverse("portaria:predio_agora"),
        },
    )


@login_required
def buscar_no_celular(request):
    """A busca da tela da guarita, em JSON, ao vivo enquanto a pessoa digita.

    A partir de dois caracteres a resposta é a mesma do domínio — por unidade,
    por nome ou por placa — sem CPF, e-mail, valores ou observação interna, e
    com o telefone só quando o cadastro o autoriza. Cada busca real fica
    registrada para a síndica ler depois.
    """
    condominio = _condominio_para_operar(request)
    termo = (request.GET.get("q") or "").strip()
    resultado = buscar_na_portaria(condominio, termo)
    total = (
        len(resultado["unidades"])
        + len(resultado["pessoas"])
        + len(resultado["veiculos"])
    )
    if len(texto.normalizar(termo)) >= 2:
        registrar_consulta(
            condominio=condominio,
            usuario=request.user,
            termo=termo,
            resultados=total,
        )
    resultado["total"] = total
    return JsonResponse(resultado, json_dumps_params={"ensure_ascii": False})


@login_required
def resumo(request):
    """As seções da tela da guarita, prontas para a tela se refazer sozinha.

    A cada cinco minutos, e toda vez que a aba volta à frente, o celular pede
    este pedaço de volta: o que muda o turno — avisos, autorizados, chegadas,
    o que está parado, obras, recados e telefones. A renderização é a mesma da
    primeira carga, para não haver duas verdades sobre o que a tela mostra.
    """
    condominio = _condominio_para_operar(request)
    return render(
        request,
        "pages/portaria/_resumo.html",
        {
            "resumo": resumo_da_portaria(condominio),
            "condominio_atual": condominio,
            "pode_ver_pedidos_email": pode_ver_pedidos_por_email(
                request.user, condominio
            ),
        },
    )


@login_required
def copia_para_offline(request):
    """A cópia mínima que o celular da guarita guarda para trabalhar sem rede."""
    condominio = _condominio_para_operar(request)
    return JsonResponse(
        copia_offline(condominio), json_dumps_params={"ensure_ascii": False}
    )


@login_required
@require_POST
def avisar_a_portaria(request):
    """Registra um aviso à portaria, a partir de uma demanda ou de uma manutenção.

    Quem responde pelo condomínio ou supervisiona escreve o recado; ele aparece
    no topo da tela da guarita e, quando há e-mail configurado, sai também por
    e-mail. A demanda ou a manutenção ganha a linha "Portaria avisada em ..." no
    histórico, e o aviso "Até resolver" some quando a origem é concluída.
    """
    condominio = _condominio_para_operar(request)
    if not pode_avisar_a_portaria(request.user, condominio):
        raise PermissionDenied("Esta pessoa não avisa a portaria deste condomínio.")
    demanda = _registro_do_aviso(Demanda, condominio, request.POST.get("demanda"))
    manutencao = _registro_do_aviso(
        Manutencao, condominio, request.POST.get("manutencao")
    )
    texto = (request.POST.get("texto") or "").strip()
    titulo = (request.POST.get("titulo") or "").strip() or _titulo_do_aviso(texto)
    try:
        avisar_portaria(
            condominio=condominio,
            usuario=request.user,
            titulo=titulo,
            texto=texto,
            validade=(request.POST.get("validade") or "").strip(),
            demanda=demanda,
            manutencao=manutencao,
        )
    except ErroDePortaria as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Portaria avisada.")
    return redirect(_volta_do_aviso(request, condominio))


@login_required
def consultas(request):
    """O que a guarita procurou, quando e quantos resultados — leitura da síndica."""
    base = _base_da_pagina(request)
    condominio = base["condominio_atual"]
    if not pode_ver_consultas(request.user, condominio):
        raise PermissionDenied("Esta pessoa não lê as consultas da portaria.")
    lista = (
        ConsultaDaPortaria.objects.do_condominio(condominio)
        .dos_ultimos_dias(90)
        .select_related("usuario")
        .order_by("-criado_em")[:300]
    )
    return render(
        request, "pages/portaria/consultas.html", {**base, "consultas": lista}
    )


@login_required
def imprimir_lista(request):
    """A lista da portaria em PDF A4 — documento confidencial, só da gestão."""
    condominio = _condominio_para_operar(request)
    if not pode_imprimir_a_lista(request.user, condominio):
        raise PermissionDenied("Esta pessoa não imprime a lista da portaria.")
    conteudo = lista_impressa.desenhar_pdf(
        condominio=condominio,
        unidades=unidades_para_a_lista(condominio),
        agora=timezone.localtime(),
    )
    resposta = HttpResponse(conteudo, content_type="application/pdf")
    resposta["Content-Disposition"] = 'inline; filename="lista-da-portaria.pdf"'
    return resposta


def _registro_do_aviso(modelo, condominio, valor):
    """O registro citado pelo aviso, se ele é mesmo deste condomínio."""
    if not valor or not _eh_uuid(valor):
        return None
    return modelo.objects.filter(pk=valor, condominio=condominio).first()


def _titulo_do_aviso(texto, limite: int = 120) -> str:
    """O título curto que o aviso à portaria ganha a partir do próprio texto.

    A tela escreve um recado só; o título é o começo dele — a primeira frase,
    ou o que couber no limite —, para o assunto do e-mail e o topo da tela da
    guarita dizerem o essencial sem repetir tudo.
    """
    texto = " ".join((texto or "").split())
    if not texto:
        return ""
    ponto = texto.find(".")
    if 0 < ponto <= limite:
        return texto[: ponto + 1]
    return texto[:limite].strip()


def _volta_do_aviso(request, condominio):
    """De volta para onde o aviso foi escrito, sem sair do próprio sistema."""
    proximo = (request.POST.get("proximo") or "").strip()
    if proximo.startswith("/") and not proximo.startswith("//"):
        return proximo
    return _destino("portaria:tela", condominio)


@login_required
def ficha_unidade(request, pk):
    """A ficha da unidade: o que a portaria precisa saber sem perguntar.

    Carregada pela busca, é leitura e não cadastro: quem vê a portaria pode
    lê-la, e nada aqui executa consequência por si.
    """
    condominios = _condominios_para_ver(request)
    condominio = _condominio_atual(request, condominios)
    if not pode_ver_portaria(request.user, condominio):
        raise PermissionDenied("Esta pessoa não vê a portaria deste condomínio.")
    unidade = _obter_ou_404(Unidade.objects.do_condominio(condominio), pk)
    return render(
        request,
        "pages/portaria/_ficha_unidade.html",
        {"unidade": unidade, "ficha": ficha_da_unidade(condominio, unidade)},
    )


@login_required
@require_POST
def criar_esperado(request):
    condominio = _condominio_para_operar(request)
    formulario = AutorizacaoPortariaForm(request.POST, condominio=condominio)
    if not formulario.is_valid():
        return _render_painel(
            request,
            formulario_esperado=formulario,
            modal="esperado",
            status=400,
        )
    try:
        registrar_esperado(
            condominio=condominio,
            usuario=request.user,
            dados=formulario.cleaned_data,
        )
    except ErroDePortaria as erro:
        formulario.add_error(None, str(erro))
        return _render_painel(
            request,
            formulario_esperado=formulario,
            modal="esperado",
            status=400,
        )
    messages.success(request, "Visita esperada registrada.")
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def criar_chegada_nao_prevista(request):
    condominio = _condominio_para_operar(request)
    formulario = ChegadaNaoPrevistaForm(request.POST, condominio=condominio)
    if not formulario.is_valid():
        return _render_painel(
            request,
            formulario_chegada=formulario,
            modal="chegada",
            status=400,
        )
    try:
        autorizacao, acesso = registrar_chegada_com_resultado(
            condominio=condominio,
            usuario=request.user,
            dados=formulario.cleaned_data,
        )
    except ErroDePortaria as erro:
        formulario.add_error(None, str(erro))
        return _render_painel(
            request,
            formulario_chegada=formulario,
            modal="chegada",
            status=400,
        )
    # A foto é evidência opcional da chegada, e a chegada já está registrada:
    # uma foto que o armazenamento recusar não desfaz o acesso nem trava a
    # portaria — a pessoa é avisada e o registro continua de pé.
    try:
        guardar_foto(acesso=acesso, arquivo=request.FILES.get("foto"))
    except ErroDeFoto as erro:
        messages.warning(request, str(erro))
    messages.success(request, _recado_do_resultado(autorizacao, acesso) + _recado_do_aviso(acesso))
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def chegou_encomenda(request):
    """Registra a encomenda em uma etapa só: a entrega, não a visita.

    O caminho curto da entrega: a etiqueta sugere o destino, o porteiro confere,
    e a chegada nasce como Correios ou Delivery conforme a transportadora — a
    autorização é presencial, porque quem entrega está no balcão agora. Só a
    unidade é obrigatória; o resto é atalho.

    Registrada a encomenda, a tela oferece o aviso ao morador: com um único
    destinatário elegível, o painel já volta pronto para abrir a conversa; com
    mais de um, a lista fica na linha da entrega; sem ninguém, a mensagem diz.
    """
    condominio = _condominio_para_operar(request)
    unidade = _unidade_da_encomenda(request, condominio)
    if unidade is None:
        return _render_painel(
            request,
            modal="chegou-encomenda",
            erro_encomenda="Escolha a unidade que recebe a encomenda.",
            status=400,
        )
    transportadora = _transportadora_da_encomenda(request)
    dados = {
        "unidade": unidade,
        "tipo_acesso": (
            TipoAcessoPortaria.CORREIOS
            if transportadora == TRANSPORTADORA_CORREIOS
            else TipoAcessoPortaria.DELIVERY
        ),
        "nome": _nome_da_encomenda(transportadora),
        # "Outra" não é transportadora: é a ausência dela. Guardar o rótulo
        # faria o recado ao morador dizer "Outra" como se fosse uma empresa.
        "empresa": "" if transportadora == TRANSPORTADORA_OUTRA else transportadora,
        "status": StatusAutorizacaoPortaria.AUTORIZADO,
        # O meio é o mesmo que a chegada não prevista já usa: a portaria é o
        # lugar onde o resultado foi obtido, e a entrega não inventa um meio
        # próprio só para caber no registro.
        "meio_autorizacao": MeioAutorizacaoPortaria.INTERFONE,
        "instrucao_entrega": _instrucao_da_encomenda(request),
    }
    try:
        _autorizacao, acesso = registrar_chegada_com_resultado(
            condominio=condominio, usuario=request.user, dados=dados
        )
    except ErroDePortaria as erro:
        return _render_painel(
            request,
            modal="chegou-encomenda",
            erro_encomenda=str(erro),
            status=400,
        )
    try:
        guardar_foto(acesso=acesso, arquivo=request.FILES.get("foto"))
    except ErroDeFoto as erro:
        messages.warning(request, str(erro))

    avisos, _sem_whatsapp = _avisos_da_entrega(acesso)
    sufixo_codigo = _sufixo_do_codigo(request, condominio, unidade)
    if not avisos:
        messages.success(
            request, "Encomenda registrada. Sem WhatsApp autorizado nesta unidade."
        )
        return redirect(f"{_destino('portaria:painel', condominio)}{sufixo_codigo}")
    if len(avisos) > 1:
        nomes = ", ".join(aviso["primeiro_nome"] for aviso in avisos)
        messages.success(
            request, f"Encomenda registrada. Avisar por WhatsApp: {nomes}."
        )
        return redirect(f"{_destino('portaria:painel', condominio)}{sufixo_codigo}")
    aviso = avisos[0]
    messages.success(
        request,
        f"Encomenda registrada. Avisando {aviso['primeiro_nome']} pelo WhatsApp.",
    )
    return redirect(
        f"{_destino('portaria:painel', condominio)}"
        f"&avisar={acesso.pk}&pessoa={aviso['pessoa_id']}{sufixo_codigo}"
    )


@login_required
@require_POST
def guardar_codigo_entrega(request):
    """Guarda o código de entrega no cadastro da pessoa.

    O código é da pessoa, e fica: na próxima encomenda a portaria já o mostra,
    em vez de perguntar de novo. Quem manda no código é o cadastro, não a tela.
    """
    condominio = _condominio_para_operar(request)
    pessoa_id = (request.POST.get("pessoa") or "").strip()
    codigo = (request.POST.get("codigo") or "").strip()[:10]
    pessoa = (
        Pessoa.objects.do_condominio(condominio).filter(pk=pessoa_id).first()
        if _eh_uuid(pessoa_id)
        else None
    )
    if pessoa is None or not codigo:
        messages.error(request, "Não foi possível guardar o código de entrega.")
        return redirect(_destino("portaria:painel", condominio))
    pessoa.codigo_entrega = codigo
    pessoa.save(update_fields=["codigo_entrega"])
    messages.success(request, f"Código de entrega de {pessoa} guardado.")
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def ler_print_portaria(request):
    """Lê o print ou o e-mail e devolve a proposta para a portaria conferir.

    Nada é gravado: a leitura é uma proposta, e quem confirma é quem opera. A
    imagem não fica no sistema — vai só na resposta, como dado embutido, para
    o porteiro ver ao lado do que foi lido. Sem IA local, a proposta volta
    vazia e o print continua ao lado, para preencher à mão.
    """
    condominio = _condominio_para_operar(request)
    try:
        conteudo, mime, texto = _print_ou_texto(request)
    except ErroDeFoto as erro:
        return render(
            request,
            "pages/portaria/_proposta_do_print.html",
            {"condominio": condominio, "erro": str(erro)},
            status=400,
        )
    lido = leitura_print.ler(conteudo, mime, texto) if (conteudo or texto) else None
    return render(
        request,
        "pages/portaria/_proposta_do_print.html",
        {
            "condominio": condominio,
            "proposta": leitura_print.normalizar(lido, condominio),
            "imagem": _imagem_data_url(conteudo, mime),
            "ia_local": lido is not None,
            "meio": "whatsapp" if conteudo else "email",
        },
    )


@login_required
@require_POST
def confirmar_print_portaria(request):
    """Confirma a proposta da leitura e executa o que ela descreve.

    O que a leitura propôs vira registro só aqui, com o toque de quem opera. A
    visita esperada usa o mesmo serviço do registro manual; o código vai para o
    cadastro da pessoa; a liberação é da gestão — pedida pela portaria, ela
    nasce como pendência para a gestão confirmar, nunca como liberação.
    """
    condominio = _condominio_para_operar(request)
    tipo = (request.POST.get("tipo") or "").strip()
    unidade = _unidade_da_proposta(request, condominio)
    try:
        if tipo in ("visita", "entrega"):
            _confirmar_proposta_como_esperado(request, condominio, unidade, tipo)
            messages.success(request, "Visita esperada registrada pela leitura.")
        elif tipo == "codigo":
            _confirmar_proposta_como_codigo(request, condominio, unidade)
            messages.success(request, "Código de entrega guardado no cadastro.")
        elif tipo == "liberacao":
            if _e_gestao(request.user, condominio):
                _confirmar_proposta_como_liberacao(request, condominio, unidade)
                messages.success(request, "Liberação permanente cadastrada.")
            else:
                _confirmar_proposta_como_pendencia(request, condominio, unidade)
                messages.success(
                    request, "Pedido enviado para a gestão confirmar a liberação."
                )
        else:
            messages.error(request, "A proposta não tem um tipo reconhecido.")
    except ErroDePortaria as erro:
        messages.error(request, str(erro))
    return redirect(_destino("portaria:painel", condominio))


def _print_ou_texto(request) -> tuple[bytes | None, str, str]:
    """O print (imagem) e o e-mail colado (texto), como vieram no pedido."""
    texto = (request.POST.get("texto") or "").strip()
    arquivo = request.FILES.get("print")
    if arquivo is None:
        return None, "", texto
    conteudo, mime, _extensao = validar_imagem(
        arquivo,
        limite_em_bytes=limite_da_foto(),
        erro=ErroDeFoto,
        sem_arquivo="Escolha o print ou cole o e-mail.",
        assunto="imagem",
    )
    return conteudo, mime, texto


def _imagem_data_url(conteudo: bytes | None, mime: str) -> str:
    """O print embutido na resposta. Não é guardado: só viaja de volta à tela."""
    if not conteudo:
        return ""
    return f"data:{mime};base64,{base64.b64encode(conteudo).decode()}"


def _unidade_da_proposta(request, condominio):
    valor = (request.POST.get("unidade") or "").strip()
    if _eh_uuid(valor):
        return Unidade.objects.do_condominio(condominio).filter(pk=valor).first()
    return None


def _e_gestao(usuario, condominio) -> bool:
    """Se quem está na tela é gestão — quem cadastra a liberação permanente."""
    from apps.comunidade.permissoes import pode_operar

    return pode_operar(usuario, condominio)


def _origem_da_proposta(request) -> str:
    """De onde o aviso veio: e-mail colado ou print de WhatsApp."""
    from .constants import OrigemPortaria

    meio = (request.POST.get("meio") or "").strip().lower()
    return (
        OrigemPortaria.EMAIL if meio == "email" else OrigemPortaria.PORTARIA_MANUAL
    )


def _confirmar_proposta_como_esperado(request, condominio, unidade, tipo):
    """A visita ou a entrega lida vira uma autorização esperada na portaria."""
    inicio, fim = _janela_da_proposta(request)
    dados = {
        "tipo_acesso": (
            TipoAcessoPortaria.VISITA
            if tipo == "visita"
            else TipoAcessoPortaria.DELIVERY
        ),
        "status": StatusAutorizacaoPortaria.AUTORIZADO,
        "nome": (request.POST.get("nome") or "").strip(),
        "empresa": (request.POST.get("empresa") or "").strip(),
        "autorizador_nome": (request.POST.get("quem_autorizou") or "").strip(),
        "unidade": unidade,
        "inicio_previsto": inicio,
        "fim_previsto": fim,
    }
    registrar_esperado(
        condominio=condominio,
        usuario=request.user,
        dados=dados,
        origem=_origem_da_proposta(request),
    )


def _janela_da_proposta(request) -> tuple[datetime, datetime]:
    """A janela de validade da visita lida: o dia e a hora do print, ou agora.

    O esperado nasce com o horário que o morador combinou; sem ele, vale a
    partir de agora por duas horas — o mesmo padrão do registro manual.
    """
    agora = timezone.localtime().replace(second=0, microsecond=0)
    dia = parse_date((request.POST.get("data") or "").strip())
    inicio = _hora_da_proposta(request.POST.get("hora_inicio"))
    fim = _hora_da_proposta(request.POST.get("hora_fim"))

    referencia = _em_dia(dia, inicio, agora) if (dia and inicio) else agora
    encerramento = _em_dia(dia, fim, referencia) if (dia and fim) else None
    if encerramento is None or encerramento <= referencia:
        encerramento = referencia + timedelta(hours=2)
    return referencia, encerramento


def _em_dia(dia, hora, padrao: datetime) -> datetime:
    if not dia or not hora:
        return padrao
    return timezone.make_aware(datetime.combine(dia, hora))


def _confirmar_proposta_como_codigo(request, condominio, unidade):
    """O código de entrega lido vai para o cadastro da pessoa da unidade."""
    codigo = (request.POST.get("codigo") or "").strip()[:10]
    if unidade is None or not codigo:
        raise ErroDePortaria("Falta a unidade ou o código para guardar.")
    pessoa = _pessoa_da_unidade(unidade)
    if pessoa is None:
        raise ErroDePortaria("Esta unidade não tem morador para guardar o código.")
    pessoa.codigo_entrega = codigo
    pessoa.save(update_fields=["codigo_entrega"])


def _pessoa_da_unidade(unidade):
    """A pessoa do código de entrega: a única moradora da unidade, ou nada.

    Escolher entre dois moradores seria adivinhar de quem é o código; sem
    certeza, o cadastro não é tocado.
    """
    moradores = list(unidade.pessoas_atuais())
    return moradores[0] if len(moradores) == 1 else None


def _confirmar_proposta_como_liberacao(request, condominio, unidade):
    """A gestão cadastra a liberação permanente que o morador pediu."""
    from .constants import DIAS_DA_LIBERACAO, InstrucaoChegada, RelacaoLiberado

    nome = (request.POST.get("nome") or "").strip()
    if unidade is None or not nome:
        raise ErroDePortaria("Falta a unidade ou o nome do liberado.")
    LiberacaoPermanente.objects.create(
        condominio=condominio,
        unidade=unidade,
        nome=nome,
        relacao=RelacaoLiberado.OUTRO,
        telefone=(request.POST.get("telefone") or "").strip(),
        dias_semana=_dias_da_proposta(request),
        hora_inicio=_hora_da_proposta(request.POST.get("hora_inicio")),
        hora_fim=_hora_da_proposta(request.POST.get("hora_fim")),
        valido_ate=timezone.localdate() + timedelta(days=DIAS_DA_LIBERACAO),
        instrucao_chegada=_instrucao_da_proposta(request),
        autorizado_por_nome=(request.POST.get("quem_autorizou") or "").strip(),
        meio=_meio_da_proposta(request),
        criado_por=request.user,
    )


def _confirmar_proposta_como_pendencia(request, condominio, unidade):
    """A portaria não cadastra liberação: registra a pendência para a gestão.

    Sem modelo novo: é uma demanda administrativa, e aparece no painel como as
    outras. O print não entra na demanda — só os campos que foram lidos.
    """
    from apps.demandas.constants import AreaDemanda, OrigemDemanda
    from apps.demandas.services import criar_demanda

    from .constants import InstrucaoChegada

    nome = (request.POST.get("nome") or "").strip()
    rotulo = unidade.identificador if unidade else "?"
    instrucao = _instrucao_da_proposta(request)
    descricao = "\n".join(
        linha
        for linha in (
            "Pedido lido por print ou e-mail na portaria.",
            f"Liberado: {nome}",
            f"Unidade: {rotulo}",
            f"Instrução pedida: {InstrucaoChegada(instrucao).label}",
            f"Dias: {_dias_da_proposta(request)}",
            f"Horário: {request.POST.get('hora_inicio', '')}–{request.POST.get('hora_fim', '')}",
            f"Quem pediu: {(request.POST.get('quem_autorizou') or '').strip()}",
            "Confirme o cadastro da liberação permanente.",
        )
        if linha.strip(" :–")
    )
    criar_demanda(
        condominio=condominio,
        criado_por=request.user,
        titulo=(
            f"Morador da {rotulo} pediu liberar {nome} (Outro) — confirme"
        )[:150],
        descricao=descricao,
        origem=OrigemDemanda.PORTARIA,
        area=AreaDemanda.ADMINISTRATIVA,
    )


def _dias_da_proposta(request) -> list[int]:
    return sorted(
        {
            int(dia)
            for dia in request.POST.getlist("dias_semana")
            if dia.strip().isdigit() and 0 <= int(dia) <= 6
        }
    )


def _hora_da_proposta(valor):
    texto = (valor or "").strip()
    if not texto:
        return None
    try:
        return datetime.strptime(texto, "%H:%M").time()
    except ValueError:
        return None


def _instrucao_da_proposta(request) -> str:
    from .constants import InstrucaoChegada

    valor = (request.POST.get("instrucao") or "").strip()
    return (
        valor
        if valor in InstrucaoChegada.values
        else InstrucaoChegada.INTERFONAR_ANTES
    )


def _meio_da_proposta(request) -> str:
    """Como o morador pediu: o print é do WhatsApp; o e-mail, por e-mail."""
    meio = (request.POST.get("meio") or "").strip().lower()
    return "whatsapp" if meio != "email" else "email"


def _sufixo_do_codigo(request, condominio, unidade) -> str:
    """O pedido para guardar o código, quando houver um novo e uma pessoa certa."""
    codigo = (request.POST.get("codigo") or "").strip()
    if not codigo:
        return ""
    pessoa = _pessoa_do_codigo(request, condominio, unidade)
    if pessoa is None or pessoa.codigo_entrega:
        return ""
    return f"&guardar_codigo={quote(codigo)}&codigo_pessoa={pessoa.pk}"


def _pessoa_do_codigo(request, condominio, unidade):
    """A pessoa a quem o código de entrega pertence.

    O código é da pessoa, não da unidade: quando a chegada já disse quem recebe,
    é ela; sem isso, só cabe oferecer o código se a unidade tiver um morador só
    — escolher por conta própria seria adivinhar.
    """
    if unidade is None or not getattr(unidade, "pk", None):
        return None
    valor = (request.POST.get("pessoa") or "").strip()
    moradores = list(unidade.pessoas_atuais())
    if _eh_uuid(valor):
        for pessoa in moradores:
            if str(pessoa.pk) == valor:
                return pessoa
    if len(moradores) == 1:
        return moradores[0]
    return None


def _codigo_a_guardar(request, condominio):
    """O código novo que a tela oferece guardar depois de registrar a encomenda."""
    codigo = (request.GET.get("guardar_codigo") or "").strip()
    pessoa_id = (request.GET.get("codigo_pessoa") or "").strip()
    if not codigo or not _eh_uuid(pessoa_id):
        return None
    pessoa = Pessoa.objects.do_condominio(condominio).filter(pk=pessoa_id).first()
    if pessoa is None:
        return None
    return {"codigo": codigo, "pessoa": pessoa}


def _unidade_da_encomenda(request, condominio):
    """A unidade escolhida para receber a encomenda, se for deste condomínio."""
    valor = (request.POST.get("unidade") or "").strip()
    if not _eh_uuid(valor):
        return None
    return Unidade.objects.filter(pk=valor, condominio=condominio).first()


def _transportadora_da_encomenda(request) -> str:
    """A transportadora escolhida nos botões, ou "Outra" quando não for uma delas."""
    escolhida = (request.POST.get("transportadora") or "").strip()
    for nome, _rotulo in TRANSPORTADORAS_DE_ENTREGA:
        if nome.casefold() == escolhida.casefold():
            return nome
    return TRANSPORTADORA_OUTRA


def _instrucao_da_encomenda(request) -> str:
    """O que fazer com a encomenda; sem escolha, ela fica na portaria."""
    escolhida = (request.POST.get("instrucao_entrega") or "").strip()
    if escolhida in InstrucaoEntrega.values:
        return escolhida
    return InstrucaoEntrega.DEIXAR_NA_PORTARIA


def _nome_da_encomenda(transportadora: str) -> str:
    """Como a encomenda aparece na lista: pela transportadora que a trouxe."""
    if transportadora == TRANSPORTADORA_OUTRA:
        return "Encomenda"
    return f"Entrega {transportadora}"


@login_required
@require_POST
def verificar(request, pk):
    condominio = _condominio_para_operar(request)
    autorizacao = _obter_ou_404(
        AutorizacaoPortaria.objects.select_related(
            "condominio", "pessoa", "unidade", "local", "veiculo", "autorizador_pessoa"
        ).filter(condominio=condominio),
        pk,
    )
    formulario = VerificarAutorizacaoForm(request.POST, condominio=condominio)
    if not formulario.is_valid():
        return _render_painel(
            request,
            formulario_verificacao=formulario,
            item_verificacao=autorizacao,
            modal="verificar",
            status=400,
        )
    try:
        autorizacao, acesso = verificar_autorizacao(
            autorizacao=autorizacao,
            usuario=request.user,
            dados=formulario.cleaned_data,
        )
    except ErroDePortaria as erro:
        formulario.add_error(None, str(erro))
        return _render_painel(
            request,
            formulario_verificacao=formulario,
            item_verificacao=autorizacao,
            modal="verificar",
            status=400,
        )
    messages.success(request, _recado_do_resultado(autorizacao, acesso))
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def chegou(request, pk):
    """Registra a chegada e, no serviço agendado, devolve o aviso pronto.

    Sem pedido de JSON, a tela continua como sempre foi: registra e recarrega
    com o recado. Com ``Accept: application/json``, a portaria num toque recebe
    o recado e o link do WhatsApp de quem pediu o serviço, sem sair do painel.
    """
    condominio = _condominio_para_operar(request)
    autorizacao = _obter_ou_404(
        AutorizacaoPortaria.objects.select_related(
            "condominio", "pessoa", "unidade", "local", "veiculo", "autorizador_pessoa"
        ).filter(condominio=condominio),
        pk,
    )
    quer_json = _pede_json(request)
    try:
        with transaction.atomic():
            acesso = registrar_chegada(autorizacao=autorizacao, usuario=request.user)
            destinatario = _destinatario_do_servico_da_autorizacao(autorizacao)
            link = ""
            if destinatario is not None:
                link = avisos.link_de_entrada(acesso, destinatario)
                registrar_aviso_de_servico(
                    acesso=acesso,
                    usuario=request.user,
                    nome=destinatario["nome"],
                    papel=destinatario["papel"],
                    evento=EventoAcessoPortaria.AVISO_ENTRADA,
                )
    except ErroDePortaria as erro:
        if quer_json:
            return JsonResponse({"ok": False, "erro": str(erro)}, status=400)
        messages.error(request, str(erro))
        return redirect(_destino("portaria:painel", condominio))
    recado = _recado_de_entrada(acesso)
    if quer_json:
        return JsonResponse(
            {
                "ok": True,
                "recado": recado,
                "link": link,
                "acesso": str(acesso.pk),
                "tipo": "entrada",
                "destinatario": destinatario["nome"] if destinatario else "",
            }
        )
    messages.success(request, recado)
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def confirmar_pedido_email(request, pk):
    """O porteiro confirmou com o morador: o pedido vira autorização agora.

    É o desfecho do que não autorizou sozinho — quem está na guarita falou com
    o morador e assume a decisão. A autorização nasce com a marca da portaria, e
    o pedido guarda quem confirmou e quando.
    """
    condominio = _condominio_para_operar(request)
    pedido = _obter_ou_404(
        PedidoDeEntradaPorEmail.objects.do_condominio(condominio), pk
    )
    confirmar_pedido(pedido=pedido, usuario=request.user)
    messages.success(request, "Entrada confirmada com o morador.")
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def recusar_pedido_email(request, pk):
    """O porteiro falou com o morador e o pedido não se confirma."""
    condominio = _condominio_para_operar(request)
    pedido = _obter_ou_404(
        PedidoDeEntradaPorEmail.objects.do_condominio(condominio), pk
    )
    recusar_pedido(pedido=pedido, usuario=request.user)
    messages.warning(request, "Pedido recusado.")
    return redirect(_destino("portaria:painel", condominio))


@login_required
def historico_pedidos_email(request):
    """O histórico completo dos pedidos de entrada por e-mail — só a síndica.

    Aqui está o rastro inteiro: quem escreveu, o veredito de autenticação do
    Gmail, o texto lido e quem confirmou o que precisou de confirmação. A
    portaria opera os pedidos, mas este histórico é de quem responde pelo
    condomínio.
    """
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)
    if not pode_ver_pedidos_por_email(request.user, atual):
        raise PermissionDenied(
            "Só a síndica vê o histórico dos pedidos de entrada por e-mail."
        )
    pedidos = (
        PedidoDeEntradaPorEmail.objects.do_condominio(atual)
        .select_related("pessoa", "unidade", "autorizacao", "confirmado_por")
        .order_by("-criado_em")
    )
    return render(
        request,
        "pages/portaria/pedidos_email.html",
        {**_base_da_pagina(request), "pedidos": pedidos},
    )


@login_required
@require_POST
def saiu(request, pk):
    """Registra a saída e, no serviço agendado, devolve o aviso pronto."""
    condominio = _condominio_para_operar(request)
    acesso = _obter_ou_404(
        AcessoPortaria.objects.select_related(
            "condominio", "pessoa", "unidade", "local", "veiculo", "autorizacao"
        ).filter(condominio=condominio),
        pk,
    )
    quer_json = _pede_json(request)
    try:
        with transaction.atomic():
            acesso = registrar_saida(acesso=acesso, usuario=request.user)
            destinatario = _destinatario_do_servico_do_acesso(acesso)
            link = ""
            if destinatario is not None:
                link = avisos.link_de_saida(acesso, destinatario)
                registrar_aviso_de_servico(
                    acesso=acesso,
                    usuario=request.user,
                    nome=destinatario["nome"],
                    papel=destinatario["papel"],
                    evento=EventoAcessoPortaria.AVISO_SAIDA,
                )
    except ErroDePortaria as erro:
        if quer_json:
            return JsonResponse({"ok": False, "erro": str(erro)}, status=400)
        messages.error(request, str(erro))
        return redirect(_destino("portaria:painel", condominio))
    recado = _recado_de_saida(acesso)
    if quer_json:
        return JsonResponse(
            {
                "ok": True,
                "recado": recado,
                "link": link,
                "acesso": str(acesso.pk),
                "tipo": "saida",
                "destinatario": destinatario["nome"] if destinatario else "",
            }
        )
    messages.success(request, recado)
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def entregar(request):
    """Fecha a encomenda com quem retirou e quem entregou.

    "Entregue" é da encomenda, não da pessoa: quem levou é registrado por toque
    (o próprio morador ou outro da unidade) ou por nome escrito à mão, e quem
    entregou é o usuário do turno. Uma encomenda ou todas as de um apartamento
    chegam aqui pelo mesmo caminho, com a mesma confirmação.
    """
    condominio = _condominio_para_operar(request)
    ids = [valor for valor in request.POST.getlist("acessos") if _eh_uuid(valor)]
    if not ids:
        messages.error(request, "Escolha a encomenda a entregar.")
        return redirect(_destino("portaria:painel", condominio))

    pessoa = None
    pessoa_id = (request.POST.get("retirada_por_pessoa") or "").strip()
    if pessoa_id:
        pessoa = Pessoa.objects.filter(pk=pessoa_id, condominio=condominio).first()
        if pessoa is None:
            messages.error(request, "Quem retirou não é deste condomínio.")
            return redirect(_destino("portaria:painel", condominio))
    nome = (request.POST.get("retirada_por_nome") or "").strip()

    # A foto é uma evidência da retirada; em várias de uma vez, uma só serve.
    arquivo = request.FILES.get("foto") if len(ids) == 1 else None
    entregues = []
    for acesso in AcessoPortaria.objects.do_condominio(condominio).filter(pk__in=ids):
        if not acesso.e_encomenda or acesso.saida_em is not None:
            continue
        try:
            registrar_retirada(
                acesso=acesso,
                usuario=request.user,
                retirada_por_pessoa=pessoa,
                retirada_por_nome=nome,
            )
        except ErroDePortaria as erro:
            messages.error(request, str(erro))
            return redirect(_destino("portaria:painel", condominio))
        try:
            guardar_foto_da_retirada(acesso=acesso, arquivo=arquivo)
        except ErroDeFoto as erro:
            messages.warning(request, str(erro))
        entregues.append(acesso)

    if not entregues:
        messages.error(request, "Nenhuma encomenda em aberto para entregar.")
        return redirect(_destino("portaria:painel", condominio))
    quem = str(pessoa) if pessoa is not None else nome
    if len(entregues) == 1:
        messages.success(request, f"Encomenda entregue a {quem}.")
    else:
        messages.success(request, f"{len(entregues)} encomendas entregues a {quem}.")
    return redirect(_destino("portaria:painel", condominio))


@login_required
def destinatario_do_esperado(request):
    """Diz, ao agendar, quem será avisado na chegada e na saída do serviço.

    A tela do esperado não inventa o destinatário: ela pergunta, pelo mesmo
    critério do registro, e mostra a resposta. Sem ninguém com WhatsApp
    autorizado, a portaria sabe que só vai registrar.
    """
    condominio = _condominio_para_operar(request)
    destinatario = avisos.destinatario_servico(
        condominio=condominio,
        unidade=_objeto_do_condominio(Unidade, condominio, request.GET.get("unidade")),
        local=_objeto_do_condominio(
            LocalOperacional, condominio, request.GET.get("local")
        ),
        autorizador_pessoa=_objeto_do_condominio(
            Pessoa, condominio, request.GET.get("autorizador_pessoa")
        ),
    )
    return JsonResponse({"texto": avisos.descricao_do_destinatario(destinatario)})


@login_required
@require_POST
def registrar_aviso(request, pk):
    """Anota que a portaria abriu o aviso de encomenda no WhatsApp do morador.

    O Eithra não envia nada: quem toca abre a conversa no próprio aparelho. O
    que se guarda é o fato de a portaria ter avisado — e quem avisou —, preso ao
    acesso, para que "o morador foi avisado?" tenha resposta depois.
    """
    condominio = _condominio_para_operar(request)
    acesso = _obter_ou_404(
        AcessoPortaria.objects.do_condominio(condominio), pk
    )
    pessoa = _obter_ou_404(
        Pessoa.objects.filter(condominio=condominio), request.POST.get("pessoa")
    )
    evento = registrar_aviso_whatsapp(
        acesso=acesso, usuario=request.user, nome=str(pessoa)
    )
    return JsonResponse(
        {"ok": True, "avisado_em": timezone.localtime(evento.data_hora).strftime("%H:%M")}
    )


# O tipo que o recado devolve vira o evento do histórico do acesso: a chegada e
# a saída do serviço agendado, os mesmos avisos do toque de um clique só.
_EVENTO_DO_AVISO_DE_SERVICO = {
    "entrada": EventoAcessoPortaria.AVISO_ENTRADA,
    "saida": EventoAcessoPortaria.AVISO_SAIDA,
}


@login_required
@require_POST
def registrar_aviso_do_servico(request):
    """Confirma o aviso de serviço aberto depois do toque, pelo botão do recado.

    Caso raro: a tela abriu sem destinatário e o servidor encontrou um, devolvendo
    o link. Sem gesto, o navegador não deixa abrir a janela — então o link vira um
    botão no recado, e é o toque nesse botão que confirma o aviso. Idempotente: o
    mesmo evento já registrado no histórico não é gravado duas vezes.
    """
    condominio = _condominio_para_operar(request)
    acesso = _obter_ou_404(
        AcessoPortaria.objects.do_condominio(condominio), request.POST.get("acesso")
    )
    evento = _EVENTO_DO_AVISO_DE_SERVICO.get(
        (request.POST.get("tipo") or "").strip().lower()
    )
    if evento is None:
        return JsonResponse(
            {"ok": False, "erro": "Tipo de aviso desconhecido."}, status=400
        )
    ja_registrado = HistoricoAcessoPortaria.objects.filter(
        acesso=acesso, evento=evento
    ).exists()
    if not ja_registrado:
        destinatario = _destinatario_do_servico_do_acesso(acesso)
        registrar_aviso_de_servico(
            acesso=acesso,
            usuario=request.user,
            nome=destinatario["nome"] if destinatario else acesso.nome_para_exibir,
            papel=destinatario["papel"] if destinatario else "",
            evento=evento,
        )
    return JsonResponse({"ok": True})


@login_required
@require_POST
def ler_etiqueta(request):
    """Lê a etiqueta fotografada e propõe unidade, morador e transportadora.

    Não grava nada: devolve a sugestão para o porteiro conferir e preencher o
    registro de chegada. A leitura é local e determinística — nada é enviado
    para fora e nenhum modelo de linguagem participa.
    """
    condominio = _condominio_para_operar(request)
    try:
        conteudo, _mime, _extensao = validar_foto(request.FILES.get("foto"))
    except ErroDeFoto as erro:
        return JsonResponse({"erro": str(erro)}, status=400)

    if not etiqueta.ocr_disponivel():
        return JsonResponse(
            {"erro": "A leitura de etiquetas não está disponível neste servidor."},
            status=400,
        )
    try:
        dados = etiqueta.ler_etiqueta(conteudo, condominio)
    except Exception:  # noqa: BLE001 - a leitura é um limite: falha vira recusa humana
        return JsonResponse(
            {"erro": "Não foi possível ler a etiqueta. Digite os dados."}, status=400
        )
    return JsonResponse(dados)


@login_required
@require_POST
def encerrar_turno(request):
    """Encerra o turno: gera o resumo e guarda o recado de quem sai.

    O resumo é montado na hora, do que ficou pendente desde a última passagem,
    e congelado na passagem nova. O recado é opcional — é o que a portaria quer
    dizer a quem chega, e pode ser ditado pelo microfone da tela.
    """
    condominio = _condominio_para_operar(request)
    entregar_turno(
        condominio=condominio,
        usuario=request.user,
        recado=(request.POST.get("recado") or "").strip(),
        pendencias_confirmadas=bool(request.POST.get("pendencias_confirmadas")),
    )
    messages.success(request, "Turno encerrado. Quem entrar vê o seu recado.")
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def ler_recado_do_turno(request):
    """Quem entra confirma que leu o recado do turno anterior.

    A marcação é o que faz o card do topo sumir, e fica guardada com quem leu e
    quando — nunca com uma nota ou um tempo médio.
    """
    condominio = _condominio_para_operar(request)
    passagem = passagem_pendente(condominio)
    if passagem is None:
        messages.info(request, "Não há recado de turno para ler.")
        return redirect(_destino("portaria:painel", condominio))
    try:
        receber_turno(passagem=passagem, usuario=request.user)
    except ErroDePortaria as erro:
        messages.warning(request, str(erro))
        return redirect(_destino("portaria:painel", condominio))
    messages.success(request, "Recado marcado como lido. Bom turno.")
    return redirect(_destino("portaria:painel", condominio))


@login_required
def passagens_de_turno(request):
    """A lista das passagens de turno do condomínio.

    Leitura de quem responde pela operação — síndica e supervisão. A pergunta
    que ela responde é "o turno passou de quem para quem?"; não há ranking nem
    tempo médio de ninguém. Quem não alcança a Portaria nem chega a ver a lista.
    """
    condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise PermissionDenied("Esta pessoa não vê as passagens de turno.")
    atual = _condominio_atual(request, condominios)
    if not pode_ver_passagens(request.user, atual):
        raise PermissionDenied("Esta pessoa não vê as passagens de turno.")
    passagens = [
        _rotular_passagem(passagem, timezone.localtime())
        for passagem in PassagemDeTurno.objects.do_condominio(atual)
        .select_related("entregue_por", "recebido_por")
        .order_by("-entregue_em")
    ]
    return render(
        request,
        "pages/portaria/passagens.html",
        {
            "condominios": condominios,
            "condominio_atual": atual,
            "logo_do_condominio": logo.endereco(atual),
            "mostrar_seletor": condominios.count() > 1,
            "agora": timezone.localtime(),
            "passagens": passagens,
        },
    )


@login_required
@require_POST
def interpretar_relato(request):
    """Lê o que a portaria escreveu e devolve a proposta — sem registrar nada.

    O relato é a única informação que vem do formulário. O condomínio continua
    sendo resolvido aqui, pela mesma permissão da Portaria inteira: quem não
    opera este condomínio não chega nem a esta leitura.
    """
    condominio = _condominio_para_operar(request)
    relato = _relato_do_pedido(request)
    return _render_painel(
        request,
        relato=relato,
        proposta=_proposta_do_relato(relato, condominio, usuario=request.user),
    )


@login_required
@require_POST
def confirmar_relato(request):
    """Executa a proposta que a portaria confirmou.

    Nada do que a tela mostrou é levado a crédito: o relato é reinterpretado
    aqui e a ação só acontece se continuar sendo a mesma leitura de agora. Só
    depois disso os services da Portaria são chamados.
    """
    condominio = _condominio_para_operar(request)
    relato = _relato_do_pedido(request)
    escolha = (request.POST.get("acao") or "").strip()
    intencao = interpretacao.interpretar(relato, condominio=condominio)
    # A portaria pode ter corrigido o tipo nos chips da leitura: a correção vale
    # para esta confirmação e só para ela — o resto é a reinterpretação de agora.
    interpretacao.corrigir_tipo(intencao, _tipo_corrigido_do_pedido(request))

    if escolha not in ROTULOS_DE_ACAO or _escolha_executavel(intencao) != escolha:
        messages.error(
            request, "O relato mudou desde a leitura. Diga de novo o que aconteceu."
        )
        return _render_painel(
            request,
            relato=relato,
            proposta=_proposta(
                intencao, relato, condominio=condominio, usuario=request.user
            ),
        )

    try:
        recado = _executar_a_intencao(
            intencao,
            escolha,
            condominio,
            request.user,
            relato=relato,
            prioridade=(request.POST.get("prioridade") or "").strip(),
            local=_local_do_pedido(request, condominio),
        )
    except ErroDePortaria as erro:
        messages.error(request, str(erro))
        return _render_painel(
            request,
            relato=relato,
            proposta=_proposta(
                intencao, relato, condominio=condominio, usuario=request.user
            ),
        )

    messages.success(request, recado)
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def registrar_manutencao_do_relato(request):
    """A demanda que a portaria presenciou — e só quando ela quer.

    É a segunda decisão da mesma fala: a leitura já diz o equipamento e o
    motivo, mas nada nasce sozinho. A visita de prestador para conserto abre
    uma demanda, e não um serviço solto: o serviço nasce dentro da demanda, que
    é a casa dele. O relato é reinterpretado aqui e usa as mesmas travas de
    quem registra demanda pela Portaria (§ decisão 5).
    """
    condominio = _condominio_para_operar(request)
    relato = _relato_do_pedido(request)
    intencao = interpretacao.interpretar(relato, condominio=condominio)

    oferta = _oferta_de_manutencao(intencao, relato, condominio)
    if oferta is None or not _pode_registrar_demanda(request.user, condominio):
        messages.error(request, "Esta fala não sustenta uma demanda.")
        return redirect(_destino("portaria:painel", condominio))

    from apps.demandas.constants import OrigemDemanda
    from apps.demandas.services import ErroDeDemanda, criar_demanda

    equipamento = oferta["equipamento"]
    prioridade = (request.POST.get("prioridade") or "").strip()
    try:
        criar_demanda(
            condominio=condominio,
            criado_por=request.user,
            titulo=oferta["titulo"],
            descricao=oferta["descricao"],
            origem=OrigemDemanda.PORTARIA,
            prioridade=(
                prioridade if prioridade in PRIORIDADES_DA_OCORRENCIA else "normal"
            ),
            local=getattr(equipamento, "local", None),
            equipamento=equipamento,
        )
    except ErroDeDemanda as erro:
        messages.error(request, str(erro))
        return redirect(_destino("portaria:painel", condominio))

    messages.success(request, "Demanda registrada.")
    return redirect(_destino("portaria:painel", condominio))


@login_required
@require_POST
def transcrever_audio(request):
    """Transforma a fala da portaria em texto — e para aí.

    Esta é a única porta de entrada de áudio da Portaria, e ela não sabe nada
    sobre chegada, saída, autorização ou presença: recebe o recado, devolve a
    transcrição e descarta o áudio. Interpretar continua sendo o passo seguinte,
    no mesmo caminho de texto de sempre — e quem decide quando é a pessoa,
    revendo o que foi transcrito e tocando em "Entender". O áudio não executa
    nada por conta própria.

    O arquivo não é gravado em lugar nenhum: vive na memória deste pedido e morre
    com ele. Nem o áudio nem a transcrição entram em log.
    """
    condominio = _condominio_para_operar(request)
    arquivo = request.FILES.get("audio")
    resultado = audio.transcrever(
        audio.PedidoDeAudio(
            conteudo=_conteudo_do_audio(arquivo),
            nome_do_arquivo=getattr(arquivo, "name", ""),
            content_type=getattr(arquivo, "content_type", ""),
            condominio=condominio,
            usuario=request.user,
            contexto="portaria",
        )
    )
    # Um recado que não pôde ser transcrito não é falha do sistema: é uma
    # situação comum, com frase pronta para a tela. Por isso a resposta é
    # sempre a mesma — ou vem o texto, ou vem o que dizer sobre ele.
    if resultado.obtida:
        return JsonResponse({"texto": resultado.texto})
    return JsonResponse({"mensagem": resultado.erro})


def _conteudo_do_audio(arquivo) -> bytes:
    """Lê o áudio sem trazer mais para a memória do que o necessário.

    A leitura para um byte além do teto: se o arquivo for maior que o aceito, o
    núcleo recebe o suficiente para recusá-lo e o resto nunca é carregado. Quem
    decide o limite continua sendo o núcleo de áudio — aqui só se evita segurar
    um arquivo inteiro na memória antes de ouvir a resposta dele.
    """
    if arquivo is None:
        return b""
    teto = int(
        getattr(settings, "EITHRA_AUDIO_MAX_BYTES", audio.LIMITE_DE_BYTES_PADRAO)
    )
    return arquivo.read(teto + 1)


# ---------------------------------------------------------------------------
# Relato conversacional
# ---------------------------------------------------------------------------

# O relato é texto livre; o espaço vazio dele convida a dizer o que aconteceu.
PLACEHOLDER_DO_RELATO = "Conte o que está acontecendo... Ex.: o elevador parou, há água na garagem ou chegou um visitante para o 902."

# O que a proposta pode executar nesta rodada. Cada chave é a ação conceitual
# que o núcleo de interpretação já devolve; nenhuma delas é inventada aqui.
CHAVES_DE_ACAO = {
    "chegada": interpretacao.ACAO_DE_CHEGADA,
    "saida": interpretacao.ACAO_DE_SAIDA,
    "ocorrencia": interpretacao.ACAO_DE_OCORRENCIA,
}

ROTULOS_DE_ACAO = {
    "chegada": "Registrar chegada",
    "saida": "Registrar saída",
    "ocorrencia": "Registrar ocorrência",
}

# Até onde vai o título sugerido da ocorrência: a própria fala, resumida no
# tamanho do cartão da demanda.
LIMITE_DO_TITULO_DA_OCORRENCIA = 80

# As prioridades que a ocorrência da Portaria oferece em chips.
PRIORIDADES_DA_OCORRENCIA = frozenset({"normal", "urgente"})

# Os três chips que corrigem o tipo de quem chega, com um toque. "Serviço"
# cobre prestador, técnico e fornecedor: o que a portaria distingue no dia a
# dia é se é visita, entrega ou serviço — não o rótulo fino do cadastro.
TIPOS_PARA_CORRIGIR = (
    {"valor": TipoAcessoPortaria.VISITANTE.value, "rotulo": "Visita", "icone": "bx-user"},
    {"valor": TipoAcessoPortaria.DELIVERY.value, "rotulo": "Entrega", "icone": "bx-package"},
    {"valor": TipoAcessoPortaria.PRESTADOR.value, "rotulo": "Serviço", "icone": "bx-wrench"},
)


def _relato_do_pedido(request) -> str:
    """O relato desta rodada, já com a resposta curta da pergunta anterior.

    Quem responde "902" a "Para qual unidade?" não reescreve o relato: a
    resposta é acrescentada à frente do texto original, porque é a mesma frase
    dita em dois tempos. Nada é guardado entre um envio e outro.
    """
    relato = (request.POST.get("relato") or "").strip()
    respondendo = (request.POST.get("respondendo") or "").strip()
    if not respondendo:
        return relato
    if not relato:
        return respondendo
    return f"{relato} {respondendo}"


def _tipo_corrigido_do_pedido(request) -> str:
    """O tipo que a portaria tocou nos chips da leitura, se for válido.

    A correção é um toque a mais; um valor que não existe no domínio é
    ignorado, e a leitura segue como veio.
    """
    escolhido = (request.POST.get("tipo_corrigido") or "").strip()
    if escolhido in TipoAcessoPortaria.values:
        return escolhido
    return ""


def _local_do_pedido(request, condominio):
    """O lugar da ocorrência que a portaria tocou, se tocou.

    A fala pode deixar dois lugares possíveis ("a garagem" com duas garagens);
    a tela mostra os dois e a portaria escolhe um. O que chega aqui é um
    identificador, e ele só vale se for de um lugar ativo deste condomínio —
    nenhum lugar de fora entra pela porta do formulário.
    """
    if condominio is None:
        return None
    escolhido = (request.POST.get("local") or "").strip()
    if not escolhido:
        return None
    try:
        return (
            LocalOperacional.objects.do_condominio(condominio)
            .ativos()
            .filter(pk=escolhido)
            .first()
        )
    except (ValueError, ValidationError):
        return None


def _proposta_do_relato(relato, condominio, usuario=None):
    return _proposta(
        interpretacao.interpretar(relato, condominio=condominio),
        relato,
        condominio=condominio,
        usuario=usuario,
    )


def _proposta(intencao, relato, *, condominio=None, usuario=None) -> dict:
    """O que a portaria escreveu, dito de volta de forma humana.

    A tela mostra a leitura e, quando ela já sustenta um registro, a única ação
    que a resolve. Não há estado, confiança nem identificador aqui: quem lê é
    quem está na portaria, e o que ele precisa saber é o que o Eithra entendeu.
    """
    pergunta = intencao.perguntas[0] if intencao.perguntas else ""
    escolha = _escolha_executavel(intencao)
    proposta = {
        "entendeu": intencao.tipo != IntencaoPortaria.INSUFICIENTE,
        "titulo": _titulo_da_leitura(intencao),
        "contexto": _contexto_da_leitura(intencao),
        "detalhe": _detalhe_da_leitura(intencao),
        "pergunta": pergunta,
        "nota": _nota_da_leitura(intencao),
        "aviso": _aviso_da_leitura(intencao, escolha),
        "acao": None,
        "campo": relato,
        "placeholder": PLACEHOLDER_DO_RELATO,
        "respondendo": "",
    }
    if escolha is not None:
        proposta["acao"] = {"chave": escolha, "rotulo": ROTULOS_DE_ACAO[escolha]}
        if escolha == "ocorrencia":
            # A ocorrência mostra o que o domínio de Demandas já leu do relato
            # — título, local e prioridade —, para o porteiro confirmar num
            # toque em vez de reescrever o que já foi dito.
            ocorrencia = _dados_da_ocorrencia(relato, condominio)
            proposta["titulo"] = ocorrencia["titulo"] or proposta["titulo"]
            proposta["contexto"] = ocorrencia["local"]
            proposta["ocorrencia"] = ocorrencia
    elif pergunta:
        # Enquanto falta informação, o campo se esvazia e passa a perguntar: a
        # resposta volta completando o relato original, sem histórico.
        proposta["campo"] = ""
        proposta["placeholder"] = pergunta
        proposta["respondendo"] = relato
    # A visita de prestador para conserto abre uma segunda porta, que a portaria
    # abre se quiser: registrar a manutenção corretiva — ou ligar a uma demanda
    # já aberta do mesmo equipamento (§ decisão 5). Nada acontece sozinho.
    oferta = _oferta_de_manutencao(intencao, relato, condominio)
    if oferta is not None:
        proposta["manutencao"] = {
            "rotulo": oferta["rotulo"],
            "disponivel": _pode_registrar_demanda(usuario, condominio),
        }
        demanda = _demanda_aberta_do_equipamento(oferta["equipamento"], condominio)
        if demanda is not None:
            proposta["demanda"] = {"pk": demanda.pk, "titulo": demanda.titulo}
    # Mudança fora de 8h–18h ou barulho entre 22h–8h é a ocorrência do regimento
    # que a portaria presencia: a tela oferece o registro já preenchido, mas
    # nada nasce sozinho — quem registra é a gestão.
    regimento = _oferta_de_ocorrencia_regimento(relato, condominio)
    if regimento is not None:
        regimento["disponivel"] = _pode_registrar_regimento(usuario, condominio)
        proposta["regimento"] = regimento
    return proposta


def _pode_registrar_regimento(usuario, condominio) -> bool:
    """Se quem está na portaria pode registrar uma ocorrência do regimento.

    O porteiro puro não pode: a Portaria oferece o atalho a quem de fato
    responde pelo condomínio, em vez de prometer um clique que terminaria em 403.
    """
    if usuario is None or condominio is None:
        return False
    from apps.governanca.permissoes import pode_operar

    return pode_operar(usuario, condominio)


def _oferta_de_manutencao(intencao, relato, condominio):
    """A manutenção corretiva que a fala sustenta — quando o equipamento está claro.

    Só há oferta quando a fala contou a visita de um prestador para conserto e
    nomeou um equipamento do cadastro: sem equipamento confirmado, a manutenção
    seria um chute, e o botão não aparece (§ decisão 5).
    """
    if intencao.tipo != IntencaoPortaria.CHEGADA or condominio is None:
        return None
    motivo = intencao.entidade("motivo")
    if motivo is None or motivo.valor != "corretiva":
        return None
    servico = intencao.entidade("servico")
    equipamento = getattr(servico, "objeto", None) if servico is not None else None
    if not isinstance(equipamento, Equipamento):
        return None
    empresa = intencao.entidade("empresa")
    fornecedor = getattr(empresa, "objeto", None) if empresa is not None else None
    if not isinstance(fornecedor, Fornecedor):
        fornecedor = None
    visita = intencao.entidade("visita")
    data_prevista = (
        parse_date(visita.valor or "")
        if visita is not None and visita.existe
        else None
    )
    return {
        "titulo": f"Manutenção corretiva no {equipamento.nome}",
        "tipo": TipoManutencao.CORRETIVA,
        "descricao": relato,
        "equipamento": equipamento,
        "fornecedor": fornecedor,
        "data_prevista": data_prevista,
        "rotulo": "Registrar demanda",
    }


# As palavras com que a portaria fala de cada item do regimento, com e sem
# acento — a fala é digitada correndo e chega das duas formas.
_PALAVRAS_DA_MUDANCA = ("mudanca", "mudança", "caminhao", "caminhão")
_PALAVRAS_DO_BARULHO = ("barulho", "som", "ruido", "ruído", "festa", "musica", "música")


def _hora_dentro(hora, inicio, fim) -> bool:
    """Diz se a hora cai na faixa, inclusive quando ela cruza a meia-noite."""
    if inicio is None or fim is None:
        return False
    if inicio <= fim:
        return inicio <= hora < fim
    return hora >= inicio or hora < fim


def _oferta_de_ocorrencia_regimento(relato, condominio, *, agora=None):
    """A ocorrência do regimento que a fala da portaria sugere, quando cabe.

    Mudança fora de 8h–18h ou barulho entre 22h–8h é a infração que a portaria
    presencia. O sistema sugere o item já preenchido; quem registra é a gestão —
    a portaria não registra sozinha. Sem regras da convenção, não há o que
    sugerir.
    """
    if condominio is None:
        return None
    regras = getattr(condominio, "regras_da_convencao", None)
    if regras is None:
        return None
    texto = (relato or "").lower()
    hora = (agora or timezone.localtime()).time()
    if any(palavra in texto for palavra in _PALAVRAS_DA_MUDANCA) and not _hora_dentro(
        hora, regras.mudanca_inicio, regras.mudanca_fim
    ):
        return {
            "item": ItemDoRegimento.MUDANCA_FORA_DE_HORARIO.value,
            "rotulo": "Registrar ocorrência do regimento",
            "descricao": relato,
        }
    if any(palavra in texto for palavra in _PALAVRAS_DO_BARULHO) and _hora_dentro(
        hora, regras.silencio_inicio, regras.silencio_fim
    ):
        return {
            "item": ItemDoRegimento.BARULHO_FORA_DE_HORA.value,
            "rotulo": "Registrar ocorrência do regimento",
            "descricao": relato,
        }
    return None


def _pode_registrar_demanda(usuario, condominio) -> bool:
    """Se quem está na portaria pode registrar demanda neste condomínio.

    O porteiro puro não pode: a Portaria oferece o botão a quem de fato registra
    demanda, em vez de prometer um clique que terminaria em erro.
    """
    if usuario is None or condominio is None:
        return False
    from apps.demandas.permissoes import pode_criar_demanda

    return pode_criar_demanda(usuario, condominio)


def _demanda_aberta_do_equipamento(equipamento, condominio):
    """A demanda ainda aberta deste equipamento, para ligar a ela (§ decisão 5)."""
    if equipamento is None or condominio is None:
        return None
    from apps.demandas.models import Demanda

    return (
        Demanda.objects.filter(condominio=condominio)
        .abertas()
        .filter(equipamento=equipamento)
        .first()
    )


def _escolha_executavel(intencao):
    """Qual ação desta leitura já pode ser registrada — e nenhuma no escuro.

    Chegada e saída são as únicas consequências desta rodada. Uma chegada só é
    executável quando a portaria consegue nomear quem chegou e dizer para onde
    ele vai; sem um dos dois, o registro seria um chute.
    """
    if (
        intencao.tipo == IntencaoPortaria.RELATO_DE_PROBLEMA
        and interpretacao.ACAO_DE_OCORRENCIA in intencao.acoes
    ):
        return "ocorrencia"

    if interpretacao.ACAO_DE_SAIDA in intencao.acoes:
        acesso = intencao.entidade("acesso")
        if acesso is not None and acesso.confirmada and acesso.objeto is not None:
            return "saida"
        return None

    if interpretacao.ACAO_DE_CHEGADA not in intencao.acoes:
        return None

    esperado = intencao.entidade("esperado")
    if esperado is not None and esperado.existe and not esperado.confirmada:
        # Duas visitas esperadas respondem à mesma fala: quem escolhe é a
        # portaria, pela lista de esperados.
        return None
    if esperado is not None and esperado.confirmada and esperado.objeto is not None:
        return "chegada"

    pessoa = intencao.entidade("pessoa")
    empresa = intencao.entidade("empresa")
    if not ((pessoa is not None and pessoa.existe) or (empresa is not None and empresa.existe)):
        return None

    unidade = intencao.entidade("unidade")
    if unidade is not None and unidade.confirmada and unidade.objeto is not None:
        return "chegada"
    if _local_da_chegada(intencao) is not None:
        return "chegada"
    return None


def _titulo_da_leitura(intencao) -> str:
    pessoa = intencao.entidade("pessoa")
    empresa = intencao.entidade("empresa")
    acesso = intencao.entidade("acesso")
    if pessoa is not None and pessoa.existe:
        return pessoa.texto
    if empresa is not None and empresa.existe:
        return empresa.texto
    if acesso is not None and acesso.existe:
        return acesso.rotulo
    if intencao.tipo == IntencaoPortaria.RELATO_DE_PROBLEMA:
        return "Problema relatado"
    if intencao.tipo == IntencaoPortaria.AUTORIZACAO:
        return "Autorização"
    return "Não entendi"


def _contexto_da_leitura(intencao) -> str:
    pedacos: list[str] = []
    tipo = intencao.entidade("tipo_acesso")
    if tipo is not None and tipo.existe:
        pedacos.append(tipo.texto)
    destino = _destino_da_leitura(intencao)
    if destino:
        pedacos.append(destino)
    servico = intencao.entidade("servico")
    if servico is not None and servico.existe:
        pedacos.append(f"serviço {servico.texto}")
    return " · ".join(pedacos)


def _destino_da_leitura(intencao) -> str:
    unidade = intencao.entidade("unidade")
    if unidade is not None and unidade.existe:
        rotulo = getattr(unidade.objeto, "rotulo", "") if unidade.objeto else ""
        return rotulo or f"Unidade {unidade.texto}"
    esperado = intencao.entidade("esperado")
    if esperado is not None and esperado.confirmada and esperado.objeto is not None:
        return esperado.objeto.destino_para_exibir
    contexto = intencao.entidade("contexto")
    if contexto is not None and contexto.valor in (
        ContextoAcessoPortaria.PRESTADOR_DO_CONDOMINIO.value,
        ContextoAcessoPortaria.FORNECEDOR_DO_CONDOMINIO.value,
    ):
        return "Condomínio"
    return ""


def _detalhe_da_leitura(intencao) -> str:
    pedacos: list[str] = []
    esperado = intencao.entidade("esperado")
    if esperado is not None and esperado.confirmada and esperado.objeto is not None:
        pedacos.append("Já esperado na portaria")

    autorizador = intencao.entidade("autorizador")
    meio = intencao.entidade("meio")
    if autorizador is not None and autorizador.existe:
        frase = f"Autorizado por {autorizador.texto}"
        if meio is not None and meio.existe:
            frase += f" · {meio.texto}"
        pedacos.append(frase)

    status = intencao.entidade("status")
    if status is not None and status.existe:
        pedacos.append(status.texto)
    return " · ".join(pedacos)


def _nota_da_leitura(intencao) -> str:
    """O que a fala trouxe além da operação desta rodada."""
    if interpretacao.ACAO_DE_OCORRENCIA not in intencao.acoes:
        return ""
    if intencao.tipo == IntencaoPortaria.RELATO_DE_PROBLEMA:
        # A ocorrência é a própria ação desta rodada: nada a anunciar à parte.
        return ""
    return "Há também um problema relatado nesta fala."


def _dados_da_ocorrencia(relato: str, condominio, *, leitura=None) -> dict:
    """O que o domínio já sustenta para a ocorrência da Portaria.

    A tela não inventa local nem título: mostra o que o domínio leu do relato,
    para o porteiro confirmar com um toque. A prioridade sai do risco dito na
    fala — gás, fogo, água, briga —, e não de uma regra escrita na tela.

    O lugar mora no campo do local, nunca no título: "vazamento no hall do 7º"
    é a ocorrência "Vazamento", no Hall do 7º. Quando dois lugares respondem à
    fala, os dois voltam como candidatos e quem escolhe é a portaria.
    """
    if leitura is None:
        # A fala da portaria traz nome de visitante, morador e funcionário:
        # ela nunca vai para a IA externa. Aqui só roda a leitura por regras;
        # a ajuda semântica, quando houver, é a IA local (``_sugestao_da_ia_local``).
        from apps.demandas import derivacao as derivacao_demanda

        leitura = derivacao_demanda.interpretar(relato, condominio=condominio)

    local = getattr(leitura, "local", None)
    candidatos: list[LocalOperacional] = []
    if local is None:
        candidatos = _locais_candidatos(relato, condominio, leitura)
        if len(candidatos) == 1:
            local, candidatos = candidatos[0], []

    return {
        "titulo": _titulo_da_ocorrencia(relato, local=local, candidatos=candidatos),
        "local": getattr(local, "nome", "") or "",
        "local_pk": str(local.pk) if local is not None else "",
        "candidatos": [{"pk": str(c.pk), "nome": c.nome} for c in candidatos],
        "prioridade": (
            "urgente" if interpretacao.ocorrencia_urgente(relato) else "normal"
        ),
    }


def _locais_candidatos(relato: str, condominio, leitura) -> list[LocalOperacional]:
    """Os lugares do cadastro que a fala pode estar citando, quando o domínio não fixou um.

    Primeiro pelas próprias palavras do relato — "hall do 7º", "garagem G2" —,
    que é o caminho barato e determinístico. Só se nada casar, e só com a IA
    local ligada, a fala é levada ao modelo: o nome de quem chega não sai da
    máquina, e o que a IA devolver ainda passa pelo cadastro antes de valer.
    """
    achados = interpretacao.locais_da_ocorrencia(relato, condominio)
    if achados:
        return achados
    sugestao = _sugestao_da_ia_local(relato)
    if not sugestao:
        return []
    return interpretacao.locais_da_ocorrencia(sugestao.get("local_texto"), condominio)


def _pode_usar_ia_local() -> bool:
    """Se há IA local configurada e o endereço é da própria máquina ou da rede.

    A fala da portaria traz nome de gente. Mandá-la para fora é proibido, então
    a ajuda só é consultada quando o endereço do Inspetor é local; um endereço
    de nuvem desliga a IA, e a leitura segue só com as regras.
    """
    from apps.governanca.importacao import ia_ligada

    return ia_ligada(
        getattr(settings, "EITHRA_INSPETOR_BASE_URL", ""),
        getattr(settings, "EITHRA_INSPETOR_MODEL", ""),
    )


def _sugestao_da_ia_local(relato: str) -> dict | None:
    """A leitura da fala pela IA local, quando ela está ligada e o endereço é local."""
    if not _pode_usar_ia_local():
        return None
    from apps.governanca.importacao import ler_com_ia

    return ler_com_ia(
        relato,
        base_url=getattr(settings, "EITHRA_INSPETOR_BASE_URL", ""),
        modelo=getattr(settings, "EITHRA_INSPETOR_MODEL", ""),
        api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        timeout=getattr(settings, "EITHRA_INSPETOR_TIMEOUT", None),
    )


# As palavras que anunciam uma unidade no relato. Elas — e o número que as
# segue — não são o problema: "barulho no apto 104" é "Barulho", e o 104 mora
# no campo da unidade, não no título.
PALAVRAS_DE_UNIDADE = frozenset(
    {"apto", "ap", "apartamento", "unidade", "bloco", "casa", "cobertura", "sala"}
)

# O que fica pendurado no fim do título quando o lugar sai dele: "vazamento no
# hall" vira "vazamento no" ao sair o lugar, e é o "no" que precisa sair também.
LIGACOES_DO_TITULO = frozenset(
    {
        "de",
        "do",
        "da",
        "dos",
        "das",
        "no",
        "na",
        "nos",
        "nas",
        "em",
        "com",
        "sem",
        "para",
        "e",
        "ao",
        "aos",
        "a",
        "o",
        "os",
        "as",
        "que",
    }
)


def _titulo_da_ocorrencia(relato: str, *, local=None, candidatos=()) -> str:
    """O problema, sem o lugar e sem a unidade, na primeira letra maiúscula.

    "Vazamento no hall do 7º" é "Vazamento": o lugar já é um campo da demanda, e
    repeti-lo no título é dizer o mesmo duas vezes. A unidade citada sai pela
    mesma razão. A fala inteira continua na descrição. Quando nada sobra, o
    título volta a ser a fala resumida — nunca fica vazio por causa do corte.
    """
    resumo = " ".join((relato or "").split())
    if not resumo:
        return ""
    lugares = set()
    for nome in ([getattr(local, "nome", "")] if local is not None else []) + [
        getattr(c, "nome", "") for c in candidatos
    ]:
        lugares |= interpretacao.palavras_do_local(nome)
    tokens = resumo.split()
    corte = len(tokens)
    for indice, token in enumerate(tokens):
        if _e_referencia_de_lugar(token, lugares):
            corte = indice
            break
    limpo = _sem_ligacoes_no_fim(tokens[:corte])
    if not limpo:
        limpo = resumo[:LIMITE_DO_TITULO_DA_OCORRENCIA].rstrip()
    return limpo[:1].upper() + limpo[1:]


def _e_referencia_de_lugar(token: str, lugares: set[str]) -> bool:
    """Se este token já é o lugar ou a unidade que devem sair do título."""
    normalizado = texto.normalizar(token).strip("ºª°")
    if not normalizado:
        return False
    return (
        normalizado in lugares
        or normalizado in PALAVRAS_DE_UNIDADE
        or normalizado.isdigit()
    )


def _sem_ligacoes_no_fim(tokens: list[str]) -> str:
    """O trecho sem as preposições que ficam penduradas quando o lugar sai."""
    while tokens and texto.normalizar(tokens[-1]) in LIGACOES_DO_TITULO:
        tokens.pop()
    return " ".join(tokens)


def _aviso_da_leitura(intencao, escolha) -> str:
    if escolha is not None or intencao.perguntas:
        return ""
    if intencao.tipo == IntencaoPortaria.AUTORIZACAO:
        return "Registrar autorização ainda não está disponível por aqui."
    if intencao.tipo == IntencaoPortaria.RELATO_DE_PROBLEMA:
        return ""
    esperado = intencao.entidade("esperado")
    if esperado is not None and esperado.existe and not esperado.confirmada:
        return "Mais de uma visita esperada corresponde a esta fala."
    if intencao.tipo == IntencaoPortaria.CHEGADA:
        return "Para registrar, diga a unidade ou a área comum desta chegada."
    return ""


def _local_da_chegada(intencao):
    """A área comum do condomínio que o serviço citado aponta, quando há uma."""
    servico = intencao.entidade("servico")
    if servico is None or not servico.existe:
        return None
    objeto = servico.objeto
    if isinstance(objeto, LocalOperacional):
        return objeto
    local = getattr(objeto, "local", None)
    if local is not None and getattr(local, "pk", None):
        return local
    return None


def _executar_a_intencao(
    intencao, escolha, condominio, usuario, *, relato="", prioridade="", local=None
) -> str:
    if escolha == "saida":
        return _recado_de_saida(
            registrar_saida(acesso=intencao.entidade("acesso").objeto, usuario=usuario)
        )
    if escolha == "ocorrencia":
        return _executar_demanda_da_portaria(
            relato=relato,
            condominio=condominio,
            usuario=usuario,
            prioridade=prioridade,
            local=local,
        )
    return _executar_chegada(intencao, condominio, usuario)


def _executar_demanda_da_portaria(
    *, relato, condominio, usuario, prioridade="", local=None
) -> str:
    """Cria pelo domínio de Demandas o problema confirmado na Portaria.

    A Portaria apenas reconhece que o relato é um problema. Título,
    classificação, prioridade, local e equipamento continuam sendo lidos
    pelo domínio canônico de Demandas. A ocorrência nasce sem responsável: quem
    a registra é o porteiro, e quem a distribui é a gestão.

    O lugar mora no campo do local, nunca no título: "vazamento no hall do 7º"
    é a ocorrência "Vazamento", no Hall do 7º. Quando a portaria escolheu um
    lugar nos candidatos, é ele que vale; senão, vale o lugar que a leitura de
    Demandas fixou e, faltando os dois, o único lugar do cadastro que a fala
    nomeia — nunca um escolhido no chute entre dois.
    """
    from apps.demandas import derivacao as derivacao_demanda
    from apps.demandas.constants import OrigemDemanda
    from apps.demandas.services import criar_demanda

    # A Portaria lê o relato só pelas regras: a fala pode trazer nome de gente,
    # e a IA externa está fora de cogitação aqui. A classificação do domínio de
    # Demandas continua valendo — só não atravessa a rede.
    leitura = derivacao_demanda.interpretar(
        relato,
        condominio=condominio,
    )

    candidatos: list[LocalOperacional] = []
    if local is None:
        local = getattr(leitura, "local", None)
    if local is None:
        candidatos = interpretacao.locais_da_ocorrencia(relato, condominio)
        if len(candidatos) == 1:
            local, candidatos = candidatos[0], []

    titulo = (
        _titulo_da_ocorrencia(relato, local=local, candidatos=candidatos)
        or (getattr(leitura, "assunto", "") or relato).strip()
    )[:150]
    if not titulo:
        raise ErroDePortaria(
            "Não consegui identificar o problema para criar a demanda."
        )

    equipamento = getattr(leitura, "equipamento", None)
    if equipamento is not None and not getattr(equipamento, "pk", None):
        equipamento = getattr(equipamento, "objeto", None)
    if equipamento is not None and not getattr(equipamento, "pk", None):
        equipamento = None

    tipo_problema = getattr(
        getattr(leitura, "tipo_problema", None), "valor", None
    )
    impacto = getattr(
        getattr(leitura, "impacto", None), "valor", None
    )
    risco = getattr(
        getattr(leitura, "risco", None), "valor", None
    )

    registro = getattr(leitura, "registro", None)
    classificacao_sugerida = (
        registro() if callable(registro) else None
    )

    # A prioridade escolhida nos chips da leitura vale mais do que a lida; sem
    # escolha válida, a leitura de Demandas continua decidindo.
    prioridade_final = (
        prioridade
        if prioridade in PRIORIDADES_DA_OCORRENCIA
        else (getattr(leitura, "prioridade", None) or "normal")
    )

    demanda = criar_demanda(
        condominio=condominio,
        criado_por=usuario,
        titulo=titulo,
        descricao=relato,
        origem=OrigemDemanda.PORTARIA,
        prioridade=prioridade_final,
        local=local,
        equipamento=equipamento,
        tipo_problema=tipo_problema,
        impacto=impacto,
        risco=risco,
        classificacao_sugerida=classificacao_sugerida,
    )

    return format_html(
        'Ocorrência registrada para a síndica. <a href="{}">Ver a demanda</a>',
        reverse("demandas:detalhe", args=[demanda.pk]),
    )


def _executar_chegada(intencao, condominio, usuario) -> str:
    esperado = intencao.entidade("esperado")
    if esperado is not None and esperado.confirmada and esperado.objeto is not None:
        # A visita já estava autorizada: a chegada cumpre o que a portaria
        # esperava, pela mesma operação que a lista de esperados usa.
        return _recado_de_entrada(
            registrar_chegada(autorizacao=esperado.objeto, usuario=usuario)
        )
    autorizacao, acesso = registrar_chegada_com_resultado(
        condominio=condominio,
        usuario=usuario,
        dados=_dados_da_chegada(intencao),
    )
    return _recado_do_resultado(autorizacao, acesso)


def _dados_da_chegada(intencao) -> dict:
    """O que a leitura já sustenta, no formato que a Portaria sempre aceitou."""
    pessoa = intencao.entidade("pessoa")
    empresa = intencao.entidade("empresa")
    unidade = intencao.entidade("unidade")
    tipo = intencao.entidade("tipo_acesso")
    autorizador = intencao.entidade("autorizador")
    meio = intencao.entidade("meio")
    status = intencao.entidade("status")

    nome = ""
    if pessoa is not None and pessoa.existe:
        nome = pessoa.texto
    elif empresa is not None and empresa.existe:
        nome = empresa.texto

    dados = {
        "nome": nome,
        "tipo_acesso": (
            tipo.valor
            if tipo is not None and tipo.existe
            else TipoAcessoPortaria.VISITANTE.value
        ),
        "empresa": empresa.texto if empresa is not None and empresa.existe else "",
        "meio_autorizacao": meio.valor if meio is not None and meio.existe else "",
        "unidade": unidade.objeto if unidade is not None and unidade.confirmada else None,
        "local": _local_da_chegada(intencao),
        # Confirmar a entrada é o próprio ato de autorizar quem está na frente
        # do porteiro; só um resultado já dito em contrário muda isso.
        "status": StatusAutorizacaoPortaria.AUTORIZADO,
    }
    if autorizador is not None and autorizador.existe:
        if autorizador.confirmada and autorizador.objeto is not None:
            dados["autorizador_pessoa"] = autorizador.objeto
        else:
            dados["autorizador_nome"] = autorizador.texto
    if status is not None and status.existe:
        dados["status"] = status.valor
    # A fala contou uma visita que já acabou ("esteve hoje", "veio ontem"): o
    # registro nasce com entrada e saída no dia dito, e não em "Aqui agora".
    quando = _quando_da_visita(intencao.entidade("visita"))
    if quando is not None:
        dados["entrada_em"] = quando
        dados["saida_em"] = quando
    return dados


def _quando_da_visita(visita):
    """O instante da visita encerrada, no dia que a fala disse.

    A hora não foi dita — a portaria contou o dia, não o relógio. Fica o
    começo do dia: o que o registro precisa dizer é a data, e o rótulo avisa
    que a hora não foi informada (§ decisão 4).
    """
    if visita is None or not visita.existe:
        return None
    dia = parse_date(visita.valor or "")
    if dia is None:
        return None
    momento = timezone.make_aware(datetime(dia.year, dia.month, dia.day))
    return momento


ABAS_DA_PORTARIA = ("painel", "historico")

# Quantos dias ainda contam como "próximas" antes de a autorização sair da fila
# de espera: a diferença entre o que se prepara nesta semana e a agenda distante.
DIAS_DE_PROXIMAS = 7

# O ícone que acompanha o tipo de quem chega. Quem diz o que é continua sendo o
# texto; a marca só ajuda o olho a reconhecer a linha de longe.
ICONES_DE_TIPO = {
    TipoAcessoPortaria.VISITANTE: "bx-user",
    TipoAcessoPortaria.PRESTADOR: "bx-wrench",
    TipoAcessoPortaria.FORNECEDOR: "bx-buildings",
    TipoAcessoPortaria.TECNICO: "bx-cog",
}


def _aba(request) -> str:
    escolhida = (request.GET.get("aba") or "").strip()
    return escolhida if escolhida in ABAS_DA_PORTARIA else "painel"


def _chegada_da_liberacao(request, condominio):
    """O registro de chegada já com o que a liberação disse: nome e unidade.

    A portaria não pergunta de novo o que já sabe: a pessoa é a liberada e o
    destino é a unidade por onde ela responde. O resto do fluxo continua igual.
    """
    unidade_id = (request.GET.get("unidade") or "").strip()
    if not _eh_uuid(unidade_id):
        return None
    unidade = Unidade.objects.do_condominio(condominio).filter(pk=unidade_id).first()
    if unidade is None:
        return None
    return ChegadaNaoPrevistaForm(
        condominio=condominio,
        initial={
            "unidade": unidade,
            "nome": (request.GET.get("nome") or "").strip(),
            "motivo": (request.GET.get("motivo") or "").strip(),
        },
    )


def _render_painel(
    request,
    *,
    formulario_esperado=None,
    formulario_chegada=None,
    formulario_verificacao=None,
    item_verificacao=None,
    modal=None,
    relato="",
    proposta=None,
    erro_encomenda="",
    status=200,
):
    """Monta a Portaria operacional, com histórico separado."""
    base = _base_da_pagina(request)
    atual = base["condominio_atual"]
    if item_verificacao is None and modal != "verificar":
        item_verificacao = _autorizacao_em_verificacao(request, atual)
        if item_verificacao is not None:
            modal = "verificar"
    # O toque "Entregue" abre o modal pelo pedido da tela (``?entregar``), com a
    # encomenda a fechar ou todas as de um apartamento já no contexto.
    item_retirada = None
    if modal is None:
        item_retirada = _item_da_retirada(request, atual)
        if item_retirada is not None:
            modal = "entregue"
    # A busca e a ficha abrem o registro de chegada já preenchido: quem chega
    # como liberação permanente não é esperado, mas a portaria já sabe quem é e
    # para onde vai — o resto do fluxo segue igual.
    if modal is None and request.GET.get("abrir") == "chegada":
        modal = "chegada"
        formulario_chegada = formulario_chegada or _chegada_da_liberacao(request, atual)
    # Enquanto a leitura espera uma resposta, o campo volta vazio e pergunta:
    # é a própria pergunta que ocupa o lugar do relato, sem histórico.
    campo_do_relato = relato
    placeholder_do_relato = PLACEHOLDER_DO_RELATO
    respondendo = ""
    if proposta is not None:
        campo_do_relato = proposta["campo"]
        placeholder_do_relato = proposta["placeholder"]
        respondendo = proposta["respondendo"]
    contexto = {
        **base,
        "formulario_esperado": formulario_esperado
        or AutorizacaoPortariaForm(condominio=atual),
        "formulario_chegada": formulario_chegada
        or ChegadaNaoPrevistaForm(condominio=atual),
        "passo_chegada": _passo_da_chegada(formulario_chegada),
        "passo_esperado": _passo_do_esperado(formulario_esperado),
        "formulario_verificacao": formulario_verificacao
        or (
            VerificarAutorizacaoForm(
                condominio=atual,
                initial=_iniciais_da_verificacao(item_verificacao),
            )
            if item_verificacao
            else None
        ),
        "item_verificacao": item_verificacao,
        "item_retirada": item_retirada,
        "autorizador_unidade": _unidade_escolhida(formulario_chegada, atual),
        "autorizador_unidade_esperado": _unidade_escolhida(formulario_esperado, atual),
        "empresas_conhecidas": empresas_conhecidas(atual),
        # A planta do condomínio para escolher o destino por clique. Sai do
        # cadastro de unidades que já existe e nunca atravessa condomínio.
        "estrutura_unidades": _estrutura_de_unidades(atual),
        # Quem responde por cada unidade, para a autorização ser um toque no
        # nome de quem atendeu o interfone. Mesma origem do cadastro real: sem
        # morador vinculado, a unidade não oferece ninguém para autorizar.
        "moradores_por_unidade": _moradores_por_unidade(atual),
        # As áreas comuns que existem no condomínio. São destino de acesso, como
        # a unidade — e nunca uma lista inventada pela tela.
        "areas_comuns": _areas_comuns(atual),
        "modal_aberto": modal,
        "relato": relato,
        "proposta": proposta,
        # Os tipos que são entrega — e não pessoa. A tela usa esta lista para
        # saber quando oferecer a leitura da etiqueta; a origem é única.
        "tipos_de_entrega": TIPOS_DE_ENTREGA,
        # Os chips que corrigem o tipo de quem chega na própria leitura, antes
        # de confirmar. A origem é única: a mesma lista que a leitura usa.
        "tipos_para_corrigir": TIPOS_PARA_CORRIGIR,
        # A encomenda em uma etapa: as transportadoras em botões e as instruções
        # de entrega vêm do domínio, não de uma lista escrita na tela.
        "transportadoras": TRANSPORTADORAS_DE_ENTREGA,
        "instrucoes_de_entrega": InstrucaoEntrega.choices,
        "erro_encomenda": erro_encomenda,
        # O código de entrega que acabou de ser lido e ainda não está no
        # cadastro: a tela oferece guardá-lo, em vez de pedir de novo amanhã.
        "codigo_a_guardar": _codigo_a_guardar(request, atual),
        # A encomenda acabou de ser registrada e há um morador a avisar: o
        # painel volta com o toque pronto. O JS abre o mesmo aviso da linha da
        # entrega, para que o histórico registre quem foi avisado.
        "aviso_a_abrir": _aviso_a_abrir(request),
        "campo_do_relato": campo_do_relato,
        "placeholder_do_relato": placeholder_do_relato,
        "respondendo": respondendo,
        # Voz é atalho, não caminho: sem serviço de transcrição configurado o
        # microfone nem aparece, e o relato por texto segue inteiro.
        "voz_disponivel": audio.disponivel(),
        # Um endereço só de transcrição viaja com a tela: o relato, o destino
        # da chegada e o nome de quem chegou ditam no mesmo serviço, pelo mesmo
        # controlador. Não há um segundo motor de voz para a Portaria.
        #
        # O nome é "url_da_transcricao" e não "voz_url" de propósito: o campo
        # compartilhado (``cadastros/_campo.html``) liga o microfone a partir de
        # um ``voz_url`` recebido na inclusão. Como a inclusão herda o contexto
        # da página, um ``voz_url`` solto aqui poria microfone em todo campo da
        # tela. Com outro nome, só dita o campo que pedir a voz explicitamente.
        "url_da_transcricao": reverse("portaria:transcrever")
        if audio.disponivel()
        else "",
        # A retirada rápida só aparece para quem alcança o estoque deste
        # condomínio — a Portaria é onde o material sai com mais frequência.
        "pode_retirar_material": pode_ver_estoque(request.user, atual),
        # O turno que se encerra e o que o próximo precisa saber: o recado
        # pendente fica no topo até alguém marcar "Li", e o resumo é gerado na
        # hora de abrir o modal. O histórico das passagens é leitura de quem
        # responde pela operação, e por isso a flag viaja com a tela.
        "passagem_pendente": _rotular_passagem(
            passagem_pendente(atual), base["agora"]
        ),
        "resumo_do_turno": resumo_do_turno(
            atual, inicio_do_resumo(atual), base["agora"]
        ),
        "pode_ver_passagens": pode_ver_passagens(request.user, atual),
        # O histórico completo dos pedidos por e-mail é leitura da síndica: a
        # portaria opera a fila, mas o link do histórico só aparece para quem
        # pode abri-lo.
        "pode_ver_pedidos_email": pode_ver_pedidos_por_email(request.user, atual),
        # O prédio agora: o mesmo desenho da gestão, com a camada de marcadores
        # da portaria. O que está parado já vem marcado, para os sinais de fora
        # de uso acenderem também aqui.
        "fora_de_uso": fora_de_uso(atual),
        "sinais_acesos": sinais_acesos(atual),
        "locais_do_desenho": _locais_do_desenho(atual),
        "predio_agora_url": reverse("portaria:predio_agora"),
        # O print ou o e-mail do morador vira proposta: quem opera a portaria
        # pode tocar — o ícone só aparece para quem alcança a operação daqui.
        "pode_ler_print": pode_operar_portaria(request.user, atual),
    }
    if base["aba"] == "historico":
        contexto.update(_historico(request, atual))
    else:
        contexto.update(
            _painel_operacional(atual, base["agora"], request.GET.get("encomenda"))
        )
    return render(request, "pages/portaria/painel.html", contexto, status=status)


def _chave_natural(valor):
    """Ordena "1, 2, 10" como o condomínio lê, não como o texto é escrito.

    Andar e bloco são texto livre: quando o que está escrito é número, ele
    ordena como número; o resto ordena alfabeticamente. Sem isso, o andar 10
    apareceria antes do andar 2.
    """
    texto = (valor or "").strip()
    if texto.isdigit():
        return (0, int(texto), "")
    return (1, 0, texto.lower())


def _chave_do_andar(valor):
    """O prédio se lê de cima para baixo: 16º, 15º, …, 2º, 1º.

    Andar sem número — o que o cadastro ainda não informou — vai para o fim e
    sem rótulo próprio: o mapa não inventa andar nenhum nem escreve o que não
    está no cadastro.
    """
    texto = (valor or "").strip()
    if texto.isdigit():
        return (0, -int(texto), "")
    return (1, 0, texto.lower())


def _rotulo_do_andar(valor):
    """Como o andar aparece no prédio: "9º" — e nada quando não há andar."""
    texto = (valor or "").strip()
    if not texto:
        return ""
    return f"{texto}º" if texto.isdigit() else texto


def _estrutura_de_unidades(condominio):
    """A planta do condomínio para escolher o destino por clique.

    Bloco/Torre → Andar → Unidade, montada do cadastro que já existe
    (bloco_torre, andar, identificador). É o prédio de pé: os andares reais na
    ordem em que se sobe — 16º, 15º, …, 1º — e as unidades de cada andar lado a
    lado, como as plantas as mostram. Só a unidade ativa do próprio condomínio
    aparece.

    Condomínio sem bloco/torre não ganha um agrupamento inventado: a lista sai
    com um bloco só, sem nome, e a tela mostra direto os andares.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []
    unidades = (
        Unidade.objects.do_condominio(condominio)
        .filter(ativa=True)
        .order_by("bloco_torre", "andar", "identificador")
    )
    blocos = {}
    for unidade in unidades:
        blocos.setdefault(unidade.bloco_torre or "", {}).setdefault(
            unidade.andar or "", []
        ).append(unidade)
    return [
        {
            "nome": bloco,
            "andares": [
                {
                    "nome": andar,
                    "rotulo": _rotulo_do_andar(andar),
                    "unidades": [
                        {
                            "pk": str(unidade.pk),
                            "identificador": unidade.identificador,
                            "rotulo": unidade.rotulo,
                        }
                        for unidade in lista
                    ],
                }
                for andar, lista in sorted(
                    andares.items(), key=lambda item: _chave_do_andar(item[0])
                )
            ],
        }
        for bloco, andares in sorted(
            blocos.items(), key=lambda item: _chave_natural(item[0])
        )
    ]


def _moradores_por_unidade(condominio):
    """Quem responde por cada unidade hoje, indexado pela unidade.

    A autorização da portaria acontece no interfone: quem atende é quem mora
    ali. Esta é a lista que a tela oferece como "Autorizado por", e ela sai do
    vínculo vigente — nunca de um cadastro paralelo. Unidade sem morador
    vinculado simplesmente não oferece ninguém, e a portaria escreve o nome à
    mão quando precisar.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return {}
    vinculos = (
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(tipo_vinculo__in=TIPOS_DE_RESIDENTE)
        .select_related("pessoa")
        .order_by("pessoa__nome")
    )
    moradores: dict[str, list[dict]] = {}
    vistos: set[tuple[str, str]] = set()
    for vinculo in vinculos:
        chave = (str(vinculo.unidade_id), str(vinculo.pessoa_id))
        if chave in vistos:
            continue
        vistos.add(chave)
        moradores.setdefault(str(vinculo.unidade_id), []).append(
            {"pk": str(vinculo.pessoa_id), "nome": str(vinculo.pessoa)}
        )
    return moradores


def _areas_comuns(condominio):
    """As áreas comuns do condomínio, como destino de um acesso.

    Piscina, salão, academia, garagem: o que a gestão cadastrou como local
    operacional. A tela mostra exatamente isto — nem um local a mais.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []
    return [
        {"pk": str(local.pk), "nome": local.nome}
        for local in LocalOperacional.objects.do_condominio(condominio)
        .ativos()
        .order_by("nome")
    ]


def _painel_operacional(condominio, agora, termo_encomenda=""):
    """O que a portaria decide agora: quem chega, o que espera e quem sai.

    São três decisões, cada uma com seu lugar: "Chegando" reúne quem ainda não
    entrou e oferece o toque que registra a entrada; "Na portaria" reúne as
    encomendas que esperam o morador buscar; "Aqui agora" reúne a presença
    aberta e oferece o toque que registra a saída. Nada mais compete com isso —
    quem procura alguém usa a busca, e o que já aconteceu é assunto do
    histórico.
    """
    autorizacoes = _autorizacoes_operacionais(condominio, agora)
    acessos_abertos = list(_acessos_operacionais(condominio).order_by("-entrada_em"))
    inicio_do_turno = _inicio_do_turno(agora)

    chegando = [
        _linha_de_autorizacao(autorizacao, agora) for autorizacao in autorizacoes
    ]
    avisados = _avisos_registrados(acessos_abertos)

    # A encomenda não é presença de gente: ela espera na portaria até alguém
    # buscá-la, e por isso tem bloco próprio em vez de dividir espaço com quem
    # entrou e ainda está dentro. O contador de "Aqui agora" também não a conta.
    encomendas = [acesso for acesso in acessos_abertos if acesso.e_encomenda]
    presencas = [acesso for acesso in acessos_abertos if not acesso.e_encomenda]
    moradores = _moradores_por_unidade(condominio)

    busca = _busca_de_encomendas(condominio, termo_encomenda, encomendas, moradores)
    na_portaria = [
        _linha_da_encomenda(acesso, avisados.get(acesso.pk, ""), agora, moradores)
        for acesso in busca["ativas"]
    ]
    aqui_agora = []
    for acesso in presencas:
        # Quem entrou antes do turno de hoje continua dentro: a lista de saída
        # precisa saber disso para a presença antiga não passar por chegada.
        _descrever_presenca(acesso, agora, inicio_do_turno)
        aqui_agora.append(_linha_de_acesso(acesso, avisados.get(acesso.pk, "")))

    acessos_do_dia = AcessoPortaria.objects.do_condominio(condominio).filter(
        entrada_em__date=agora.date()
    ).count()
    # A fila do que chegou por e-mail e não pôde autorizar sozinho. O porteiro
    # confere com o morador pelo interfone antes de liberar — por isso a lista
    # traz o texto, o remetente e o motivo, e não só o nome.
    pedidos_email = [
        _linha_do_pedido_email(pedido)
        for pedido in PedidoDeEntradaPorEmail.objects.do_condominio(condominio)
        .para_confirmar()
        .do_dia(agora.date())
        .select_related("unidade", "pessoa")
        .order_by("criado_em")
    ]
    return {
        "chegando": chegando,
        "na_portaria": na_portaria,
        "aqui_agora": aqui_agora,
        "pedidos_email": pedidos_email,
        "busca_encomenda": busca["termo"],
        "entregar_todas": busca["unidade"],
        # Indicador é leitura de relance, não painel: os números cabem em blocos
        # compactos, com ícone e cor de apoio, sem disputar espaço com a
        # operação. Chegando, Na portaria e Aqui agora usam o teal estrutural;
        # Hoje fica no lilás de detalhe, como nas referências.
        "resumo": [
            {
                "rotulo": "Chegando",
                "valor": len(chegando),
                "icone": "bx-user-plus",
                "tom": "teal",
            },
            {
                "rotulo": "Na portaria",
                "valor": len(na_portaria),
                "icone": "bx-package",
                "tom": "teal",
            },
            {
                "rotulo": "Aqui agora",
                "valor": len(aqui_agora),
                "icone": "bx-group",
                "tom": "teal",
            },
            {
                "rotulo": "Hoje",
                "valor": acessos_do_dia,
                "icone": "bx-calendar",
                "tom": "lilas",
            },
        ],
    }


def _busca_de_encomendas(condominio, termo, abertas, moradores):
    """O que a busca do bloco "Na portaria" devolve.

    Sem termo, devolve todas as encomendas abertas. Com termo, filtra por
    apartamento, morador ou transportadora e, quando tudo o que sobrou é de uma
    unidade só, oferece o atalho para entregar todas as dela de uma vez.
    """
    termo = (termo or "").strip()
    if not termo:
        return {"termo": "", "ativas": abertas, "unidade": None}
    filtradas = [
        acesso
        for acesso in abertas
        if _encomenda_combina(acesso, termo, moradores)
    ]
    unidades = {acesso.unidade_id for acesso in filtradas}
    unidade = None
    if len(unidades) == 1 and filtradas:
        referencia = filtradas[0]
        unidade = {
            "pk": str(referencia.unidade_id),
            "rotulo": referencia.destino_para_exibir,
            "quantas": len(filtradas),
        }
    return {"termo": termo, "ativas": filtradas, "unidade": unidade}


def _encomenda_combina(acesso, termo, moradores):
    """O termo aparece no apartamento, num morador ou na transportadora."""
    unidade = acesso.unidade if acesso.unidade_id else None
    nomes = [morador["nome"] for morador in moradores.get(str(acesso.unidade_id), [])]
    alvo = " ".join(
        [
            unidade.identificador if unidade else "",
            unidade.rotulo if unidade else "",
            " ".join(nomes),
            acesso.empresa or "",
        ]
    )
    return termo.casefold() in alvo.casefold()


def _linha_da_encomenda(acesso, avisado_em, agora, moradores):
    """Como a encomenda aparece no bloco "Na portaria".

    Diz o essencial de quem espera: o apartamento que a recebe, o morador, a
    transportadora, há quanto tempo está lá e se o morador já foi avisado. O
    aviso por WhatsApp é o mesmo; o lembrete só troca o recado quando a espera
    passa do prazo.
    """
    avisos_da_linha, sem_whatsapp = _avisos_da_entrega(acesso)
    nomes = [
        morador["nome"]
        for morador in moradores.get(str(acesso.unidade_id), [])
    ]
    lembrete = _lembrete_da_encomenda(acesso, agora)
    if lembrete is not None:
        # Passado o prazo, o toque de aviso é o de lembrete: o morador já foi
        # avisado uma vez, e a segunda mensagem cobra a retirada.
        avisos_da_linha, sem_whatsapp = _avisos_da_entrega(acesso, lembrete=True)
    return {
        "kind": "encomenda",
        "pk": acesso.pk,
        "apartamento": acesso.destino_para_exibir,
        "morador": " · ".join(nomes),
        "transportadora": acesso.empresa or acesso.get_tipo_acesso_display(),
        "ha_quanto": _ha_quanto(acesso.entrada_em, agora),
        "avisado_em": avisado_em,
        "avisos": avisos_da_linha,
        "sem_whatsapp": sem_whatsapp,
        "lembrete": lembrete,
        "entrega_url": _url_da_entrega(acesso.pk),
    }


def _url_da_entrega(acesso_id) -> str:
    return f"{reverse('portaria:painel')}?entregar={acesso_id}"


def _lembrete_da_encomenda(acesso, agora):
    """O chip âmbar do que passou do prazo, ou nada quando ainda está no tempo."""
    minutos = _minutos_desde(acesso.entrada_em, agora)
    if _e_delivery_rapido(acesso):
        if minutos < MINUTOS_DE_LEMBRETE_DO_DELIVERY:
            return None
        return {"rotulo": f"{MINUTOS_DE_LEMBRETE_DO_DELIVERY} min"}
    if minutos < DIAS_DE_LEMBRETE_DA_ENCOMENDA * 24 * 60:
        return None
    return {"rotulo": f"{DIAS_DE_LEMBRETE_DA_ENCOMENDA} dias"}


def _e_delivery_rapido(acesso) -> bool:
    """A encomenda que não espera: o delivery, com prazo próprio no lembrete."""
    return (
        (acesso.empresa or "").strip().casefold()
        == TRANSPORTADORA_DELIVERY.casefold()
    )


def _minutos_desde(momento, agora) -> int:
    return int((agora - timezone.localtime(momento)).total_seconds() // 60)


def _item_da_retirada(request, condominio):
    """A encomenda — ou as de uma unidade — que o modal "Entregue" vai fechar.

    Uma encomenda abre o modal por ``?entregar=<pk>``; o atalho do apartamento
    abre o mesmo modal por ``?entregar_todas=<unidade>``, com todas as abertas
    dela de uma vez. Em qualquer caso, os moradores da unidade viajam com o item
    para o modal oferecer os nomes, e não um campo em branco.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return None
    encomendas = [
        acesso
        for acesso in _acessos_operacionais(condominio)
        if acesso.e_encomenda
    ]
    unidade_id = (request.GET.get("entregar_todas") or "").strip()
    if _eh_uuid(unidade_id):
        escolhidas = [
            acesso for acesso in encomendas if str(acesso.unidade_id) == unidade_id
        ]
    else:
        pk = (request.GET.get("entregar") or "").strip()
        escolhidas = [
            acesso for acesso in encomendas if str(acesso.pk) == pk
        ]
    if not escolhidas:
        return None
    moradores = _moradores_por_unidade(condominio)
    return {
        "acessos": [
            {
                "pk": str(acesso.pk),
                "apartamento": acesso.destino_para_exibir,
                "transportadora": acesso.empresa or acesso.get_tipo_acesso_display(),
            }
            for acesso in escolhidas
        ],
        "apartamento": escolhidas[0].destino_para_exibir,
        "moradores": moradores.get(str(escolhidas[0].unidade_id), []),
        "quantas": len(escolhidas),
    }


def _autorizacoes_operacionais(condominio, agora):
    """Autorizações ainda relevantes para a operação de agora."""
    return (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .select_related(
            "pessoa",
            "unidade",
            "local",
            "veiculo",
            "autorizador_pessoa",
        )
        .exclude(acessos__id__isnull=False)
        .filter(
            Q(status=StatusAutorizacaoPortaria.AUTORIZADO, fim_previsto__date__gte=agora.date())
            | Q(
                status__in=[
                    StatusAutorizacaoPortaria.AGUARDANDO,
                    StatusAutorizacaoPortaria.NAO_AUTORIZADO,
                    StatusAutorizacaoPortaria.SEM_RESPOSTA,
                ],
                criado_em__date=agora.date(),
            )
        )
        .order_by("-resultado_registrado_em", "-inicio_previsto", "-criado_em")
    )


def _acessos_operacionais(condominio):
    """Presenças que continuam dentro agora."""
    return (
        AcessoPortaria.objects.do_condominio(condominio)
        .abertas()
        .select_related(
            "condominio", "pessoa", "unidade", "local", "veiculo", "autorizacao"
        )
    )


def _linha_de_autorizacao(autorizacao, agora):
    situacao = autorizacao.situacao_para_exibir
    tom = {
        "Aguardando confirmação": "warning",
        "Autorizado": "success",
        "Não autorizado": "danger",
        "Sem resposta": "secondary",
    }.get(situacao, "secondary")
    autorizacao.iniciais = _iniciais(autorizacao.nome_para_exibir)
    momento = (
        autorizacao.resultado_registrado_em
        or autorizacao.inicio_previsto
        or autorizacao.criado_em
    )
    contexto = autorizacao.destino_para_exibir
    if autorizacao.autorizador_para_exibir:
        contexto = f"{contexto} · {autorizacao.autorizador_para_exibir}"
    # No serviço agendado, o toque da linha não é só "Chegou": ele registra a
    # entrada e devolve o aviso pronto para quem pediu o serviço.
    aviso_servico = (
        autorizacao.status == StatusAutorizacaoPortaria.AUTORIZADO
        and autorizacao.tipo_acesso in avisos.TIPOS_DE_SERVICO
    )
    destinatario = (
        avisos.destinatario_da_autorizacao(autorizacao) if aviso_servico else None
    )
    return {
        "kind": "autorizacao",
        "pk": autorizacao.pk,
        "momento": momento,
        "iniciais": autorizacao.iniciais,
        "nome": autorizacao.nome_para_exibir,
        "tipo": autorizacao.get_tipo_acesso_display(),
        "destino": autorizacao.destino_para_exibir,
        "horario": timezone.localtime(momento).strftime("%H:%M"),
        "situacao": situacao,
        "tom": tom,
        "contexto": contexto,
        "contexto_secundario": _contexto_da_autorizacao(autorizacao, agora),
        # O selo "Por e-mail" só marca o que nasceu do recado do morador, para o
        # porteiro saber que aquele nome não foi digitado por ninguém da guarita.
        "por_email": autorizacao.origem == OrigemPortaria.EMAIL,
        "acao_label": "Chegou"
        if autorizacao.status == StatusAutorizacaoPortaria.AUTORIZADO
        else "Verificar",
        "acao_url": reverse("portaria:chegou", args=[autorizacao.pk])
        if autorizacao.status == StatusAutorizacaoPortaria.AUTORIZADO
        else f"{reverse('portaria:painel')}?condominio={autorizacao.condominio_id}&abrir=verificar&item={autorizacao.pk}",
        "acao_post": autorizacao.status == StatusAutorizacaoPortaria.AUTORIZADO,
        "aviso_servico": aviso_servico,
        "destinatario": destinatario["primeiro_nome"] if destinatario else "",
    }


def _linha_do_pedido_email(pedido) -> dict:
    """Como um pedido por e-mail "para confirmar" aparece para a portaria.

    Traz o que o porteiro precisa para interfonar ao morador: quem escreveu, o
    que o texto dizia, o motivo de não ter autorizado e a data pedida. O que
    não deu para ler aparece como o pedido chegou, sem inventar dado.
    """
    return {
        "pk": pedido.pk,
        "nome": pedido.nome or "Não foi possível ler o nome",
        "remetente": pedido.remetente,
        "unidade": pedido.unidade.rotulo if pedido.unidade_id else "",
        "assunto": pedido.assunto,
        "texto": pedido.texto,
        "data": pedido.data_para_exibir,
        "periodo": pedido.periodo_para_exibir,
        "tipo": pedido.get_tipo_acesso_display(),
        "motivo": pedido.motivo,
        "autenticacao": pedido.autenticacao_para_exibir,
        "confirmar_url": reverse("portaria:confirmar_pedido_email", args=[pedido.pk]),
        "recusar_url": reverse("portaria:recusar_pedido_email", args=[pedido.pk]),
    }


def _primeiro_nome(nome: str) -> str:
    """Como a portaria chama a pessoa: só o primeiro nome."""
    partes = [parte for parte in (nome or "").split() if parte]
    return partes[0] if partes else ""


def _nome_da_pessoa(usuario) -> str:
    """O primeiro nome de quem entregou ou recebeu o turno. Vazio sem pessoa."""
    if usuario is None:
        return ""
    return _primeiro_nome(getattr(usuario, "full_name", "") or usuario.get_username())


def _tempo_entre(inicio, fim) -> str:
    """O tempo entre dois momentos, dito como se fala: 12 min, 1h30, 2 dias."""
    if inicio is None or fim is None:
        return ""
    minutos = int(
        (timezone.localtime(fim) - timezone.localtime(inicio)).total_seconds() // 60
    )
    if minutos < 1:
        return "na hora"
    if minutos < 60:
        return f"{minutos} min"
    horas, resto = divmod(minutos, 60)
    if horas < 24:
        return f"{horas}h" if not resto else f"{horas}h{resto:02d}"
    dias = horas // 24
    return "1 dia" if dias == 1 else f"{dias} dias"


def _rotular_passagem(passagem, agora):
    """Os nomes e os tempos que a tela mostra, prontos na própria passagem."""
    if passagem is None:
        return None
    passagem.quem_entregou = _nome_da_pessoa(passagem.entregue_por)
    passagem.quem_recebeu = _nome_da_pessoa(passagem.recebido_por)
    passagem.iniciais = _iniciais(passagem.quem_entregou)
    passagem.tempo_ate_ler = _tempo_entre(passagem.entregue_em, passagem.recebido_em)
    passagem.entregue_humano = _quando(passagem.entregue_em, agora, "entregou")
    passagem.recebido_humano = _quando(passagem.recebido_em, agora, "leu")
    return passagem


def _moradores_a_avisar(acesso):
    """Quem, nesta unidade, autorizou ser avisado por WhatsApp.

    Só entra quem tem número E autorização: sem qualquer um dos dois, a portaria
    não oferece o aviso — uma encomenda não vira uma mensagem que ninguém pediu.
    """
    if not acesso.unidade_id:
        return []
    return [
        pessoa
        for pessoa in acesso.unidade.pessoas_atuais()
        if pessoa.ativa and pessoa.aceita_avisos_whatsapp and pessoa.whatsapp
    ]


def _pede_json(request) -> bool:
    """Diz se quem chamou espera JSON, e não o redirecionamento de sempre."""
    return "application/json" in (request.headers.get("Accept") or "")


def _destinatario_do_servico_da_autorizacao(autorizacao):
    """Quem avisar quando o serviço agendado chega — se for um serviço."""
    if autorizacao.tipo_acesso not in avisos.TIPOS_DE_SERVICO:
        return None
    return avisos.destinatario_da_autorizacao(autorizacao)


def _e_servico_agendado(acesso) -> bool:
    """O acesso é um serviço do item 1 que veio de uma autorização."""
    return (
        acesso.tipo_acesso in avisos.TIPOS_DE_SERVICO and bool(acesso.autorizacao_id)
    )


def _destinatario_do_servico_do_acesso(acesso):
    """Quem avisar quando o serviço sai — se veio de uma autorização."""
    if not _e_servico_agendado(acesso):
        return None
    return avisos.destinatario_da_autorizacao(acesso.autorizacao)


def _objeto_do_condominio(modelo, condominio, valor):
    """Um registro deste condomínio pelo identificador, ou None."""
    if not _eh_uuid(valor):
        return None
    return modelo.objects.filter(pk=valor, condominio=condominio).first()


def _mensagem_do_aviso(acesso, pessoa) -> str:
    """O recado que a portaria manda ao morador quando a encomenda chega."""
    primeiro = _primeiro_nome(str(pessoa))
    hora = timezone.localtime(acesso.entrada_em).strftime("%H:%M")
    texto = (
        f"📦 Olá, {primeiro}! Chegou uma encomenda para o apto "
        f"{acesso.destino_para_exibir}"
    )
    transportadora = (acesso.empresa or "").strip()
    if transportadora:
        texto += f", {transportadora}"
    texto += f" às {hora}."
    if acesso.instrucao_entrega:
        texto += f" {acesso.get_instrucao_entrega_display()}."
    return f"{texto} Portaria {acesso.condominio.nome}."


def _link_do_aviso(acesso, pessoa) -> str:
    """O endereço wa.me que abre a conversa com a mensagem já escrita."""
    texto = quote(_mensagem_do_aviso(acesso, pessoa), safe="")
    return f"https://wa.me/55{pessoa.whatsapp}?text={texto}"


def _mensagem_do_lembrete(acesso, pessoa) -> str:
    """O recado de quem espera demais: a encomenda ainda está na portaria."""
    primeiro = _primeiro_nome(str(pessoa))
    data = timezone.localtime(acesso.entrada_em).strftime("%d/%m")
    transportadora = (acesso.empresa or "encomenda").strip()
    texto = (
        f"📦 Olá, {primeiro}! Sua encomenda da {transportadora} está na portaria "
        f"desde {data}."
    )
    return f"{texto} Portaria {acesso.condominio.nome}."


def _link_do_lembrete(acesso, pessoa) -> str:
    """O mesmo wa.me, com o recado de lembrete no texto."""
    texto = quote(_mensagem_do_lembrete(acesso, pessoa), safe="")
    return f"https://wa.me/55{pessoa.whatsapp}?text={texto}"


def _avisos_da_entrega(acesso, lembrete=False):
    """O que a linha da entrega oferece: quem avisar e se ninguém pode receber.

    Com ``lembrete=True``, o recado deixa de ser o da chegada e vira o de quem
    espera demais — o morador já foi avisado uma vez.
    """
    if acesso.tipo_acesso not in TIPOS_DE_ENTREGA:
        return [], False
    pessoas = _moradores_a_avisar(acesso)
    if not pessoas:
        return [], bool(acesso.unidade_id)
    montar_link = _link_do_lembrete if lembrete else _link_do_aviso
    avisos = [
        {
            "pessoa_id": str(pessoa.pk),
            "nome": str(pessoa),
            "primeiro_nome": _primeiro_nome(str(pessoa)),
            "link": montar_link(acesso, pessoa),
        }
        for pessoa in pessoas
    ]
    return avisos, False


def _aviso_a_abrir(request):
    """O aviso que o painel deve abrir sozinho depois de registrar a encomenda.

    A tela só volta com esta marca quando a encomenda acabou de ser registrada
    e há um morador elegível: o resto do tempo o painel é só o painel, e abrir
    uma conversa de WhatsApp por conta própria seria um susto, não um atalho.
    """
    acesso = (request.GET.get("avisar") or "").strip()
    pessoa = (request.GET.get("pessoa") or "").strip()
    if not _eh_uuid(acesso) or not _eh_uuid(pessoa):
        return None
    return {"acesso": acesso, "pessoa": pessoa}


def _avisos_registrados(acessos, eventos=EVENTOS_DE_AVISO_ABERTO) -> dict:
    """Quando cada acesso teve o aviso aberto, para a linha dizer "avisado às"."""
    ids = [acesso.pk for acesso in acessos]
    if not ids:
        return {}
    eventos = HistoricoAcessoPortaria.objects.filter(
        acesso_id__in=ids, evento__in=eventos
    ).order_by("data_hora")
    ultimos = {}
    for evento in eventos:
        ultimos[evento.acesso_id] = timezone.localtime(evento.data_hora).strftime(
            "%H:%M"
        )
    return ultimos


def _linha_de_acesso(acesso, avisado_em=""):
    avisos_da_linha, sem_whatsapp = _avisos_da_entrega(acesso)
    aviso_servico = _e_servico_agendado(acesso)
    destinatario = _destinatario_do_servico_do_acesso(acesso) if aviso_servico else None
    return {
        "kind": "acesso",
        "pk": acesso.pk,
        "momento": acesso.entrada_em,
        "iniciais": acesso.iniciais,
        "nome": acesso.nome_para_exibir,
        "tipo": acesso.get_tipo_acesso_display(),
        "destino": acesso.destino_para_exibir,
        "horario": timezone.localtime(acesso.entrada_em).strftime("%H:%M"),
        "situacao": "Dentro",
        "tom": "success",
        "contexto": acesso.destino_para_exibir,
        "contexto_secundario": acesso.entrada_humana,
        # Quem entrou antes do turno de hoje continua dentro e não é novidade
        # nenhuma: a tela precisa dizer isso, senão a presença antiga passa por
        # chegada recente.
        "turno_anterior": getattr(acesso, "do_turno_anterior", False),
        # A entrega oferece o aviso por WhatsApp ao morador que o autorizou; sem
        # ninguém elegível, a linha diz isso em vez de esconder o fato.
        "avisos": avisos_da_linha,
        "sem_whatsapp": sem_whatsapp,
        "avisado_em": avisado_em,
        # O serviço agendado tem o toque de saída que também avisa quem pediu:
        # o nome de quem recebe vem da autorização que abriu este acesso.
        "aviso_servico": aviso_servico,
        "destinatario": destinatario["primeiro_nome"] if destinatario else "",
        "acao_label": "Saiu",
        "acao_url": reverse("portaria:saiu", args=[acesso.pk]),
        "acao_post": True,
    }


def _contexto_da_autorizacao(autorizacao, agora):
    if autorizacao.status == StatusAutorizacaoPortaria.AUTORIZADO:
        return _quando(
            autorizacao.resultado_registrado_em or autorizacao.criado_em,
            agora,
            "autorizado",
        )
    if autorizacao.status == StatusAutorizacaoPortaria.NAO_AUTORIZADO:
        return _quando(
            autorizacao.resultado_registrado_em or autorizacao.criado_em,
            agora,
            "negado",
        )
    if autorizacao.status == StatusAutorizacaoPortaria.SEM_RESPOSTA:
        return _quando(
            autorizacao.resultado_registrado_em or autorizacao.criado_em,
            agora,
            "sem resposta",
        )
    return _quando(autorizacao.criado_em, agora, "aguardando desde")


def _historico(request, condominio):
    """O que já aconteceu, para consulta — não para operação.

    Entram os acessos encerrados: enquanto alguém continua dentro, ele é
    assunto da aba Agora. Aqui a pergunta é outra — "quem passou por aqui
    naquele dia?" —, e a resposta se procura por nome, unidade, placa ou data.
    """
    termo = (request.GET.get("q") or "").strip()
    de = parse_date((request.GET.get("de") or "").strip())
    ate = parse_date((request.GET.get("ate") or "").strip())
    registros = (
        AcessoPortaria.objects.do_condominio(condominio)
        .exclude(saida_em__isnull=True)
        .select_related("pessoa", "unidade", "local", "veiculo", "autorizacao")
    )
    if termo:
        registros = registros.buscar(termo)
    if de:
        registros = registros.filter(entrada_em__date__gte=de)
    if ate:
        registros = registros.filter(entrada_em__date__lte=ate)

    pagina = paginar_do_pedido(registros.order_by("-entrada_em"), request.GET)
    agora = timezone.localtime()
    saidas_avisadas = _avisos_registrados(
        pagina, eventos=(EventoAcessoPortaria.AVISO_SAIDA,)
    )
    for acesso in pagina:
        acesso.iniciais = _iniciais(acesso.nome_para_exibir)
        acesso.entrada_humana = _quando(acesso.entrada_em, agora, "entrou")
        acesso.saida_humana = _quando(acesso.saida_em, agora, "saiu")
        acesso.autorizador_humano = ""
        acesso.meio_humano = ""
        acesso.saida_avisada = saidas_avisadas.get(acesso.pk, "")
        if acesso.autorizacao_id:
            acesso.autorizador_humano = acesso.autorizacao.autorizador_para_exibir
            acesso.meio_humano = acesso.autorizacao.get_meio_autorizacao_display()

    return {
        "historico": pagina,
        "historico_de": request.GET.get("de") or "",
        "historico_ate": request.GET.get("ate") or "",
        "historico_filtrado": bool(termo or de or ate),
    }


def _descrever_presenca(acesso, agora, inicio_do_turno):
    """Como esta presença se conta na tela, em linguagem de portaria."""
    acesso.iniciais = _iniciais(acesso.nome_para_exibir)
    acesso.entrada_humana = _quando(acesso.entrada_em, agora, "entrou")
    acesso.ha_quanto = _ha_quanto(acesso.entrada_em, agora)
    acesso.do_turno_anterior = (
        timezone.localtime(acesso.entrada_em) < inicio_do_turno
    )


def _inicio_do_turno(agora):
    """Quando o turno de hoje começou, no relógio da portaria."""
    return agora.replace(
        hour=HORA_DE_ABERTURA, minute=0, second=0, microsecond=0
    )


def _ha_quanto(momento, agora) -> str:
    """Há quanto tempo, dito como se fala no balcão."""
    if momento is None:
        return ""
    minutos = int((agora - timezone.localtime(momento)).total_seconds() // 60)
    if minutos < 1:
        return "agora mesmo"
    if minutos < 60:
        return f"há {minutos} min"
    horas, resto = divmod(minutos, 60)
    if horas < 24:
        return f"há {horas}h" if not resto else f"há {horas}h{resto:02d}"
    dias = horas // 24
    return "há 1 dia" if dias == 1 else f"há {dias} dias"


def _quando(momento, agora, verbo="entrou") -> str:
    """O momento na fala do dia: hoje, ontem, ou com a data.

    Serve para entrada e saída — o que muda é o verbo e o momento contado.
    """
    if momento is None:
        return ""
    local = timezone.localtime(momento)
    if local.date() == agora.date():
        return f"{verbo} às {local:%H:%M}"
    if local.date() == (agora - timedelta(days=1)).date():
        return f"{verbo} ontem às {local:%H:%M}"
    return f"{verbo} em {local:%d/%m} às {local:%H:%M}"


def _iniciais(nome) -> str:
    """As letras que cabem no avatar: a primeira e a última do nome."""
    partes = [parte for parte in (nome or "").split() if parte]
    if not partes:
        return "?"
    if len(partes) == 1:
        return partes[0][:1].upper()
    return (partes[0][:1] + partes[-1][:1]).upper()


def _como_chamar(registro) -> str:
    """O nome pelo qual a portaria chama esta pessoa, ou nada se não houver."""
    if registro.pessoa_id or (registro.nome or "").strip():
        return registro.nome_para_exibir
    return ""


def _recado_de_entrada(acesso) -> str:
    """O que a portaria acabou de registrar, dito como se conta a alguém."""
    nome = _como_chamar(acesso)
    if acesso.saida_em is not None and acesso.saida_em == acesso.entrada_em:
        # Visita que a fala contou no passado: entrou e saiu no dia dito, sem
        # hora. O recado diz o dia, e não um relógio que ninguém informou (§
        # decisão 4).
        dia = _dia_da_visita(acesso.entrada_em)
        if not nome:
            return f"Visita de {dia} registrada (horário não informado)."
        return f"{nome}: visita de {dia} registrada (horário não informado)."
    if not nome:
        return "Entrada registrada."
    return f"{nome} entrou às {timezone.localtime(acesso.entrada_em):%H:%M}."


def _dia_da_visita(quando) -> str:
    """O dia de uma visita já registrada, dito como se fala no balcão."""
    dia = timezone.localtime(quando).date()
    hoje = timezone.localdate()
    if dia == hoje:
        return "hoje"
    if dia == hoje - timedelta(days=1):
        return "ontem"
    return f"em {dia:%d/%m}"


def _recado_de_saida(acesso) -> str:
    nome = _como_chamar(acesso)
    if not nome:
        return "Saída registrada."
    return f"Saída de {nome} registrada."


def _recado_do_resultado(autorizacao, acesso) -> str:
    """O resultado humano do contato feito pela Portaria."""
    if acesso is not None:
        return _recado_de_entrada(acesso)
    nome = _como_chamar(autorizacao)
    situacao = autorizacao.situacao_para_exibir.casefold()
    if not nome:
        return f"Resultado registrado: {situacao}."
    return f"{nome}: {situacao}."


def _recado_do_aviso(acesso) -> str:
    """O que a mensagem de sucesso acrescenta sobre o aviso por WhatsApp.

    A mensagem de sucesso é texto: o ícone do aviso vive na linha da entrega, em
    "Aqui agora". Aqui a portaria é avisada, por escrito, de quem pode receber o
    recado — ou de que ninguém autorizou.
    """
    if acesso is None or acesso.tipo_acesso not in TIPOS_DE_ENTREGA:
        return ""
    pessoas = _moradores_a_avisar(acesso)
    if pessoas:
        nomes = ", ".join(_primeiro_nome(str(pessoa)) for pessoa in pessoas)
        return f" Aviso por WhatsApp disponível para {nomes}."
    if acesso.unidade_id:
        return " Sem WhatsApp autorizado nesta unidade."
    return ""


# A busca de autorizador não é catálogo: quem foi encontrado responde agora.
# Pouca coisa já basta para agir, e uma lista longa só empurra a escolha certa
# para baixo da dobra.
QUANTOS_AUTORIZADORES = 6


def _autorizadores(condominio, termo):
    """Quem pode autorizar, encontrado pelo apartamento ou pelo nome.

    Uma busca, dois caminhos: quem digita "301" vê quem responde por aquela
    unidade; quem digita "Maria" vê a unidade de Maria. Nos dois casos o que
    sai é o mesmo par — quem autoriza e a unidade que é o destino.

    Quando a fala traz um número — "902", "novecentos e dois", "nove zero
    dois" —, ele é lido e comparado só com as unidades reais e ativas deste
    condomínio. Havendo correspondência exata, é ela o destino. Não havendo, o
    Eithra não assume nada: devolve a sugestão segura, se houver, e o resto
    continua como sempre foi.
    """
    if not termo:
        return [], [], ""

    ativas = Unidade.objects.do_condominio(condominio).ativas()
    numero = numero_falado.em_digitos(termo)

    if numero:
        unidades = [
            unidade
            for unidade in ativas
            if numero in numero_falado.digitos(unidade.identificador)
        ]
        sugestao = (
            ""
            if unidades
            else numero_falado.sugestao(
                numero, [unidade.identificador for unidade in ativas]
            )
        )
    else:
        unidades = list(ativas.buscar(termo))
        sugestao = ""

    unidades.sort(key=lambda unidade: _proximidade(unidade.identificador, termo))
    unidades = unidades[:QUANTOS_AUTORIZADORES]

    encontradas = _pessoas_que_autorizam(condominio, termo)
    por_unidade = _pessoas_por_unidade(condominio, unidades)
    por_pessoa = _unidades_por_pessoa(condominio, encontradas)

    return (
        [
            {
                "id": unidade.pk,
                "rotulo": unidade.rotulo,
                "pessoas": por_unidade.get(unidade.pk, []),
            }
            for unidade in unidades
        ],
        [
            opcao
            for pessoa in encontradas
            for opcao in por_pessoa.get(pessoa.pk, [])
        ],
        sugestao,
    )


def _quem_autoriza(vinculo):
    """Uma linha da busca: quem responde, com que papel e por qual unidade."""
    nome = str(vinculo.pessoa)
    return {
        "pessoa_id": vinculo.pessoa_id,
        "nome": nome,
        "iniciais": _iniciais(nome),
        "vinculo": vinculo.get_tipo_vinculo_display(),
        "unidade_id": vinculo.unidade_id,
        "unidade_rotulo": vinculo.unidade.rotulo,
    }


def _proximidade(valor, termo) -> int:
    """Quem casa exatamente com o que foi digitado vem antes do resto."""
    return 0 if (valor or "").casefold() == termo.casefold() else 1


def _pessoas_que_autorizam(condominio, termo):
    """Quem foi encontrado pelo nome e responde hoje por alguma unidade.

    Sem vínculo vigente não há destino, e sem destino não há o que autorizar:
    quem só tem cadastro não entra na lista de quem pode liberar a entrada.
    """
    candidatas = list(
        Pessoa.objects.do_condominio(condominio).ativas().buscar(termo)
    )
    if not candidatas:
        return []
    respondem = set(
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(tipo_vinculo__in=TIPOS_DE_RESIDENTE)
        .filter(pessoa__in=candidatas)
        .values_list("pessoa_id", flat=True)
    )
    encontradas = [pessoa for pessoa in candidatas if pessoa.pk in respondem]
    encontradas.sort(key=lambda pessoa: _proximidade(pessoa.nome, termo))
    return encontradas[:QUANTOS_AUTORIZADORES]


def _pessoas_por_unidade(condominio, unidades):
    """Quem responde hoje por cada unidade procurada."""
    if not unidades:
        return {}
    vinculos = (
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(tipo_vinculo__in=TIPOS_DE_RESIDENTE)
        .filter(unidade__in=unidades)
        .select_related("pessoa", "unidade")
        .order_by("pessoa__nome")
    )
    moradores = {}
    for vinculo in vinculos:
        moradores.setdefault(vinculo.unidade_id, []).append(_quem_autoriza(vinculo))
    return moradores


def _unidades_por_pessoa(condominio, pessoas):
    """As unidades por onde cada pessoa procurada responde hoje."""
    if not pessoas:
        return {}
    vinculos = (
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(tipo_vinculo__in=TIPOS_DE_RESIDENTE)
        .filter(pessoa__in=pessoas)
        .select_related("pessoa", "unidade")
        .order_by("unidade__bloco_torre", "unidade__identificador")
    )
    unidades = {}
    for vinculo in vinculos:
        unidades.setdefault(vinculo.pessoa_id, []).append(_quem_autoriza(vinculo))
    return unidades


# Onde cada campo do registro de chegada é perguntado. Serve para reabrir o
# fluxo no passo em que o erro precisa ser visto.
#
# Os passos são as decisões da portaria, nesta ordem: para onde vai, quem
# chegou, quem autorizou. O campo "local" é destino, como a unidade, e por isso
# mora no primeiro passo.
CAMPOS_DO_PASSO_DA_CHEGADA = {
    1: {"unidade", "local"},
    2: {"nome", "tipo_acesso", "empresa", "motivo", "placa", "natureza_objeto", "instrucao_entrega"},
    3: {"status", "meio_autorizacao", "autorizador_pessoa", "autorizador_nome", "observacao"},
}


def _passo_da_chegada(formulario) -> int:
    """Em que passo o registro de chegada deve reabrir depois de um erro.

    O wizard volta no passo em que a pessoa estava. Se o erro ficou em outro
    passo, ela veria o modal reabrir sem explicação — então é o erro quem
    decide onde a tela volta a abrir.
    """
    informado = 1
    if formulario is None or not formulario.is_bound:
        return informado
    try:
        informado = min(max(int(formulario.data.get("passo") or 1), 1, 3), 3)
    except (TypeError, ValueError):
        informado = 1
    for passo, campos in CAMPOS_DO_PASSO_DA_CHEGADA.items():
        if campos & set(formulario.errors):
            return passo
    if NON_FIELD_ERRORS in formulario.errors:
        return 1
    return informado


# Onde cada campo do registro de esperado é perguntado. É o mesmo fluxo de
# decisões do registro de chegada — destino, quem é esperado, quem autorizou —
# e por isso o mapa de reabertura é o mesmo, trocando só o que a chegada tem de
# próprio (o resultado da autorização) pelo que o esperado tem (o autorizador).
CAMPOS_DO_PASSO_DO_ESPERADO = {
    1: {"unidade", "local"},
    2: {
        "nome",
        "tipo_acesso",
        "empresa",
        "motivo",
        "placa",
        "natureza_objeto",
        "instrucao_entrega",
    },
    3: {"autorizador_pessoa", "autorizador_nome", "observacao"},
}


def _passo_do_esperado(formulario) -> int:
    """Em que passo o registro de esperado deve reabrir depois de um erro.

    Mesma regra do registro de chegada: quem decide onde o modal reabre é o
    erro, não o passo em que a pessoa parou. Sem isso, a correção apareceria
    num passo sem explicação na tela.
    """
    informado = 1
    if formulario is None or not formulario.is_bound:
        return informado
    try:
        informado = min(max(int(formulario.data.get("passo") or 1), 1, 3), 3)
    except (TypeError, ValueError):
        informado = 1
    for passo, campos in CAMPOS_DO_PASSO_DO_ESPERADO.items():
        if campos & set(formulario.errors):
            return passo
    if NON_FIELD_ERRORS in formulario.errors:
        return 1
    return informado


def _unidade_escolhida(formulario, condominio):
    """A unidade que o formulário já trazia, para a tela não perder a escolha.

    Quando a portaria reenvia o formulário por causa de outro erro, quem vai
    autorizar continua escolhido: a tela só precisa voltar a dizer qual é a
    unidade, em vez de pedir a mesma informação outra vez. Antes de qualquer
    envio, vale o que já veio preenchido — a chegada aberta por uma liberação.
    """
    if formulario is None:
        return None
    if not formulario.is_bound:
        escolhida = formulario.initial.get("unidade")
        if escolhida is None or not getattr(escolhida, "pk", None):
            return None
        return escolhida
    valor = formulario.data.get("unidade")
    if not valor or not _eh_uuid(valor):
        return None
    return Unidade.objects.do_condominio(condominio).filter(pk=valor).first()


def _resultado_da_busca(condominio, termo):
    if not termo:
        return None
    pessoas = (
        Pessoa.objects.do_condominio(condominio)
        .ativas()
        .buscar(termo)
        .order_by("nome")[:5]
    )
    unidades = list(
        Unidade.objects.do_condominio(condominio)
        .ativas()
        .buscar(termo)
        .order_by("bloco_torre", "identificador")[:5]
    )
    veiculos = (
        Veiculo.objects.do_condominio(condominio)
        .ativos()
        .buscar(termo)
        .order_by("placa")[:5]
    )
    fornecedores = (
        Fornecedor.objects.do_condominio(condominio)
        .ativos()
        .buscar(termo)
        .order_by("nome_razao_social")[:5]
    )
    esperados = (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .select_related("pessoa", "unidade", "local", "veiculo", "autorizador_pessoa")
        .buscar(termo)
        .order_by("-resultado_registrado_em", "-inicio_previsto")[:5]
    )
    presencas = (
        AcessoPortaria.objects.do_condominio(condominio)
        .abertas()
        .select_related("pessoa", "unidade", "local", "veiculo")
        .buscar(termo)
        .order_by("-entrada_em")[:5]
    )
    historico = (
        AcessoPortaria.objects.do_condominio(condominio)
        .select_related("pessoa", "unidade", "local", "veiculo")
        .buscar(termo)
        .order_by("-entrada_em")[:5]
    )
    unidades_resumo = [
        {
            "registro": unidade,
            "pessoas": list(unidade.pessoas_atuais()),
            "veiculos": list(unidade.veiculos_relacionados()),
            "autorizacoes": list(
                AutorizacaoPortaria.objects.do_condominio(condominio)
                .filter(unidade=unidade)
                .select_related("pessoa")
                .order_by("-inicio_previsto")[:3]
            ),
        }
        for unidade in unidades
    ]
    # Quem mora não é recebido como visita: ao ser buscado, a pessoa entra como
    # contexto — a unidade por onde responde e o que foi autorizado para ela.
    pessoas_resumo = [
        {
            "registro": pessoa,
            "unidades": list(pessoa.unidades_atuais()),
            "veiculos": list(pessoa.veiculos_atuais()),
            "autorizacoes": list(
                AutorizacaoPortaria.objects.do_condominio(condominio)
                .filter(unidade__in=pessoa.unidades_atuais())
                .select_related("pessoa")
                .order_by("-inicio_previsto")[:3]
            ),
        }
        for pessoa in pessoas
    ]
    return {
        "pessoas": pessoas_resumo,
        "unidades": unidades_resumo,
        "veiculos": veiculos,
        "fornecedores": fornecedores,
        "esperados": esperados,
        "presencas": presencas,
        "historico": historico,
    }


def _resultados_da_portaria(condominio, termo):
    """A busca da portaria numa lista só, na ordem em que a portaria olha.

    A busca já sabe achar cada coisa — pessoa, unidade, veículo, fornecedor,
    espera e passagem. O que faltava era dizer tudo junto: primeiro quem está
    dentro agora, depois quem se espera, e então o cadastro. Nada aparece duas
    vezes, e nada de outro condomínio entra.

    A busca localiza contexto, não opera: cada item que tem para onde ir leva o
    endereço de uma tela que já existe. Quem não tem — hoje, o fornecedor — vem
    sem destino, e a tela o apresenta como informação, não como ação.
    """
    achados = _resultado_da_busca(condominio, termo)
    if not achados:
        return []

    agora = timezone.localtime()
    ligacoes = _vinculos_das_pessoas(
        condominio, [resumo["registro"] for resumo in achados["pessoas"]]
    )
    itens = []
    vistos = set()

    def acrescentar(
        chave,
        nome,
        contexto,
        destino=None,
        cor=None,
        unidade_pk=None,
        registrar=None,
        faixa=None,
        foto=None,
    ):
        if not nome or chave in vistos:
            return
        vistos.add(chave)
        itens.append(
            {
                "nome": nome,
                "contexto": contexto,
                "iniciais": _iniciais(nome),
                "url": destino,
                "cor": cor,
                "unidade_pk": unidade_pk,
                "registrar_url": registrar,
                "faixa": faixa,
                "foto": foto or "",
            }
        )

    for acesso in achados["presencas"]:
        # Quem está dentro se procura no histórico pelo nome: a saída continua
        # sendo ato da operação, e a busca não a executa por ninguém.
        acrescentar(
            ("acesso", acesso.pk),
            acesso.nome_para_exibir,
            "Dentro agora · %s · %s"
            % (acesso.get_tipo_acesso_display().lower(), acesso.destino_para_exibir),
            _destino_do_historico(condominio, acesso.nome_para_exibir),
        )
    for liberacao in liberacao_por_nome(condominio, termo, agora):
        registro = liberacao["registro"]
        # A liberação permanente não é visita nem espera: é quem pode entrar
        # sem ser aguardado. A linha diz o que fazer quando a pessoa chegar —
        # verde, amarelo ou cinza — e leva à ficha da unidade por onde ela
        # responde.
        acrescentar(
            ("liberacao", registro.pk),
            registro.nome,
            "Liberado · %s · %s" % (liberacao["relacao"], liberacao["instrucao"]),
            _destino_da_ficha(condominio, registro.unidade_id),
            cor=liberacao["cor"],
            unidade_pk=str(registro.unidade_id),
            registrar=_destino_de_registrar_chegada(condominio, registro),
            faixa=liberacao["faixa"],
        )
    for esperado in achados["esperados"]:
        # A revisão da autorização já existe na tela: o clique só a abre.
        acrescentar(
            ("autorizacao", esperado.pk),
            esperado.nome_para_exibir,
            "%s · %s"
            % (esperado.situacao_para_exibir, esperado.destino_para_exibir),
            _destino_da_verificacao(condominio, esperado),
        )
    for resumo in achados["pessoas"]:
        pessoa = resumo["registro"]
        papeis = ligacoes.get(pessoa.pk, [])
        if papeis:
            contexto = "%s · %s" % (
                papeis[0].get_tipo_vinculo_display(),
                ", ".join(vinculo.unidade.rotulo for vinculo in papeis),
            )
        else:
            contexto = "Sem unidade ativa"
        acrescentar(
            ("pessoa", pessoa.pk),
            str(pessoa),
            contexto,
            _destino_do_historico(condominio, str(pessoa)),
            # A foto só chega aqui quando o morador autorizou; sem autorização,
            # o endereço é vazio e a busca mostra as iniciais.
            foto=foto_morador.endereco_da_portaria(pessoa),
        )
    for resumo in achados["unidades"]:
        registro = resumo["registro"]
        moradores = ", ".join(str(morador) for morador in resumo["pessoas"])
        acrescentar(
            ("unidade", registro.pk),
            registro.rotulo,
            moradores or "Sem moradores vinculados hoje",
            # O histórico procura pela unidade pelo identificador, e não pelo
            # rótulo com bloco: é o identificador que o filtro entende.
            _destino_do_historico(condominio, registro.identificador),
        )
    for veiculo in achados["veiculos"]:
        condutores = ", ".join(str(pessoa) for pessoa in veiculo.pessoas_atuais())
        acrescentar(
            ("veiculo", veiculo.pk),
            veiculo.placa,
            condutores or "Veículo cadastrado no condomínio",
            # O histórico já aceita placa na busca; o veículo leva para lá.
            _destino_do_historico(condominio, veiculo.placa),
        )
    for fornecedor in achados["fornecedores"]:
        # Sem tela própria de fornecedor, ele apenas se apresenta.
        acrescentar(("fornecedor", fornecedor.pk), str(fornecedor), "Fornecedor")
    for acesso in achados["historico"]:
        acrescentar(
            ("acesso", acesso.pk),
            acesso.nome_para_exibir,
            "%s · %s"
            % (acesso.destino_para_exibir, _quando(acesso.entrada_em, agora)),
            _destino_do_historico(condominio, acesso.nome_para_exibir),
        )
    return itens


def _endereco_do_painel(parametros):
    """Um endereço da própria Portaria, com o condomínio viajando junto."""
    return "%s?%s" % (reverse("portaria:painel"), urlencode(parametros))


def _destino_do_historico(condominio, termo):
    """O histórico já procura por nome, unidade e placa: a busca só aponta."""
    return _endereco_do_painel(
        {"aba": "historico", "q": termo, "condominio": condominio.pk}
    )


def _destino_da_ficha(condominio, unidade_id):
    """A ficha da unidade é a leitura da portaria sobre ela."""
    return "%s?%s" % (
        reverse("portaria:ficha_unidade", args=[unidade_id]),
        urlencode({"condominio": condominio.pk}),
    )


def _locais_do_desenho(condominio):
    """Os locais do cadastro como o alfinete do desenho precisa deles.

    O desenho traz o texto do local escrito nele; o cadastro tem o nome de
    verdade e a página dele. A tela compara os dois textos e, quando se
    parecem, oferece o link — sem inventar lugar nenhum.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []
    return [
        {"nome": local.nome, "url": reverse("cadastros:local", args=[local.pk])}
        for local in LocalOperacional.objects.filter(
            condominio=condominio, ativo=True
        ).only("pk", "nome")
    ]


def _destino_de_registrar_chegada(condominio, liberacao):
    """O registro de chegada já aberto e preenchido para quem é liberado."""
    return _endereco_do_painel(
        {
            "abrir": "chegada",
            "unidade": str(liberacao.unidade_id),
            "nome": liberacao.nome,
            "motivo": "liberação permanente",
            "condominio": condominio.pk,
        }
    )


def _destino_da_verificacao(condominio, autorizacao):
    """A revisão da autorização já existe: o clique abre, não registra."""
    return _endereco_do_painel(
        {
            "abrir": "verificar",
            "item": str(autorizacao.pk),
            "condominio": condominio.pk,
        }
    )


def _vinculos_das_pessoas(condominio, pessoas):
    """Por onde cada pessoa responde hoje, e com que papel.

    Uma consulta para todas: o papel é do vínculo, e sem ele a busca diria só
    um nome solto, sem dizer de que unidade ele é.
    """
    if not pessoas:
        return {}
    vinculos = (
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(pessoa__in=pessoas)
        .select_related("unidade")
        .order_by("unidade__bloco_torre", "unidade__identificador")
    )
    ligacoes = {}
    for vinculo in vinculos:
        ligacoes.setdefault(vinculo.pessoa_id, []).append(vinculo)
    return ligacoes


def _autorizacao_em_verificacao(request, condominio):
    if request.GET.get("abrir") != "verificar":
        return None
    pk = request.GET.get("item")
    if not pk or not _eh_uuid(pk):
        return None
    return (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .select_related("unidade", "local", "autorizador_pessoa")
        .filter(pk=pk)
        .first()
    )


def _iniciais_da_verificacao(autorizacao):
    if autorizacao is None:
        return {}
    return {
        "autorizador_pessoa": autorizacao.autorizador_pessoa_id,
        "autorizador_nome": autorizacao.autorizador_para_exibir,
        "status": autorizacao.status,
        "meio_autorizacao": autorizacao.meio_autorizacao,
        "observacao": autorizacao.observacao,
    }


def _condominios_para_ver(request):
    condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível.")
    return condominios


def _condominio_atual(request, condominios):
    escolhido = request.POST.get("condominio") or request.GET.get("condominio")
    if not escolhido:
        return condominios.first()
    if not _eh_uuid(escolhido):
        raise Http404("Condomínio não encontrado.")
    return _obter_ou_404(condominios, escolhido)


def _condominio_para_operar(request):
    visualizaveis = _condominios_para_ver(request)
    atual = _condominio_atual(request, visualizaveis)
    if not pode_operar_portaria(request.user, atual):
        raise PermissionDenied("Esta pessoa não opera a portaria deste condomínio.")
    return atual


def _base_da_pagina(request):
    condominios = _condominios_para_ver(request)
    atual = _condominio_atual(request, condominios)
    return {
        "condominios": condominios,
        "condominio_atual": atual,
        "logo_do_condominio": logo.endereco(atual),
        "mostrar_seletor": condominios.count() > 1,
        "aba": _aba(request),
        "termo": (request.GET.get("q") or "").strip(),
        "agora": timezone.localtime(),
    }


def _obter_ou_404(queryset, pk):
    try:
        return get_object_or_404(queryset, pk=pk)
    except (ValidationError, ValueError, TypeError):
        raise Http404("Registro não encontrado.") from None


def _eh_uuid(valor):
    try:
        uuid.UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return False
    return True


def _destino(view_name, condominio):
    return f"{reverse(view_name)}?condominio={condominio.pk}"
