"""Telas de manutenções operacionais.

A manutenção existe para virar acompanhamento: o que motivou, quem responde,
onde e em quê, quando está previsto, o que foi feito e quanto custou. A tela
mostra isso e o que já aconteceu — sem transformar o módulo em almoxarifado,
ordem de serviço ou fluxo de aprovação.

A autorização é decidida no backend, sempre a partir do vínculo ativo da pessoa
com o condomínio. Quem não enxerga o módulo não é avisado de que a manutenção
existe: a resposta é 404. Quem enxerga e não responde por ela é recusado com
403 — a existência já é legítima, a decisão não é.
"""
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Q
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from apps.core.detalhe import (
    destaque_da_linha,
    dias_parado,
    faltam_dos_dados,
    frase_de_parada,
)
from django.utils.formats import number_format
from django.views.decorators.http import require_POST

from apps.balancos import vinculos
from apps.balancos.permissoes import pode_corrigir_balanco
from apps.cadastros import foto_referencia
from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
from apps.comunicacao.constants import TomDoSelo
from apps.condominios.acesso import condominios_do_usuario
from apps.comunicacao.permissoes import pode_criar_comunicacao
from apps.comunicacao.services import precisa_avisar_normalizacao
from apps.core import audio
from apps.core import leitura_foto
from apps.core.filtros import quantos_filtros, tem_filtros
from apps.core.paginacao import paginar_do_pedido
from apps.core.storage import ErroDeStorage
from apps.demandas.models import Demanda
from apps.estoque.constants import StatusCompra
from apps.estoque.permissoes import pode_criar_compra, pode_ver_estoque
from apps.estoque.services import material_da_manutencao
from apps.governanca import acervo
from apps.governanca import propostas_tela
from apps.governanca.permissoes import pode_gerenciar_acervo, pode_ver_acervo
from apps.portaria.permissoes import pode_avisar_a_portaria
from apps.portaria.services import sugestao_de_aviso

from . import interpretacao
from .atencao import _atencao_da_manutencao, _dias_de_antecedencia
from .garantia_reincidencia import (
    cobertura_do_servico,
    pks_reincidentes,
    reincidencia_da_manutencao,
)
from .constants import (
    ContextoEvidencia,
    FrequenciaUnidade,
    ResultadoCriterio,
    StatusConferencia,
    StatusManutencao,
    TipoManutencao,
)
from .evidencias import (
    ErroDeEvidencia,
    acesso_temporario,
    adicionar_evidencia,
    limites_legiveis,
)
from .forms import (
    ESCOLHA_DE_FREQUENCIA,
    RESULTADOS_DA_CONFERENCIA,
    AcaoDeStatusForm,
    CancelamentoDeManutencaoForm,
    ConferenciaDeManutencaoForm,
    ConclusaoDeManutencaoForm,
    EvidenciaDaExecucaoForm,
    ExecucaoDeManutencaoForm,
    FiltroDeManutencoesForm,
    ManutencaoForm,
    ModeloDeConferenciaForm,
    NovidadeDeManutencaoForm,
    PlanoPreventivoForm,
    acoes_de_status,
    avaliacoes_da_conferencia_no_envio,
    criterios_do_modelo_no_envio,
    escolha_de_frequencia,
)
from .models import (
    EvidenciaManutencao,
    Manutencao,
    ModeloConferenciaPreventiva,
    PlanoPreventivo,
    SITUACOES_ENCERRADAS,
)
from .permissoes import (
    condominios_para_administrar_modelos,
    condominios_para_criar,
    condominios_para_ver,
    pode_administrar_manutencao,
    pode_alterar_status,
    pode_anexar_evidencia,
    pode_cancelar_manutencao,
    pode_concluir,
    pode_conferir,
    pode_ditar_texto,
    pode_editar_manutencao,
    pode_registrar_execucao,
    situacoes_para_mudar,
    usuarios_elegiveis_entre,
)
from .services import (
    ErroDeManutencao,
    acompanhamento_do_plano,
    alterar_status,
    aplicar_modelo_de_conferencia,
    aprovar_conferencia,
    cancelar_manutencao,
    concluir_manutencao,
    criar_manutencao,
    criar_modelo_conferencia,
    criar_plano_preventivo,
    definir_ativo,
    definir_proximo_passo,
    definir_ativo_do_modelo,
    definir_fora_de_uso as definir_fora_de_uso_servico,
    editar_manutencao,
    editar_modelo_conferencia,
    editar_plano_preventivo,
    nao_avaliar_conferencia,
    ocorrencia_para_orcamentos,
    registrar_atualizacao,
    registrar_execucao,
    reprovar_conferencia,
)

# Tom de cada situação e prioridade no badge. Discreto: nada de cor agressiva,
# porque a lista inteira não pode gritar.
TOM_POR_STATUS = {
    StatusManutencao.ABERTA: "secondary",
    StatusManutencao.PROGRAMADA: "info",
    StatusManutencao.EM_ANDAMENTO: "primary",
    StatusManutencao.AGUARDANDO: "warning",
    StatusManutencao.CONCLUIDA: "success",
    StatusManutencao.CANCELADA: "secondary",
}
# A cor do chip da situação no topo do detalhe: aqui, sim, a situação se destaca.
CHIP_POR_STATUS = {
    StatusManutencao.ABERTA: "alerta",
    StatusManutencao.PROGRAMADA: "teal",
    StatusManutencao.EM_ANDAMENTO: "teal",
    StatusManutencao.AGUARDANDO: "alerta",
    StatusManutencao.CONCLUIDA: "sucesso",
    StatusManutencao.CANCELADA: "neutro",
}
TOM_POR_PRIORIDADE = {
    "baixa": "secondary",
    "normal": "secondary",
    "alta": "warning",
    "urgente": "danger",
}

# O ícone de cada situação e de cada tipo. O ícone muda junto com o estado: a
# mesma moldura conta coisas diferentes sem precisar de uma cor nova.
ICONE_POR_STATUS = {
    StatusManutencao.ABERTA: "bx-circle",
    StatusManutencao.PROGRAMADA: "bx-calendar-event",
    StatusManutencao.EM_ANDAMENTO: "bx-loader-circle",
    StatusManutencao.AGUARDANDO: "bx-time-five",
    StatusManutencao.CONCLUIDA: "bx-check-circle",
    StatusManutencao.CANCELADA: "bx-x-circle",
}
ICONE_POR_TIPO = {
    TipoManutencao.CORRETIVA: "bx-wrench",
    TipoManutencao.PREVENTIVA: "bx-calendar-check",
}

# O estado da conferência e o resultado de cada item são vocabulários próprios,
# separados da situação. O tom só ajuda a ler; a palavra é a do domínio.
TOM_POR_CONFERENCIA = {
    StatusConferencia.NAO_EXIGIDA: "secondary",
    StatusConferencia.PENDENTE: "warning",
    StatusConferencia.APROVADA: "success",
    StatusConferencia.REPROVADA: "danger",
}
TOM_POR_RESULTADO = {
    ResultadoCriterio.NAO_AVALIADO: "secondary",
    ResultadoCriterio.CONFORME: "success",
    ResultadoCriterio.NAO_CONFORME: "danger",
    ResultadoCriterio.NAO_SE_APLICA: "secondary",
}

# O que dizer depois de cada decisão da conferência, em uma linha.
RECADO_DA_CONFERENCIA = {
    "aprovar": "Conferência aprovada.",
    "reprovar": "Conferência reprovada. A correção ficou registrada.",
    "nao_avaliar": "Conferência registrada como não avaliada.",
}

# As abas da listagem. A operação corrente e o histórico encerrado não se
# misturam: o padrão é o que ainda pede ação agora.
ABAS_DA_LISTAGEM = ("ativas", "concluidas")
ABA_PADRAO = "ativas"

# Os filtros rápidos da listagem, no mesmo espírito dos chips das demandas: cada
# um é um recorte do domínio dito em uma palavra, e o contador é o número exato
# de linhas que ele mostra. Reaproveitam as leituras que a lista já faz.
CHIPS_DA_LISTAGEM = ("atrasadas", "esperando", "sem_responsavel", "concluidas_mes")

# A aba que cada chip abre. Só "Concluídas no mês" troca de lado; os demais vivem
# na operação corrente.
ABA_DO_CHIP = {"concluidas_mes": "concluidas"}

# O que cada chip diz na tela: rótulo, ícone e tom. O tom pinta sem gritar.
CHIP_NA_TELA = {
    "atrasadas": {"titulo": "Atrasadas", "icone": "bx-error-circle", "tom": "danger"},
    "esperando": {"titulo": "Esperando fornecedor", "icone": "bx-time-five", "tom": "warning"},
    "sem_responsavel": {"titulo": "Sem responsável", "icone": "bx-user-x", "tom": "muted"},
    "concluidas_mes": {"titulo": "Concluídas no mês", "icone": "bx-check-circle", "tom": "success"},
}

# A situação que cada novidade produz. "Andando" põe a manutenção em andamento;
# as duas esperas viram "aguardando", porque a manutenção não guarda o motivo.
NOVO_STATUS_DA_NOVEDADE = {
    "andando": StatusManutencao.EM_ANDAMENTO,
    "fornecedor": StatusManutencao.AGUARDANDO,
    "peca": StatusManutencao.AGUARDANDO,
}

# Os nomes de espera e os prazos que o "Contar novidade" oferece como chips. Não
# são um catálogo fechado: "Outro" abre o campo curto, e o campo aceita qualquer
# texto. Os prazos são contados de hoje; "Escolher data" abre o calendário.
PASSOS_SUGERIDOS = (
    "Retirada",
    "Orçamento",
    "Aprovação",
    "Peça",
    "Entrega",
    "Execução",
)
PRAZOS_SUGERIDOS = (
    {"rotulo": "Amanhã", "dias": 1},
    {"rotulo": "Em 3 dias", "dias": 3},
    {"rotulo": "Em 7 dias", "dias": 7},
    {"rotulo": "Em 15 dias", "dias": 15},
)


def _frase_do_passo_vencido(manutencao) -> str:
    """A frase que abre o "Contar novidade" quando a data do passo já passou."""
    ate = manutencao.proximo_passo_ate
    if not ate or ate >= timezone.localdate():
        return ""
    data = ate.strftime("%d/%m")
    passo = (manutencao.proximo_passo or "").strip()
    if passo:
        return f"{passo} estava previsto para {data}. Qual o próximo passo e até quando?"
    return f"A data prevista era {data}. Até quando agora?"


@login_required
def listagem(request):
    """As manutenções dos condomínios que esta pessoa pode acompanhar."""
    condominios = _condominios_para_ver(request)
    return _render_listagem(request, condominios)


