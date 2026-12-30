"""Telas de rotinas recorrentes.

Uma rotina é a regra que faz uma atividade voltar a acontecer sem depender de
alguém lembrar; a execução é a ocorrência concreta daquela regra. A tela da
rotina mostra o combinado — o ritmo, o contexto e a próxima data — e as
ocorrências que já caíram. A tela das execuções é a lista de trabalho: o que
está atrasado, o que cai hoje e o que vem por aí.

A autorização é decidida no backend, sempre a partir do vínculo ativo da pessoa
com o condomínio. Quem não enxerga o módulo não descobre que a rotina existe: a
resposta é 404. Quem enxerga mas não responde por ela é recusado com 403 — a
existência já é legítima, a decisão não é. A operação não alcança o cadastro das
rotinas: o que ela vê são as ocorrências atribuídas a ela, na mesma rota, com o
conteúdo filtrado.
"""
from datetime import date, timedelta
from itertools import groupby

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
from apps.comunidade.models import Pessoa
from apps.comunicacao.permissoes import (
    condominios_para_criar as condominios_para_comunicar,
)
from apps.core import audio
from apps.core.detalhe import destaque_da_linha
from apps.core.filtros import quantos_filtros, tem_filtros
from apps.core.paginacao import paginar_do_pedido
from apps.demandas.evidencias import (
    ErroDeEvidencia,
    anexar_evidencias,
    limites_legiveis,
)
from apps.demandas.services import registrar_evidencia_anexada
from apps.estoque.permissoes import pode_ver_estoque
from apps.estoque.services import material_da_ocorrencia
from apps.manutencoes.forms import PlanoPreventivoForm
from apps.manutencoes.models import Manutencao, PlanoPreventivo
from apps.manutencoes.permissoes import (
    condominios_para_criar as condominios_para_criar_plano,
)
from apps.manutencoes.views import _iniciais_do_plano, _plano_pedido_para_editar

from .biblioteca import (
    ErroDeBiblioteca,
    ativar_modelo,
    marcar_nao_aplica,
    modelos_para_condominio,
    reabrir_modelo,
)
from .constants import (
    CategoriaRotina,
    MOTIVOS_DE_LIMPEZA,
    Periodicidade,
    ResultadoExecucao,
    StatusExecucao,
    StatusItemChecklist,
)
from .forms import (
    AtivacaoModeloForm,
    ChecklistForm,
    ConclusaoDeExecucaoForm,
    DemandaDaExecucaoForm,
    FiltroDeExecucoesForm,
    FiltroDeRotinasForm,
    InicioDeExecucaoForm,
    ItemDoChecklistForm,
    JustificativaDaExecucaoForm,
    ManutencaoDaExecucaoForm,
    RotinaForm,
    TratamentoDeItemForm,
)
from .models import (
    DecisaoModeloAtividade,
    ExecucaoRotina,
    EstadoModeloAtividade,
    ItemExecucaoChecklist,
    ItemModeloChecklist,
    ModeloAtividadeProgramada,
    RotinaRecorrente,
)
from .permissoes import (
    checklists_para_ver,
    condominios_da_limpeza,
    condominios_para_checklist,
    condominios_para_criar,
    condominios_para_ver,
    execucoes_para_ver,
    pode_abrir_problema_na_limpeza,
    pode_administrar_checklist,
    pode_administrar_rotina,
    pode_cancelar_execucao,
    pode_concluir,
    pode_criar_em_algum_condominio,
    pode_editar_checklist,
    pode_editar_item_do_checklist,
    pode_editar_rotina,
    pode_gerar_demanda,
    pode_gerar_execucao,
    pode_gerar_manutencao,
    pode_ignorar,
    pode_iniciar,
    pode_marcar_item_da_limpeza,
    pode_tratar_item,
    pode_ver_limpeza,
    rotinas_para_ver,
    usuarios_elegiveis_entre,
)
from .services import (
    ErroDeRotina,
    abrir_demanda_da_execucao,
    cancelar_execucao,
    concluir_execucao,
    criar_checklist,
    criar_item_do_checklist,
    criar_manutencao_da_execucao,
    criar_rotina,
    definir_ativo,
    definir_checklist_ativo,
    definir_item_do_checklist_ativo,
    duplicar_rotina,
    editar_checklist,
    editar_item_do_checklist,
    editar_rotina,
    gerar_proxima_execucao,
    ignorar_execucao,
    iniciar_execucao,
    remover_item_do_checklist,
    reordenar_itens_do_checklist,
    tratar_item_checklist,
    trocar_executante_em_lote,
)

# Quantas ocorrências recentes a ficha da rotina mostra. A ficha é um resumo,
# não um arquivo: o histórico inteiro vive na lista de ocorrências.
LIMITE_DE_OCORRENCIAS_NA_FICHA = 50
RESUMO_DA_ROTINA = (
    ("titulo", "Atividade"),
    ("descricao", "Descrição"),
    ("tipo", "Tipo"),
    ("prioridade", "Prioridade"),
    ("periodicidade_tipo", "Periodicidade"),
    ("intervalo", "A cada"),
    ("dia_semana", "Dia da semana"),
    ("dia_mes", "Dia do mês"),
    ("mes_ano", "Mês"),
    ("data_inicio", "Início"),
    ("data_fim", "Fim"),
    ("responsavel", "Responsável"),
    ("local", "Local"),
    ("equipamento", "Equipamento"),
    ("fornecedor", "Fornecedor"),
    ("checklist_modelo", "Checklist"),
    ("gera_manutencao", "Manutenção preventiva"),
)

# Tom de cada situação de execução no badge. Discreto: a lista inteira não
# pode gritar.
TOM_POR_STATUS = {
    StatusExecucao.PENDENTE: "secondary",
    StatusExecucao.EM_ANDAMENTO: "primary",
    StatusExecucao.CONCLUIDA: "success",
    StatusExecucao.IGNORADA: "warning",
    StatusExecucao.CANCELADA: "secondary",
}

# Tom de cada situação de uma tarefa do checklist. Discreto também: a lista
# inteira não pode gritar.
TOM_DO_STATUS_DO_ITEM = {
    StatusItemChecklist.PENDENTE: "secondary",
    StatusItemChecklist.CONCLUIDO: "success",
    StatusItemChecklist.NAO_APLICAVEL: "secondary",
}


@login_required
def listagem(request):
    """As rotinas dos condomínios desta pessoa, ou as ocorrências dela.

    Quem responde ou supervisiona chega ao cadastro das rotinas. A operação não
    alcança o cadastro: a mesma rota recebe o conteúdo filtrado, e o que aparece
    são as ocorrências atribuídas a ela.
    """
    condominios = _condominios_para_ver(request)
    if not pode_criar_em_algum_condominio(request.user):
        return _render_execucoes(request, condominios)
    return _render_listagem(request, condominios)


@login_required
def criar(request):
    """Registra uma rotina nova. A primeira ocorrência nasce junto."""
    if request.method != "POST":
        return redirect("rotinas:listagem")

    condominios = condominios_para_criar(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para registrar rotina.")

    formulario = RotinaForm(request.POST, condominios=condominios)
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
        rotina = criar_rotina(
            condominio=dados["condominio"],
            criado_por=request.user,
            titulo=dados["titulo"],
            tipo=dados["tipo"],
            categoria=dados["categoria"],
            descricao=dados["descricao"],
            periodicidade_tipo=dados["periodicidade_tipo"],
            intervalo=dados["intervalo"],
            dia_semana=dados["dia_semana"],
            dia_mes=dados["dia_mes"],
            mes_ano=dados["mes_ano"],
            data_inicio=dados["data_inicio"],
            data_fim=dados["data_fim"],
            responsavel=dados["responsavel"],
            executante=dados["executante"],
            local=dados["local"],
            equipamento=dados["equipamento"],
            fornecedor=dados["fornecedor"],
            checklist_modelo=dados["checklist_modelo"],
            prioridade=dados["prioridade"],
            gera_manutencao=dados["gera_manutencao"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return _render_listagem(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            modal="criar",
            status=400,
        )

    messages.success(request, "Rotina registrada.")
    return redirect("rotinas:detalhe", pk=rotina.pk)


@login_required
@require_POST
def transcrever_audio(request):
    """Transforma a fala em texto no relato de uma rotina nova — e para aí.

    Esta é a porta de áudio das Rotinas, e ela termina no texto. Recebe o
    recado falado, devolve a transcrição fiel e descarta o arquivo: não
    interpreta, não sugere periodicidade nem responsável, não cria nada. O
    texto cai no mesmo campo que a pessoa digitaria, e daí em diante o caminho
    é o do relato escrito.

    Falar é uma forma de escrever, não um caminho paralelo: por isso a
    permissão é a própria de registrar rotina — quem cria, registra. O
    condomínio não é adivinhado: é o que o formulário escolheu, conferido
    contra os condomínios em que a pessoa pode criar. Nada aqui recorre a um
    ``first()`` sobre tudo o que a pessoa alcança.

    O arquivo não é gravado em lugar nenhum — vive na memória deste pedido e
    morre com ele. Nem o áudio nem a transcrição entram em log.

    A resposta termina no texto: só a transcrição de Demandas diz se a fala
    basta para seguir adiante.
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
            contexto="rotinas",
        )
    )
    # Um recado que não pôde ser transcrito não é falha do sistema: é uma
    # situação comum, com frase pronta para a tela. A resposta é sempre a mesma
    # forma — ou vem o texto, ou vem o que dizer sobre ele.
    if resultado.obtida:
        return JsonResponse({"texto": resultado.texto})
    return JsonResponse({"mensagem": resultado.erro})


def _condominio_para_ditar(request):
    """O condomínio em que esta pessoa pode ditar um relato de rotinas.

    Ditar é escrever o relato: quem cria uma rotina dita o texto dela, e quem
    executa a limpeza dita o problema que encontrou — a limpeza também é uma
    atividade programada. O condomínio vem do próprio formulário — o que a
    pessoa escolheu —, conferido contra os condomínios em que ela cria rotina ou
    opera a limpeza. Condomínio fora da lista autorizada não existe para esta
    pessoa, e a resposta é 404: esconder o botão na tela nunca substituiu esta
    checagem.
    """
    autorizados = condominios_para_criar(request.user) | condominios_da_limpeza(
        request.user
    )
    if not autorizados.exists():
        raise Http404("Nenhum condomínio disponível para ditar o relato.")

    escolhido = (request.POST.get("condominio") or "").strip()
    if not escolhido:
        raise Http404("Informe o condomínio do relato.")

    try:
        condominio = autorizados.filter(pk=escolhido).first()
    except (ValidationError, ValueError, TypeError):
        condominio = None
    if condominio is None:
        raise Http404("Condomínio não autorizado.")
    return condominio


@login_required
def detalhe(request, pk):
    """A rotina como ela é hoje e as ocorrências que já caíram."""
    rotina = _rotina_autorizada(request, pk)
    return _render_detalhe(request, rotina, modal=request.GET.get("abrir"))


@login_required
@require_POST
def editar(request, pk):
    """Atualiza a regra da rotina. O que muda vale para o que vem depois."""
    rotina = _rotina_para_editar(request, pk)
    formulario = RotinaForm(
        request.POST, condominio=rotina.condominio, rotina=rotina
    )
    if not formulario.is_valid():
        return _render_detalhe(
            request, rotina, formulario=formulario, modal="editar", status=400
        )

    dados = formulario.cleaned_data
    try:
        editar_rotina(
            rotina=rotina,
            titulo=dados["titulo"],
            tipo=dados["tipo"],
            categoria=dados["categoria"],
            descricao=dados["descricao"],
            periodicidade_tipo=dados["periodicidade_tipo"],
            intervalo=dados["intervalo"],
            dia_semana=dados["dia_semana"],
            dia_mes=dados["dia_mes"],
            mes_ano=dados["mes_ano"],
            data_inicio=dados["data_inicio"],
            data_fim=dados["data_fim"],
            responsavel=dados["responsavel"],
            executante=dados["executante"],
            local=dados["local"],
            equipamento=dados["equipamento"],
            fornecedor=dados["fornecedor"],
            checklist_modelo=dados["checklist_modelo"],
            prioridade=dados["prioridade"],
            gera_manutencao=dados["gera_manutencao"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        rotina.refresh_from_db()
        return _render_detalhe(
            request, rotina, formulario=formulario, modal="editar", status=400
        )

    messages.success(request, "Rotina atualizada.")
    return redirect("rotinas:detalhe", pk=rotina.pk)


@login_required
@require_POST
def alternar_ativo(request, pk):
    """Retira a rotina da operação, ou a devolve, sem apagar nada."""
    rotina = _rotina_para_administrar(request, pk)
    novo = not rotina.ativo
    definir_ativo(rotina=rotina, ativo=novo)
    if novo:
        messages.success(request, "Rotina devolvida à operação.")
    else:
        messages.success(request, "Rotina retirada da operação.")
    return redirect("rotinas:detalhe", pk=rotina.pk)


@login_required
@require_POST
def duplicar(request, pk):
    """Copia a rotina para uma nova, aberta para ajustar o título e a data."""
    rotina = _rotina_para_editar(request, pk)
    nova = duplicar_rotina(rotina=rotina, criado_por=request.user)
    messages.success(request, "Rotina duplicada. Ajuste o título e a data.")
    return redirect(f"{reverse('rotinas:detalhe', args=[nova.pk])}?abrir=editar")


@login_required
@require_POST
def trocar_executante(request, pk):
    """Troca, em lote, quem faz as atividades desta categoria no condomínio."""
    rotina = _rotina_para_editar(request, pk)
    condominio = rotina.condominio

    pessoas = Pessoa.objects.filter(condominio=condominio)
    escolha_de = request.POST.get("de") or ""
    escolha_para = request.POST.get("para") or ""
    de = pessoas.filter(pk=escolha_de).first() if escolha_de else None
    para = pessoas.filter(pk=escolha_para).first() if escolha_para else None
    if de is None or para is None:
        messages.error(request, "Escolha quem sai e quem entra.")
        return redirect("rotinas:detalhe", pk=rotina.pk)

    quantas = trocar_executante_em_lote(
        condominio=condominio, categoria=rotina.categoria, de=de, para=para
    )
    if quantas:
        messages.success(
            request,
            f"{quantas} atividade(s) de {rotina.get_categoria_display()} "
            f"agora são de {para.nome}.",
        )
    else:
        messages.info(request, "Nenhuma atividade estava com esse executante.")
    return redirect("rotinas:detalhe", pk=rotina.pk)


# -- Modelos de checklist -------------------------------------------------------
#
# O checklist é contexto da Rotina, não um módulo à parte: monta-se a lista aqui
# e ela é citada ao registrar a rotina. Não há item de menu próprio — o acesso
# sai da tela de Rotinas. Montar a lista é a mesma responsabilidade de criar a
# rotina; tirá-la de circulação é de quem responde pelo condomínio. Quem não
# alcança o cadastro recebe 404, e não descobre que o checklist existe.


@login_required
def checklists(request):
    """Os modelos de checklist dos condomínios que esta pessoa monta."""
    condominios = condominios_para_checklist(request.user)
    if not condominios.exists():
        raise Http404("Nenhum checklist disponível para consulta.")
    return _render_checklists(request, condominios)


@login_required
@require_POST
def checklist_criar(request):
    """Registra um modelo de checklist. As tarefas entram depois, uma a uma."""
    condominios = condominios_para_checklist(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para criar checklist.")

    formulario = ChecklistForm(request.POST, condominios=condominios)
    if not formulario.is_valid():
        return _render_checklists(
            request, condominios, formulario=formulario, modal="criar", status=400
        )

    dados = formulario.cleaned_data
    try:
        checklist = criar_checklist(
            condominio=dados["condominio"],
            criado_por=request.user,
            nome=dados["nome"],
            descricao=dados["descricao"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return _render_checklists(
            request, condominios, formulario=formulario, modal="criar", status=400
        )

    messages.success(request, "Checklist criado. Agora acrescente as tarefas.")
    return redirect("rotinas:checklist", pk=checklist.pk)


@login_required
def checklist_detalhe(request, pk):
    """O modelo por dentro: as tarefas, na ordem, e as rotinas que o citam."""
    checklist = _checklist_autorizado(request, pk)
    return _render_checklist_detalhe(
        request, checklist, modal=request.GET.get("abrir")
    )


@login_required
@require_POST
def checklist_editar(request, pk):
    """Atualiza o nome e a descrição do modelo. Vale para o que vem depois."""
    checklist = _checklist_para_editar(request, pk)
    formulario = ChecklistForm(
        request.POST, condominio=checklist.condominio, initial=_iniciais_do_checklist(checklist)
    )
    if not formulario.is_valid():
        return _render_checklist_detalhe(
            request, checklist, formulario=formulario, modal="editar", status=400
        )

    try:
        editar_checklist(
            checklist=checklist,
            nome=formulario.cleaned_data["nome"],
            descricao=formulario.cleaned_data["descricao"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        checklist.refresh_from_db()
        return _render_checklist_detalhe(
            request, checklist, formulario=formulario, modal="editar", status=400
        )

    messages.success(request, "Checklist atualizado.")
    return redirect("rotinas:checklist", pk=checklist.pk)


@login_required
@require_POST
def checklist_alternar(request, pk):
    """Retira o modelo das próximas rotinas, ou o devolve, sem apagar nada."""
    checklist = _checklist_para_administrar(request, pk)
    novo = not checklist.ativo
    definir_checklist_ativo(checklist=checklist, ativo=novo)
    if novo:
        messages.success(request, "Checklist devolvido às rotinas.")
    else:
        messages.success(request, "Checklist retirado das próximas rotinas.")
    return redirect("rotinas:checklist", pk=checklist.pk)


@login_required
@require_POST
def checklist_item_criar(request, pk):
    """Acrescenta uma tarefa ao modelo, no fim da lista quando a ordem não vem."""
    checklist = _checklist_para_editar(request, pk)
    volta = _destino_de_volta(request) or reverse(
        "rotinas:checklist", kwargs={"pk": checklist.pk}
    )
    formulario = ItemDoChecklistForm(request.POST, condominio=checklist.condominio)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect(volta)

    try:
        criar_item_do_checklist(
            checklist=checklist,
            descricao=formulario.cleaned_data["descricao"],
            ordem=formulario.cleaned_data["ordem"],
            obrigatorio=formulario.cleaned_data["obrigatorio"],
            locais=formulario.cleaned_data["locais"],
            equipamentos=formulario.cleaned_data["equipamentos"],
            horario_sugerido=formulario.cleaned_data["horario_sugerido"],
            minutos=formulario.cleaned_data["minutos"],
            olhe_tambem=formulario.cleaned_data["olhe_tambem"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect(volta)

    messages.success(request, "Tarefa acrescentada.")
    return redirect(volta)


@login_required
@require_POST
def checklist_item_editar(request, pk, item_pk):
    """Ajusta a tarefa do modelo: o que fazer, em que posição e se é obrigatória."""
    checklist = _checklist_para_editar(request, pk)
    item = _item_do_modelo_autorizado(request, checklist, item_pk)
    volta = _destino_de_volta(request) or reverse(
        "rotinas:checklist", kwargs={"pk": checklist.pk}
    )

    formulario = ItemDoChecklistForm(request.POST, condominio=checklist.condominio)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect(volta)

    try:
        editar_item_do_checklist(
            item=item,
            descricao=formulario.cleaned_data["descricao"],
            ordem=formulario.cleaned_data["ordem"] or item.ordem,
            obrigatorio=formulario.cleaned_data["obrigatorio"],
            locais=formulario.cleaned_data["locais"],
            equipamentos=formulario.cleaned_data["equipamentos"],
            horario_sugerido=formulario.cleaned_data["horario_sugerido"],
            minutos=formulario.cleaned_data["minutos"],
            olhe_tambem=formulario.cleaned_data["olhe_tambem"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect(volta)

    messages.success(request, "Tarefa atualizada.")
    return redirect(volta)


@login_required
@require_POST
def checklist_item_remover(request, pk, item_pk):
    """Tira a tarefa do modelo. As ocorrências antigas guardam a cópia."""
    checklist = _checklist_para_editar(request, pk)
    item = _item_do_modelo_autorizado(request, checklist, item_pk)
    volta = _destino_de_volta(request) or reverse(
        "rotinas:checklist", kwargs={"pk": checklist.pk}
    )

    remover_item_do_checklist(item=item)
    messages.success(request, "Tarefa removida do checklist.")
    return redirect(volta)


@login_required
@require_POST
def checklist_reordenar(request, pk):
    """Guarda a nova ordem das tarefas, como quem arrastou deixou."""
    checklist = _checklist_para_editar(request, pk)

    ordem = [chave for chave in request.POST.getlist("ordem") if chave]
    if ordem:
        reordenar_itens_do_checklist(checklist=checklist, ordem_dos_pks=ordem)

    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return JsonResponse({"ok": True})
    return redirect(
        _destino_de_volta(request)
        or reverse("rotinas:checklist", kwargs={"pk": checklist.pk})
    )


@login_required
@require_POST
def checklist_item_alternar(request, pk, item_pk):
    """Tira a tarefa das próximas ocorrências, ou a devolve, sem apagar nada."""
    checklist = _checklist_para_editar(request, pk)
    item = _item_do_modelo_autorizado(request, checklist, item_pk)

    novo = not item.ativo
    definir_item_do_checklist_ativo(item=item, ativo=novo)
    if novo:
        messages.success(request, "Tarefa devolvida ao checklist.")
    else:
        messages.success(request, "Tarefa retirada das próximas ocorrências.")
    return redirect("rotinas:checklist", pk=checklist.pk)


@login_required
@require_POST
def executar_geracao(request, pk):
    """Adianta a próxima ocorrência da rotina, se houver uma por preparar."""
    rotina = _rotina_para_gerar(request, pk)
    execucao = gerar_proxima_execucao(rotina)
    if execucao is None:
        messages.info(
            request,
            "A rotina não tem nova ocorrência a preparar agora.",
        )
    else:
        messages.success(request, "Próxima ocorrência preparada.")
    return redirect("rotinas:detalhe", pk=rotina.pk)


@login_required
def execucoes(request):
    """A lista de trabalho: o que está atrasado, o que cai hoje e o que vem."""
    return _render_execucoes(request, _condominios_para_ver(request))


@login_required
def limpeza_dia(request):
    """A limpeza do dia: uma seção por folha prevista para a data.

    É a porta do chão do prédio. Uma seção por ocorrência, com o executante, o
    título curto, quantas tarefas já foram tratadas e a etiqueta do estado. Cada
    linha se marca e se desmarca no toque, diz que não foi feita com um motivo,
    ou abre uma demanda quando algo foi encontrado. Quem lança a folha é quem
    responde ou supervisiona; quem executa não lança nem edita a rotina.
    """
    condominios = condominios_da_limpeza(request.user)
    if not condominios.exists():
        raise PermissionDenied("Esta pessoa não acompanha a limpeza de nenhum condomínio.")

    condominio = _condominio_do_dia(request, condominios)
    if not pode_ver_limpeza(request.user, condominio):
        raise PermissionDenied("Esta pessoa não acompanha a limpeza deste condomínio.")

    data = _data_da_limpeza(request)
    execucoes = (
        ExecucaoRotina.objects.do_condominio(condominio)
        .filter(data_prevista=data, rotina__categoria=CategoriaRotina.LIMPEZA)
        .select_related("rotina", "rotina__executante", "rotina__local")
        .prefetch_related("itens__locais", "itens__equipamentos")
        .order_by("rotina__titulo")
    )
    contexto = {
        "data": data,
        "condominio": condominio,
        "dia_anterior": data - timedelta(days=1),
        "dia_seguinte": data + timedelta(days=1),
        "hoje": timezone.localdate(),
        "secoes": [
            _secao_de_limpeza(execucao, request.user) for execucao in execucoes
        ],
        "mostrar_condominio": condominios.count() > 1,
        "limites_evidencia": limites_legiveis(),
        "transcrever_url": reverse("rotinas:transcrever"),
        "imprimir_url": reverse("rotinas:limpeza_imprimir"),
        "voz_disponivel": audio.disponivel(),
        "motivos_da_limpeza": MOTIVOS_DE_LIMPEZA,
    }
    contexto["locais_da_limpeza"] = LocalOperacional.objects.filter(
        condominio=condominio, ativo=True
    ).order_by("nome")
    return render(request, "pages/rotinas/limpeza_dia.html", contexto)


@login_required
@require_POST
def limpeza_item_marcar(request, execucao_pk, item_pk):
    """Marca ou desmarca uma tarefa da limpeza, no mesmo toque.

    O mesmo serviço que trata a tarefa da ocorrência é usado aqui, com
    ``reabrir`` ligado: o toque de novo devolve a tarefa ao estado inicial.
    """
    execucao = _execucao_da_limpeza(request, execucao_pk)
    item = _obter_ou_404(
        ItemExecucaoChecklist.objects.filter(execucao=execucao), item_pk
    )
    volta = _destino_de_volta(request) or _url_da_limpeza(request, execucao)

    novo = StatusItemChecklist.PENDENTE if item.esta_tratado else StatusItemChecklist.CONCLUIDO
    try:
        tratar_item_checklist(
            item=item, usuario=request.user, status=novo, reabrir=True
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))

    return redirect(volta)


@login_required
@require_POST
def limpeza_item_nao_feito(request, execucao_pk, item_pk):
    """Diz que a tarefa não foi feita, com o motivo que já existe: não aplicável."""
    execucao = _execucao_da_limpeza(request, execucao_pk)
    item = _obter_ou_404(
        ItemExecucaoChecklist.objects.filter(execucao=execucao), item_pk
    )
    volta = _destino_de_volta(request) or _url_da_limpeza(request, execucao)

    motivo = (request.POST.get("motivo") or "").strip()
    if not motivo:
        messages.error(request, "Diga por que não foi feito.")
        return redirect(volta)

    try:
        tratar_item_checklist(
            item=item,
            usuario=request.user,
            status=StatusItemChecklist.NAO_APLICAVEL,
            observacao=motivo,
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))

    return redirect(volta)


@login_required
@require_POST
def limpeza_marcar_resto(request, execucao_pk):
    """Marca como feito tudo o que ainda está pendente nesta folha.

    Não mexe no que já foi dito que não foi feito: o "não aplicável" continua
    como está — o atalho só adianta o que falta, e nunca reescreve uma decisão.
    """
    execucao = _execucao_da_limpeza(request, execucao_pk)
    pendentes = [
        item
        for item in execucao.itens.all()
        if item.status == StatusItemChecklist.PENDENTE
    ]
    for item in pendentes:
        tratar_item_checklist(
            item=item, usuario=request.user, status=StatusItemChecklist.CONCLUIDO
        )

    if pendentes:
        messages.success(request, f"{len(pendentes)} tarefa(s) marcadas como feitas.")
    else:
        messages.info(request, "Não havia nada pendente nesta folha.")
    return redirect(_destino_de_volta(request) or _url_da_limpeza(request, execucao))


@login_required
@require_POST
def limpeza_lancar(request, execucao_pk):
    """Lança a folha: conclui a ocorrência pelo serviço existente.

    Quem responde ou supervisiona lança; quem executa não. Nenhuma tarefa pode
    ficar pendente — o atalho de marcar o resto existe para isso.
    """
    execucao = _execucao_da_limpeza(request, execucao_pk)
    if not pode_concluir(request.user, execucao):
        raise PermissionDenied("Esta pessoa não lança a folha de limpeza.")

    try:
        concluir_execucao(
            execucao=execucao,
            usuario=request.user,
            resultado=ResultadoExecucao.OK,
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Folha lançada.")

    return redirect(_destino_de_volta(request) or _url_da_limpeza(request, execucao))


@login_required
@require_POST
def limpeza_problema(request, execucao_pk):
    """Abre uma demanda a partir de um problema visto na limpeza.

    É a ação de abrir demanda que já existe, com o local da linha: quem viu o
    problema descreve em um passo, pode ditar e anexar a prova, e a demanda
    nasce com a procedência registrada.
    """
    execucao = _execucao_da_limpeza(request, execucao_pk, para_problema=True)
    volta = _destino_de_volta(request) or _url_da_limpeza(request, execucao)

    formulario = DemandaDaExecucaoForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect(volta)

    local = _local_do_post(request, execucao.condominio)
    dados = formulario.cleaned_data
    try:
        abrir_demanda_da_execucao(
            execucao=execucao,
            usuario=request.user,
            titulo=dados["titulo"],
            descricao=dados["descricao"],
            prioridade=dados["prioridade"],
            prazo=dados["prazo"],
            local=local,
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect(volta)

    arquivos = request.FILES.getlist("evidencias")
    if arquivos:
        try:
            evento = registrar_evidencia_anexada(
                demanda=execucao.demanda_gerada, usuario=request.user
            )
            anexar_evidencias(
                demanda=execucao.demanda_gerada,
                arquivos=arquivos,
                usuario=request.user,
                evento=evento,
            )
        except ErroDeEvidencia as erro:
            messages.warning(request, str(erro))

    messages.success(request, "Demanda aberta a partir da limpeza.")
    return redirect("demandas:detalhe", pk=execucao.demanda_gerada_id)


@login_required
def limpeza_imprimir(request):
    """A folha de limpeza para imprimir: uma página A4 em pé por ocorrência."""
    condominios = condominios_da_limpeza(request.user)
    if not condominios.exists():
        raise PermissionDenied("Esta pessoa não acompanha a limpeza de nenhum condomínio.")

    condominio = _condominio_do_dia(request, condominios)
    inicio = _data_da_impressao(request)
    dias = _dias_da_impressao(request)
    fim = inicio + timedelta(days=dias - 1)

    execucoes = (
        ExecucaoRotina.objects.do_condominio(condominio)
        .filter(
            data_prevista__range=(inicio, fim),
            rotina__categoria=CategoriaRotina.LIMPEZA,
        )
        .select_related("rotina", "rotina__executante", "rotina__local")
        .prefetch_related("itens__locais", "itens__equipamentos")
        .order_by("data_prevista", "rotina__titulo")
    )
    contexto = {
        "condominio": condominio,
        "inicio": inicio,
        "dias": dias,
        "folhas": [_folha_impressa(execucao) for execucao in execucoes],
    }
    return render(request, "pages/rotinas/limpeza_imprimir.html", contexto)


@login_required
def execucao_detalhe(request, pk):
    """A ocorrência por dentro: o contexto do dia e o checklist que a acompanha."""
    execucao = _execucao_autorizada(request, pk)
    return _render_execucao(request, execucao)


@login_required
@require_POST
def tratar_item(request, execucao_pk, item_pk):
    """Registra o que aconteceu com uma tarefa do checklist.

    Uma ação rápida diz como a tarefa ficou — concluída ou não aplicável —, e a
    anotação diz o que vale lembrar. Uma tarefa só é tratada dentro da ocorrência
    aberta, e só por quem pode movimentá-la; encerrada a ocorrência, o retrato
    não se mexe mais.
    """
    execucao = _execucao_autorizada(request, execucao_pk)
    if not pode_tratar_item(request.user, execucao):
        raise PermissionDenied("Esta pessoa não registra tarefas desta ocorrência.")

    item = _obter_ou_404(
        ItemExecucaoChecklist.objects.filter(execucao=execucao), item_pk
    )

    # Quem trata a tarefa pode mandar voltar para a lista de ocorrências; sem
    # um destino confiável, a volta é a tela da ocorrência, como antes.
    volta = _destino_de_volta(request) or reverse("rotinas:execucao", args=[execucao.pk])

    formulario = TratamentoDeItemForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect(volta)

    try:
        tratar_item_checklist(
            item=item,
            usuario=request.user,
            status=formulario.cleaned_data["status"] or None,
            observacao=formulario.cleaned_data["observacao"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect(volta)

    messages.success(request, "Tarefa registrada.")
    return redirect(volta)


@login_required
@require_POST
def iniciar(request, pk):
    """Começa uma ocorrência, guardando quando isso aconteceu."""
    execucao = _execucao_para_iniciar(request, pk)
    formulario = InicioDeExecucaoForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, "Não foi possível iniciar esta ocorrência.")
        return redirect("rotinas:execucoes")

    try:
        iniciar_execucao(execucao=execucao, usuario=request.user)
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect("rotinas:execucoes")

    messages.success(request, "Ocorrência iniciada.")
    return redirect("rotinas:execucoes")


@login_required
@require_POST
def concluir(request, pk):
    """Conclui a ocorrência dizendo o que se encontrou."""
    execucao = _execucao_para_concluir(request, pk)
    formulario = ConclusaoDeExecucaoForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect("rotinas:execucoes")

    try:
        with transaction.atomic():
            concluir_execucao(
                execucao=execucao,
                usuario=request.user,
                resultado=formulario.cleaned_data["resultado"],
                observacao=formulario.cleaned_data["observacao"],
                data_execucao=formulario.cleaned_data["data_execucao"],
            )
            # O material consumido entra na mesma transação da conclusão: ou os
            # dois valem, ou nenhum vale.
            negativo = _registrar_material(request, execucao)
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect("rotinas:execucoes")

    messages.success(request, "Ocorrência concluída.")
    if negativo:
        messages.warning(request, "Estoque ficou negativo, confira na contagem.")
    return redirect("rotinas:execucoes")


def _registrar_material(request, execucao):
    """Registra o material marcado no modal, se a pessoa alcança o estoque."""
    material = request.POST.get("material", "")
    if not material or not pode_ver_estoque(request.user, execucao.condominio):
        return False
    _, negativo = material_da_ocorrencia(
        execucao=execucao, usuario=request.user, material=material
    )
    return negativo


@login_required
@require_POST
def ignorar(request, pk):
    """Registra que a atividade não se aplicava naquele período."""
    execucao = _execucao_para_ignorar(request, pk)
    formulario = JustificativaDaExecucaoForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect("rotinas:execucoes")

    try:
        ignorar_execucao(
            execucao=execucao,
            usuario=request.user,
            justificativa=formulario.cleaned_data["justificativa"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect("rotinas:execucoes")

    messages.success(request, "Ocorrência ignorada. A rotina segue adiante.")
    return redirect("rotinas:execucoes")


@login_required
@require_POST
def cancelar(request, pk):
    """Encerra uma ocorrência que não vai acontecer, sem cancelar a rotina."""
    execucao = _execucao_para_cancelar(request, pk)
    formulario = JustificativaDaExecucaoForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect("rotinas:execucoes")

    try:
        cancelar_execucao(
            execucao=execucao,
            usuario=request.user,
            justificativa=formulario.cleaned_data["justificativa"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect("rotinas:execucoes")

    messages.success(request, "Ocorrência cancelada. A rotina segue adiante.")
    return redirect("rotinas:execucoes")


@login_required
@require_POST
def demanda(request, pk):
    """Abre uma demanda a partir do que a ocorrência encontrou."""
    execucao = _execucao_para_demanda(request, pk)
    formulario = DemandaDaExecucaoForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect("rotinas:execucoes")

    dados = formulario.cleaned_data
    try:
        abrir_demanda_da_execucao(
            execucao=execucao,
            usuario=request.user,
            titulo=dados["titulo"],
            descricao=dados["descricao"],
            prioridade=dados["prioridade"],
            prazo=dados["prazo"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect("rotinas:execucoes")

    messages.success(request, "Demanda aberta a partir desta ocorrência.")
    return redirect("demandas:detalhe", pk=execucao.demanda_gerada_id)


@login_required
@require_POST
def manutencao(request, pk):
    """Cria uma manutenção preventiva a partir da ocorrência."""
    execucao = _execucao_para_manutencao(request, pk)
    formulario = ManutencaoDaExecucaoForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, _primeiro_erro(formulario))
        return redirect("rotinas:execucoes")

    dados = formulario.cleaned_data
    try:
        criar_manutencao_da_execucao(
            execucao=execucao,
            usuario=request.user,
            titulo=dados["titulo"],
            descricao_problema=dados["descricao_problema"],
            data_prevista=dados["data_prevista"],
        )
    except ErroDeRotina as erro:
        messages.error(request, str(erro))
        return redirect("rotinas:execucoes")

    messages.success(request, "Manutenção preventiva criada a partir desta ocorrência.")
    return redirect("manutencoes:detalhe", pk=execucao.manutencao_gerada_id)


# -- Autorização ----------------------------------------------------------------
#
# Toda pergunta passa pelo domínio. Quem não enxerga o módulo não descobre que a
# rotina existe: a resposta é 404. Quem enxerga mas não responde por ela é
# recusado com 403 — a existência já é legítima, a decisão não é.


def _condominios_para_ver(request):
    """Condomínios cujas rotinas esta pessoa acompanha, ou 404."""
    condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise Http404("Nenhuma rotina disponível para consulta.")
    return condominios


def _condominio_do_dia(request, condominios):
    """O condomínio em vista na tela do dia — o pedido ou o único que há."""
    informado = (request.GET.get("condominio") or "").strip()
    if informado:
        condominio = condominios.filter(pk=informado).first()
        if condominio is None:
            raise Http404("Condomínio não encontrado.")
        return condominio
    return condominios.order_by("nome").first()


def _data_da_limpeza(request):
    """A data em vista na tela da limpeza — o parâmetro informado ou hoje."""
    informada = (request.GET.get("data") or "").strip()
    if informada:
        try:
            return date.fromisoformat(informada)
        except ValueError:
            pass
    return timezone.localdate()


def _data_da_impressao(request):
    """O primeiro dia das folhas a imprimir — ``inicio`` informado ou hoje."""
    informada = (request.GET.get("inicio") or "").strip()
    if informada:
        try:
            return date.fromisoformat(informada)
        except ValueError:
            pass
    return timezone.localdate()


def _dias_da_impressao(request) -> int:
    """Quantos dias de folhas imprimir, entre um e trinta. Sem número, sete."""
    informado = (request.GET.get("dias") or "").strip()
    if informado.isdigit():
        return max(1, min(30, int(informado)))
    return 7


def _execucao_da_limpeza(request, pk, *, para_problema: bool = False):
    """Resolve a folha de limpeza e exige, no backend, o direito de mexer nela."""
    execucao = _obter_ou_404(
        ExecucaoRotina.objects.select_related("condominio", "rotina"), pk
    )
    if not execucao.rotina.categoria == CategoriaRotina.LIMPEZA:
        raise Http404("Esta ocorrência não é de limpeza.")
    if not pode_ver_limpeza(request.user, execucao.condominio):
        raise PermissionDenied("Esta pessoa não acompanha a limpeza deste condomínio.")

    permitido = (
        pode_abrir_problema_na_limpeza(request.user, execucao)
        if para_problema
        else pode_marcar_item_da_limpeza(request.user, execucao)
    )
    if not permitido:
        raise PermissionDenied("Esta pessoa não mexe nesta folha de limpeza.")
    return execucao


def _url_da_limpeza(request, execucao) -> str:
    """A tela do dia da folha, para onde a ação volta depois de acontecer."""
    return (
        f"{reverse('rotinas:limpeza_dia')}"
        f"?data={execucao.data_prevista.isoformat()}&condominio={execucao.condominio_id}"
    )


def _local_do_post(request, condominio):
    """O local escolhido na linha, conferido contra o cadastro do condomínio."""
    escolhido = (request.POST.get("local") or "").strip()
    if not escolhido:
        return None
    return LocalOperacional.objects.filter(
        condominio=condominio, pk=escolhido
    ).first()


def _secao_de_limpeza(execucao, usuario) -> dict:
    """Uma folha de limpeza como a tela do dia precisa dela."""
    rotina = execucao.rotina
    itens = [_linha_da_limpeza(item) for item in execucao.itens.all()]
    tratados = sum(1 for item in itens if item["tratado"])
    executante = rotina.executante
    return {
        "pk": execucao.pk,
        "titulo": rotina.titulo,
        "executante": executante.nome if executante else "Sem executante definido",
        "local": rotina.local.nome if rotina.local_id else "",
        "lancada": execucao.status == StatusExecucao.CONCLUIDA,
        "situacao": "Lançada" if execucao.status == StatusExecucao.CONCLUIDA else "Aberta",
        "situacao_tom": "success" if execucao.status == StatusExecucao.CONCLUIDA else "warning",
        "atrasada": execucao.esta_atrasada,
        "tratados": tratados,
        "total": len(itens),
        "itens": itens,
        "pode_marcar": pode_marcar_item_da_limpeza(usuario, execucao),
        "pode_lancar": pode_concluir(usuario, execucao),
        "tem_pendente": tratados < len(itens),
    }


def _onde_do_item(item) -> str:
    """Os locais e equipamentos de uma tarefa, em texto para a tela."""
    partes = [local.nome for local in item.locais.all()]
    partes += [equipamento.nome for equipamento in item.equipamentos.all()]
    return " · ".join(partes)


def _linha_da_limpeza(item) -> dict:
    """Uma tarefa da folha como a tela do dia precisa dela."""
    locais = list(item.locais.all())
    return {
        "pk": item.pk,
        "descricao": item.descricao,
        "horario": (
            item.horario_sugerido.strftime("%H:%M") if item.horario_sugerido else ""
        ),
        "local": _onde_do_item(item),
        "local_id": locais[0].pk if locais else "",
        "olhe_tambem": item.olhe_tambem,
        "observacao": item.observacao,
        "tratado": item.esta_tratado,
        "feito": item.status == StatusItemChecklist.CONCLUIDO,
        "nao_feito": item.status == StatusItemChecklist.NAO_APLICAVEL,
    }


def _folha_impressa(execucao) -> dict:
    """Uma folha de limpeza como a página de impressão precisa dela."""
    rotina = execucao.rotina
    executante = rotina.executante
    return {
        "data": execucao.data_prevista,
        "executante": executante.nome if executante else "",
        "posto": rotina.local.nome if rotina.local_id else "",
        "titulo": rotina.titulo,
        "linhas": [
            {
                "horario": (
                    item.horario_sugerido.strftime("%H:%M")
                    if item.horario_sugerido
                    else ""
                ),
                "oque": item.descricao,
                "onde": _onde_do_item(item),
                "olhe": item.olhe_tambem,
            }
            for item in execucao.itens.all()
        ],
    }


def _rotina_autorizada(request, pk):
    """Resolve a rotina dentro dos condomínios que esta pessoa acompanha."""
    return _obter_ou_404(
        rotinas_para_ver(request.user).select_related(
            "condominio", "responsavel", "local", "equipamento", "fornecedor"
        ),
        pk,
    )


def _rotina_para_editar(request, pk):
    """Resolve a rotina e exige, no backend, o direito de editar a regra."""
    rotina = _rotina_autorizada(request, pk)
    if not pode_editar_rotina(request.user, rotina):
        raise PermissionDenied("Esta pessoa não responde por esta rotina.")
    return rotina


def _rotina_para_administrar(request, pk):
    """Resolve a rotina e exige, no backend, o direito de ativá-la ou inativá-la."""
    rotina = _rotina_autorizada(request, pk)
    if not pode_administrar_rotina(request.user, rotina):
        raise PermissionDenied("Esta pessoa não administra esta rotina.")
    return rotina


def _rotina_para_gerar(request, pk):
    """Resolve a rotina e exige, no backend, o direito de gerar a ocorrência."""
    rotina = _rotina_autorizada(request, pk)
    if not pode_gerar_execucao(request.user, rotina):
        raise PermissionDenied("Esta pessoa não gera ocorrências desta rotina.")
    return rotina


def _execucao_autorizada(request, pk):
    """Resolve a execução dentro do que esta pessoa alcança agora."""
    return _obter_ou_404(
        execucoes_para_ver(request.user).select_related(
            "condominio",
            "responsavel",
            "rotina",
            "rotina__local",
            "rotina__equipamento",
            "rotina__fornecedor",
        ),
        pk,
    )


def _execucao_para_iniciar(request, pk):
    """Resolve a execução e exige, no backend, o direito de começar."""
    execucao = _execucao_autorizada(request, pk)
    if not pode_iniciar(request.user, execucao):
        raise PermissionDenied("Esta pessoa não pode iniciar esta ocorrência.")
    return execucao


def _execucao_para_concluir(request, pk):
    """Resolve a execução e exige, no backend, o direito de concluir."""
    execucao = _execucao_autorizada(request, pk)
    if not pode_concluir(request.user, execucao):
        raise PermissionDenied("Esta pessoa não pode concluir esta ocorrência.")
    return execucao


def _execucao_para_ignorar(request, pk):
    """Resolve a execução e exige, no backend, o direito de ignorá-la."""
    execucao = _execucao_autorizada(request, pk)
    if not pode_ignorar(request.user, execucao):
        raise PermissionDenied("Esta pessoa não pode ignorar esta ocorrência.")
    return execucao


def _execucao_para_cancelar(request, pk):
    """Resolve a execução e exige, no backend, o direito de cancelá-la."""
    execucao = _execucao_autorizada(request, pk)
    if not pode_cancelar_execucao(request.user, execucao):
        raise PermissionDenied("Esta pessoa não pode cancelar esta ocorrência.")
    return execucao


def _execucao_para_demanda(request, pk):
    """Resolve a execução e exige, no backend, o direito de abrir a demanda."""
    execucao = _execucao_autorizada(request, pk)
    if not pode_gerar_demanda(request.user, execucao):
        raise PermissionDenied("Esta pessoa não abre demanda neste condomínio.")
    return execucao


def _execucao_para_manutencao(request, pk):
    """Resolve a execução e exige, no backend, o direito de criar a manutenção."""
    execucao = _execucao_autorizada(request, pk)
    if not pode_gerar_manutencao(request.user, execucao):
        raise PermissionDenied("Esta pessoa não cria manutenção neste condomínio.")
    return execucao


def _obter_ou_404(queryset, pk):
    """Resolve um registro pela chave, ou 404 — inclusive se a chave vier torta."""
    try:
        return get_object_or_404(queryset, pk=pk)
    except (ValidationError, ValueError, TypeError):
        raise Http404("Registro não encontrado.") from None


def _destino_de_volta(request) -> str:
    """Para onde voltar depois de um POST, quando quem postou diz o destino.

    Só um endereço do próprio site é aceito — o `next` que vier de fora é
    ignorado —, e a resposta é vazia quando não houver destino confiável, para
    quem chamou seguir o caminho padrão.
    """
    proximo = request.POST.get("next") or ""
    if proximo and url_has_allowed_host_and_scheme(
        proximo,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return proximo
    return ""


def _checklist_autorizado(request, pk):
    """Resolve o checklist dentro do que esta pessoa alcança agora."""
    return _obter_ou_404(
        checklists_para_ver(request.user).select_related("condominio", "criado_por"),
        pk,
    )


def _checklist_para_editar(request, pk):
    """Resolve o checklist e exige, no backend, o direito de montar a lista.

    Montar a lista é a mesma responsabilidade de criar a rotina: administração,
    síndica e supervisão.
    """
    checklist = _checklist_autorizado(request, pk)
    if not pode_editar_checklist(request.user, checklist):
        raise PermissionDenied("Esta pessoa não monta este checklist.")
    return checklist


def _checklist_para_administrar(request, pk):
    """Resolve o checklist e exige o direito de ativá-lo ou inativá-lo.

    Tirar o modelo de circulação é decisão de quem responde pelo condomínio, e
    não de quem apenas supervisiona — como acontece com a rotina.
    """
    checklist = _checklist_autorizado(request, pk)
    if not pode_administrar_checklist(request.user, checklist):
        raise PermissionDenied("Esta pessoa não administra este checklist.")
    return checklist


def _item_do_modelo_autorizado(request, checklist, item_pk):
    """Resolve uma tarefa do modelo e exige, no backend, o direito de mexer nela."""
    item = _obter_ou_404(
        ItemModeloChecklist.objects.filter(checklist=checklist), item_pk
    )
    if not pode_editar_item_do_checklist(request.user, item):
        raise PermissionDenied("Esta pessoa não edita as tarefas deste checklist.")
    return item


# -- Montagem das telas ---------------------------------------------------------


def _cadastros_ativos_entre(modelo, condominios):
    """Os cadastros em uso nos condomínios que a pessoa enxerga, para filtrar."""
    if condominios is None:
        return modelo.objects.none()
    return modelo.objects.filter(condominio__in=condominios, ativo=True)


def _volta_da_listagem(request) -> str:
    """A lista como a pessoa a abriu, sem o pedido de edição do plano.

    Serve ao formulário do plano, que volta para cá ao salvar: o que estava
    filtrado continua filtrado, e o parâmetro que abriu o modal sai do caminho.
    """
    parametros = request.GET.copy()
    parametros.pop("abrir", None)
    parametros.pop("item", None)
    consulta = parametros.urlencode()
    return f"{request.path}?{consulta}" if consulta else request.path


def _render_listagem(request, condominios, *, formulario=None, modal=None, status=200):
    """Monta a lista única de atividades programadas.

    Rotina da equipe e manutenção de equipamento chegam juntas, na ordem de
    atenção. A porta é uma só: quem chega pela origem "Manutenção de
    equipamento" vê só os planos; "Rotina da equipe" vê só as rotinas.
    """
    filtros = FiltroDeRotinasForm(
        request.GET or None,
        condominios=condominios,
        responsaveis=usuarios_elegiveis_entre(condominios),
        locais=_cadastros_ativos_entre(LocalOperacional, condominios),
        equipamentos=_cadastros_ativos_entre(Equipamento, condominios),
    )
    # O aviso de repetição precisa ver a lista inteira, e não só a página: um
    # par pode ter metade dos dois lados em páginas diferentes.
    atividades = _atividades_filtradas(request, condominios, filtros)
    _marcar_parecidas(atividades)
    pagina_rotinas = paginar_do_pedido(atividades, request.GET)
    pode_criar_condominios = condominios_para_criar(request.user)
    pode_criar = pode_criar_condominios.exists()

    if formulario is None and pode_criar:
        formulario = RotinaForm(condominios=pode_criar_condominios)

    # Editar o plano sem sair da lista: quando o endereço pede a edição de um
    # plano que a pessoa pode editar, o formulário abre aqui mesmo, no modal.
    # O que ela não pode editar simplesmente não abre — a lista aparece inteira.
    plano_em_edicao = None
    formulario_plano = None
    if request.GET.get("abrir") == "editar_plano":
        plano_em_edicao = _plano_pedido_para_editar(request)
        if plano_em_edicao is not None:
            formulario_plano = PlanoPreventivoForm(
                condominio=plano_em_edicao.condominio,
                plano=plano_em_edicao,
                initial=_iniciais_do_plano(plano_em_edicao),
            )

    contexto = {
        "rotinas": list(pagina_rotinas),
        "pagina_rotinas": pagina_rotinas,
        "filtros": filtros,
        "filtros_ativos": tem_filtros(filtros),
        "filtros_quantos": quantos_filtros(filtros),
        "total": pagina_rotinas.paginator.count,
        "pode_criar": pode_criar,
        "formulario_rotina": formulario,
        "modal_aberto": modal,
        "mostrar_condominio": condominios.count() > 1,
        "resumo_da_rotina": RESUMO_DA_ROTINA,
        "plano_em_edicao": plano_em_edicao,
        "formulario_plano": formulario_plano,
        "volta_da_listagem": _volta_da_listagem(request),
        # A origem vem do formulário já limpo: é a mesma leitura que recortou a
        # lista, para o chip aceso nunca discordar do que está na tela.
        "origem_escolhida": (
            filtros.cleaned_data.get("origem") if filtros.is_valid() else ""
        ),
        # Ditar é escrever: o microfone só se oferece onde a pessoa poderia
        # registrar rotina — a mesma permissão que o serviço de transcrição
        # confere no backend, para o botão nunca dar em nada.
        "voz_disponivel": audio.disponivel() and pode_criar,
    }
    return render(request, "pages/rotinas/listagem.html", contexto, status=status)


def _condominio_da_biblioteca(request, condominios):
    """Resolve só o condomínio que a pessoa pode operar."""
    fonte = request.POST if request.method == "POST" else request.GET
    informado = fonte.get("condominio")
    if not informado:
        elegiveis = list(condominios[:2])
        return elegiveis[0] if len(elegiveis) == 1 else None
    return _obter_ou_404(condominios, informado)


def _categorias_da_biblioteca(itens):
    """Agrupa cartões preservando a ordem do catálogo."""
    categorias = []
    for categoria, grupo in groupby(itens, key=lambda item: item["modelo"].categoria):
        categorias.append({"nome": categoria, "itens": list(grupo)})
    return categorias


# As abas da biblioteca. "Para ativar" é o recorte que pede decisão; o que já
# foi decidido sai da frente e vive nas outras duas.
ABAS_DA_BIBLIOTECA = (
    ("para_ativar", "Para ativar"),
    ("ja_ativas", "Já ativas"),
    ("nao_aplicam", "Não se aplicam"),
)

# As frequências oferecidas no ajuste da própria linha, na ordem em que a
# síndica costuma pensar: do mais frequente ao anual.
FREQUENCIAS_DO_AJUSTE = (
    ("semanal", 1, "Toda semana"),
    ("mensal", 1, "Todo mês"),
    ("mensal", 3, "A cada 3 meses"),
    ("mensal", 6, "A cada 6 meses"),
    ("anual", 1, "Todo ano"),
)


# Mensagens de vazio de cada aba, ditas como quem lê a tela.
VAZIOS_DA_BIBLIOTECA = {
    "para_ativar": "Nenhuma atividade esperando decisão. O que já foi ativado ou dispensado está nas outras abas.",
    "ja_ativas": "Nenhuma atividade foi ativada a partir destas sugestões ainda.",
    "nao_aplicam": "Nenhum modelo foi marcado como não aplicável.",
}


def _ordenar_biblioteca(itens):
    """Agrupa por categoria e deixa as sugestões com evidência à frente."""
    return sorted(
        itens,
        key=lambda item: (
            item["modelo"].categoria,
            not item["sugerido"],
            item["modelo"].titulo,
        ),
    )


def _permite_ativacao_rapida(modelo) -> bool:
    """Um modelo se ativa em um toque quando nada pede confirmação humana."""
    return bool(
        modelo.periodicidade_tipo
        and not modelo.condicional
        and not modelo.exige_fornecedor_especializado
        and not modelo.exige_validacao_tecnica
    )


def _frequencia_do_modelo(modelo) -> str:
    """Qual botão de frequência já vem marcado, a partir da referência do modelo."""
    intervalo = modelo.periodicidade_intervalo or 1
    for tipo, passo, _ in FREQUENCIAS_DO_AJUSTE:
        if tipo == modelo.periodicidade_tipo and passo == intervalo:
            return f"{tipo}:{passo}"
    return "mensal:1"


def _texto_da_confirmacao(modelo) -> str:
    """A caixa única de confirmação, montada só com o que se aplica."""
    partes = ["revisei e confirmei a frequência"]
    if modelo.condicional:
        partes.append("a estrutura indicada existe neste condomínio")
    if modelo.exige_fornecedor_especializado:
        partes.append("vou acionar o fornecedor especializado")
    if modelo.exige_validacao_tecnica:
        partes.append("a frequência tem respaldo técnico")
    return "Confirmo que " + "; ".join(partes) + "."


def _linha_da_biblioteca(item):
    """O que a linha precisa além do modelo: selos, ajuste e ações."""
    modelo = item["modelo"]
    selos = []
    if modelo.exige_fornecedor_especializado:
        selos.append("Fornecedor especializado")
    if modelo.exige_validacao_tecnica:
        selos.append("Validação técnica")
    if modelo.condicional:
        selos.append("Depende de condição")

    frequencia_atual = _frequencia_do_modelo(modelo)

    return {
        **item,
        "selos": selos,
        "ativacao_rapida": _permite_ativacao_rapida(modelo)
        and item["rotina_existente"] is None,
        "frequencias": [
            {
                "tipo": tipo,
                "passo": passo,
                "rotulo": rotulo,
                "escolhido": f"{tipo}:{passo}" == frequencia_atual,
            }
            for tipo, passo, rotulo in FREQUENCIAS_DO_AJUSTE
        ],
        "texto_confirmacao": _texto_da_confirmacao(modelo),
        "confirmar_condicao": modelo.condicional,
        "confirmar_fornecedor": modelo.exige_fornecedor_especializado,
        "confirmar_validacao_tecnica": modelo.exige_validacao_tecnica,
    }


@login_required
def biblioteca_preventiva(request):
    """Mostra as sugestões em abas, com ativação em um toque."""
    condominios = condominios_para_criar(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para revisar modelos.")
    condominio = _condominio_da_biblioteca(request, condominios)
    sugestoes, demais = modelos_para_condominio(condominio) if condominio else ([], [])
    itens = [_linha_da_biblioteca(item) for item in _ordenar_biblioteca([*sugestoes, *demais])]

    recortes = {
        "para_ativar": [item for item in itens if item["estado"] == EstadoModeloAtividade.DISPONIVEL],
        "ja_ativas": [item for item in itens if item["estado"] == EstadoModeloAtividade.ATIVADA],
        "nao_aplicam": [item for item in itens if item["estado"] == EstadoModeloAtividade.NAO_APLICA],
    }
    abas = [
        {"chave": chave, "rotulo": rotulo, "total": len(recortes[chave])}
        for chave, rotulo in ABAS_DA_BIBLIOTECA
    ]
    aba = request.GET.get("aba") or "para_ativar"
    if aba not in recortes:
        aba = "para_ativar"

    return render(
        request,
        "pages/rotinas/biblioteca_preventiva.html",
        {
            "condominios": condominios,
            "condominio": condominio,
            "abas": abas,
            "aba": aba,
            "grupos": _categorias_da_biblioteca(recortes[aba]),
            "vazio_da_aba": VAZIOS_DA_BIBLIOTECA[aba],
            "fornecedores": (
                Fornecedor.objects.filter(condominio=condominio).order_by("nome_razao_social")
                if condominio
                else []
            ),
            "frequencias": FREQUENCIAS_DO_AJUSTE,
            "hoje_iso": timezone.localdate().isoformat(),
            "hoje_semana": timezone.localdate().weekday(),
            "hoje_dia": timezone.localdate().day,
            "hoje_mes": timezone.localdate().month,
            "estado_disponivel": EstadoModeloAtividade.DISPONIVEL,
            "estado_ativado": EstadoModeloAtividade.ATIVADA,
            "estado_nao_aplica": EstadoModeloAtividade.NAO_APLICA,
        },
    )


@login_required
def revisar_modelo_preventivo(request, chave):
    """Exige a revisão da atividade e da frequência antes de qualquer gravação."""
    condominios = condominios_para_criar(request.user)
    condominio = _condominio_da_biblioteca(request, condominios)
    if condominio is None:
        raise Http404("Escolha um condomínio autorizado.")
    modelo = get_object_or_404(
        ModeloAtividadeProgramada.objects.ativos(), chave=chave
    )
    sugestoes, demais = modelos_para_condominio(condominio)
    item = next(
        (
            candidato
            for candidato in (*sugestoes, *demais)
            if candidato["modelo"].pk == modelo.pk
        ),
        None,
    )
    if item is None:
        raise Http404("Modelo não encontrado.")

    equipamentos = list(
        condominio.equipamentos.ativos()
        .select_related("tipo_equipamento", "local")
        .order_by("nome")
    )
    locais = list(
        condominio.locais.ativos().select_related("tipo_local").order_by("nome")
    )
    from .biblioteca import _equipamentos_compativeis, _locais_compativeis

    equipamentos_sugeridos = _equipamentos_compativeis(
        modelo, equipamentos
    ) if modelo.gatilhos_equipamento else []
    locais_sugeridos = _locais_compativeis(modelo, locais) if modelo.gatilhos_local else []
    initial = {
        "titulo": modelo.titulo,
        "descricao": modelo.descricao or modelo.observacoes,
        "tipo": modelo.tipo,
        "periodicidade_tipo": modelo.periodicidade_tipo,
        "intervalo": modelo.periodicidade_intervalo or 1,
        "dia_semana": timezone.localdate().weekday(),
        "dia_mes": timezone.localdate().day,
        "mes_ano": timezone.localdate().month,
        "data_inicio": timezone.localdate(),
        "prioridade": modelo.prioridade,
        "equipamento": (
            equipamentos_sugeridos[0].pk if len(equipamentos_sugeridos) == 1 else None
        ),
        "local": locais_sugeridos[0].pk if len(locais_sugeridos) == 1 else None,
    }
    formulario = AtivacaoModeloForm(
        request.POST or None,
        condominios=condominios,
        condominio=condominio,
        initial=initial,
        modelo=modelo,
    )
    if request.method == "POST" and formulario.is_valid():
        try:
            # A ativação devolve uma rotina ou um plano, conforme o modelo. Quem
            # grava não escolhe o tipo: o próprio modelo decide. Por isso a volta
            # é para a lista, que mostra as duas origens juntas — e não para a
            # ficha de uma rotina que pode nem ter sido criada.
            ativar_modelo(
                modelo=modelo,
                condominio=condominio,
                usuario=request.user,
                dados=formulario.cleaned_data,
            )
        except ErroDeBiblioteca as erro:
            formulario.add_error(None, str(erro))
        else:
            messages.success(
                request, "Atividade programada criada e vinculada ao modelo."
            )
            return redirect("rotinas:listagem")

    return render(
        request,
        "pages/rotinas/revisar_modelo_preventivo.html",
        {
            "modelo": modelo,
            "condominio": condominio,
            "formulario": formulario,
            "evidencias": item["evidencias"],
            "total_de_tarefas": len(modelo.checklist_sugerido),
        },
        status=400 if request.method == "POST" else 200,
    )


@login_required
@require_POST
def dispensar_modelo_preventivo(request, chave):
    """Marca o modelo como não aplicável, com observação opcional.

    A observação ajuda quem relê depois, mas não é condição para decidir: no
    ajuste da própria linha, dispensar é um toque só.
    """
    condominios = condominios_para_criar(request.user)
    condominio = _condominio_da_biblioteca(request, condominios)
    if condominio is None:
        raise Http404("Escolha um condomínio autorizado.")
    modelo = get_object_or_404(
        ModeloAtividadeProgramada.objects.ativos(), chave=chave
    )
    observacao = (request.POST.get("observacao") or "").strip()
    try:
        marcar_nao_aplica(
            modelo=modelo,
            condominio=condominio,
            usuario=request.user,
            observacao=observacao,
        )
    except ErroDeBiblioteca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Modelo marcado como não aplicável.")
    return redirect(f"{reverse('rotinas:biblioteca_preventiva')}?condominio={condominio.pk}")


def _dados_da_ativacao_rapida(modelo, condominio):
    """Os valores sugeridos que bastam para criar a atividade em um toque.

    É o mesmo ponto de partida da revisão — título, frequência de referência,
    começar hoje — completado com a confirmação de frequência que o domínio
    exige. Serve só a modelos que nada mais pede confirmar.
    """
    from .biblioteca import _equipamentos_compativeis, _locais_compativeis

    hoje = timezone.localdate()
    compativeis = _equipamentos_compativeis(
        modelo, list(condominio.equipamentos.ativos().order_by("nome"))
    )
    locais = _locais_compativeis(
        modelo, list(condominio.locais.ativos().order_by("nome"))
    )
    return {
        "titulo": modelo.titulo,
        "descricao": modelo.descricao or modelo.observacoes,
        "tipo": modelo.tipo,
        "periodicidade_tipo": modelo.periodicidade_tipo,
        "intervalo": modelo.periodicidade_intervalo or 1,
        "dia_semana": hoje.weekday(),
        "dia_mes": hoje.day,
        "mes_ano": hoje.month,
        "data_inicio": hoje,
        "prioridade": modelo.prioridade,
        "equipamento": compativeis[0] if len(compativeis) == 1 else None,
        "local": locais[0] if len(locais) == 1 else None,
        "confirmar_frequencia": True,
    }


@login_required
@require_POST
def ativar_modelo_rapido(request, chave):
    """Ativa um modelo simples em um toque, sem passar pela revisão.

    Vale só para modelo que nada pede confirmar. O que exige condição,
    fornecedor especializado ou validação técnica continua indo ao ajuste da
    própria linha, onde a confirmação é lida antes de marcar.
    """
    condominios = condominios_para_criar(request.user)
    condominio = _condominio_da_biblioteca(request, condominios)
    if condominio is None:
        raise Http404("Escolha um condomínio autorizado.")
    modelo = get_object_or_404(
        ModeloAtividadeProgramada.objects.ativos(), chave=chave
    )
    if not _permite_ativacao_rapida(modelo):
        messages.error(
            request, "Este modelo pede ajuste antes de ativar. Confira a frequência."
        )
        return redirect(
            f"{reverse('rotinas:biblioteca_preventiva')}?condominio={condominio.pk}"
        )
    try:
        ativar_modelo(
            modelo=modelo,
            condominio=condominio,
            usuario=request.user,
            dados=_dados_da_ativacao_rapida(modelo, condominio),
        )
    except ErroDeBiblioteca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Atividade criada. Ajuste quando quiser.")
    return redirect(f"{reverse('rotinas:biblioteca_preventiva')}?condominio={condominio.pk}")


@login_required
@require_POST
def reabrir_modelo_preventivo(request, chave):
    condominios = condominios_para_criar(request.user)
    condominio = _condominio_da_biblioteca(request, condominios)
    if condominio is None:
        raise Http404("Escolha um condomínio autorizado.")
    modelo = get_object_or_404(
        ModeloAtividadeProgramada.objects.ativos(), chave=chave
    )
    try:
        reabrir_modelo(modelo=modelo, condominio=condominio, usuario=request.user)
    except ErroDeBiblioteca as erro:
        messages.error(request, str(erro))
    else:
        messages.success(request, "Modelo disponível novamente para revisão.")
    return redirect(f"{reverse('rotinas:biblioteca_preventiva')}?condominio={condominio.pk}")


def _itens_do_checklist_para_a_rotina(checklist) -> list[dict]:
    """As tarefas do checklist da rotina, na ordem, prontas para editar no lugar."""
    if checklist is None:
        return []
    return [
        {
            "pk": item.pk,
            "descricao": item.descricao,
            "ordem": item.ordem,
            "obrigatorio": item.obrigatorio,
            "local": _onde_do_item(item),
            "locais_ids": [str(local.pk) for local in item.locais.all()],
            "equipamentos_ids": [
                str(equipamento.pk) for equipamento in item.equipamentos.all()
            ],
            "horario": (
                item.horario_sugerido.strftime("%H:%M") if item.horario_sugerido else ""
            ),
            "minutos": item.minutos,
            "olhe_tambem": item.olhe_tambem,
        }
        for item in checklist.itens.filter(ativo=True).prefetch_related(
            "locais", "equipamentos"
        )
    ]


def _resumo_de_minutos(checklist) -> dict:
    """A soma do tempo pedido, comparada com uma jornada de oito horas."""
    if checklist is None:
        return {"total": 0, "texto": "0h", "jornada": "8h"}
    total = (
        checklist.itens.filter(ativo=True).aggregate(soma=Sum("minutos"))["soma"] or 0
    )
    horas, minutos = divmod(total, 60)
    return {
        "total": total,
        "texto": f"{horas}h{minutos:02d}" if total else "0h",
        "jornada": "8h",
    }


def _locais_da_rotina(condominio):
    """Os locais em uso do condomínio, para a busca do campo de local."""
    return LocalOperacional.objects.filter(
        condominio=condominio, ativo=True
    ).order_by("nome")


def _equipamentos_do_condominio(condominio):
    """Os equipamentos em uso do condomínio, para a escolha do item."""
    return Equipamento.objects.do_condominio(condominio).ativos().order_by("nome")


def _render_detalhe(request, rotina, *, formulario=None, modal=None, status=200):
    """Monta a tela da rotina com o que esta pessoa pode fazer com ela."""
    pode_editar = pode_editar_rotina(request.user, rotina)
    if modal == "editar" and not pode_editar:
        modal = None

    checklist = rotina.checklist_modelo
    pode_montar_checklist = checklist is not None and pode_editar_checklist(
        request.user, checklist
    )

    contexto = {
        "rotina": _rotina_para_detalhe(rotina),
        "execucoes": _execucoes_da_rotina(rotina),
        "pode_editar": pode_editar,
        "pode_gerar": pode_gerar_execucao(request.user, rotina),
        "pode_administrar": pode_administrar_rotina(request.user, rotina),
        "formulario_rotina": formulario
        or RotinaForm(
            condominio=rotina.condominio,
            rotina=rotina,
            initial=_iniciais_da_rotina(rotina),
        ),
        "modal_aberto": modal,
        "checklist": checklist,
        "itens_do_checklist": _itens_do_checklist_para_a_rotina(checklist),
        "resumo_de_minutos": _resumo_de_minutos(checklist),
        "locais_da_rotina": _locais_da_rotina(rotina.condominio),
        "equipamentos_da_rotina": _equipamentos_do_condominio(rotina.condominio),
        "formulario_item": ItemDoChecklistForm(condominio=rotina.condominio),
        "pode_editar_checklist": pode_montar_checklist,
        "pessoas_da_rotina": (
            Pessoa.objects.filter(condominio=rotina.condominio).order_by("nome")
            if pode_editar
            else []
        ),
    }
    return render(request, "pages/rotinas/detalhe.html", contexto, status=status)


def _render_execucoes(request, condominios, *, status=200):
    """Monta a lista de ocorrências, aberta no recorte que merece atenção."""
    # Sem recorte informado, a lista abre no que ainda depende de alguém. O
    # recorte entra nos dados do formulário para que a escolha apareça na tela.
    dados = request.GET.copy()
    if "recorte" not in dados:
        dados["recorte"] = "pendentes"

    filtros = FiltroDeExecucoesForm(
        dados,
        condominios=condominios,
        responsaveis=usuarios_elegiveis_entre(condominios),
    )
    pagina_execucoes = paginar_do_pedido(
        _execucoes_filtradas(request, condominios, filtros), request.GET
    )
    linhas = [_execucao_para_tela(item, request.user) for item in pagina_execucoes]

    # Cada ação da lista abre o mesmo modal, e o modal recebe o endereço da
    # ocorrência no momento em que abre. Assim os modais são poucos — um por
    # ação —, e não um por linha.
    acoes_disponiveis = {
        acao["chave"] for linha in linhas for acao in linha["acoes"]
    }
    # "Concluir" tem ícone próprio na linha, fora do menu de ações; o formulário
    # do modal de conclusão existe quando alguém na lista pode concluir.
    pode_concluir_alguma = any(linha["pode_concluir"] for linha in linhas)

    contexto = {
        "execucoes": linhas,
        "pagina_execucoes": pagina_execucoes,
        "filtros": filtros,
        "total": pagina_execucoes.paginator.count,
        "mostrar_condominio": condominios.count() > 1,
        "filtros_ativos": bool(request.GET),
        # Para onde voltar depois de tratar uma tarefa: a própria lista, no
        # recorte em que a pessoa estava.
        "proximo": request.get_full_path(),
        # Quem responde ou supervisiona chega ao cadastro das rotinas; a
        # operação entra pela lista de ocorrências dela e não volta para lá.
        "pode_ver_cadastro": pode_criar_em_algum_condominio(request.user),
        "acoes_disponiveis": acoes_disponiveis,
        "formulario_conclusao": (
            ConclusaoDeExecucaoForm(auto_id="concluir_%s")
            if pode_concluir_alguma
            else None
        ),
        "formulario_ignorar": (
            JustificativaDaExecucaoForm(auto_id="ignorar_%s")
            if "ignorar" in acoes_disponiveis
            else None
        ),
        "formulario_cancelar": (
            JustificativaDaExecucaoForm(auto_id="cancelar_%s")
            if "cancelar" in acoes_disponiveis
            else None
        ),
        "formulario_demanda": (
            DemandaDaExecucaoForm(auto_id="demanda_%s")
            if "demanda" in acoes_disponiveis
            else None
        ),
        "formulario_manutencao": (
            ManutencaoDaExecucaoForm(auto_id="manutencao_%s")
            if "manutencao" in acoes_disponiveis
            else None
        ),
    }
    return render(request, "pages/rotinas/execucoes.html", contexto, status=status)


def _rotinas_filtradas(request, condominios, filtros):
    """Aplica os filtros essenciais e devolve as rotinas na ordem de atenção."""
    queryset = (
        rotinas_para_ver(request.user)
        .filter(condominio__in=condominios)
        .select_related("condominio", "responsavel", "local", "equipamento")
    )

    if filtros.is_valid():
        dados = filtros.cleaned_data
        if dados["condominio"]:
            queryset = queryset.filter(condominio=dados["condominio"])
        if dados["tipo"]:
            queryset = queryset.filter(tipo=dados["tipo"])
        if dados["categoria"]:
            queryset = queryset.filter(categoria=dados["categoria"])
        if dados["responsavel"]:
            queryset = queryset.filter(responsavel=dados["responsavel"])
        if dados["local"]:
            queryset = queryset.filter(local=dados["local"])
        if dados["equipamento"]:
            queryset = queryset.filter(equipamento=dados["equipamento"])

        situacao = dados["situacao"]
        if situacao == "ativas":
            queryset = queryset.ativas()
        elif situacao == "vencidas":
            queryset = queryset.vencidas()
        elif situacao == "proximas":
            queryset = queryset.proximas()
        elif situacao == "sem_proxima":
            queryset = queryset.ativas().filter(proxima_execucao__isnull=True)
        elif situacao == "inativas":
            queryset = queryset.filter(ativo=False)

        if dados["busca"]:
            queryset = queryset.buscar(dados["busca"])

    return queryset.na_ordem_de_atencao()


def _planos_filtrados(request, condominios, filtros):
    """Os planos preventivos com os mesmos filtros essenciais da lista.

    O plano não tem "tipo" de rotina: quando o filtro pede um tipo, a resposta
    honesta é "nenhum plano" — não inventar uma classificação que ele não tem.
    """
    consulta = PlanoPreventivo.objects.filter(
        condominio__in=condominios
    ).select_related("condominio", "responsavel", "local", "equipamento")

    if filtros.is_valid():
        dados = filtros.cleaned_data
        if dados["tipo"] or dados["categoria"]:
            # Nem o tipo nem a categoria são atributos do plano preventivo:
            # pedir por eles é pedir por uma classificação que ele não tem.
            return consulta.none()
        if dados["condominio"]:
            consulta = consulta.filter(condominio=dados["condominio"])
        if dados["responsavel"]:
            consulta = consulta.filter(responsavel=dados["responsavel"])
        if dados["local"]:
            consulta = consulta.filter(local=dados["local"])
        if dados["equipamento"]:
            consulta = consulta.filter(equipamento=dados["equipamento"])

        hoje = timezone.localdate()
        situacao = dados["situacao"]
        if situacao == "ativas":
            consulta = consulta.filter(ativo=True)
        elif situacao == "vencidas":
            consulta = consulta.filter(ativo=True, proxima_data_prevista__lt=hoje)
        elif situacao == "proximas":
            consulta = consulta.filter(
                ativo=True,
                proxima_data_prevista__gte=hoje,
                proxima_data_prevista__lte=hoje + timezone.timedelta(days=7),
            )
        elif situacao == "sem_proxima":
            # O plano tem sempre uma próxima data: esse recorte é só de rotina.
            consulta = consulta.none()
        elif situacao == "inativas":
            consulta = consulta.filter(ativo=False)

        if dados["busca"]:
            termo = dados["busca"]
            consulta = consulta.filter(
                Q(titulo__icontains=termo) | Q(descricao__icontains=termo)
            )

    return consulta


def _atividades_filtradas(request, condominios, filtros):
    """Rotinas e planos na mesma lista, já na ordem de atenção.

    A origem recorta o conjunto antes de qualquer outra coisa: quem chega pela
    porta "Manutenção de equipamento" não precisa ver a rotina da equipe, e
    vice-versa.
    """
    origem = filtros.cleaned_data.get("origem") if filtros.is_valid() else ""
    atividades = []
    if origem != "manutencao":
        atividades.extend(
            _rotina_para_tela(item, request.user)
            for item in _rotinas_filtradas(request, condominios, filtros)
        )
    if origem != "rotina":
        atividades.extend(
            _plano_para_a_lista(item, request.user)
            for item in _planos_filtrados(request, condominios, filtros)
        )
    return _na_ordem_de_atencao(atividades)


def _execucoes_filtradas(request, condominios, filtros):
    """Aplica os filtros essenciais e devolve as ocorrências na ordem de atenção."""
    queryset = execucoes_para_ver(request.user).filter(
        condominio__in=condominios
    ).select_related("condominio", "responsavel", "rotina").prefetch_related("itens")

    if filtros.is_valid():
        dados = filtros.cleaned_data
        if dados["condominio"]:
            queryset = queryset.filter(condominio=dados["condominio"])

        recorte = dados["recorte"]
        if recorte == "pendentes":
            queryset = queryset.pendentes()
        elif recorte == "atrasadas":
            queryset = queryset.atrasadas()
        elif recorte == "hoje":
            queryset = queryset.de_hoje()
        elif recorte == "proximas":
            queryset = queryset.proximas()
        elif recorte == "com_checklist_pendente":
            queryset = queryset.com_checklist_pendente()
        elif recorte == "concluidas":
            queryset = queryset.concluidas()

        if dados["responsavel"]:
            queryset = queryset.filter(responsavel=dados["responsavel"])
        if dados["busca"]:
            queryset = queryset.filter(rotina__titulo__icontains=dados["busca"])

    return queryset.na_ordem_de_atencao()


# -- Tradução para a tela -------------------------------------------------------


def _nome_de(usuario) -> str:
    """O nome pelo qual a pessoa é reconhecida na tela."""
    return (
        getattr(usuario, "full_name", "")
        or getattr(usuario, "email", "")
        or "Sem responsável"
    )


def _data_por_extenso(valor) -> str:
    """A data como a gestão a lê, ou a ausência dela."""
    return valor.strftime("%d/%m/%Y") if valor else "Sem data"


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


def _primeiro_erro(formulario) -> str:
    """A primeira frase humana de um erro de formulário."""
    for erros in formulario.errors.values():
        if erros:
            return erros[0]
    return "Não foi possível concluir a ação."


def _periodicidade_por_extenso(rotina) -> str:
    """A periodicidade dita em palavras simples: 'toda semana', 'a cada 2 meses'."""
    tipo = rotina.periodicidade_tipo
    intervalo = rotina.intervalo or 1

    if tipo in (Periodicidade.DIARIA, Periodicidade.INTERVALO_DIAS):
        return "Todo dia" if intervalo == 1 else f"A cada {intervalo} dias"

    if tipo == Periodicidade.SEMANAL:
        base = "Toda semana" if intervalo == 1 else f"A cada {intervalo} semanas"
        dia = rotina.get_dia_semana_display()
        return f"{base} · {dia}" if dia else base

    if tipo == Periodicidade.MENSAL:
        base = "Todo mês" if intervalo == 1 else f"A cada {intervalo} meses"
        return f"{base} · dia {rotina.dia_mes}" if rotina.dia_mes else base

    if tipo == Periodicidade.ANUAL:
        base = "Todo ano" if intervalo == 1 else f"A cada {intervalo} anos"
        if rotina.dia_mes and rotina.mes_ano:
            return f"{base} · {rotina.dia_mes:02d}/{rotina.mes_ano:02d}"
        return base

    return rotina.get_periodicidade_tipo_display()


def _situacao_da_rotina(rotina):
    """Como a rotina deve ser lida agora. Derivada, nunca persistida.

    A situação sai de duas coisas que já existem — estar ativa e ter uma próxima
    execução marcada —, e não de um campo à parte que precisaria ser mantido.
    """
    if not rotina.ativo:
        return "Inativa", "secondary"
    if rotina.proxima_execucao is None:
        return "Sem próxima", "warning"
    if rotina.proxima_execucao < timezone.localdate():
        return "Vencida", "danger"
    return "Ativa", "success"


def _iniciais_da_rotina(rotina) -> dict:
    """O que o formulário já deve trazer quando a rotina é aberta para edição."""
    return {
        "titulo": rotina.titulo,
        "descricao": rotina.descricao,
        "tipo": rotina.tipo,
        "categoria": rotina.categoria,
        "periodicidade_tipo": rotina.periodicidade_tipo,
        "intervalo": rotina.intervalo,
        "dia_semana": rotina.dia_semana,
        "dia_mes": rotina.dia_mes,
        "mes_ano": rotina.mes_ano,
        "data_inicio": rotina.data_inicio,
        "data_fim": rotina.data_fim,
        "prioridade": rotina.prioridade,
        "local": rotina.local_id,
        "equipamento": rotina.equipamento_id,
        "fornecedor": rotina.fornecedor_id,
        "responsavel": rotina.responsavel_id,
        "executante": rotina.executante_id,
        "checklist_modelo": rotina.checklist_modelo_id,
        "gera_manutencao": rotina.gera_manutencao,
    }


def _acoes_da_rotina(rotina, usuario):
    """As ações oferecidas na linha da rotina, já decididas pelo domínio."""
    if usuario is None:
        return []

    destino = reverse("rotinas:detalhe", args=[rotina.pk])
    acoes = []
    if pode_editar_rotina(usuario, rotina):
        acoes.append(
            {
                "label": "Editar",
                "icon": "bx-pencil",
                "url": f"{destino}?abrir=editar",
                "post": False,
                "menu": True,
            }
        )
    if pode_gerar_execucao(usuario, rotina):
        acoes.append(
            {
                "label": "Gerar próxima ocorrência",
                "icon": "bx-calendar-plus",
                "url": reverse("rotinas:executar_geracao", args=[rotina.pk]),
                "post": True,
            }
        )
    if pode_administrar_rotina(usuario, rotina):
        acoes.append(
            {
                "label": "Desativar" if rotina.ativo else "Ativar",
                "icon": "bx-block" if rotina.ativo else "bx-check-circle",
                "url": reverse("rotinas:alternar_ativo", args=[rotina.pk]),
                "post": True,
                "menu": True,
            }
        )
    return acoes


def _rotina_para_tela(rotina, usuario=None) -> dict:
    """A rotina como a linha da lista precisa dela."""
    situacao, tom = _situacao_da_rotina(rotina)
    acoes = _acoes_da_rotina(rotina, usuario)
    return {
        "pk": rotina.pk,
        "titulo": rotina.titulo,
        "tipo": rotina.get_tipo_display(),
        "periodicidade": _periodicidade_por_extenso(rotina),
        "condominio": rotina.condominio.nome,
        "responsavel": _nome_de(rotina.responsavel),
        "local": rotina.local.nome if rotina.local else "",
        "equipamento": rotina.equipamento.nome if rotina.equipamento else "",
        "proxima": _data_por_extenso(rotina.proxima_execucao),
        "situacao": situacao,
        "situacao_tom": tom,
        "ativo": rotina.ativo,
        "destaque": destaque_da_linha(tom, encerrada=not rotina.ativo),
        "acoes": acoes,
        "tem_menu": any(acao.get("menu") for acao in acoes),
        # O que a lista única precisa além da linha da rotina: a origem, o
        # endereço que abre a ficha e as chaves que só a ordenação usa.
        "tipo_chave": "rotina",
        "origem_rotulo": "Rotina da equipe",
        "url": reverse("rotinas:detalhe", args=[rotina.pk]),
        "parece_repetida": False,
        "parecida_com": "",
        "equipamento_id": rotina.equipamento_id,
        "_ordem": rotina.proxima_execucao,
        "_vencida": bool(
            rotina.ativo
            and rotina.proxima_execucao
            and rotina.proxima_execucao < timezone.localdate()
        ),
    }


# -- Os planos preventivos na lista única ---------------------------------------
#
# O plano vive em outro app, mas entra na mesma lista: a pessoa não precisa
# saber onde cada regra mora. A linha do plano imita a da rotina — mesmas
# colunas —, e o que é próprio dele (o ritmo em dias/meses/anos e a edição, que
# acontece na tela de planos) aparece traduzido aqui.


def _ritmo_do_plano(plano) -> str:
    """A frequência do plano em palavras simples, como a da rotina."""
    intervalo = plano.frequencia_intervalo or 1
    unidade = plano.get_frequencia_unidade_display().lower()
    if intervalo == 1:
        return {"dias": "Todo dia", "meses": "Todo mês", "anos": "Todo ano"}.get(
            plano.frequencia_unidade, f"A cada 1 {unidade}"
        )
    return f"A cada {intervalo} {unidade}"


def _situacao_do_plano(plano):
    """Como o plano deve ser lido agora, na mesma linguagem da rotina."""
    if not plano.ativo:
        return "Inativa", "secondary"
    if plano.proxima_data_prevista is None:
        return "Sem próxima", "warning"
    if plano.proxima_data_prevista < timezone.localdate():
        return "Vencida", "danger"
    return "Ativa", "success"


def _acoes_do_plano(plano, usuario) -> list[dict]:
    """As ações da linha do plano na lista única.

    O plano era só "Editar", e a edição vivia na tela dos planos. Agora a linha
    resolve o que é do dia a dia sem sair dela: registrar o serviço feito, ver as
    ocorrências do plano, avisar os moradores e adiantar os orçamentos. Editar a
    regra abre o modal aqui mesmo. Quem não responde pelo condomínio não vê ação
    nenhuma — o menu pode esconder o que não serve.
    """
    if usuario is None:
        return []
    if not condominios_para_criar_plano(usuario).filter(
        pk=plano.condominio_id
    ).exists():
        return []

    vencido = bool(
        plano.ativo
        and plano.proxima_data_prevista
        and plano.proxima_data_prevista < timezone.localdate()
    )
    ocorrencia = (
        Manutencao.objects.filter(plano_preventivo=plano)
        .abertas()
        .order_by("competencia_preventiva")
        .first()
    )

    acoes: list[dict] = []

    # Registrar o serviço feito: a ocorrência aberta mais antiga é a vez em
    # campo. Sem ocorrência aberta e com o plano vencido, o que falta é gerar a
    # vez — a mesma rota do "Pedir orçamentos". Nada vencido, nada a fazer agora.
    if ocorrencia is not None:
        acoes.append(
            {
                "label": "Registrar feito",
                "icon": "bx-check-circle",
                "url": f"{reverse('manutencoes:detalhe', args=[ocorrencia.pk])}"
                "?abrir=execucao",
                "post": False,
                "principal": vencido,
            }
        )
    elif vencido:
        acoes.append(
            {
                "label": "Gerar e registrar",
                "icon": "bx-check-circle",
                "url": reverse(
                    "manutencoes:pedir_orcamentos_do_plano", args=[plano.pk]
                ),
                "post": True,
                "principal": True,
            }
        )

    acoes.append(
        {
            "label": "Ver ocorrências",
            "icon": "bx-history",
            "url": f"{reverse('manutencoes:planos')}?abrir=editar&item={plano.pk}",
            "post": False,
        }
    )

    # Avisar moradores: o comunicado nasce da ocorrência do plano, com a
    # sugestão de texto pronta. Só quem pode escrever comunicado vê o megafone.
    if condominios_para_comunicar(usuario).filter(pk=plano.condominio_id).exists():
        acoes.append(
            {
                "label": "Avisar moradores",
                "icon": "bx-broadcast",
                "url": reverse(
                    "manutencoes:avisar_moradores_do_plano", args=[plano.pk]
                ),
                "post": True,
            }
        )

    # As do menu: editar a regra sem sair da lista e adiantar os orçamentos.
    acoes.append(
        {
            "label": "Editar",
            "icon": "bx-pencil",
            "url": f"{reverse('rotinas:listagem')}?abrir=editar_plano&item={plano.pk}",
            "post": False,
            "menu": True,
        }
    )
    if not plano.fornecedor_id and plano.ativo:
        acoes.append(
            {
                "label": "Pedir orçamentos",
                "icon": "bx-receipt",
                "url": reverse(
                    "manutencoes:pedir_orcamentos_do_plano", args=[plano.pk]
                ),
                "post": True,
                "menu": True,
            }
        )
    return acoes


def _plano_para_a_lista(plano, usuario=None) -> dict:
    """O plano como a linha da lista única precisa dele."""
    situacao, tom = _situacao_do_plano(plano)
    acoes = _acoes_do_plano(plano, usuario)
    return {
        "pk": plano.pk,
        "titulo": plano.titulo,
        "tipo": "Manutenção de equipamento",
        "periodicidade": _ritmo_do_plano(plano),
        "condominio": plano.condominio.nome,
        "responsavel": _nome_de(plano.responsavel),
        "local": plano.local.nome if plano.local else "",
        "equipamento": plano.equipamento.nome if plano.equipamento else "",
        "proxima": _data_por_extenso(plano.proxima_data_prevista),
        "situacao": situacao,
        "situacao_tom": tom,
        "ativo": plano.ativo,
        "destaque": destaque_da_linha(tom, encerrada=not plano.ativo),
        "acoes": acoes,
        "tem_menu": any(acao.get("menu") for acao in acoes),
        "tipo_chave": "plano",
        "origem_rotulo": "Manutenção de equipamento",
        # A linha inteira leva à edição do plano, na própria lista.
        "url": f"{reverse('rotinas:listagem')}?abrir=editar_plano&item={plano.pk}",
        "parece_repetida": False,
        "parecida_com": "",
        "equipamento_id": plano.equipamento_id,
        "_ordem": plano.proxima_data_prevista,
        "_vencida": bool(
            plano.ativo
            and plano.proxima_data_prevista
            and plano.proxima_data_prevista < timezone.localdate()
        ),
    }


def _na_ordem_de_atencao(atividades: list[dict]) -> list[dict]:
    """O que venceu primeiro; depois, o que vence antes; sem data no fim.

    A mesma leitura da rotina, agora valendo para as duas origens juntas: a
    lista é de trabalho, e o trabalho urgente não espera pela ordem de cadastro.
    """
    hoje = timezone.localdate()
    return sorted(
        atividades,
        key=lambda linha: (
            not linha["_vencida"],
            linha["_ordem"] is None,
            linha["_ordem"] or hoje,
            linha["titulo"].lower(),
        ),
    )


def _marcar_parecidas(atividades: list[dict]) -> None:
    """Sinaliza as linhas que parecem repetir outra — sem criar nem fundir nada.

    Duas atividades parecem a mesma quando têm o mesmo título (sem diferenciar
    maiúsculas) ou quando apontam para o mesmo equipamento. O aviso só diz com
    qual linha se parece: quem decide o que fazer é quem está olhando a tela.
    """

    def chave(titulo):
        return " ".join(titulo.lower().split())

    grupos = {}
    for linha in atividades:
        grupos.setdefault(("titulo", chave(linha["titulo"])), []).append(linha)
        if linha["equipamento_id"]:
            grupos.setdefault(("equipamento", linha["equipamento_id"]), []).append(
                linha
            )

    for grupo in grupos.values():
        if len(grupo) < 2:
            continue
        for linha in grupo:
            for outra in grupo:
                if outra is linha:
                    continue
                linha["parece_repetida"] = True
                linha["parecida_com"] = outra["titulo"]
                break



def _rotina_para_detalhe(rotina) -> dict:
    """A rotina como a página dela precisa: a regra, o contexto e a vigência."""
    dados = _rotina_para_tela(rotina)
    dados.update(
        {
            "descricao": rotina.descricao,
            "categoria": rotina.categoria,
            "categoria_rotulo": rotina.get_categoria_display().lower(),
            "executante": _nome_de(rotina.executante),
            "fornecedor": (
                rotina.fornecedor.nome_razao_social if rotina.fornecedor else ""
            ),
            "prioridade": rotina.get_prioridade_display(),
            "gera_manutencao": rotina.gera_manutencao,
            "checklist": (
                rotina.checklist_modelo.nome if rotina.checklist_modelo_id else ""
            ),
            "inicio": _data_por_extenso(rotina.data_inicio),
            "fim": _data_por_extenso(rotina.data_fim) if rotina.data_fim else "Sem fim",
            "criada_em": _momento_por_extenso(rotina.criado_em),
            "criada_por": _nome_de(rotina.criado_por),
            "proxima_iso": rotina.proxima_execucao,
        }
    )
    return dados


def _execucoes_da_rotina(rotina) -> list[dict]:
    """As ocorrências mais recentes da rotina, do que já caiu para o que vem."""
    recentes = (
        rotina.execucoes.select_related("responsavel")
        .prefetch_related("itens")
        .order_by("-data_prevista")[:LIMITE_DE_OCORRENCIAS_NA_FICHA]
    )
    return [_execucao_para_tela(item) for item in recentes]


def _acoes_da_execucao(execucao, usuario) -> list[dict]:
    """As ações oferecidas na linha da ocorrência, já decididas pelo domínio.

    Cada ação traz o endereço que confirma a decisão. A lista abre um modal
    curto e a decisão só sai por POST — a linha não muda nada sozinha.
    """

    def acao(chave, label, icon):
        return {
            "chave": chave,
            "label": label,
            "icon": icon,
            "url": reverse(f"rotinas:{chave}", args=[execucao.pk]),
        }

    if usuario is None:
        return []

    acoes = []
    if pode_iniciar(usuario, execucao):
        acoes.append(acao("iniciar", "Iniciar", "bx-play-circle"))
    if pode_ignorar(usuario, execucao):
        acoes.append(acao("ignorar", "Ignorar", "bx-block"))
    if pode_cancelar_execucao(usuario, execucao):
        acoes.append(acao("cancelar", "Cancelar ocorrência", "bx-x-circle"))
    if pode_gerar_demanda(usuario, execucao) and not execucao.demanda_gerada_id:
        acoes.append(acao("demanda", "Abrir demanda", "bx-list-plus"))
    if pode_gerar_manutencao(usuario, execucao) and not execucao.manutencao_gerada_id:
        acoes.append(acao("manutencao", "Criar manutenção", "bx-wrench"))
    return acoes


def _execucao_para_tela(execucao, usuario=None) -> dict:
    """A ocorrência como a linha da lista precisa dela."""
    progresso = execucao.progresso_do_checklist

    # Só a lista precisa saber se a pessoa pode concluir e quais tarefas ainda
    # seguram a conclusão; a ficha da rotina não carrega isso.
    pode_concluir_agora = usuario is not None and pode_concluir(usuario, execucao)
    itens_pendentes = []
    if pode_concluir_agora and execucao.tem_item_obrigatorio_pendente:
        itens_pendentes = [
            {
                "pk": item.pk,
                "descricao": item.descricao,
                "obrigatorio": item.obrigatorio,
                "tratar_url": reverse(
                    "rotinas:tratar_item", args=[execucao.pk, item.pk]
                ),
            }
            for item in execucao.itens.all()
            if not item.esta_tratado
        ]

    return {
        "pk": execucao.pk,
        "rotina": execucao.rotina.titulo,
        "rotina_pk": execucao.rotina_id,
        "condominio": execucao.condominio.nome,
        "responsavel": _nome_de(execucao.responsavel),
        "data_prevista": _data_por_extenso(execucao.data_prevista),
        "situacao": execucao.get_status_display(),
        "situacao_valor": execucao.status,
        "situacao_tom": TOM_POR_STATUS.get(execucao.status, "secondary"),
        "resultado": execucao.get_resultado_display() if execucao.resultado else "",
        "atrasada": execucao.esta_atrasada,
        "encerrada": execucao.esta_encerrada,
        "destaque": destaque_da_linha(
            "danger" if execucao.esta_atrasada else "",
            encerrada=execucao.esta_encerrada,
        ),
        "concluida_em": _momento_por_extenso(execucao.concluido_em),
        "observacao": execucao.observacao_execucao,
        "tem_checklist": progresso["total"] > 0,
        "checklist_percentual": progresso["percentual"],
        "checklist_pendentes": progresso["pendentes"],
        "checklist_obrigatorio_pendente": execucao.tem_item_obrigatorio_pendente,
        "pode_concluir": pode_concluir_agora,
        "itens_pendentes": itens_pendentes,
        "demanda_gerada": (
            execucao.demanda_gerada.titulo if execucao.demanda_gerada_id else ""
        ),
        "demanda_gerada_pk": execucao.demanda_gerada_id,
        "manutencao_gerada": (
            execucao.manutencao_gerada.titulo if execucao.manutencao_gerada_id else ""
        ),
        "manutencao_gerada_pk": execucao.manutencao_gerada_id,
        "acoes": _acoes_da_execucao(execucao, usuario),
    }


def _item_para_tela(item) -> dict:
    """Uma tarefa do checklist como a tela da ocorrência precisa dela."""
    return {
        "pk": item.pk,
        "descricao": item.descricao,
        "obrigatorio": item.obrigatorio,
        "situacao": item.get_status_display(),
        "situacao_valor": item.status,
        "situacao_tom": TOM_DO_STATUS_DO_ITEM.get(item.status, "secondary"),
        "pendente": not item.esta_tratado,
        "observacao": item.observacao,
        "tratado_por": _nome_de(item.concluido_por) if item.concluido_por_id else "",
        "tratado_em": _momento_por_extenso(item.concluido_em),
    }


def _execucao_para_detalhe(execucao) -> dict:
    """A ocorrência como a página dela precisa: o dia, o contexto e o desfecho."""
    dados = _execucao_para_tela(execucao)
    rotina = execucao.rotina
    dados.update(
        {
            "iniciada_em": _momento_por_extenso(execucao.iniciado_em),
            "prioridade": rotina.get_prioridade_display(),
            "descricao_rotina": rotina.descricao,
            "local": rotina.local.nome if rotina.local_id else "",
            "equipamento": rotina.equipamento.nome if rotina.equipamento_id else "",
            "fornecedor": (
                rotina.fornecedor.nome_razao_social if rotina.fornecedor_id else ""
            ),
        }
    )
    return dados


def _render_execucao(request, execucao, *, status=200):
    """Monta a tela da ocorrência com o checklist e as ações que restam nela."""
    progresso = execucao.progresso_do_checklist
    itens = [_item_para_tela(item) for item in execucao.itens.all()]
    rotina = execucao.rotina

    contexto = {
        "execucao": _execucao_para_detalhe(execucao),
        "itens": itens,
        "progresso": progresso,
        "tem_checklist": progresso["total"] > 0,
        "pode_tratar": pode_tratar_item(request.user, execucao),
        "formulario_item": TratamentoDeItemForm(auto_id="item_%s_%s"),
        "pode_iniciar": pode_iniciar(request.user, execucao),
        "pode_concluir": pode_concluir(request.user, execucao),
        "pode_ignorar": pode_ignorar(request.user, execucao),
        "pode_cancelar": pode_cancelar_execucao(request.user, execucao),
        "pode_demanda": (
            pode_gerar_demanda(request.user, execucao) and not execucao.demanda_gerada_id
        ),
        "pode_manutencao": (
            pode_gerar_manutencao(request.user, execucao)
            and not execucao.manutencao_gerada_id
        ),
        "formulario_conclusao": ConclusaoDeExecucaoForm(auto_id="concluir_%s"),
        "formulario_ignorar": JustificativaDaExecucaoForm(auto_id="ignorar_%s"),
        "formulario_cancelar": JustificativaDaExecucaoForm(auto_id="cancelar_%s"),
        "formulario_demanda": DemandaDaExecucaoForm(
            auto_id="demanda_%s",
            initial={"titulo": rotina.titulo, "descricao": rotina.descricao},
        ),
        "formulario_manutencao": ManutencaoDaExecucaoForm(
            auto_id="manutencao_%s",
            initial={
                "titulo": rotina.titulo,
                "descricao_problema": rotina.descricao,
                "data_prevista": execucao.data_prevista,
            },
        ),
    }
    return render(request, "pages/rotinas/execucao_detalhe.html", contexto, status=status)


# -- Tradução do checklist para a tela ------------------------------------------


def _iniciais_do_checklist(checklist) -> dict:
    """O que o formulário já deve trazer quando o modelo é aberto para edição."""
    return {"nome": checklist.nome, "descricao": checklist.descricao}


def _acoes_do_checklist(checklist, usuario) -> list[dict]:
    """As ações oferecidas na linha do checklist, já decididas pelo domínio."""
    if usuario is None:
        return []

    destino = reverse("rotinas:checklist", args=[checklist.pk])
    acoes = []
    if pode_editar_checklist(usuario, checklist):
        acoes.append(
            {
                "label": "Renomear",
                "icon": "bx-pencil",
                "url": f"{destino}?abrir=editar",
                "post": False,
            }
        )
    if pode_administrar_checklist(usuario, checklist):
        acoes.append(
            {
                "label": "Desativar" if checklist.ativo else "Ativar",
                "icon": "bx-block" if checklist.ativo else "bx-check-circle",
                "url": reverse("rotinas:checklist_alternar", args=[checklist.pk]),
                "post": True,
            }
        )
    return acoes


def _checklist_para_tela(checklist, usuario=None) -> dict:
    """O checklist como a linha da lista precisa dele."""
    return {
        "pk": checklist.pk,
        "nome": checklist.nome,
        "titulo": checklist.nome,
        "descricao": checklist.descricao,
        "condominio": checklist.condominio.nome,
        "ativo": checklist.ativo,
        "situacao": "Ativo" if checklist.ativo else "Inativo",
        "situacao_tom": "success" if checklist.ativo else "secondary",
        "total_de_itens": getattr(checklist, "itens_ativos", checklist.itens.count()),
        "rotinas": getattr(checklist, "rotinas_vinculadas", 0),
        "acoes": _acoes_do_checklist(checklist, usuario),
    }


def _checklist_para_detalhe(checklist) -> dict:
    """O modelo como a página dele precisa: o nome, a origem e a situação."""
    dados = _checklist_para_tela(checklist)
    dados.update(
        {
            "criado_em": _momento_por_extenso(checklist.criado_em),
            "criado_por": _nome_de(checklist.criado_por),
        }
    )
    return dados


def _acoes_do_item_do_modelo(item, usuario) -> list[dict]:
    """As ações de uma tarefa do modelo: editar e tirar de circulação."""
    if not pode_editar_item_do_checklist(usuario, item):
        return []

    destino = reverse("rotinas:checklist", args=[item.checklist_id])
    return [
        {
            "label": "Editar tarefa",
            "icon": "bx-pencil",
            "url": f"{destino}?abrir=item-{item.pk}",
            "post": False,
        },
        {
            "label": "Desativar" if item.ativo else "Ativar",
            "icon": "bx-block" if item.ativo else "bx-check-circle",
            "url": reverse(
                "rotinas:checklist_item_alternar", args=[item.checklist_id, item.pk]
            ),
            "post": True,
        },
    ]


def _item_do_modelo_para_tela(item, usuario) -> dict:
    """Uma tarefa do modelo como a lista da página do checklist precisa dela."""
    return {
        "pk": item.pk,
        "descricao": item.descricao,
        "titulo": item.descricao,
        "ordem": item.ordem,
        "obrigatorio": item.obrigatorio,
        "ativo": item.ativo,
        "situacao": "Ativa" if item.ativo else "Inativa",
        "situacao_tom": "success" if item.ativo else "secondary",
        "acoes": _acoes_do_item_do_modelo(item, usuario),
    }


def _rotinas_que_usam(checklist, usuario) -> list[dict]:
    """As rotinas que citam este checklist, as ativas primeiro."""
    rotinas = (
        rotinas_para_ver(usuario)
        .filter(checklist_modelo=checklist)
        .select_related("condominio", "responsavel")
        .order_by("-ativo", "titulo")
    )
    return [
        {
            "pk": rotina.pk,
            "titulo": rotina.titulo,
            "situacao": "Ativa" if rotina.ativo else "Inativa",
            "situacao_tom": "success" if rotina.ativo else "secondary",
        }
        for rotina in rotinas
    ]


def _render_checklists(request, condominios, *, formulario=None, modal=None, status=200):
    """Monta a lista de modelos de checklist com o formulário de novo."""
    if formulario is None:
        formulario = ChecklistForm(condominios=condominios)

    modelos = (
        checklists_para_ver(request.user)
        .filter(condominio__in=condominios)
        .select_related("condominio")
        .annotate(
            itens_ativos=Count("itens", filter=Q(itens__ativo=True), distinct=True),
            rotinas_vinculadas=Count(
                "rotinas", filter=Q(rotinas__ativo=True), distinct=True
            ),
        )
        .order_by("condominio__nome", "nome")
    )
    linhas = [_checklist_para_tela(modelo, request.user) for modelo in modelos]

    contexto = {
        "checklists": linhas,
        "total": len(linhas),
        "mostrar_condominio": condominios.count() > 1,
        "formulario_checklist": formulario,
        "modal_aberto": modal,
    }
    return render(request, "pages/rotinas/checklists.html", contexto, status=status)


def _render_checklist_detalhe(request, checklist, *, formulario=None, modal=None, status=200):
    """Monta a tela do modelo: as tarefas, na ordem, e as rotinas que o citam."""
    itens = [
        _item_do_modelo_para_tela(item, request.user) for item in checklist.itens.all()
    ]

    item_em_edicao = None
    if modal and modal.startswith("item-"):
        try:
            item_em_edicao = checklist.itens.filter(pk=modal[5:]).first()
        except (ValidationError, ValueError, TypeError):
            item_em_edicao = None
        if item_em_edicao is None:
            modal = None

    contexto = {
        "checklist": _checklist_para_detalhe(checklist),
        "itens": itens,
        "total_de_itens": len(itens),
        "rotinas_que_usam": _rotinas_que_usam(checklist, request.user),
        "pode_editar": pode_editar_checklist(request.user, checklist),
        "pode_administrar": pode_administrar_checklist(request.user, checklist),
        "formulario_checklist": formulario
        or ChecklistForm(
            condominio=checklist.condominio,
            initial=_iniciais_do_checklist(checklist),
        ),
        "formulario_item": ItemDoChecklistForm(condominio=checklist.condominio),
        "locais_do_checklist": LocalOperacional.objects.filter(
            condominio=checklist.condominio, ativo=True
        ).order_by("nome"),
        "equipamentos_do_checklist": _equipamentos_do_condominio(checklist.condominio),
        "item_em_edicao": item_em_edicao,
        "modal_aberto": modal,
    }
    return render(
        request, "pages/rotinas/checklist_detalhe.html", contexto, status=status
    )