@login_required
def criar(request):
    """Registra uma manutenção nova. O serviço só nasce do que a gestão decidiu."""
    if request.method != "POST":
        return redirect("manutencoes:listagem")

    condominios = condominios_para_criar(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para registrar manutenção.")

    formulario = ManutencaoForm(request.POST, condominios=condominios)
    if not formulario.is_valid():
        return _render_listagem(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        manutencao = criar_manutencao(
            condominio=dados["condominio"],
            criado_por=request.user,
            titulo=dados["titulo"],
            tipo=dados["tipo"],
            descricao_problema=dados["descricao_problema"],
            prioridade=dados["prioridade"],
            local=dados["local"],
            equipamento=dados["equipamento"],
            fornecedor=dados["fornecedor"],
            responsavel=dados["responsavel"],
            data_prevista=dados["data_prevista"],
            proximo_passo=dados["proximo_passo"],
            custo_previsto=dados["custo_previsto"],
            demanda_origem=_demanda_de_origem(request.POST.get("demanda_origem"), dados["condominio"]),
        )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return _render_listagem(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    messages.success(request, "Manutenção registrada.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


@login_required
@require_POST
def transcrever_audio(request):
    """Transforma a fala em texto no texto livre da manutenção — e para aí.

    Esta é a porta de áudio das Manutenções, e ela termina no texto. Recebe o
    recado falado, devolve a transcrição fiel e descarta o arquivo: não
    interpreta, não sugere, não registra nada. O texto cai no mesmo campo que a
    pessoa digitaria — "o que foi feito" na execução, o parecer na conferência,
    o serviço realizado na conclusão, o motivo no cancelamento — e daí em
    diante o caminho é o de sempre.

    Falar é uma forma de escrever, não um caminho paralelo: por isso a
    permissão é a de quem escreve nesta manutenção, e não uma regra nova. Quem
    pode registrar manutenção neste condomínio ou executar o serviço sob sua
    responsabilidade escreve o texto; os demais, não. O condomínio não é
    escolhido pelo navegador: sai do próprio registro apontado no pedido.

    O arquivo não é gravado em lugar nenhum — vive na memória deste pedido e
    morre com ele. Nem o áudio nem a transcrição entram em log.

    A resposta termina no texto: só a transcrição de Demandas diz se a fala
    basta para seguir adiante. Aqui não há etapa a avançar — a manutenção
    continua exigindo a revisão e o clique de quem escreveu.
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
            contexto="manutencoes",
        )
    )
    # Um recado que não pôde ser transcrito não é falha do sistema: é uma
    # situação comum, com frase pronta para a tela. A resposta é sempre a mesma
    # forma — ou vem o texto, ou vem o que dizer sobre ele.
    if resultado.obtida:
        return JsonResponse({"texto": resultado.texto})
    return JsonResponse({"mensagem": resultado.erro})


@login_required
@require_POST
def interpretar_relato(request):
    """Lê o "Problema" da manutenção nova e devolve o que o formulário preenche.

    A leitura é a mesma das Demandas para o local e a prioridade; o que é de
    manutenção — tipo, equipamento, fornecedor, data e custo — vem por cima.
    Nada é gravado: a resposta é uma proposta, e o formulário só é enviado
    quando a pessoa salva. Quem não pode registrar manutenção não recebe leitura
    nenhuma — o condomínio é conferido contra o vínculo, nunca aceito do
    navegador.
    """
    autorizados = condominios_para_criar(request.user)
    if not autorizados.exists():
        raise PermissionDenied("Você não pode registrar manutenção.")

    escolhido = (request.POST.get("condominio") or "").strip()
    try:
        condominio = autorizados.filter(pk=escolhido).first()
    except (ValidationError, ValueError, TypeError):
        condominio = None
    if condominio is None:
        raise PermissionDenied("Condomínio não autorizado.")

    leitura = interpretacao.interpretar(
        request.POST.get("relato") or "", condominio, hoje=timezone.localdate()
    )
    return JsonResponse(_leitura_para_json(leitura))


def _leitura_para_json(leitura) -> dict:
    """A leitura do relato na forma que a tela preenche: nome e identificador."""
    return {
        "titulo": leitura.titulo,
        "tipo": leitura.tipo,
        "prioridade": leitura.prioridade,
        "local": _referencia_para_json(leitura.local),
        "equipamento": _referencia_para_json(leitura.equipamento),
        "equipamento_candidatos": [
            _referencia_para_json(item) for item in leitura.equipamentos
        ],
        "fornecedor": _referencia_para_json(leitura.fornecedor),
        "fornecedor_candidatos": [
            _referencia_para_json(item) for item in leitura.fornecedores
        ],
        "data_prevista": (
            leitura.data_prevista.isoformat() if leitura.data_prevista else ""
        ),
        "custo_previsto": (
            str(leitura.custo_previsto) if leitura.custo_previsto is not None else ""
        ),
        "faltando": list(leitura.faltando),
    }


def _referencia_para_json(objeto):
    if objeto is None:
        return None
    return {"pk": str(objeto.pk), "nome": str(objeto)}


def _condominio_para_ditar(request):
    """O condomínio em que esta pessoa pode ditar o texto de uma manutenção.

    Quando o pedido aponta uma manutenção, o condomínio não é escolhido pelo
    navegador: sai do próprio registro — a mesma fonte que a tela mostra —, e a
    permissão é a de quem escreve nela. Sem manutenção indicada, o pedido é o
    de uma manutenção nova: vale o condomínio do formulário, conferido contra
    os condomínios em que a pessoa pode registrar.

    Condomínio fora da lista autorizada não existe para esta pessoa, e a
    resposta é 404 — esconder o botão na tela nunca substituiu esta checagem.
    Nada aqui adivinha o condomínio: ele vem do registro ou do que o pedido
    escolheu, e nunca de um ``first()`` sobre tudo o que a pessoa alcança.
    """
    identificador = (
        request.POST.get("manutencao") or request.GET.get("manutencao") or ""
    ).strip()
    if identificador:
        manutencao = _manutencao_autorizada(request, identificador)
        if not pode_ditar_texto(request.user, manutencao):
            raise Http404("Esta pessoa não pode escrever nesta manutenção.")
        return manutencao.condominio

    autorizados = condominios_para_criar(request.user)
    if not autorizados.exists():
        raise Http404("Nenhum condomínio disponível para registrar manutenção.")

    escolhido = (request.POST.get("condominio") or "").strip()
    if not escolhido:
        raise Http404("Informe o condomínio da manutenção.")

    try:
        condominio = autorizados.filter(pk=escolhido).first()
    except (ValidationError, ValueError, TypeError):
        condominio = None
    if condominio is None:
        raise Http404("Condomínio não autorizado.")
    return condominio


@login_required
def detalhe(request, pk):
    """A manutenção, o que ela é hoje e o que já aconteceu com ela."""
    manutencao = _manutencao_autorizada(request, pk)
    return _render_detalhe(request, manutencao, modal=request.GET.get("abrir"))


@login_required
@require_POST
def editar(request, pk):
    """Atualiza o conteúdo da manutenção. Só quem responde pelo condomínio edita."""
    manutencao = _manutencao_para_editar(request, pk)
    formulario = ManutencaoForm(
        request.POST, condominio=manutencao.condominio, manutencao=manutencao
    )
    if not formulario.is_valid():
        return _render_detalhe(
            request, manutencao, formulario=formulario, modal="editar", status=400
        )

    dados = formulario.cleaned_data
    try:
        editar_manutencao(
            manutencao=manutencao,
            usuario=request.user,
            tipo=dados["tipo"],
            titulo=dados["titulo"],
            descricao_problema=dados["descricao_problema"],
            prioridade=dados["prioridade"],
            local=dados["local"],
            equipamento=dados["equipamento"],
            fornecedor=dados["fornecedor"],
            responsavel=dados["responsavel"],
            data_prevista=dados["data_prevista"],
            proximo_passo=dados["proximo_passo"],
            custo_previsto=dados["custo_previsto"],
            custo_real=dados["custo_real"],
        )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        manutencao.refresh_from_db()
        return _render_detalhe(
            request, manutencao, formulario=formulario, modal="editar", status=400
        )

    messages.success(request, "Manutenção atualizada.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


@login_required
@require_POST
def mudar_status(request, pk):
    """Registra a ação que move a manutenção entre as que esta pessoa alcança."""
    manutencao = _manutencao_para_mudar_status(request, pk)
    permitidos = situacoes_para_mudar(request.user, manutencao)
    formulario = AcaoDeStatusForm(
        request.POST, permitidos=permitidos, manutencao=manutencao
    )
    acao = formulario.cleaned_data.get("acao") if formulario.is_valid() else ""
    if not formulario.is_valid() or not acao:
        if formulario.is_valid():
            formulario.add_error("acao", "Diga o que aconteceu com a manutenção.")
        return _render_detalhe(
            request, manutencao, formulario_status=formulario, modal="reabrir", status=400
        )

    try:
        alterar_status(
            manutencao=manutencao,
            usuario=request.user,
            novo_status=acao,
        )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return redirect("manutencoes:detalhe", pk=manutencao.pk)

    messages.success(request, "Situação atualizada.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


def _mensagem_de_conclusao(request, texto, origem):
    """A mensagem de sucesso da conclusão, com o atalho de normalização quando cabe.

    Quando a origem concluída ainda tem um comunicado em aberto e nada foi dito
    de volta, a mensagem oferece o mesmo toque da tela do comunicado: avisar que
    tudo voltou ao normal. É sugestão — o comunicado só nasce se a pessoa tocar.
    """
    if not precisa_avisar_normalizacao(origem):
        return texto
    aberto = next(
        (c for c in origem.comunicacoes.all() if c.tom_do_selo != TomDoSelo.RESOLVIDO),
        None,
    )
    if aberto is None:
        return texto
    return format_html(
        "{} Há um comunicado em aberto sobre isto: "
        '<form method="post" action="{}" class="d-inline ms-2">'
        '<input type="hidden" name="csrfmiddlewaretoken" value="{}">'
        '<button type="submit" class="btn btn-sm btn-label-success">'
        '<i class="bx bx-check-circle me-1" aria-hidden="true"></i> Avisar que voltou ao normal'
        "</button></form>",
        texto,
        reverse("comunicacao:normalizar", args=[aberto.pk]),
        get_token(request),
    )


@login_required
@require_POST
def concluir(request, pk):
    """Conclui a manutenção dizendo o que foi feito."""
    manutencao = _manutencao_para_concluir(request, pk)
    formulario = ConclusaoDeManutencaoForm(request.POST, request.FILES)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            manutencao,
            formulario_conclusao=formulario,
            modal="concluir",
            status=400,
        )

    arquivos = formulario.arquivos_enviados()
    try:
        with transaction.atomic():
            concluir_manutencao(
                manutencao=manutencao,
                usuario=request.user,
                descricao_servico=formulario.cleaned_data["descricao_servico"],
                custo_real=formulario.cleaned_data["custo_real"],
                data_conclusao=formulario.cleaned_data["data_conclusao"],
            )
            # A foto que sustenta o serviço realizado entra pela porta oficial da
            # evidência, presa à manutenção concluída. Um só passo: serviço, custo
            # e prova valem juntos, ou nenhum deles vale.
            for arquivo in arquivos:
                adicionar_evidencia(
                    manutencao=manutencao,
                    arquivo=arquivo,
                    usuario=request.user,
                    contexto=ContextoEvidencia.GERAL,
                )
            # O material que a manutenção consumiu entra na mesma transação: ou
            # a conclusão e a baixa valem juntas, ou nenhuma das duas vale.
            negativo = _registrar_material(request, manutencao)
    except ErroDeManutencao as erro:
        # O domínio recusou (conferência pendente, por exemplo): a manutenção
        # continua como estava, e o aviso volta pela tela do detalhe.
        messages.error(request, str(erro))
        return redirect("manutencoes:detalhe", pk=manutencao.pk)
    except (ErroDeEvidencia, ErroDeStorage) as erro:
        # O arquivo não passou: o erro fica no próprio modal, para ser corrigido
        # sem perder o serviço que já está escrito.
        formulario.add_error(None, str(erro))
        return _render_detalhe(
            request,
            manutencao,
            formulario_conclusao=formulario,
            modal="concluir",
            status=400,
        )

    messages.success(
        request, _mensagem_de_conclusao(request, "Manutenção concluída.", manutencao)
    )
    if negativo:
        messages.warning(request, "Estoque ficou negativo, confira na contagem.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


@login_required
@require_POST
def contar_novidade(request, pk):
    """Conta, em um passo, onde a manutenção está e o que mudou.

    A pessoa escolhe a situação de agora — andando ou esperando — e escreve a
    novidade. A situação é consequência da fala, nunca uma escolha solta: o
    serviço oficial move a manutenção e o texto entra no histórico como
    acompanhamento. Os dois entram juntos, ou nenhum entra.
    """
    manutencao = _manutencao_para_contar_novidade(request, pk)
    formulario = NovidadeDeManutencaoForm(request.POST)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            manutencao,
            formulario_novidade=formulario,
            modal="novidade",
            status=400,
        )

    novo_status = NOVO_STATUS_DA_NOVEDADE[formulario.cleaned_data["situacao"]]
    try:
        with transaction.atomic():
            alterar_status(
                manutencao=manutencao,
                usuario=request.user,
                novo_status=novo_status,
            )
            registrar_atualizacao(
                manutencao, request.user, formulario.cleaned_data["texto"]
            )
            # O próximo passo anda junto com a novidade: quem conta o que mudou
            # também diz o que espera agora e até quando. Vazio, não mexe.
            definir_proximo_passo(
                manutencao,
                request.user,
                passo=formulario.cleaned_data["proximo_passo"],
                ate=formulario.cleaned_data["proximo_passo_ate"],
            )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return redirect("manutencoes:detalhe", pk=manutencao.pk)

    messages.success(request, "Novidade registrada.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


def _registrar_material(request, manutencao):
    """Registra o material marcado no modal, se a pessoa alcança o estoque.

    Sem acesso ao estoque, o modal nem oferece material — e nada é gravado. O
    que voltar é o aviso de que alguma saída deixou o saldo negativo.
    """
    material = request.POST.get("material", "")
    if not material or not pode_ver_estoque(request.user, manutencao.condominio):
        return False
    _, negativo = material_da_manutencao(
        manutencao=manutencao, usuario=request.user, material=material
    )
    return negativo


@login_required
@require_POST
def cancelar(request, pk):
    """Encerra a manutenção sem que o serviço aconteça."""
    manutencao = _manutencao_para_cancelar(request, pk)
    formulario = CancelamentoDeManutencaoForm(request.POST)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            manutencao,
            formulario_cancelamento=formulario,
            modal="cancelar",
            status=400,
        )

    try:
        cancelar_manutencao(
            manutencao=manutencao,
            usuario=request.user,
            motivo=formulario.cleaned_data["motivo"],
        )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return redirect("manutencoes:detalhe", pk=manutencao.pk)

    messages.success(request, "Manutenção cancelada.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


@login_required
@require_POST
def alternar_ativo(request, pk):
    """Retira a manutenção da operação, ou a devolve, sem apagar nada."""
    manutencao = _manutencao_para_administrar(request, pk)
    novo = not manutencao.ativo
    definir_ativo(manutencao=manutencao, ativo=novo)
    if novo:
        messages.success(request, "Manutenção devolvida à operação.")
    else:
        messages.success(request, "Manutenção retirada da operação.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


@login_required
@require_POST
def definir_fora_de_uso(request, pk):
    """Liga ou desliga a marca "fora de uso" da manutenção, com registro.

    Fora de uso é explícito: só quem responde pela manutenção diz que o
    equipamento ou o lugar não pode ser usado. O serviço grava a marca e o
    evento no histórico na mesma transação, sem mexer na situação do serviço.
    """
    manutencao = _manutencao_para_editar(request, pk)
    fora = not manutencao.fora_de_uso
    definir_fora_de_uso_servico(
        manutencao=manutencao, usuario=request.user, fora=fora
    )
    if fora:
        messages.success(request, "Manutenção marcada como fora de uso.")
    else:
        messages.success(request, "Manutenção voltou a funcionar.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


# -- O ciclo da ocorrência ------------------------------------------------------
#
# Executar, anexar e conferir são passos da mesma ocorrência, e nenhum deles
# conclui a manutenção: a conclusão é decisão à parte, e o domínio a cobra. Cada
# passo tem uma porta própria, e todas escrevem pelo serviço oficial — a view só
# organiza o que a pessoa respondeu. A tela oferece a ação do estado em que a
# ocorrência está; quem decide de verdade é o domínio.


@login_required
@require_POST
def executar(request, pk):
    """Registra que o serviço foi executado, sem concluir a manutenção."""
    manutencao = _manutencao_para_registrar_execucao(request, pk)
    formulario = ExecucaoDeManutencaoForm(request.POST)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            manutencao,
            formulario_execucao=formulario,
            modal="execucao",
            status=400,
        )

    try:
        registrar_execucao(
            manutencao=manutencao,
            usuario=request.user,
            descricao_servico=formulario.cleaned_data["descricao_servico"],
            data_execucao=formulario.cleaned_data["data_execucao"],
        )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return redirect("manutencoes:detalhe", pk=manutencao.pk)

    messages.success(request, "Execução registrada.")
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


@login_required
@require_POST
def conferir(request, pk):
    """Decide a conferência de uma execução: aprovar, reprovar ou não avaliar."""
    manutencao = _manutencao_para_conferir(request, pk)
    formulario = ConferenciaDeManutencaoForm(request.POST)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            manutencao,
            formulario_conferencia=formulario,
            modal="conferir",
            status=400,
        )

    decisao = formulario.cleaned_data["decisao"]
    avaliacoes = avaliacoes_da_conferencia_no_envio(request.POST)
    try:
        if decisao == "aprovar":
            aprovar_conferencia(
                manutencao=manutencao,
                usuario=request.user,
                avaliacoes=avaliacoes,
                observacao=formulario.cleaned_data["observacao"],
            )
        elif decisao == "reprovar":
            reprovar_conferencia(
                manutencao=manutencao,
                usuario=request.user,
                motivo=formulario.cleaned_data["motivo"],
                criterios_nao_conformes=[
                    avaliacao
                    for avaliacao in avaliacoes
                    if avaliacao["resultado"] == ResultadoCriterio.NAO_CONFORME
                ],
            )
        else:
            nao_avaliar_conferencia(
                manutencao=manutencao,
                usuario=request.user,
                observacao=formulario.cleaned_data["observacao"],
            )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return redirect("manutencoes:detalhe", pk=manutencao.pk)

    messages.success(request, RECADO_DA_CONFERENCIA[decisao])
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


@login_required
@require_POST
def anexar_evidencia(request, pk):
    """Anexa provas à ocorrência sem mexer na situação nem na conferência.

    É a mesma evidência da execução, por outra porta: quem só quer guardar a
    prova não precisa registrar execução para isso. Cada arquivo entra pelo
    serviço oficial, que o confere, guarda no bucket privado e anuncia no
    histórico; anexar não conclui, não aprova e não reprova nada.
    """
    manutencao = _manutencao_para_anexar_evidencia(request, pk)
    formulario = EvidenciaDaExecucaoForm(request.POST, request.FILES)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            manutencao,
            formulario_evidencia=formulario,
            modal="evidencia",
            status=400,
        )

    arquivos = formulario.arquivos_enviados()
    try:
        for arquivo in arquivos:
            adicionar_evidencia(
                manutencao=manutencao,
                arquivo=arquivo,
                usuario=request.user,
                contexto=ContextoEvidencia.EXECUCAO,
            )
    except (ErroDeEvidencia, ErroDeStorage) as erro:
        formulario.add_error("evidencias", str(erro))
        return _render_detalhe(
            request,
            manutencao,
            formulario_evidencia=formulario,
            modal="evidencia",
            status=400,
        )

    recado = "Evidência anexada." if len(arquivos) == 1 else "Evidências anexadas."
    messages.success(request, recado)
    return redirect("manutencoes:detalhe", pk=manutencao.pk)


@login_required
def evidencia_arquivo(request, pk, evidencia_id):
    """Entrega o arquivo de uma evidência a quem pode acompanhar a manutenção.

    A autorização é a da própria manutenção: quem não a acompanha não descobre
    que a evidência existe — a resposta é 404, e não uma negativa que
    confirmaria o arquivo. O endereço devolvido é temporário, gerado na hora:
    nunca fica guardado nem circula.
    """
    manutencao = _manutencao_autorizada(request, pk)
    evidencia = get_object_or_404(
        EvidenciaManutencao, pk=evidencia_id, manutencao=manutencao
    )
    try:
        destino = acesso_temporario(evidencia)
    except (ErroDeStorage, ImproperlyConfigured) as erro:
        raise Http404("O arquivo desta evidência não está disponível.") from erro
    return redirect(destino)


@login_required
@require_POST
def ajustar_evidencia(request, pk, evidencia_id):
    """Confirma ou corrige a legenda e a etapa que a IA sugeriu para a foto.

    A leitura da IA é sugestão: quem acompanha a manutenção aceita a legenda,
    reescreve ou troca a etapa com um toque. Só se grava o que a pessoa
    confirmou — a legenda vira texto da evidência, e a etapa roda a ordem da
    tela. A IA continua propondo, nunca decidindo.
    """
    manutencao = _manutencao_para_anexar_evidencia(request, pk)
    evidencia = get_object_or_404(
        EvidenciaManutencao, pk=evidencia_id, manutencao=manutencao
    )

    campos = []
    if "legenda" in request.POST:
        evidencia.legenda = leitura_foto.limpar_legenda(request.POST.get("legenda", ""))
        campos.append("legenda")
    if "etapa" in request.POST:
        leitura = dict(_leitura_da_evidencia(evidencia))
        leitura["etapa"] = leitura_foto.proxima_etapa(leitura.get("etapa"))
        evidencia.leitura_ia = leitura
        campos.append("leitura_ia")
    if campos:
        evidencia.save(update_fields=campos)

    return redirect("manutencoes:detalhe", pk=manutencao.pk)


# -- Planos preventivos ---------------------------------------------------------
#
# A preventiva que volta sempre é uma regra, e a tela de cadastro pergunta só o
# que a gestão decide: o que fazer, onde, com quem, de quanto em quanto e quando
# volta. Quem acompanha e a conferência não são perguntas: o domínio as fixa ao
# gravar, a partir do vínculo de administração do condomínio. Não existe campo
# para nenhuma das duas, e é por isso que ninguém as escolhe por engano.


@login_required
def planos(request):
    """As preventivas que voltam sempre, nos condomínios que esta pessoa acompanha."""
    condominios = _condominios_para_ver(request)
    if request.GET.get("abrir") == "editar":
        plano = _plano_pedido_para_editar(request)
        if plano is not None:
            return _render_planos(request, condominios, plano=plano, modal="editar")
    if request.GET.get("abrir") == "criar":
        # A entrada única das atividades programadas abre o modal de plano por
        # aqui, sem tirar a tela de planos do ar.
        return _render_planos(request, condominios, modal="criar")
    return _render_planos(request, condominios)


@login_required
def criar_plano(request):
    """Registra a regra de uma preventiva. Quem acompanha e a conferência vêm do domínio."""
    if request.method != "POST":
        return redirect("manutencoes:planos")

    condominios = condominios_para_criar(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para registrar plano preventivo.")

    formulario = PlanoPreventivoForm(request.POST, condominios=condominios)
    if not formulario.is_valid():
        return _render_planos(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        with transaction.atomic():
            plano = criar_plano_preventivo(
                condominio=dados["condominio"],
                criado_por=request.user,
                titulo=dados["titulo"],
                local=dados["local"],
                equipamento=dados["equipamento"],
                fornecedor=dados["fornecedor"],
                frequencia_unidade=dados["frequencia_unidade"],
                frequencia_intervalo=dados["frequencia_intervalo"],
                proxima_data_prevista=dados["proxima_data_prevista"],
            )
            # O modelo é aplicado pelo serviço oficial: os critérios são
            # copiados por valor para o plano, e nada liga os dois depois.
            _aplicar_modelo_escolhido(
                plano=plano, dados=dados, usuario=request.user
            )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return _render_planos(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    messages.success(request, "Plano preventivo registrado.")
    # A porta única das atividades programadas: depois de criar, a pessoa volta
    # para a lista que mostra rotina e manutenção juntas, e não para uma tela
    # interna que ela nem chegou a escolher.
    return redirect("rotinas:listagem")


def _volta_para_a_lista(volta, plano) -> str:
    """A lista de atividades programadas com o plano de novo aberto para edição.

    O formulário volta para onde a pessoa estava — e reabre a edição do mesmo
    plano, para os erros caírem ao lado dos campos, sem trocar de tela.
    """
    separador = "&" if "?" in volta else "?"
    return f"{volta}{separador}abrir=editar_plano&item={plano.pk}"


@login_required
@require_POST
def editar_plano(request, pk):
    """Atualiza a regra da preventiva. Só quem responde pelo condomínio edita."""
    plano = _plano_para_editar(request, pk)
    # A edição pode vir da própria lista de atividades programadas: nesse caso a
    # pessoa nunca sai da tela, e o formulário volta para onde ela estava.
    volta = request.POST.get("volta", "")
    de_rotinas = volta.startswith("/rotinas/")
    formulario = PlanoPreventivoForm(
        request.POST, condominio=plano.condominio, plano=plano
    )
    if not formulario.is_valid():
        if de_rotinas:
            for erros in formulario.errors.values():
                for erro in erros:
                    messages.error(request, erro)
            return redirect(_volta_para_a_lista(volta, plano))
        return _render_planos(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            plano=plano,
            modal="editar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        with transaction.atomic():
            editar_plano_preventivo(
                plano=plano,
                titulo=dados["titulo"],
                local=dados["local"],
                equipamento=dados["equipamento"],
                fornecedor=dados["fornecedor"],
                frequencia_unidade=dados["frequencia_unidade"],
                frequencia_intervalo=dados["frequencia_intervalo"],
                proxima_data_prevista=dados["proxima_data_prevista"],
            )
            # Trocar a lista do plano nunca é silencioso: quando já há itens, o
            # serviço só substitui com a confirmação explícita da tela.
            _aplicar_modelo_escolhido(
                plano=plano, dados=dados, usuario=request.user
            )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        if de_rotinas:
            return redirect(_volta_para_a_lista(volta, plano))
        return _render_planos(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            plano=plano,
            modal="editar",
            status=400,
        )

    messages.success(request, "Plano preventivo atualizado.")
    if de_rotinas:
        return redirect(volta)
    return redirect("manutencoes:planos")


@login_required
@require_POST
def pedir_orcamentos_do_plano(request, pk):
    """Abre a ocorrência da próxima vez para receber os orçamentos.

    Pedir orçamentos é adiantar a vez seguinte: a ocorrência precisa existir
    para receber propostas. Quando já existe, é ela que abre; senão, gera agora.
    """
    plano = _plano_para_editar(request, pk)
    ocorrencia = ocorrencia_para_orcamentos(plano=plano, usuario=request.user)
    return redirect(
        reverse("manutencoes:detalhe", args=[ocorrencia.pk]) + "#orcamentos"
    )


@login_required
@require_POST
def avisar_moradores_do_plano(request, pk):
    """Leva a ocorrência do plano para a tela do comunicado.

    Avisar moradores é escrever comunicado: a porta é a mesma de quem cria
    comunicado, e a decisão fica no backend. O plano é resolvido entre os
    condomínios em que a pessoa tem vínculo — quem só tem vínculo operacional
    conhece a existência, mas não escreve aos moradores, e é recusado com 403.
    A ocorrência aberta mais antiga é a vez em campo; sem ela, o comunicado
    nasce da próxima vez, gerada na hora.
    """
    plano = _obter_ou_404(
        PlanoPreventivo.objects.select_related("condominio").filter(
            condominio__in=condominios_do_usuario(request.user)
        ),
        pk,
    )
    if not pode_criar_comunicacao(request.user, plano.condominio):
        raise PermissionDenied(
            "Esta pessoa não escreve comunicado neste condomínio."
        )

    ocorrencia = (
        Manutencao.objects.filter(plano_preventivo=plano)
        .abertas()
        .order_by("competencia_preventiva")
        .first()
    )
    if ocorrencia is None:
        ocorrencia = ocorrencia_para_orcamentos(plano=plano, usuario=request.user)

    return redirect(reverse("comunicacao:criar") + f"?manutencao={ocorrencia.pk}")


def _aplicar_modelo_escolhido(*, plano, dados, usuario) -> None:
    """Aplica ao plano o modelo escolhido na tela, quando houve escolha.

    A decisão de substituir é da tela, e chega como confirmação explícita: sem
    ela, o serviço recusa trocar uma lista que já existe. Nada de critérios é
    copiado aqui — quem copia é o serviço.
    """
    modelo = dados.get("modelo_de_conferencia")
    if modelo is None or not dados.get("usar_modelo_de_conferencia"):
        return
    aplicar_modelo_de_conferencia(
        plano=plano,
        modelo=modelo,
        usuario=usuario,
        substituir=bool(dados.get("substituir_conferencia")),
    )


# -- Modelos de conferência -----------------------------------------------------
#
# A biblioteca de modelos reutilizáveis vive dentro das preventivas, e é
# administrada pela Administradora do condomínio — a mesma autorização dos
# modelos, e nunca ``is_staff``. Quem não administra não enxerga a tela: a
# resposta é 404, para não anunciar o que não é dela.


@login_required
def modelos_de_conferencia(request):
    """A biblioteca de modelos de conferência dos condomínios desta Administradora."""
    condominios = _condominios_para_administrar_modelos(request)
    if request.GET.get("abrir") == "editar":
        modelo = _modelo_pedido_para_editar(request, condominios)
        if modelo is not None:
            return _render_modelos(request, condominios, modelo=modelo, modal="editar")
    return _render_modelos(request, condominios)


@login_required
def novo_modelo(request):
    """Registra um modelo reutilizável de conferência. Só a Administradora."""
    if request.method != "POST":
        return redirect("manutencoes:modelos_conferencia")

    condominios = condominios_para_administrar_modelos(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para administrar modelos.")

    formulario = ModeloDeConferenciaForm(request.POST, condominios=condominios)
    if not formulario.is_valid():
        return _render_modelos(
            request,
            _condominios_para_administrar_modelos(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        criar_modelo_conferencia(
            condominio=dados["condominio"],
            criado_por=request.user,
            nome=dados["nome"],
            descricao=dados["descricao"],
            criterios=criterios_do_modelo_no_envio(request.POST),
        )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return _render_modelos(
            request,
            _condominios_para_administrar_modelos(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    messages.success(request, "Modelo de conferência registrado.")
    return redirect("manutencoes:modelos_conferencia")


@login_required
@require_POST
def editar_modelo(request, pk):
    """Atualiza o roteiro reutilizável, sem alcançar o que já foi copiado dele."""
    modelo = _modelo_autorizado(request, pk)
    formulario = ModeloDeConferenciaForm(
        request.POST, condominio=modelo.condominio, modelo=modelo
    )
    if not formulario.is_valid():
        return _render_modelos(
            request,
            _condominios_para_administrar_modelos(request),
            formulario=formulario,
            modelo=modelo,
            modal="editar",
            status=400,
        )

    dados = formulario.cleaned_data
    try:
        editar_modelo_conferencia(
            modelo=modelo,
            usuario=request.user,
            nome=dados["nome"],
            descricao=dados["descricao"],
            criterios=criterios_do_modelo_no_envio(request.POST),
        )
    except ErroDeManutencao as erro:
        messages.error(request, str(erro))
        return _render_modelos(
            request,
            _condominios_para_administrar_modelos(request),
            formulario=formulario,
            modelo=modelo,
            modal="editar",
            status=400,
        )

    messages.success(request, "Modelo de conferência atualizado.")
    return redirect("manutencoes:modelos_conferencia")


@login_required
@require_POST
def alternar_modelo(request, pk):
    """Retira o modelo das próximas aplicações, ou o devolve, sem apagar nada."""
    modelo = _modelo_autorizado(request, pk)
    novo = not modelo.ativo
    definir_ativo_do_modelo(modelo=modelo, usuario=request.user, ativo=novo)
    if novo:
        messages.success(request, "Modelo de conferência reativado.")
    else:
        messages.success(request, "Modelo de conferência desativado.")
    return redirect("manutencoes:modelos_conferencia")


# -- Autorização ----------------------------------------------------------------
#
# Toda pergunta passa pelo domínio. Quem não enxerga o módulo não descobre que a
# manutenção existe: a resposta é 404. Quem enxerga mas não responde por ela é
# recusado com 403 — a existência já é legítima, a decisão não é.


def _condominios_para_ver(request):
    """Condomínios cujas manutenções esta pessoa acompanha, ou 404."""
    condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise Http404("Nenhuma manutenção disponível para consulta.")
    return condominios


def _manutencao_autorizada(request, pk):
    """Resolve a manutenção dentro dos condomínios que esta pessoa acompanha."""
    condominios = _condominios_para_ver(request)
    return _obter_ou_404(
        Manutencao.objects.select_related(
            "condominio", "responsavel", "local", "equipamento", "fornecedor"
        ).filter(condominio__in=condominios),
        pk,
    )


def _manutencao_para_editar(request, pk):
    """Resolve a manutenção e exige, no backend, o direito de editar o conteúdo."""
    manutencao = _manutencao_autorizada(request, pk)
    if not pode_editar_manutencao(request.user, manutencao):
        raise PermissionDenied("Esta pessoa não responde por esta manutenção.")
    return manutencao


def _manutencao_para_mudar_status(request, pk):
    """Resolve a manutenção e exige, no backend, o direito de mover a situação."""
    manutencao = _manutencao_autorizada(request, pk)
    if not situacoes_para_mudar(request.user, manutencao):
        raise PermissionDenied("Esta pessoa não pode mudar a situação desta manutenção.")
    return manutencao


def _manutencao_para_contar_novidade(request, pk):
    """Resolve a manutenção e exige o direito de contar novidade sobre ela.

    Contar novidade move a situação e escreve no histórico: vale a mesma régua
    de quem move a manutenção. O que já terminou não conta novidade — não há
    andamento a relatar depois do fim.
    """
    manutencao = _manutencao_autorizada(request, pk)
    if manutencao.esta_encerrada or not pode_alterar_status(request.user, manutencao):
        raise PermissionDenied("Esta pessoa não pode contar novidade desta manutenção.")
    return manutencao


def _manutencao_para_concluir(request, pk):
    """Resolve a manutenção e exige, no backend, o direito de concluí-la."""
    manutencao = _manutencao_autorizada(request, pk)
    if not pode_concluir(request.user, manutencao):
        raise PermissionDenied("Esta pessoa não pode concluir esta manutenção.")
    return manutencao


def _manutencao_para_cancelar(request, pk):
    """Resolve a manutenção e exige, no backend, o direito de cancelá-la."""
    manutencao = _manutencao_autorizada(request, pk)
    if not pode_cancelar_manutencao(request.user, manutencao):
        raise PermissionDenied("Esta pessoa não pode cancelar esta manutenção.")
    return manutencao


def _manutencao_para_administrar(request, pk):
    """Resolve a manutenção e exige, no backend, o direito de retirá-la da operação."""
    manutencao = _manutencao_autorizada(request, pk)
    if not pode_administrar_manutencao(request.user, manutencao):
        raise PermissionDenied("Esta pessoa não administra esta manutenção.")
    return manutencao


def _pode_conferir_agora(usuario, manutencao) -> bool:
    """Diz se a conferência pode ser decidida neste momento.

    Quem confere é decidido pelo domínio; quando, pelo estado da ocorrência. Uma
    ocorrência nasce com a conferência pendente mesmo antes de o serviço ser
    executado, então pendente sozinho não basta: a conferência pressupõe uma
    execução registrada, porque é ela que se olha. ``data_execucao`` é o mesmo
    sinal que o domínio usa para recusar — sem ele não há entrega para conferir.
    Depois de aprovada o caminho é concluir, e depois de reprovada é registrar a
    nova execução. Esta é a leitura compartilhada pela tela e pela porta da
    view; a recusa de verdade continua sendo do serviço.
    """
    return (
        pode_conferir(usuario, manutencao)
        and manutencao.data_execucao is not None
        and manutencao.status_conferencia == StatusConferencia.PENDENTE
    )


def _manutencao_para_registrar_execucao(request, pk):
    """Resolve a manutenção e exige, no backend, o direito de registrar execução."""
    manutencao = _manutencao_autorizada(request, pk)
    if not pode_registrar_execucao(request.user, manutencao):
        raise PermissionDenied(
            "Esta pessoa não pode registrar execução desta manutenção."
        )
    return manutencao


def _manutencao_para_conferir(request, pk):
    """Resolve a manutenção e exige, no backend, o direito de conferi-la agora.

    A mesma leitura que a tela usa governa o acesso direto: quem não pode
    conferir neste momento — por não ter o direito, por não haver execução
    registrada ou por a conferência já estar decidida — é recusado aqui, sem
    depender de a tela ter escondido a ação.
    """
    manutencao = _manutencao_autorizada(request, pk)
    if not _pode_conferir_agora(request.user, manutencao):
        raise PermissionDenied(
            "Esta pessoa não pode conferir esta manutenção agora."
        )
    return manutencao


def _manutencao_para_anexar_evidencia(request, pk):
    """Resolve a manutenção e exige, no backend, o direito de anexar prova."""
    manutencao = _manutencao_autorizada(request, pk)
    if not pode_anexar_evidencia(request.user, manutencao):
        raise PermissionDenied(
            "Esta pessoa não pode anexar evidência a esta manutenção."
        )
    return manutencao


def _plano_autorizado(request, pk):
    """Resolve o plano dentro dos condomínios que esta pessoa acompanha."""
    condominios = _condominios_para_ver(request)
    return _obter_ou_404(
        PlanoPreventivo.objects.select_related(
            "condominio", "responsavel", "local", "equipamento", "fornecedor"
        ).filter(condominio__in=condominios),
        pk,
    )


def _pode_editar_plano(usuario, plano) -> bool:
    """Diz se a pessoa responde pelo condomínio deste plano."""
    if plano is None or not getattr(plano, "pk", None):
        return False
    return condominios_para_criar(usuario).filter(pk=plano.condominio_id).exists()


def _plano_para_editar(request, pk):
    """Resolve o plano e exige, no backend, o direito de editar a regra."""
    plano = _plano_autorizado(request, pk)
    if not _pode_editar_plano(request.user, plano):
        raise PermissionDenied("Esta pessoa não responde por este condomínio.")
    return plano


def _plano_pedido_para_editar(request):
    """O plano que a tela pediu para editar, quando esta pessoa pode editá-lo.

    Serve à abertura do formulário por endereço. O que a pessoa não pode editar
    simplesmente não abre — a lista aparece sem o modal, em vez de recusar a
    tela inteira por causa de um parâmetro de endereço.
    """
    pk = request.GET.get("item")
    if not pk or not _eh_uuid(pk):
        return None
    plano = _plano_autorizado(request, pk)
    return plano if _pode_editar_plano(request.user, plano) else None


def _condominios_para_administrar_modelos(request):
    """Condomínios cujos modelos esta pessoa administra, ou 404.

    Só a Administradora chega aqui. Quem não administra nenhum condomínio não é
    avisado de que a biblioteca existe: a resposta é 404.
    """
    condominios = condominios_para_administrar_modelos(request.user)
    if not condominios.exists():
        raise Http404("Nenhum modelo de conferência disponível.")
    return condominios


def _modelo_autorizado(request, pk):
    """Resolve o modelo dentro dos condomínios que esta pessoa administra."""
    condominios = _condominios_para_administrar_modelos(request)
    return _obter_ou_404(
        ModeloConferenciaPreventiva.objects.select_related("condominio").filter(
            condominio__in=condominios
        ),
        pk,
    )


def _modelo_pedido_para_editar(request, condominios):
    """O modelo que a tela pediu para editar, quando esta pessoa pode editá-lo.

    Serve à abertura do formulário por endereço. O que a pessoa não pode editar
    simplesmente não abre — a lista aparece sem o modal, em vez de recusar a tela
    inteira por causa de um parâmetro de endereço.
    """
    pk = request.GET.get("item")
    if not pk or not _eh_uuid(pk):
        return None
    return _obter_ou_404(
        ModeloConferenciaPreventiva.objects.select_related("condominio").filter(
            condominio__in=condominios
        ),
        pk,
    )


def _demanda_de_origem(pk, condominio):
    """A demanda de onde a manutenção veio, quando a tela informou uma.

    A demanda precisa ser do mesmo condomínio da manutenção. O que o navegador
    enviou não decide nada, e uma procedência que não se confirma é recusada em
    vez de guardada pela metade.
    """
    if not pk:
        return None
    if not _eh_uuid(pk):
        raise Http404("Demanda não encontrada.")
    return _obter_ou_404(Demanda.objects.filter(condominio=condominio), pk)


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


# -- Montagem das telas ---------------------------------------------------------


def _cadastros_ativos_entre(modelo, condominios):
    """Os cadastros em uso nos condomínios que a pessoa enxerga, para filtrar.

    A lista deixa escolher local, equipamento e fornecedor de uma vez só, então
    as opções vêm dos condomínios visíveis — sempre em uso, nunca de outro
    condomínio. Sem condomínios, a resposta é vazia.
    """
    if condominios is None:
        return modelo.objects.none()
    return modelo.objects.filter(condominio__in=condominios, ativo=True)


def _detalhes_com_erro(formulario) -> bool:
    """Se algum campo do bloco recolhido trouxe erro, o bloco abre sozinho.

    Só interessam os campos que a tela esconde atrás de "+ Mais detalhes": o que
    está à vista já mostra o próprio erro sem precisar de ajuda.
    """
    if formulario is None:
        return False
    return any(
        formulario.has_error(campo)
        for campo in (
            "responsavel",
            "equipamento",
            "fornecedor",
            "data_prevista",
            "custo_previsto",
            "custo_real",
        )
    )


def _render_listagem(request, condominios, *, formulario=None, modal=None, status=200):
    """Monta a lista com os filtros aplicados e o formulário de nova manutenção."""
    filtros = FiltroDeManutencoesForm(
        request.GET or None,
        condominios=condominios,
        responsaveis=usuarios_elegiveis_entre(condominios),
        locais=_cadastros_ativos_entre(LocalOperacional, condominios),
        equipamentos=_cadastros_ativos_entre(Equipamento, condominios),
        fornecedores=_cadastros_ativos_entre(Fornecedor, condominios),
    )
    # O filtro rápido manda na aba quando está ativo: "Concluídas no mês" abre
    # as concluídas, os demais vivem na operação corrente.
    chip = _chip_da_listagem(request)
    aba = ABA_DO_CHIP.get(chip) if chip else _aba_da_listagem(request)
    pagina_manutencoes = paginar_do_pedido(
        _manutencoes_filtradas(request, condominios, filtros, aba, chip), request.GET
    )
    # O chip "Reincidente" da lista inteira: uma leitura por página, nunca uma
    # consulta por linha.
    reincidentes = pks_reincidentes(pagina_manutencoes.object_list)
    pode_criar_condominios = condominios_para_criar(request.user)
    pode_criar = pode_criar_condominios.exists()
    origem = _origem_pedida(request, pode_criar_condominios) if pode_criar else None

    if formulario is None and pode_criar:
        if origem is not None:
            formulario = ManutencaoForm(
                condominio=origem.condominio, initial=_iniciais_da_demanda(origem)
            )
            # Veio da demanda: o formulário abre preenchido para revisão, sem
            # nada ser gravado antes de quem registra confirmar.
            modal = modal or "criar"
        else:
            formulario = ManutencaoForm(condominios=pode_criar_condominios)

    contexto = {
        "manutencoes": [
            _manutencao_para_tela(
                item, request.user, reincidente=item.pk in reincidentes
            )
            for item in pagina_manutencoes
        ],
        # Os filtros rápidos com o contador exato de cada recorte: cada número é
        # o número de linhas que o chip abre.
        "chips": _chips_da_listagem(request, condominios, filtros, chip),
        "chip": chip,
        "pagina_manutencoes": pagina_manutencoes,
        "filtros": filtros,
        "filtros_ativos": tem_filtros(filtros),
        "filtros_quantos": quantos_filtros(filtros),
        "total": pagina_manutencoes.paginator.count,
        # O recorte em vigor: o que a tela precisa para marcar a aba certa.
        "aba": aba,
        "abas": ABAS_DA_LISTAGEM,
        "pode_criar": pode_criar,
        "formulario_manutencao": formulario,
        # O bloco recolhido abre sozinho quando um campo de dentro trouxe erro:
        # o que a pessoa digitou não fica escondido atrás de um clique.
        "mais_detalhes_aberto": _detalhes_com_erro(formulario),
        "demanda_origem": origem,
        "modal_aberto": modal,
        "mostrar_condominio": condominios.count() > 1,
        # O que a tela pode dizer do arquivo de prova sem expor bytes nem termos
        # técnicos: os formatos aceitos e o tamanho de cada um.
        "limites_evidencia": limites_legiveis(),
        # Ditar é escrever: o microfone só se oferece onde a pessoa poderia
        # registrar manutenção — a mesma permissão que o serviço de transcrição
        # confere no backend. O botão nunca leva a um lugar sem saída.
        "voz_disponivel": audio.disponivel() and pode_criar,
    }
    return render(request, "pages/manutencoes/listagem.html", contexto, status=status)


def _origem_pedida(request, condominios):
    """A demanda que a tela pediu para originar uma manutenção, se houver.

    Só vale a demanda de um condomínio em que esta pessoa pode registrar
    manutenção — sempre conferida no backend, nunca aceita pelo que diz.
    """
    pk = request.GET.get("demanda")
    if not pk or not _eh_uuid(pk):
        return None
    return _obter_ou_404(Demanda.objects.filter(condominio__in=condominios), pk)


def _render_detalhe(
    request,
    manutencao,
    *,
    formulario=None,
    formulario_status=None,
    formulario_novidade=None,
    formulario_conclusao=None,
    formulario_cancelamento=None,
    formulario_execucao=None,
    formulario_conferencia=None,
    formulario_evidencia=None,
    modal=None,
    status=200,
):
    """Monta a tela da manutenção com o que esta pessoa pode fazer com ela."""
    permitidos = situacoes_para_mudar(request.user, manutencao)
    acoes = acoes_de_status(permitidos, manutencao)
    pode_editar = pode_editar_manutencao(request.user, manutencao)
    pode_concluir_agora = pode_concluir(request.user, manutencao)
    pode_cancelar_agora = pode_cancelar_manutencao(request.user, manutencao)
    pode_executar_agora = pode_registrar_execucao(request.user, manutencao)
    pode_conferir_agora = _pode_conferir_agora(request.user, manutencao)
    pode_anexar_agora = pode_anexar_evidencia(request.user, manutencao)
    # Contar novidade só faz sentido enquanto a manutenção anda: ela move a
    # situação e escreve no histórico. O que terminou não conta novidade.
    pode_contar_novidade = (
        not manutencao.esta_encerrada
        and pode_alterar_status(request.user, manutencao)
    )
    # Reabrir é só para o que já terminou e pode voltar: a tela não oferece o
    # retorno a quem ainda está na operação.
    pode_reabrir = manutencao.esta_encerrada and StatusManutencao.ABERTA in permitidos
    # Comprar material para o serviço é a mesma autoridade de registrar compras
    # no condomínio; o que já terminou não compra mais.
    pode_comprar = not manutencao.esta_encerrada and pode_criar_compra(
        request.user, manutencao.condominio
    )

    if (
        (modal == "editar" and not pode_editar)
        or (modal == "reabrir" and not pode_reabrir)
        or (modal == "novidade" and not pode_contar_novidade)
        or (modal == "concluir" and not pode_concluir_agora)
        or (modal == "cancelar" and not pode_cancelar_agora)
        or (modal == "execucao" and not pode_executar_agora)
        or (modal == "conferir" and not pode_conferir_agora)
        or (modal == "evidencia" and not pode_anexar_agora)
    ):
        modal = None

    detalhe = _manutencao_para_detalhe(manutencao)
    historico = _historico_para_tela(manutencao)
    pode_gerar_comunicado = pode_criar_comunicacao(request.user, manutencao.condominio)
    topo = _topo_da_manutencao(
        manutencao=detalhe,
        pode_conferir=pode_conferir_agora,
        pode_registrar_execucao=pode_executar_agora,
        pode_anexar_evidencia=pode_anexar_agora,
        pode_concluir=pode_concluir_agora,
        pode_contar_novidade=pode_contar_novidade,
        pode_reabrir=pode_reabrir,
        pode_editar=pode_editar,
        pode_cancelar=pode_cancelar_agora,
        pode_gerar_comunicado=pode_gerar_comunicado,
        pode_comprar=pode_comprar,
        avisar_portaria=(
            {
                "sugestao": sugestao_de_aviso(manutencao=manutencao),
                "url": reverse("portaria:avisar"),
                "manutencao": str(manutencao.pk),
                "proximo": request.get_full_path(),
            }
            if pode_avisar_a_portaria(request.user, manutencao.condominio)
            else None
        ),
    )

    dados = _dados_da_manutencao(detalhe)
    # Só se pede o que importa agora: executada, a previsão já passou; com o
    # custo real lançado, o previsto não acrescenta nada.
    if detalhe["tem_execucao"] or manutencao.esta_encerrada:
        dados = [item for item in dados if item["campo"] != "data_prevista" or not item["vazio"]]
    if not any(item["campo"] == "custo_real" and item["vazio"] for item in dados):
        dados = [item for item in dados if item["campo"] != "custo_previsto" or not item["vazio"]]
    # Aberta e sem nenhum fato há dias: a frase vira faixa de atenção.
    frase_parada = ""
    if not manutencao.esta_encerrada:
        ultimo = (
            manutencao.historico.order_by("-data_hora")
            .values_list("data_hora", flat=True)
            .first()
        ) or manutencao.criado_em
        frase_parada = frase_de_parada(dias_parado(ultimo))

    # O que a Governança já sabe deste equipamento ou local, e o que já voltou
    # aqui: os dois avisos do topo, lidos na hora e nunca guardados.
    cobertura = cobertura_do_servico(manutencao, request.user)
    reincidencias = reincidencia_da_manutencao(manutencao)

    contexto = {
        "manutencao": detalhe,
        "topo_avisar": topo.get("avisar"),
        # Os orçamentos desta vez só existem na ocorrência de um plano: a
        # proposta responde à vez, não ao plano. Sem plano, a seção não aparece.
        "orcamentos": (
            propostas_tela.bloco_da_manutencao(request, manutencao)
            if manutencao.plano_preventivo_id
            else None
        ),
        # As pranchas do acervo que respondem por esta manutenção: as ligadas ao
        # local e ao equipamento dela, o vínculo explícito e até três sugestões
        # pela disciplina do problema. Operacional abre o PDF; só a gestão liga.
        **(
            acervo.bloco_do_fato(
                condominio=manutencao.condominio,
                documentos=acervo.documentos_da_manutencao(manutencao),
                ligados_ids=[
                    vinculo.documento_id
                    for vinculo in acervo.vinculos_do_fato(manutencao=manutencao)
                ],
                texto=f"{manutencao.titulo} {manutencao.descricao_problema}",
                alvo_tipo="manutencao",
                alvo_id=manutencao.pk,
                voltar=request.get_full_path(),
                pode_ligar=pode_gerenciar_acervo(request.user, manutencao.condominio),
            )
            if pode_ver_acervo(request.user, manutencao.condominio)
            else {}
        ),
        "historico": historico,
        # A garantia e o contrato vigentes que cobrem este serviço. Sem
        # permissão de Governança, ou sem vínculo, ambos vêm vazios e nada
        # aparece na tela.
        "cobertura": cobertura,
        # Os temas que já voltaram a este equipamento ou local, com a última
        # vez e os links das ocorrências.
        "reincidencias": reincidencias,
        # Como o equipamento deve estar quando está bom: a foto de referência
        # dele, ao lado do nome, para comparar com o que a falha mostrou.
        "foto_referencia_equipamento": (
            foto_referencia.endereco(manutencao.equipamento)
            if manutencao.equipamento_id
            else ""
        ),
        # O aviso do modal de conclusão: sem nenhuma foto lida como "depois", a
        # tela lembra que ela costuma fazer falta — sem bloquear quem conclui.
        "tem_foto_do_depois": leitura_foto.tem_etapa_depois(manutencao.evidencias.all()),
        # O topo e a frase de estado: o que a página diz antes de qualquer
        # detalhe — chips do contexto, ações como ícones e a manchete do agora.
        "topo_chips": topo["chips"],
        "topo_acoes": topo["acoes"],
        "topo_menu": topo["menu"],
        "frase": frase_parada or _frase_da_manutencao(detalhe, historico),
        "frase_alerta": bool(frase_parada),
        "dados": dados,
        "dados_faltam": faltam_dos_dados(dados),
        # Ligar um pagamento do balanço a esta manutenção é decidir pelo mês:
        # a mesma autoridade que corrige o balanço.
        "pode_ligar_pagamentos": pode_corrigir_balanco(
            request.user, manutencao.condominio
        ),
        # Os campos que o "Completar" mostra: só os vazios. O resto vai escondido,
        # com o valor atual, para a mesma gravação da edição completa.
        "campos_faltando": [item["campo"] for item in dados if item["vazio"]],
        "pode_editar": pode_editar,
        "pode_alterar_status": bool(acoes),
        "pode_concluir": pode_concluir_agora,
        "pode_cancelar": pode_cancelar_agora,
        "pode_administrar": pode_administrar_manutencao(request.user, manutencao),
        "pode_registrar_execucao": pode_executar_agora,
        "pode_conferir": pode_conferir_agora,
        "pode_anexar_evidencia": pode_anexar_agora,
        # Contar novidade e reabrir são os movimentos que restam depois de tirar
        # a antiga "mudar situação" da tela: a novidade anda enquanto há
        # operação, a reabertura devolve o que já terminou.
        "pode_contar_novidade": pode_contar_novidade,
        "pode_reabrir": pode_reabrir,
        # Comunicar aos moradores é uma capacidade transversal: a manutenção é a
        # origem do aviso, e quem responde pelo condomínio é quem o escreve.
        "pode_gerar_comunicado": pode_criar_comunicacao(
            request.user, manutencao.condominio
        ),
        "formulario_manutencao": formulario
        or ManutencaoForm(
            condominio=manutencao.condominio,
            manutencao=manutencao,
            initial=_iniciais_da_manutencao(manutencao),
        ),
        # O mesmo recolhimento da listagem: se um campo de dentro trouxe erro, o
        # bloco "+ Mais detalhes" já abre aberto na edição.
        "mais_detalhes_aberto": _detalhes_com_erro(formulario),
        "formulario_status": formulario_status
        or AcaoDeStatusForm(permitidos=permitidos, manutencao=manutencao),
        "formulario_novidade": formulario_novidade
        or NovidadeDeManutencaoForm(
            initial={
                "proximo_passo": manutencao.proximo_passo,
                "proximo_passo_ate": manutencao.proximo_passo_ate,
            }
        ),
        # Os chips e a frase do "Contar novidade": a espera e a data vêm
        # preenchidas com o atual, e trocar é opcional.
        "passos_sugeridos": PASSOS_SUGERIDOS,
        "prazos_sugeridos": PRAZOS_SUGERIDOS,
        "frase_do_passo_vencido": _frase_do_passo_vencido(manutencao),
        "formulario_conclusao": formulario_conclusao or ConclusaoDeManutencaoForm(),
        "formulario_cancelamento": formulario_cancelamento
        or CancelamentoDeManutencaoForm(),
        "formulario_execucao": formulario_execucao or ExecucaoDeManutencaoForm(),
        "formulario_conferencia": formulario_conferencia
        or ConferenciaDeManutencaoForm(),
        "formulario_evidencia": formulario_evidencia or EvidenciaDaExecucaoForm(),
        "resultados_da_conferencia": RESULTADOS_DA_CONFERENCIA,
        "modal_aberto": modal,
        # O que a tela pode dizer do arquivo de prova sem expor bytes nem termos
        # técnicos: os formatos aceitos e o tamanho de cada um. É o mesmo
        # contexto da listagem, porque o clipe do concluir é o mesmo.
        "limites_evidencia": limites_legiveis(),
        # Ditar é escrever: o microfone aparece onde a pessoa pode escrever o
        # texto livre desta manutenção — quem a registra neste condomínio ou
        # quem executa o serviço sob sua responsabilidade. É a mesma permissão
        # que o serviço de transcrição confere no backend, para o botão nunca
        # dar em nada.
        "voz_disponivel": audio.disponivel()
        and pode_ditar_texto(request.user, manutencao),
    }
    from apps.cadastros import dependencias
    if manutencao.equipamento_id or manutencao.local_id:
        contexto["impacto"] = dependencias.afetados(
            manutencao.condominio, equipamento=manutencao.equipamento if manutencao.equipamento_id else None,
            local=None if manutencao.equipamento_id else manutencao.local)
        contexto["frase_do_impacto"] = dependencias.frase(manutencao.condominio, contexto["impacto"])
    return render(request, "pages/manutencoes/detalhe.html", contexto, status=status)


def _render_planos(
    request, condominios, *, formulario=None, plano=None, modal=None, status=200
):
    """Monta a tela dos planos com o formulário que estiver em uso.

    Os planos da lista vêm dos condomínios que esta pessoa acompanha. O
    formulário — de criação ou de edição — é único na tela, e é ele que decide
    para qual condomínio o vínculo de administração será lido.
    """
    consulta = (
        PlanoPreventivo.objects.filter(condominio__in=condominios)
        .select_related(
            "condominio", "responsavel", "local", "equipamento", "fornecedor"
        )
        .prefetch_related("criterios_conferencia")
        .order_by("proxima_data_prevista", "titulo")
    )
    pagina_planos = paginar_do_pedido(consulta, request.GET)
    condominios_criaveis = condominios_para_criar(request.user)
    pode_criar = condominios_criaveis.exists()

    formulario_criacao = None
    formulario_edicao = None
    if modal == "editar" and plano is not None:
        formulario_edicao = formulario or PlanoPreventivoForm(
            condominio=plano.condominio,
            plano=plano,
            initial=_iniciais_do_plano(plano),
        )
    elif formulario is not None:
        formulario_criacao = formulario
    elif pode_criar:
        formulario_criacao = PlanoPreventivoForm(condominios=condominios_criaveis)

    condominio_do_formulario = getattr(
        formulario_edicao or formulario_criacao, "condominio_efetivo", None
    )
    acompanhamento, erro_acompanhamento = _acompanhamento_para_tela(
        condominio_do_formulario
    )

    contexto = {
        "planos": [_plano_para_tela(item, request.user) for item in pagina_planos],
        "pagina_planos": pagina_planos,
        "total": pagina_planos.paginator.count,
        "pode_criar": pode_criar,
        "formulario_criacao": formulario_criacao,
        "formulario_edicao": formulario_edicao,
        "plano_em_edicao": plano,
        "modal_aberto": modal,
        "mostrar_condominio": condominios.count() > 1,
        "acompanhamento": acompanhamento,
        "erro_acompanhamento": erro_acompanhamento,
        "pode_administrar_modelos": condominios_para_administrar_modelos(
            request.user
        ).exists(),
        "modelos_disponiveis": _modelos_do_condominio(condominio_do_formulario),
        "modelos_previa": _previa_dos_modelos(condominio_do_formulario),
        "criterios_do_plano": _criterios_do_plano_para_tela(plano),
    }
    return render(request, "pages/manutencoes/planos.html", contexto, status=status)


def _modelos_do_condominio(condominio):
    """Os modelos ativos que podem ser aplicados a um plano deste condomínio."""
    if condominio is None:
        return ModeloConferenciaPreventiva.objects.none()
    return (
        ModeloConferenciaPreventiva.objects.ativos()
        .do_condominio(condominio)
        .prefetch_related("criterios")
    )


def _previa_dos_modelos(condominio) -> list[dict]:
    """Os critérios de cada modelo ativo, como a tela os mostra em prévia.

    É o mesmo conteúdo que será copiado ao aplicar: a prévia não inventa nada
    além do que o modelo já tem.
    """
    return [
        {
            "id": str(modelo.pk),
            "nome": modelo.nome,
            "criterios": [
                {"descricao": criterio.descricao, "obrigatorio": criterio.obrigatorio}
                for criterio in modelo.criterios.all()
            ],
        }
        for modelo in _modelos_do_condominio(condominio)
    ]


def _criterios_do_plano_para_tela(plano) -> list[dict]:
    """Os critérios que o plano já tem, quando há plano em edição."""
    if plano is None:
        return []
    return [
        {"descricao": criterio.descricao, "obrigatorio": criterio.obrigatorio}
        for criterio in plano.criterios_conferencia.all()
    ]


def _render_modelos(
    request, condominios, *, formulario=None, modelo=None, modal=None, status=200
):
    """Monta a biblioteca de modelos com o formulário que estiver em uso.

    Os modelos vêm dos condomínios que esta Administradora responde. O
    formulário — de criação ou de edição — é único na tela, e é ele que decide
    para qual condomínio o vínculo de administração será lido.
    """
    consulta = (
        ModeloConferenciaPreventiva.objects.filter(condominio__in=condominios)
        .select_related("condominio")
        .prefetch_related("criterios")
        .order_by("condominio__nome", "nome")
    )
    modelos = list(consulta)

    formulario_criacao = None
    formulario_edicao = None
    if modal == "editar" and modelo is not None:
        formulario_edicao = formulario or ModeloDeConferenciaForm(
            condominio=modelo.condominio,
            modelo=modelo,
            initial=_iniciais_do_modelo(modelo),
        )
    elif formulario is not None:
        formulario_criacao = formulario
    else:
        formulario_criacao = ModeloDeConferenciaForm(condominios=condominios)

    contexto = {
        "modelos": [_modelo_para_tela(item) for item in modelos],
        "total": len(modelos),
        "formulario_criacao": formulario_criacao,
        "formulario_edicao": formulario_edicao,
        "modelo_em_edicao": modelo,
        "criterios_do_modelo": _criterios_para_tela(modelo),
        "modal_aberto": modal,
        "mostrar_condominio": condominios.count() > 1,
    }
    return render(
        request, "pages/manutencoes/modelos_conferencia.html", contexto, status=status
    )


def _criterios_para_tela(modelo) -> list[dict]:
    """Os critérios do modelo como as linhas do editor precisam deles."""
    if modelo is None:
        return []
    return [
        {"descricao": criterio.descricao, "obrigatorio": criterio.obrigatorio}
        for criterio in modelo.criterios.all()
    ]


def _iniciais_do_modelo(modelo) -> dict:
    """O que o formulário já deve trazer quando o modelo é aberto para edição."""
    return {
        "nome": modelo.nome,
        "descricao": modelo.descricao,
    }


def _modelo_para_tela(modelo) -> dict:
    """O modelo como a linha da biblioteca precisa dele."""
    return {
        "pk": modelo.pk,
        "nome": modelo.nome,
        "descricao": modelo.descricao,
        "condominio": modelo.condominio.nome,
        "criterios": len(modelo.criterios.all()),
        "ativo": modelo.ativo,
        "abrir_edicao": (
            f"{reverse('manutencoes:modelos_conferencia')}"
            f"?abrir=editar&item={modelo.pk}"
        ),
    }


def _base_da_listagem(request, condominios, filtros):
    """O universo visível já passado pelos filtros do formulário.

    Filtro não é recorte de aba nem de chip: é o que a pessoa digitou ou
    escolheu. Fica separado para a lista e os contadores dos chips lerem a mesma
    base — assim o número do chip nunca discorda das linhas que ele mostra.
    """
    queryset = Manutencao.objects.filter(
        condominio__in=condominios, ativo=True
    ).select_related(
        "condominio", "responsavel", "local", "equipamento", "fornecedor",
        "demanda_origem",
    )

    if filtros.is_valid():
        dados = filtros.cleaned_data
        if dados["condominio"]:
            queryset = queryset.filter(condominio=dados["condominio"])
        if dados["status"]:
            queryset = queryset.filter(status=dados["status"])
        if dados["tipo"]:
            queryset = queryset.filter(tipo=dados["tipo"])
        if dados["prioridade"]:
            queryset = queryset.filter(prioridade=dados["prioridade"])
        if dados["responsavel"]:
            queryset = queryset.filter(responsavel=dados["responsavel"])
        if dados["local"]:
            queryset = queryset.filter(local=dados["local"])
        if dados["equipamento"]:
            queryset = queryset.filter(equipamento=dados["equipamento"])
        if dados["fornecedor"]:
            queryset = queryset.filter(fornecedor=dados["fornecedor"])

        previsao = dados["previsao"]
        if previsao == "atrasadas":
            queryset = queryset.atrasadas()
        elif previsao == "hoje":
            queryset = queryset.previstas_para_hoje()
        elif previsao == "proximas":
            queryset = queryset.proximas()
        elif previsao == "sem_previsao":
            queryset = queryset.sem_previsao()

        busca = dados["busca"]
        if busca:
            queryset = queryset.filter(
                Q(titulo__icontains=busca)
                | Q(descricao_problema__icontains=busca)
                | Q(descricao_servico__icontains=busca)
                | Q(local__nome__icontains=busca)
                | Q(equipamento__nome__icontains=busca)
            )

        if dados["minhas"]:
            queryset = queryset.minhas(request.user)

    # O serviço avulso — o que nasceu sem demanda — tem recorte próprio, para a
    # lista dele poder ser aberta direto da lista de demandas.
    if request.GET.get("sem_demanda") == "1":
        queryset = queryset.filter(demanda_origem__isnull=True)

    # Ver as ocorrências de um plano: a lista abre recortada pelo plano
    # preventivo, vinda da lista de atividades programadas.
    plano_pedido = request.GET.get("plano")
    if plano_pedido and _eh_uuid(plano_pedido):
        queryset = queryset.filter(plano_preventivo_id=plano_pedido)

    return queryset


def _recorte_do_chip(queryset, chip):
    """O recorte que um filtro rápido aplica sobre a base visível.

    Cada chip reaproveita uma leitura que o domínio já sustenta: o atraso é a
    data prevista vencida, a espera é a manutenção aguardando, o vazio é a que
    está sem responsável e o concluído é o que fechou neste mês. Nada nasce
    aqui — só a escolha de qual leitura mostrar.
    """
    hoje = timezone.localdate()
    if chip == "atrasadas":
        return queryset.atrasadas()
    if chip == "esperando":
        return queryset.abertas().filter(status=StatusManutencao.AGUARDANDO)
    if chip == "sem_responsavel":
        return queryset.abertas().filter(responsavel__isnull=True)
    if chip == "concluidas_mes":
        inicio_mes = hoje.replace(day=1)
        return queryset.filter(
            status=StatusManutencao.CONCLUIDA,
            data_conclusao__date__gte=inicio_mes,
            data_conclusao__date__lte=hoje,
        )
    return queryset


def _manutencoes_filtradas(request, condominios, filtros, aba=ABA_PADRAO, chip=""):
    """Aplica os filtros e devolve a lista já no recorte da aba ou do chip.

    O recorte da aba é a fronteira do domínio — a operação corrente ou o
    histórico encerrado — e vem depois dos filtros, para os dois valerem juntos.
    Quando um filtro rápido está ativo, ele é o recorte no lugar da aba.
    """
    queryset = _base_da_listagem(request, condominios, filtros)
    if chip:
        queryset = _recorte_do_chip(queryset, chip)
    elif aba == "concluidas":
        queryset = queryset.filter(status__in=SITUACOES_ENCERRADAS)
    else:
        queryset = queryset.abertas()
    return _ordenar_manutencoes(queryset, aba)


def _ordenar_manutencoes(queryset, aba):
    """A ordem padrão de cada recorte: o que pede atenção, ou o que fechou por último."""
    if aba == "concluidas":
        return queryset.order_by(
            F("data_conclusao").desc(nulls_last=True), "-criado_em"
        )
    return queryset.na_ordem_de_atencao()


def _chip_da_listagem(request) -> str:
    """O filtro rápido pedido no endereço, validado — ou vazio, sem nenhum."""
    chip = (request.GET.get("chip") or "").strip().lower()
    return chip if chip in CHIPS_DA_LISTAGEM else ""


def _aba_da_listagem(request) -> str:
    """A aba pedida, validada — ou a operacional, quando não dá para ler."""
    aba = (request.GET.get("aba") or "").strip().lower()
    return aba if aba in ABAS_DA_LISTAGEM else ABA_PADRAO


def _chips_da_listagem(request, condominios, filtros, chip_ativo):
    """Os filtros rápidos com o número exato de linhas que cada um mostra.

    Cada contador sai da mesma base que a lista usa, com o mesmo recorte que o
    chip aplica — por isso o número nunca discorda do que aparece ao clicar. O
    chip ativo fica marcado e, clicado de novo, limpa o filtro.
    """
    base = _base_da_listagem(request, condominios, filtros)
    chips = []
    for chave in CHIPS_DA_LISTAGEM:
        tela = CHIP_NA_TELA[chave]
        ativo = chave == chip_ativo
        chips.append(
            {
                "chave": chave,
                "titulo": tela["titulo"],
                "icone": tela["icone"],
                "tom": tela["tom"],
                "total": _recorte_do_chip(base, chave).count(),
                "ativo": ativo,
                "url": _url_com(
                    request,
                    chip=None if ativo else chave,
                    aba=ABA_DO_CHIP.get(chave, ABA_PADRAO),
                    page=None,
                ),
            }
        )
    return chips


def _url_com(request, **trocas) -> str:
    """O endereço atual com alguns parâmetros trocados, o resto preservado.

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


# -- Tradução para a tela -------------------------------------------------------


def _iniciais_da_demanda(demanda) -> dict:
    """O que a manutenção já sabe quando ela nasce de uma demanda.

    É sugestão, não decisão: o formulário abre preenchido e quem registra revisa
    antes de confirmar. O lugar e o equipamento vêm junto porque a demanda já
    sabe onde o problema está — perguntar de novo seria refazer um trabalho que
    o registro do relato já fez.
    """
    return {
        "titulo": demanda.titulo,
        "descricao_problema": demanda.descricao,
        "responsavel": demanda.responsavel_id,
        "data_prevista": demanda.prazo,
        "local": demanda.local_id,
        "equipamento": demanda.equipamento_id,
    }


def _iniciais_da_manutencao(manutencao) -> dict:
    """O que o formulário já deve trazer quando a manutenção é aberta para edição."""
    return {
        "tipo": manutencao.tipo,
        "titulo": manutencao.titulo,
        "descricao_problema": manutencao.descricao_problema,
        "local": manutencao.local_id,
        "equipamento": manutencao.equipamento_id,
        "fornecedor": manutencao.fornecedor_id,
        "responsavel": manutencao.responsavel_id,
        "data_prevista": manutencao.data_prevista,
        "proximo_passo": manutencao.proximo_passo,
        "custo_previsto": manutencao.custo_previsto,
        "custo_real": manutencao.custo_real,
    }


def _nome_de(usuario) -> str:
    """O nome pelo qual a pessoa é reconhecida na tela."""
    return (
        getattr(usuario, "full_name", "")
        or getattr(usuario, "email", "")
        or "Sem responsável"
    )


def _dinheiro(valor) -> str:
    """O dinheiro como a gestão o lê, ou a ausência dele."""
    if valor is None:
        return "Sem valor"
    return f"R$ {number_format(valor, decimal_pos=2, force_grouping=True)}"


def _custo_da_manutencao(manutencao) -> str:
    """O custo da linha: o que saiu do bolso, ou o previsto, ou nada ainda.

    Quando o serviço já fechou valor, o número real é o que importa; antes
    disso, vale o previsto — dito como previsão, para não se confundir com o que
    já foi gasto. Sem nenhum dos dois, um traço discreto.
    """
    if manutencao.custo_real is not None:
        return _dinheiro(manutencao.custo_real)
    if manutencao.custo_previsto is not None:
        return f"prev. {_dinheiro(manutencao.custo_previsto)}"
    return "—"


def _data_por_extenso(valor) -> str:
    """A data como a gestão a lê, ou a ausência dela."""
    return valor.strftime("%d/%m/%Y") if valor else "Sem previsão"


def _momento_por_extenso(momento) -> str:
    """O momento como a gestão o lê: hoje, ontem ou a data, com a hora."""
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


def _passo_na_tela(manutencao, hoje):
    """Como a espera aparece na linha: o próximo passo e até quando.

    Vencida, é a própria frase do atraso, com o nome do passo: "Retirada
    atrasada 3 dias". Em curso, é "Esperando orçamento · até 06/01"; sem passo,
    a data fala sozinha. Encerrada, é a data, sem julgamento.
    """
    ate = manutencao.proximo_passo_ate
    passo = (manutencao.proximo_passo or "").strip()
    if manutencao.esta_encerrada:
        return _data_por_extenso(ate), "", ""
    if ate and ate < hoje:
        dias = (hoje - ate).days
        plural = "s" if dias != 1 else ""
        if passo:
            return (
                _data_por_extenso(ate),
                f"{passo} atrasado {dias} dia{plural}",
                "danger",
            )
        return _data_por_extenso(ate), f"Atrasada {dias} dia{plural}", "danger"
    if passo and ate:
        return f"Esperando {passo.lower()} · até {ate.strftime('%d/%m')}", "", ""
    if ate:
        return f"Até {ate.strftime('%d/%m')}", "", ""
    if passo:
        return f"Esperando {passo.lower()}", "", ""
    return "", "", ""


def _manutencao_para_tela(manutencao, usuario=None, *, reincidente=False) -> dict:
    """A manutenção como a linha da lista precisa dela.

    As ações por linha saem da mesma regra do domínio que o resto do sistema: a
    interface só desenha o que a pessoa já poderia fazer.
    """
    previsao, situacao, tom = _passo_na_tela(manutencao, timezone.localdate())
    return {
        "pk": manutencao.pk,
        "titulo": manutencao.titulo,
        "tipo": manutencao.get_tipo_display(),
        "tipo_valor": manutencao.tipo,
        "tipo_icone": ICONE_POR_TIPO.get(manutencao.tipo, "bx-wrench"),
        "condominio": manutencao.condominio.nome,
        "responsavel": _nome_de(manutencao.responsavel),
        "local": manutencao.local.nome if manutencao.local else "",
        "equipamento": manutencao.equipamento.nome if manutencao.equipamento else "",
        "fornecedor": (
            manutencao.fornecedor.nome_razao_social if manutencao.fornecedor else ""
        ),
        "previsao": previsao,
        "previsao_situacao": situacao,
        "previsao_tom": tom,
        "prioridade": manutencao.get_prioridade_display(),
        "prioridade_tom": TOM_POR_PRIORIDADE.get(manutencao.prioridade, "secondary"),
        "status": manutencao.get_status_display(),
        "status_valor": manutencao.status,
        "status_tom": TOM_POR_STATUS.get(manutencao.status, "secondary"),
        "status_icone": ICONE_POR_STATUS.get(manutencao.status, "bx-circle"),
        "custo": _custo_da_manutencao(manutencao),
        "encerrada": manutencao.esta_encerrada,
        # O mesmo problema já voltou a este equipamento ou local: um chip
        # pequeno avisa, sem abrir a manutenção.
        "reincidente": reincidente,
        "destaque": destaque_da_linha(
            tom,
            TOM_POR_PRIORIDADE.get(manutencao.prioridade, "secondary"),
            encerrada=manutencao.esta_encerrada,
        ),
        "prioridade_em_destaque": manutencao.prioridade in ("alta", "urgente"),
        "veio_da_demanda": manutencao.demanda_origem_id is not None,
        "demanda_titulo": (
            manutencao.demanda_origem.titulo if manutencao.demanda_origem_id else ""
        ),
        "demanda_origem_pk": manutencao.demanda_origem_id,
        # O ícone só se oferece onde a ação tem destino: concluir exige a
        # permissão de quem encerra o serviço, contar novidade a de quem o move.
        "pode_concluir": usuario is not None and pode_concluir(usuario, manutencao),
        "contar_novidade": (
            usuario is not None
            and not manutencao.esta_encerrada
            and pode_alterar_status(usuario, manutencao)
        ),
        "acoes": _acoes_da_linha(manutencao, usuario),
    }


def _acoes_da_linha(manutencao, usuario):
    """As ações do menu ⋮, já decididas pelo domínio.

    Editar, gerar comunicado e cancelar são o que sobra fora dos ícones do dia a
    dia. Encerrada, a manutenção oferece só reabrir — e só a quem o domínio
    autoriza de volta à operação.
    """
    if usuario is None:
        return []

    destino = reverse("manutencoes:detalhe", args=[manutencao.pk])
    acoes = []

    if manutencao.esta_encerrada:
        if StatusManutencao.ABERTA in situacoes_para_mudar(usuario, manutencao):
            acoes.append(
                {"label": "Reabrir", "icon": "bx-revision", "url": f"{destino}?abrir=reabrir"}
            )
        return acoes

    if pode_editar_manutencao(usuario, manutencao):
        acoes.append(
            {"label": "Editar", "icon": "bx-pencil", "url": f"{destino}?abrir=editar"}
        )
    if pode_criar_comunicacao(usuario, manutencao.condominio):
        acoes.append(
            {
                "label": "Gerar comunicado",
                "icon": "bx-broadcast",
                "url": f"{reverse('comunicacao:criar')}?manutencao={manutencao.pk}",
            }
        )
        acoes.append(
            {
                "label": "Criar aviso programado",
                "icon": "bx-calendar-event",
                "url": f"{reverse('comunicacao:criar')}?aviso=1&manutencao={manutencao.pk}",
            }
        )
    if pode_cancelar_manutencao(usuario, manutencao):
        acoes.append(
            {
                "label": "Cancelar",
                "icon": "bx-x-circle",
                "url": f"{destino}?abrir=cancelar",
                "perigo": True,
            }
        )
    return acoes


def _referencia_da_manutencao(manutencao) -> str:
    """O número curto pelo qual a ocorrência é citada na tela.

    Não é um protocolo guardado — é a leitura curta do próprio identificador,
    derivada e nunca persistida. Serve para a gestão citar a ocorrência sem
    decorar o identificador inteiro.
    """
    return str(manutencao.pk).split("-")[0].upper()


# Como a etapa sugerida pela IA aparece no chip clicável.
ROTULO_DA_ETAPA = {
    "antes": "Antes",
    "durante": "Durante",
    "depois": "Depois",
    "indefinida": "Indefinida",
}


def _leitura_da_evidencia(evidencia) -> dict:
    """O que a IA local leu da foto, quando há leitura — senão, um dicionário vazio."""
    leitura = evidencia.leitura_ia
    return leitura if isinstance(leitura, dict) else {}


def _sugestao_da_evidencia(evidencia) -> str:
    """A legenda que a IA sugeriu, só enquanto não há legenda confirmada."""
    if evidencia.legenda:
        return ""
    return str(_leitura_da_evidencia(evidencia).get("descricao") or "")


def _evidencias_para_tela(manutencao) -> list[dict]:
    """As provas anexadas, como a lista compacta precisa delas.

    Tipo, nome e data bastam para reconhecer o arquivo; o endereço é o da
    própria evidência, que gera um acesso curto na hora de abrir. A leitura da
    IA local entra como sugestão: a descrição, a etapa e a comparação com a foto
    de referência ficam à mão para a pessoa confirmar — nunca como verdade já
    decidida. Nada aqui afirma nada sobre a conferência: a evidência é prova,
    não decisão.
    """
    itens = []
    for evidencia in manutencao.evidencias.select_related("enviada_por").order_by(
        "enviada_em"
    ):
        leitura = _leitura_da_evidencia(evidencia)
        etapa = str(leitura.get("etapa") or "indefinida")
        itens.append(
            {
                "pk": evidencia.pk,
                "tipo": evidencia.get_tipo_midia_display(),
                "nome": evidencia.nome_original or "Arquivo",
                "momento": _momento_por_extenso(evidencia.enviada_em),
                "enviada_por": _nome_de(evidencia.enviada_por),
                "url": reverse(
                    "manutencoes:evidencia_arquivo", args=[manutencao.pk, evidencia.pk]
                ),
                "tem_leitura": bool(leitura),
                "legenda": evidencia.legenda,
                "sugestao": _sugestao_da_evidencia(evidencia),
                "etapa": etapa,
                "etapa_rotulo": ROTULO_DA_ETAPA.get(etapa, ""),
                "diferente_da_referencia": (
                    leitura.get("parece_com_referencia") == "nao"
                ),
                "observacao_referencia": str(
                    leitura.get("observacao_referencia") or ""
                ),
            }
        )
    return itens


def _criterios_da_ocorrencia_para_tela(manutencao) -> list[dict]:
    """Os itens observáveis da ocorrência, como a conferência os lê.

    A lista é o retrato copiado do plano quando a ocorrência nasceu — nunca
    uma busca ao plano de agora. Cada item traz o que já foi respondido, se for
    o caso, para a tela reabrir a conferência com o que ficou registrado.
    """
    return [
        {
            "pk": criterio.pk,
            "descricao": criterio.descricao,
            "obrigatorio": criterio.obrigatorio,
            "resultado": criterio.resultado,
            "resultado_rotulo": criterio.get_resultado_display(),
            "resultado_tom": TOM_POR_RESULTADO.get(criterio.resultado, "secondary"),
            "observacao": criterio.observacao,
            "nao_conforme": criterio.resultado == ResultadoCriterio.NAO_CONFORME,
            # Ninguém respondeu ainda quando o item continua no ponto de partida;
            # a tela usa isto para não escolher uma resposta por conta própria.
            "respondido": criterio.resultado != ResultadoCriterio.NAO_AVALIADO,
        }
        for criterio in manutencao.criterios_conferencia.all()
    ]


def _atencao_para_tela(manutencao):
    """A atenção derivada da ocorrência, ou nada quando não há o que sinalizar.

    A atenção não é guardada: é lida do estado real, pela mesma autoridade do
    resto do sistema. Manutenção encerrada ou fora da operação não pede atenção
    — do mesmo modo que a leitura de conjunto só devolve o que está aberto.
    """
    if manutencao.esta_encerrada or not manutencao.ativo:
        return None

    atencao = _atencao_da_manutencao(
        manutencao,
        hoje=timezone.localdate(),
        dias_antecedencia=_dias_de_antecedencia(None),
    )
    if atencao is None:
        return None
    return {
        "titulo": atencao.titulo,
        "mensagem": atencao.mensagem,
        "acao": atencao.acao_sugerida,
    }


TOM_DO_CHIP = {
    "success": "sucesso",
    "warning": "alerta",
    "danger": "alerta",
    "info": "teal",
    "primary": "teal",
}


def _chip_tom(tom):
    """O tom do badge traduzido para a cor do chip da tela."""
    return TOM_DO_CHIP.get(tom, "neutro")


def _topo_da_manutencao(
    *,
    manutencao,
    pode_conferir,
    pode_registrar_execucao,
    pode_anexar_evidencia,
    pode_concluir,
    pode_contar_novidade,
    pode_reabrir,
    pode_editar,
    pode_cancelar,
    pode_gerar_comunicado,
    pode_comprar,
    avisar_portaria=None,
):
    """O topo do detalhe: chips do contexto e as ações como ícones.

    O dia a dia fica à vista — conferir, registrar execução, concluir, contar
    novidade, anexar evidência. O que é raro vive no menu ⋮. Encerrada, a
    manutenção só oferece reabrir, e só a quem o domínio autoriza.
    """
    chips = [
        {
            "icone": "bx-circle",
            "texto": manutencao["status"],
            "tom": CHIP_POR_STATUS.get(manutencao["status_valor"], "neutro"),
        },
        {"icone": "bx-cog", "texto": manutencao["tipo"], "tom": "neutro"},
    ]
    # Prioridade só aparece quando foge do comum: "normal" não diz nada.
    if manutencao["prioridade_tom"] not in ("secondary", ""):
        chips.insert(
            1,
            {
                "icone": "bx-flag",
                "texto": f"Prioridade {manutencao['prioridade'].lower()}",
                "tom": _chip_tom(manutencao["prioridade_tom"]),
            },
        )
    if manutencao["local"]:
        chips.append(
            {"icone": "bx-map-pin", "texto": manutencao["local"], "tom": "neutro"}
        )

    acoes = []
    if pode_conferir:
        acoes.append(
            {
                "tipo": "modal",
                "icone": "bx-check-shield",
                "rotulo": "Conferir execução",
                "alvo": "#conferir-execucao",
            }
        )
    elif pode_registrar_execucao:
        acoes.append(
            {
                "tipo": "modal",
                "icone": "bx-play-circle",
                "rotulo": (
                    "Registrar nova execução"
                    if manutencao["conferencia_reprovada"]
                    else "Registrar execução"
                ),
                "alvo": "#registrar-execucao",
            }
        )
    # Quando o aviso amarelo já oferece "Concluir a manutenção", o topo não
    # repete o botão: uma ação, um lugar.
    atencao = manutencao.get("atencao") or {}
    concluir_no_aviso = atencao.get("titulo") == "Aguardando conclusão"
    if pode_concluir and not concluir_no_aviso:
        acoes.append(
            {
                "tipo": "modal",
                "icone": "bx-check-circle",
                "rotulo": "Concluir",
                "alvo": "#concluir-manutencao",
            }
        )
    if pode_contar_novidade:
        acoes.append(
            {
                "tipo": "modal",
                "icone": "bx-message-rounded-dots",
                "rotulo": "Contar novidade",
                "alvo": "#contar-novidade",
            }
        )
    if pode_anexar_evidencia:
        acoes.append(
            {
                "tipo": "modal",
                "icone": "bx-paperclip",
                "rotulo": "Adicionar evidência",
                "alvo": "#anexar-evidencia",
            }
        )

    # Comprar material nasce do serviço: o caminho é o mesmo modal curto de
    # compra, já ligado a esta manutenção. Enquanto a peça é esperada, a ação
    # fica à vista; nos outros casos, vive no menu ⋮ — uma ação, um lugar.
    comprar_material = None
    if pode_comprar and not manutencao["encerrada"]:
        comprar_material = {
            "tipo": "link",
            "icone": "bx-cart-add",
            "rotulo": "Comprar material",
            "url": (
                f"{reverse('compras:listagem')}?abrir=manual"
                f"&manutencao={manutencao['pk']}"
            ),
        }
        if manutencao["status_valor"] == StatusManutencao.AGUARDANDO:
            acoes.append(comprar_material)

    menu = []
    if manutencao["encerrada"]:
        if pode_reabrir:
            menu.append(
                {
                    "tipo": "modal",
                    "icone": "bx-revision",
                    "rotulo": "Reabrir",
                    "alvo": "#reabrir-manutencao",
                }
            )
    else:
        if pode_editar:
            menu.append(
                {
                    "tipo": "modal",
                    "icone": "bx-pencil",
                    "rotulo": "Editar manutenção",
                    "alvo": "#editar-manutencao",
                }
            )
        if pode_gerar_comunicado:
            menu.append(
                {
                    "tipo": "link",
                    "icone": "bx-broadcast",
                    "rotulo": "Gerar comunicado",
                    "url": f"{reverse('comunicacao:criar')}?manutencao={manutencao['pk']}",
                }
            )
            menu.append(
                {
                    "tipo": "link",
                    "icone": "bx-calendar-event",
                    "rotulo": "Criar aviso programado",
                    "url": f"{reverse('comunicacao:criar')}?aviso=1&manutencao={manutencao['pk']}",
                }
            )
        # Fora do caso "esperando peça", comprar material vive aqui.
        if (
            comprar_material is not None
            and manutencao["status_valor"] != StatusManutencao.AGUARDANDO
        ):
            menu.append(comprar_material)
        # Fora de uso é uma marca explícita de quem responde pela manutenção: diz
        # que o equipamento ou o lugar não pode ser usado — e o mesmo item
        # desliga. Some quando a manutenção já encerrou, porque aí ela sai da
        # lista sozinha.
        if pode_editar:
            menu.append(
                {
                    "tipo": "post",
                    "icone": (
                        "bx-check-circle"
                        if manutencao.get("fora_de_uso")
                        else "bx-block"
                    ),
                    "rotulo": (
                        "Voltou a funcionar"
                        if manutencao.get("fora_de_uso")
                        else "Marcar fora de uso"
                    ),
                    "url": reverse(
                        "manutencoes:definir_fora_de_uso", args=[manutencao["pk"]]
                    ),
                }
            )
        if pode_cancelar and manutencao["status_valor"] != StatusManutencao.CANCELADA:
            menu.append(
                {
                    "tipo": "modal",
                    "icone": "bx-x-circle",
                    "rotulo": "Cancelar manutenção",
                    "alvo": "#cancelar-manutencao",
                    "perigo": True,
                }
            )
    # Avisar a portaria: o recado curto que a guarita precisa saber agora. Vive
    # no ⋮ porque é raro e é de quem responde pelo condomínio.
    if avisar_portaria:
        menu.append(
            {
                "tipo": "modal",
                "icone": "bx-bell",
                "rotulo": "Avisar a portaria",
                "alvo": "#eithra-avisar-portaria",
            }
        )
    return {"chips": chips, "acoes": acoes, "menu": menu, "avisar": avisar_portaria}


def _dados_da_manutencao(manutencao):
    """Os dados do documento, uma vez cada, com o que falta marcado.

    A ordem é a de quem lê a ocorrência: quem responde, em quê, com quem,
    quando está previsto e quanto custa. O local não entra aqui: ele já é um
    chip no topo, e cada dado aparece uma vez só na tela. O que não foi definido
    continua na lista — mostrar "definir" é dizer que o dado existe e ainda não
    foi preenchido.
    """
    return [
        {
            "rotulo": "Responsável",
            "campo": "responsavel",
            "valor": manutencao["responsavel"],
            "vazio": manutencao["responsavel"] in ("", "Sem responsável"),
        },
        {
            "rotulo": "Equipamento",
            "campo": "equipamento",
            "valor": manutencao["equipamento"],
            "vazio": not manutencao["equipamento"],
        },
        {
            "rotulo": "Fornecedor",
            "campo": "fornecedor",
            "valor": manutencao["fornecedor"],
            "vazio": not manutencao["fornecedor"],
        },
        {
            "rotulo": "Previsão",
            "campo": "data_prevista",
            "valor": manutencao["previsao"],
            "vazio": manutencao["previsao"] in ("", "Sem previsão"),
        },
        {
            "rotulo": "Custo previsto",
            "campo": "custo_previsto",
            "valor": manutencao["custo_previsto"],
            "vazio": manutencao["custo_previsto"] in ("", "Sem valor"),
        },
        {
            "rotulo": "Custo real",
            "campo": "custo_real",
            "valor": manutencao["custo_real"],
            "vazio": manutencao["custo_real"] in ("", "Sem valor"),
        },
    ]


def _frase_da_manutencao(manutencao, historico) -> str:
    """A frase que resume o estado atual, no idioma de quem acompanha."""
    if manutencao["status_valor"] == StatusManutencao.CONCLUIDA:
        frase = f"Concluída em {manutencao['conclusao']}."
        servico = (manutencao["servico"] or "").strip()
        if servico:
            frase = f"{frase[:-1]}: {servico}"
        return frase
    if manutencao["status_valor"] == StatusManutencao.CANCELADA:
        return "Cancelada — o serviço não chegou a acontecer."
    # A novidade é o último fato que não seja o próprio registro de criação: o
    # que mudou desde que a manutenção nasceu. Sem nenhum, resta dizer desde
    # quando ninguém contou nada.
    novidades = [
        evento for evento in historico if evento["tipo"] != "Manutenção criada"
    ]
    if novidades:
        ultima = novidades[-1]
        return f"Última novidade: {ultima['descricao'] or ultima['tipo']}."
    return f"Ninguém registrou novidade desde {manutencao['criada_em']}."


def _compras_da_manutencao_para_tela(manutencao) -> list[dict]:
    """As compras ligadas a esta manutenção, da mais recente para a mais antiga."""
    return [
        {
            "pk": compra.pk,
            "valor": _dinheiro(compra.total_calculado()),
            "fornecedor": (
                compra.fornecedor.nome_razao_social if compra.fornecedor_id else ""
            ),
            "status": compra.get_status_display(),
            "confirmada": compra.esta_confirmada,
            "url": reverse("compras:detalhe", args=[compra.pk]),
        }
        for compra in manutencao.compras_originadas.select_related("fornecedor").order_by(
            "-criado_em"
        )
    ]


def _manutencao_para_detalhe(manutencao) -> dict:
    """A manutenção como a página dela precisa: os dados e o que dá para fazer."""
    dados = _manutencao_para_tela(manutencao)
    # O que os balanços já pagaram por esta manutenção manda no custo real: se
    # há vínculo, o valor é calculado; sem vínculo, vale o que foi digitado.
    pago = vinculos.pago_da_manutencao(manutencao)
    custo_real_calculado = pago > 0
    custo_real = _dinheiro(pago if custo_real_calculado else manutencao.custo_real)
    if custo_real_calculado:
        custo_real = f"{custo_real} · calculado dos balanços"
    dados.update(
        {
            "referencia": _referencia_da_manutencao(manutencao),
            "problema": manutencao.descricao_problema,
            "servico": manutencao.descricao_servico,
            "fornecedor": (
                manutencao.fornecedor.nome_razao_social if manutencao.fornecedor else ""
            ),
            "custo_previsto": _dinheiro(manutencao.custo_previsto),
            "custo_real": custo_real,
            "custo_real_calculado": custo_real_calculado,
            "pago": _dinheiro(pago),
            "pagamentos": vinculos.pagamentos_para_tela(manutencao, "manutencao"),
            # As compras que nasceram deste serviço, para a tela mostrar valor,
            # fornecedor e situação sem sair da manutenção.
            "compras": _compras_da_manutencao_para_tela(manutencao),
            # A peça esperada chegou: a compra ligada foi confirmada e a
            # manutenção ainda está parada aguardando — hora de voltar a andar.
            "peca_chegou": (
                manutencao.status == StatusManutencao.AGUARDANDO
                and manutencao.compras_originadas.filter(
                    status=StatusCompra.CONFIRMADA
                ).exists()
            ),
            "inicio": _momento_por_extenso(manutencao.data_inicio),
            "conclusao": _momento_por_extenso(manutencao.data_conclusao),
            "execucao": _momento_por_extenso(manutencao.data_execucao),
            "tem_execucao": manutencao.data_execucao is not None,
            "criada_em": _momento_por_extenso(manutencao.criado_em),
            "criada_por": _nome_de(manutencao.criado_por),
            "demanda_origem": (
                manutencao.demanda_origem.titulo if manutencao.demanda_origem_id else ""
            ),
            "demanda_origem_pk": manutencao.demanda_origem_id,
            "ativo": manutencao.ativo,
            "fora_de_uso": manutencao.fora_de_uso,
            # A conferência é um vocabulário à parte da situação, e a tela lê as
            # três palavras do estado para dizer onde ela está e o que vem agora.
            "exige_conferencia": manutencao.exige_conferencia,
            "conferencia": manutencao.get_status_conferencia_display(),
            "conferencia_valor": manutencao.status_conferencia,
            "conferencia_tom": TOM_POR_CONFERENCIA.get(
                manutencao.status_conferencia, "secondary"
            ),
            "conferencia_pendente": (
                manutencao.status_conferencia == StatusConferencia.PENDENTE
            ),
            "conferencia_aprovada": (
                manutencao.status_conferencia == StatusConferencia.APROVADA
            ),
            "conferencia_reprovada": (
                manutencao.status_conferencia == StatusConferencia.REPROVADA
            ),
            "criterios": _criterios_da_ocorrencia_para_tela(manutencao),
            "evidencias": _evidencias_para_tela(manutencao),
            "atencao": _atencao_para_tela(manutencao),
        }
    )
    dados["tem_criterios"] = bool(dados["criterios"])
    dados["nao_conformes"] = [
        criterio["descricao"] for criterio in dados["criterios"] if criterio["nao_conforme"]
    ]
    return dados


def _historico_para_tela(manutencao) -> list[dict]:
    """O que aconteceu com a manutenção, do começo para o fim."""
    return [
        {
            "momento": _momento_por_extenso(evento.data_hora),
            "tipo": evento.get_tipo_evento_display(),
            "descricao": evento.descricao,
            "quem": _nome_de(evento.usuario),
        }
        for evento in manutencao.historico.select_related("usuario").order_by("data_hora")
    ]


# As respostas prontas de frequência, como a tela as mostra. "Personalizar" não
# entra: ele não é uma regra, é o caminho para dizer o número e a unidade.
ROTULO_DE_FREQUENCIA = dict(ESCOLHA_DE_FREQUENCIA)


def _frequencia_por_extenso(plano) -> str:
    """A frequência do plano na linguagem de quem cuida do condomínio."""
    escolha = escolha_de_frequencia(plano.frequencia_unidade, plano.frequencia_intervalo)
    if escolha != "personalizar":
        return ROTULO_DE_FREQUENCIA[escolha]
    unidade = FrequenciaUnidade(plano.frequencia_unidade).label.lower()
    return f"A cada {plano.frequencia_intervalo} {unidade}"


def _acompanhamento_para_tela(condominio):
    """Quem acompanha o plano, para a tela mostrar — ou o motivo de não haver.

    A resposta é a mesma que o cadastro vai gravar: a Administradora do
    condomínio, lida do vínculo. Quando o domínio não consegue responder sem
    adivinhar, a tela recebe o motivo em vez de uma pessoa inventada.
    """
    if condominio is None:
        return None, ""
    try:
        return acompanhamento_do_plano(condominio), ""
    except ErroDeManutencao as erro:
        return None, str(erro)


def _iniciais_do_plano(plano) -> dict:
    """O que o formulário já deve trazer quando o plano é aberto para edição.

    A frequência volta à pergunta que a tela faz: uma regra guardada como
    "todo mês" reaparece como "Todo mês", e uma regra sem resposta pronta volta
    como "Personalizar" com o número e a unidade já preenchidos.
    """
    return {
        "titulo": plano.titulo,
        "local": plano.local_id,
        "equipamento": plano.equipamento_id,
        "fornecedor": plano.fornecedor_id,
        "frequencia": escolha_de_frequencia(
            plano.frequencia_unidade, plano.frequencia_intervalo
        ),
        "frequencia_intervalo_personalizado": plano.frequencia_intervalo,
        "frequencia_unidade_personalizada": plano.frequencia_unidade,
        "proxima_data_prevista": plano.proxima_data_prevista,
    }


def _plano_para_tela(plano, usuario=None) -> dict:
    """O plano como a linha da lista precisa dele."""
    return {
        "pk": plano.pk,
        "titulo": plano.titulo,
        "condominio": plano.condominio.nome,
        "local": plano.local.nome if plano.local else "",
        "equipamento": plano.equipamento.nome if plano.equipamento else "",
        "fornecedor": plano.fornecedor.nome_razao_social if plano.fornecedor else "",
        "responsavel": _nome_de(plano.responsavel),
        "frequencia": _frequencia_por_extenso(plano),
        "proxima": _data_por_extenso(plano.proxima_data_prevista),
        "ativo": plano.ativo,
        # Plano com a próxima data já passada está atrasado; plano sem o que
        # conferir está incompleto. Plano desligado não chama o olho.
        "destaque": destaque_da_linha(
            "danger"
            if plano.proxima_data_prevista
            and plano.proxima_data_prevista < timezone.localdate()
            else "",
            "warning" if not plano.criterios_conferencia.all() else "",
            encerrada=not plano.ativo,
        ),
        "exige_conferencia": plano.exige_conferencia,
        # A conferência é sempre exigida; o que pode faltar é o que conferir.
        # Esta é uma leitura derivada do próprio plano, sem novo estado.
        "tem_criterios_conferencia": bool(plano.criterios_conferencia.all()),
        "pode_editar": bool(usuario) and _pode_editar_plano(usuario, plano),
        "abrir_edicao": f"{reverse('manutencoes:planos')}?abrir=editar&item={plano.pk}",
        # Pedir orçamentos só faz sentido para o que volta em breve e ainda não
        # tem prestador definido — é adiantar a vez seguinte, não um atalho perene.
        "pedir_orcamentos": (
            not plano.fornecedor_id
            and plano.ativo
            and plano.proxima_data_prevista is not None
            and (plano.proxima_data_prevista - timezone.localdate()).days <= 30
        ),
        "pedir_orcamentos_url": reverse(
            "manutencoes:pedir_orcamentos_do_plano", args=[plano.pk]
        ),
    }
