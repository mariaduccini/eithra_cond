"""Telas de demandas operacionais.

O domínio já sabe criar, editar, mover situação, observar e relacionar
manutenção. Esta camada organiza isso na interface aprovada: tabela
operacional, wizard curto de registro, detalhe em seções contínuas e
atualização sem reinventar o backend.
"""
import uuid

import re

from datetime import date, timedelta
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Case, Count, Exists, F, IntegerField, OuterRef, Q, Sum, Value, When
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
from apps.cadastros.models import Fornecedor
from apps.cadastros.permissoes import pode_gerenciar_cadastros
from apps.comunicacao.constants import OrigemComunicado, PublicoComunicado, TomDoSelo
from apps.comunicacao.permissoes import pode_criar_comunicacao
from apps.comunicacao.services import criar_comunicacao, precisa_avisar_normalizacao
from apps.condominios import logo
from apps.condominios.constants import Papel
from apps.condominios.models import AcessoUsuarioCondominio
from apps.core import audio
from apps.core.arquivos import formatar_tamanho
from apps.core.filtros import tem_filtros
from apps.core.paginacao import paginar_do_pedido
from apps.core.storage import ErroDeStorage
from apps.estoque.constants import DestinoDoItem, TipoDocumentoCompra
from apps.estoque.forms import CompraForm
from apps.estoque.permissoes import pode_criar_compra, pode_ver_estoque
from apps.estoque.services import (
    ErroDeEstoque,
    adicionar_item_compra,
    configurar_reembolso_compra,
    criar_compra,
    criar_compra_com_documento,
    material_da_demanda,
)
from apps.governanca import acervo
from apps.governanca.constants import StatusProjeto
from apps.governanca.models import ProjetoDemanda, PropostaFornecedor, VinculoDocumentoTecnico
from apps.governanca.permissoes import (
    pode_gerenciar_acervo,
    pode_ver_acervo,
    pode_ver_governanca,
)
from apps.manutencoes.constants import StatusConferencia, TipoManutencao
from apps.manutencoes.models import SITUACOES_ENCERRADAS, Manutencao
from apps.manutencoes.permissoes import pode_criar_manutencao
from apps.manutencoes.services import ErroDeManutencao, concluir_manutencao
from apps.portaria.permissoes import pode_avisar_a_portaria
from apps.portaria.services import sugestao_de_aviso

from . import acionamento, movimentacao, rascunhos
from .constants import (
    AguardandoTipo,
    AreaDemanda,
    AvaliacaoMorador,
    EtapaDoRascunho,
    ImpactoDemanda,
    OrigemDemanda,
    PrioridadeDemanda,
    RiscoDemanda,
    StatusAlvo,
    StatusDemanda,
    TipoAdministrativo,
    TipoEventoDemanda,
    TipoMidiaEvidencia,
    TipoProblema,
)
from .derivacao import (
    LIMITE_DO_ASSUNTO_NO_CABECALHO,
    OrigemSugestao,
    area_do_contexto,
    assunto_do_relato,
    locais_do_relato,
    sustenta_registro,
)
from .evidencias import (
    ErroDeEvidencia,
    acesso_temporario,
    anexar_evidencias,
    limites_legiveis,
)
from .forms import (
    AcompanhamentoDaDemandaForm,
    AcaoDeStatusForm,
    ConclusaoDaDemandaForm,
    DemandaForm,
    EvidenciaDaDemandaForm,
    FiltroDeDemandasForm,
    ObservacaoDaDemandaForm,
    ORDEM_DOS_STATUS,
    SUGESTOES_DE_PROXIMA_ACAO,
    acoes_de_status,
    chave_do_lugar,
    chaves_dos_lugares,
)
from .models import (
    AcompanhamentoMorador,
    AlvoDemanda,
    Demanda,
    EvidenciaDemanda,
    PedidoAgrupado,
    RascunhoDeEvidencia,
    TIPOS_ADMINISTRATIVOS_SEMPRE_OCULTOS,
    parece_compra,
    parece_fora_de_uso,
    peso_da_prioridade,
)
from .permissoes import (
    acionado_pela_portaria,
    condominios_para_acionar,
    condominios_para_criar,
    condominios_para_gerenciar,
    condominios_para_ver,
    pode_acionar,
    pode_adicionar_observacao,
    pode_alterar_status,
    pode_editar_demanda,
    status_permitidos_para,
    usuarios_elegiveis_como_responsavel,
    usuarios_elegiveis_entre,
)
from .services import (
    ErroDeDemanda,
    agrupar_pedido,
    alterar_status,
    alterar_status_alvo,
    atualizar_acompanhamento,
    contexto_de_governanca,
    criar_demanda,
    definir_fora_de_uso as definir_fora_de_uso_servico,
    demandas_parecidas,
    editar_demanda,
    registrar_avaliacao_do_morador,
    registrar_comunicado,
    registrar_evidencia_anexada,
    registrar_observacao,
    registrar_protocolo,
    sugerir_para_plano as sugerir_para_plano_servico,
    voltar_do_plano,
)

# Tom de cada situação e prioridade no badge. Discreto: nada de cor agressiva,
# porque a lista inteira não pode gritar.
TOM_POR_STATUS = {
    StatusDemanda.ABERTA: "secondary",
    StatusDemanda.EM_ANDAMENTO: "info",
    StatusDemanda.AGUARDANDO: "warning",
    StatusDemanda.CONCLUIDA: "success",
    StatusDemanda.CANCELADA: "secondary",
}
# A cor do chip da situação no topo do detalhe: aqui, sim, a situação se destaca.
CHIP_POR_STATUS = {
    StatusDemanda.ABERTA: "alerta",
    StatusDemanda.EM_ANDAMENTO: "teal",
    StatusDemanda.AGUARDANDO: "alerta",
    StatusDemanda.CONCLUIDA: "sucesso",
    StatusDemanda.CANCELADA: "neutro",
}
TOM_POR_PRIORIDADE = {
    PrioridadeDemanda.BAIXA: "secondary",
    PrioridadeDemanda.NORMAL: "secondary",
    PrioridadeDemanda.ALTA: "warning",
    PrioridadeDemanda.URGENTE: "danger",
}
ABAS_DA_DEMANDA = (
    ("visao_geral", "Visão geral", False),
    ("historico", "Histórico", False),
    ("anexos", "Anexos", True),
    ("relacionadas", "Relacionadas", False),
)
ETAPAS_DO_REGISTRO = (
    ("descricao", "Descrição", False),
    ("informacoes", "Informações", False),
    ("revisao", "Revisão", False),
)
ETAPAS_DA_ATUALIZACAO = (
    ("informacoes", "Informações", False),
    ("conclusao", "Conclusão", False),
)

# As situações que o relato oferece como botões, acima do texto: o que a pessoa
# está fazendo com a demanda agora. "Andando" a põe em movimento; as três esperas
# usam o único status de espera que existe e dizem por quem se espera no motivo —
# o mesmo vocabulário do acompanhamento, sem inventar estado novo. A chave é o
# par (situação, motivo): o motivo é vazio em "Andando".
SITUACOES_DO_RELATO = (
    (StatusDemanda.EM_ANDAMENTO, "", "Andando"),
    (StatusDemanda.AGUARDANDO, AguardandoTipo.FORNECEDOR, "Esperando fornecedor"),
    (StatusDemanda.AGUARDANDO, AguardandoTipo.MORADOR, "Esperando morador"),
    (StatusDemanda.AGUARDANDO, AguardandoTipo.OUTRO, "Esperando outro"),
)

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


def _frase_do_passo_vencido(demanda) -> str:
    """A frase que abre o "Contar novidade" quando a data do passo já passou."""
    ate = demanda.proximo_passo_ate
    if not ate or ate >= timezone.localdate():
        return ""
    data = ate.strftime("%d/%m")
    passo = (demanda.proximo_passo or "").strip()
    if passo:
        return f"{passo} estava previsto para {data}. Qual o próximo passo e até quando?"
    return f"A data prevista era {data}. Até quando agora?"


def _situacoes_do_relato(demanda, permitidos, escolhida="") -> list[dict]:
    """Os botões de situação da janela do relato.

    Pré-seleciona o que a pessoa já escolheu ao corrigir o relato; sem escolha,
    pré-seleciona a situação em que a demanda está — em movimento, ou a espera
    pelo motivo que o acompanhamento registra. Uma demanda que ainda não começou
    a andar não pré-seleciona nada: registrar a novidade é o que a põe em
    andamento. Só aparece o botão que a pessoa alcança.
    """
    atual = getattr(demanda, "status", None)
    motivo_atual = getattr(demanda, "aguardando_tipo", "") or ""
    botoes = []
    for situacao, motivo, rotulo in SITUACOES_DO_RELATO:
        if situacao not in permitidos:
            continue
        valor = f"{situacao}:{motivo}" if motivo else situacao
        if escolhida:
            selecionada = escolhida == valor
        elif situacao == StatusDemanda.EM_ANDAMENTO:
            selecionada = atual == StatusDemanda.EM_ANDAMENTO
        else:
            # Sem motivo registrado, a espera se lê como "por outro": é a leitura
            # que não inventa destinatário.
            selecionada = atual == StatusDemanda.AGUARDANDO and (
                motivo_atual or AguardandoTipo.OUTRO
            ) == (motivo or AguardandoTipo.OUTRO)
        botoes.append(
            {
                "valor": valor,
                "rotulo": rotulo,
                "selecionada": selecionada,
            }
        )
    return botoes


def _situacao_do_relato(valor) -> tuple[str, str]:
    """Lê o botão escolhido: a situação que ele pede e, na espera, por quem."""
    if not valor:
        return "", ""
    situacao, _, motivo = valor.partition(":")
    return situacao, motivo


# As abas da listagem. A operação corrente, o que a gestão entregou ao plano e o
# histórico encerrado não se misturam: cada aba é um recorte, e o padrão é o que
# está pedindo ação agora. "No plano" é o que saiu da operação por virar assunto
# do condomínio — vive entre as ativas e as concluídas.
ABAS_DA_LISTAGEM = ("ativas", "no_plano", "concluidas")
ABA_PADRAO = "ativas"

# As colunas da grade que aceitam ordenação. A chave viaja no endereço, no
# parâmetro `ordenar`; fora desta lista não há ordenação manual.
COLUNAS_ORDENAVEIS = (
    ("titulo", "Título"),
    ("local", "Local"),
    ("prioridade", "Prioridade"),
    ("criado_em", "Registrada em"),
    ("prazo", "Prazo"),
    ("status", "Situação"),
)

# Cada chave ordenável e a expressão ORM que ela vale. Nada além do que está
# aqui chega ao `order_by`: o endereço carrega uma chave desta lista, nunca a
# expressão em si — é a whitelist que impede qualquer valor de virar consulta.
EXPRESSAO_DA_ORDEM = {
    "titulo": "titulo",
    "local": "local__nome",
    "prioridade": "_peso_da_prioridade",
    "criado_em": "criado_em",
    "prazo": "prazo",
    "status": "_ordem_da_situacao",
}

# Colunas que podem vir sem valor. O vazio vai ao fim nas duas direções: uma
# lista que abre por "sem data" ou "sem local" não ajuda a decidir nada.
COLUNAS_QUE_ADMITEM_VAZIO = frozenset({"local__nome", "prazo"})

# A direção do primeiro clique de cada coluna. A data de registro lê melhor do
# mais recente para o mais antigo; o resto, do começo para o fim.
PRIMEIRA_DIRECAO_DESCE = {"criado_em": True}

# Os filtros rápidos da listagem. Cada um é um recorte do domínio dito em uma
# palavra, e "reaproveite as regras que já existem" vale aqui: o chip não cria
# uma leitura nova, só escolhe entre as que a lista já faz. O contador de cada
# um é o número exato de linhas que ele mostra — a mesma base e o mesmo recorte
# que a lista aplica quando ele está ativo.
CHIPS_DA_LISTAGEM = ("atrasadas", "esperando", "paradas", "concluidas", "para_comprar")

# Quantos dias sem atualização fazem uma demanda ser lida como parada.
DIAS_PARA_ESTAR_PARADA = 7

# A aba que cada chip abre. Só "Concluídas no mês" troca de lado; os demais
# vivem na operação corrente.
ABA_DO_CHIP = {"concluidas": "concluidas"}

# Os grupos da lista: o que a obra acompanha e o que o escritório resolve fora
# dela. Sem grupo escolhido, a lista mostra a demanda do dia a dia — os dois
# lados têm porta própria, e é por ela que eles aparecem.
GRUPOS_DA_LISTAGEM = ("obras", "gestao")

# O que cada chip diz na tela: o rótulo, o ícone e o tom. O tom pinta o chip sem
# gritar — o atraso usa o vermelho claro, a espera o laranja, a parada o cinza e
# o que fechou o verde.
CHIP_NA_TELA = {
    "atrasadas": {"titulo": "Atrasadas", "icone": "bx-error-circle", "tom": "danger"},
    "esperando": {"titulo": "Esperando alguém", "icone": "bx-time-five", "tom": "warning"},
    "paradas": {"titulo": "Paradas há +7 dias", "icone": "bx-pause-circle", "tom": "muted"},
    "concluidas": {"titulo": "Concluídas no mês", "icone": "bx-check-circle", "tom": "success"},
    "para_comprar": {"titulo": "Para comprar", "icone": "bx-cart", "tom": "primary"},
}

# O ícone de cada ação de situação, para o menu da linha e o do detalhe usarem o
# mesmo desenho. A chave é a situação que a ação produz, não o verbo.
ICONE_DA_SITUACAO = {
    StatusDemanda.ABERTA: "bx-folder-open",
    StatusDemanda.EM_ANDAMENTO: "bx-play-circle",
    StatusDemanda.AGUARDANDO: "bx-pause-circle",
    StatusDemanda.CONCLUIDA: "bx-check-circle",
    StatusDemanda.CANCELADA: "bx-x-circle",
}

# Onde a sessão guarda as confirmações que já produziram movimentação. Existe
# para uma coisa só: o mesmo formulário não escrever duas vezes no histórico.
CHAVE_DAS_CONFIRMACOES = "demandas_confirmacoes"
LIMITE_DAS_CONFIRMACOES = 20


@login_required
def listagem(request):
    """As demandas dos condomínios que esta pessoa pode acompanhar."""
    condominios = _condominios_para_ver(request)
    # O atalho do painel chega com "abrir=criar" e encontra a janela de registro
    # já aberta, com o microfone à mão. Sem isso, a lista abre como sempre.
    return _render_listagem(request, condominios, modal=request.GET.get("abrir"))


def _fora_de_uso_do_registro(request):
    """A marca "fora de uso" como a tela a confirmou, e não como ela nasceu.

    A leitura do relato propõe a marca, e a tela a confirma ou desfaz: o que
    chega aqui é a decisão de quem registrou. Sem a marca no envio — o caso das
    integrações, que não passam pelo wizard —, devolve ``None`` para a leitura
    do domínio responder sozinha.
    """
    marca = request.POST.get("fora_de_uso")
    if marca is None:
        return None
    return marca == "1"


@login_required
def criar(request):
    """Registra uma demanda nova a partir do que aconteceu.

    O primeiro envio traz só o relato. O que a leitura dele sustentar volta
    pronto para conferência — e só o segundo envio registra. Quem manda o
    formulário inteiro de uma vez, como fazem as integrações, continua sendo
    atendido no mesmo passo de sempre.
    """
    if request.method != "POST":
        return redirect("demandas:listagem")

    condominios = condominios_para_criar(request.user)
    if not condominios.exists():
        raise Http404("Nenhum condomínio disponível para registrar demanda.")

    formulario = DemandaForm(request.POST, condominios=condominios)
    etapa = request.POST.get("wizard", "")
    if not formulario.is_valid():
        return _render_listagem(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            modal="criar",
            registro_etapa=_etapa_do_registro_invalida(etapa),
            status=400,
        )

    if etapa == "descricao":
        return _render_listagem(
            request,
            _condominios_para_ver(request),
            formulario=_formulario_da_informacao(formulario, condominios, request.user),
            modal="criar",
            registro_etapa="informacoes",
            sugestoes=_sugestoes_para_tela(formulario, request.user),
        )

    if etapa == "informacoes":
        return _render_listagem(
            request,
            _condominios_para_ver(request),
            formulario=_formulario_da_revisao(formulario, condominios, request.user),
            modal="criar",
            registro_etapa="revisao",
            revisao=_resumo_do_registro(formulario, request.user),
            # A marca "fora de uso" confirmada — ou desligada — na etapa anterior
            # atravessa oculta para o registro: o que se confirmou é o que grava.
            fora_de_uso=request.POST.get("fora_de_uso") == "1",
            # Antes de registrar, a revisão mostra se este problema já está em
            # acompanhamento. Juntar os dois é uma decisão de quem registra —
            # nada é agrupado sozinho.
            parecidas=_parecidas_para_tela(formulario),
        )

    dados = formulario.cleaned_data
    # O anexo do registro viaja junto do envio que cria a demanda — a mesma
    # tela, o mesmo clique. Se o arquivo for recusado, nada fica: nem a demanda
    # sem a prova, nem o objeto sem dono no bucket.
    arquivos = request.FILES.getlist("evidencias")
    # "É a mesma" chega no envio da revisão apontando a demanda já aberta: o
    # relato vira um pedido dela, e nenhuma demanda nova nasce.
    agrupar_em = (request.POST.get("agrupar") or "").strip()
    try:
        with transaction.atomic():
            if agrupar_em:
                demanda = _juntar_pedido_a_demanda(request, formulario, agrupar_em)
            else:
                demanda = criar_demanda(
                    condominio=dados["condominio"],
                    criado_por=request.user,
                    titulo=dados["titulo"],
                    descricao=dados["descricao"],
                    prioridade=dados["prioridade"],
                    responsavel=dados["responsavel"],
                    prazo=dados["prazo"],
                    local=dados["local"],
                    local_contexto=dados.get("local_contexto") or "",
                    equipamento=dados.get("equipamento"),
                    tipo_problema=dados.get("tipo_problema"),
                    impacto=dados.get("impacto"),
                    risco=dados.get("risco"),
                    area=dados.get("area"),
                    tipo_administrativo=dados.get("tipo_administrativo"),
                    solicitante=dados.get("solicitante"),
                    classificacao_sugerida=dados.get("classificacao_sugerida"),
                    alvos=dados.get("alvos"),
                    # No registro, o chip marcado força "É compra"; em branco, a
                    # leitura do título e da natureza responde sozinha.
                    e_compra=True if dados.get("e_compra") else None,
                    o_que_comprar=dados.get("o_que_comprar") or "",
                    quantidade=dados.get("quantidade") or "",
                    valor_estimado=dados.get("valor_estimado"),
                    # O chip "Fora de uso" da leitura já chega ligado quando o
                    # relato sustenta; aqui a tela confirma — ou desliga — o que
                    # ela propôs. Sem o campo (integrações), a leitura responde
                    # sozinha.
                    fora_de_uso=_fora_de_uso_do_registro(request),
                )
            if arquivos:
                evento = registrar_evidencia_anexada(
                    demanda=demanda, usuario=request.user
                )
                anexar_evidencias(
                    demanda=demanda,
                    arquivos=arquivos,
                    usuario=request.user,
                    evento=evento,
                )
    except (ErroDeDemanda, ErroDeEvidencia, ErroDeStorage) as erro:
        formulario.add_error(None, str(erro))
        return _render_listagem(
            request,
            _condominios_para_ver(request),
            formulario=formulario,
            modal="criar",
            registro_etapa="revisao",
            revisao=_resumo_do_registro(formulario, request.user),
            status=400,
        )

    if agrupar_em:
        messages.success(request, "Pedido juntado à demanda já aberta.")
        # Quem juntou precisa ver a demanda que passou a reunir as queixas —
        # inclusive quem mais pediu, que é o que a tela do detalhe mostra.
        return redirect("demandas:detalhe", pk=demanda.pk)
    messages.success(request, "Demanda registrada.")
    # A demanda recém-criada é uma demanda ativa: quem acabou de registrá-la
    # volta para o recorte operacional, onde ela aparece — sem filtros herdados
    # de um endereço antigo que poderiam escondê-la logo depois de criada.
    return redirect("demandas:listagem")


@login_required
@require_POST
def transcrever_audio(request):
    """Transforma a fala em texto do relato — e para aí.

    Esta é a única porta de áudio das Demandas, e ela termina no texto. Recebe
    o recado falado, devolve a transcrição fiel e descarta o arquivo: não
    interpreta, não sugere local nem prioridade, não cria nada. O texto cai no
    mesmo campo que a pessoa digitaria, e daí em diante o caminho é
    exatamente o do relato escrito — as etapas de informação, revisão e a
    criação pelo mesmo serviço de sempre.

    Falar é uma forma de escrever, não um caminho paralelo: é por isso que não
    existe aqui nenhuma regra de demanda. O arquivo não é gravado em lugar
    nenhum — vive na memória deste pedido e morre com ele. Nem o áudio nem a
    transcrição entram em log.

    O mesmo endereço serve às duas situações, porque as duas são a mesma coisa:
    escrever um relato. No registro de uma demanda nova o texto vai para o campo
    do relato; na atualização de uma demanda existente ele é a atualização dela,
    e a demanda vem indicada no próprio pedido.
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
            contexto="demandas",
        )
    )
    # Um recado que não pôde ser transcrito não é falha do sistema: é uma
    # situação comum, com frase pronta para a tela. A resposta é sempre a
    # mesma forma — ou vem o texto, ou vem o que dizer sobre ele.
    if resultado.obtida:
        return JsonResponse(
            {
                "texto": resultado.texto,
                # A fala bastou para registrar? Quem responde é o domínio, não o
                # navegador: é isso que deixa a tela seguir para as informações
                # sem exigir mais um clique. Fala vazia ou sem fato operacional
                # devolve ``False``, e a etapa da descrição continua aberta para
                # ser completada.
                "avancar": sustenta_registro(resultado.texto),
            }
        )
    return JsonResponse({"mensagem": resultado.erro})


def _condominio_para_ditar(request):
    """O condomínio em que esta pessoa pode escrever agora.

    Ditar é escrever o relato, então quem dita é quem registra: a permissão é a
    mesma de ``criar``, sem papel novo e sem regra nova. Condomínio fora da
    lista autorizada não existe para esta pessoa, e a resposta é 404 — esconder
    o botão na tela nunca substituiu esta checagem.

    Quando o pedido aponta uma demanda, o relato ditado é a atualização dela, e
    a permissão é a de quem acompanha aquela demanda. Aí o condomínio não é
    escolhido pelo navegador: ele sai da demanda autorizada.
    """
    identificador_da_demanda = (
        request.POST.get("demanda") or request.GET.get("demanda") or ""
    ).strip()
    if identificador_da_demanda:
        return _demanda_para_observar(request, identificador_da_demanda).condominio

    autorizados = condominios_para_criar(request.user)
    if not autorizados.exists():
        raise Http404("Nenhum condomínio disponível para registrar demanda.")

    identificador = (request.POST.get("condominio") or "").strip()
    if not identificador:
        return autorizados.first()

    try:
        condominio = autorizados.filter(pk=identificador).first()
    except (ValidationError, ValueError, TypeError):
        condominio = None
    if condominio is None:
        raise Http404("Condomínio não autorizado.")
    return condominio


@login_required
def detalhe(request, pk):
    """A demanda, o que ela é hoje e o que já aconteceu com ela."""
    demanda = _demanda_autorizada(request, pk)
    modal = request.GET.get("abrir")
    if modal == "atualizar":
        # Chamada oportunista: ao abrir a atualização, o que ficou pela metade
        # há mais de um dia é apagado — arquivo e registro. A tela não mostra
        # rascunho velho, e o bucket não guarda arquivo sem dono esperando o
        # próximo comando de limpeza.
        rascunhos.limpar_rascunhos_vencidos(demanda=demanda, usuario=request.user)
    return _render_detalhe(
        request,
        demanda,
        modal=modal,
        aba=request.GET.get("aba"),
        # Sem "etapa" na URL, o Atualizar abre no começo do fluxo. Sem o
        # "or", o None que vem do GET anularia o padrão de _render_detalhe e a
        # revisão apareceria como primeira tela.
        etapa_atualizacao=request.GET.get("etapa") or "informacoes",
    )


@login_required
@require_POST
def editar(request, pk):
    """Atualiza o conteúdo da demanda. Só quem responde pelo condomínio edita."""
    demanda = _demanda_para_editar(request, pk)
    formulario = DemandaForm(
        request.POST, condominio=demanda.condominio, instancia=demanda
    )
    if not formulario.is_valid():
        return _render_detalhe(
            request, demanda, formulario=formulario, modal="editar", status=400
        )

    dados = formulario.cleaned_data
    # Só o que a tela perguntou pode mudar. Quando o envio não fala de um campo —
    # o caso das integrações e das telas antigas —, ele fica como está: quem não
    # falou do equipamento não o apagou, e o histórico não registra mudança que
    # ninguém pediu.
    classificacao = {
        campo: dados.get(campo)
        for campo in (
            "equipamento",
            "tipo_problema",
            "impacto",
            "risco",
            "solicitante",
            "area",
            "tipo_administrativo",
            "alvos",
            "o_que_comprar",
            "quantidade",
            "valor_estimado",
        )
        if campo in request.POST
    }
    # O chip "É compra" é um checkbox: desmarcado, o navegador não o envia. Aqui
    # ele é lido sempre, para que desmarcar a compra de fato a tire da lista.
    classificacao["e_compra"] = bool(dados.get("e_compra"))
    editar_demanda(
        demanda=demanda,
        usuario=request.user,
        titulo=dados["titulo"],
        descricao=dados["descricao"],
        prioridade=dados["prioridade"],
        responsavel=dados["responsavel"],
        prazo=dados["prazo"],
        proximo_passo=dados.get("proximo_passo") or "",
        local=dados["local"],
        local_contexto=dados.get("local_contexto"),
        **classificacao,
    )
    messages.success(request, "Demanda atualizada.")
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def sugerir_para_plano(request, pk):
    """Marca a demanda como sugestão para o plano do condomínio.

    A assembleia não mostra o texto da demanda: o que passa a valer é o assunto
    curto que quem opera escreve — ou o nome da categoria, quando fica vazio. A
    marca tira a demanda da lista ativa e a leva à aba "No plano", sem criar
    projeto: quem a leva ao plano é a assembleia, quando for a hora.
    """
    demanda = _demanda_para_editar(request, pk)
    assunto = (request.POST.get("assunto") or "").strip()
    try:
        sugerir_para_plano_servico(demanda, usuario=request.user, assunto=assunto)
    except ErroDeDemanda:
        messages.error(
            request,
            "Escreva o assunto curto que vai ao plano — sem dado de quem pediu.",
        )
        return redirect(f"{reverse('demandas:detalhe', args=[demanda.pk])}?abrir=sugerir")
    messages.success(request, "Assunto sugerido para o plano do condomínio.")
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def voltar_para_ativas(request, pk):
    """Devolve a demanda do plano à lista ativa, desfazendo a sugestão.

    Nada é apagado: o histórico registra que ela voltou. É o caminho do menu
    "Voltar para ativas" da demanda que está no plano.
    """
    demanda = _demanda_para_editar(request, pk)
    voltar_do_plano(demanda, usuario=request.user)
    messages.success(request, "Demanda de volta à lista ativa.")
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def definir_fora_de_uso(request, pk):
    """Liga ou desliga a marca "fora de uso" da demanda, com registro.

    Fora de uso é explícito: só quem responde pela demanda diz que o equipamento
    ou o lugar não pode ser usado. O serviço grava a marca e o evento no
    histórico na mesma transação, sem mexer na situação da demanda.
    """
    demanda = _demanda_para_editar(request, pk)
    fora = not demanda.fora_de_uso
    definir_fora_de_uso_servico(
        demanda=demanda, usuario=request.user, fora=fora
    )
    if fora:
        messages.success(request, "Demanda marcada como fora de uso.")
    else:
        messages.success(request, "Demanda voltou a funcionar.")
    return redirect("demandas:detalhe", pk=demanda.pk)



# O que a janela diz quando alguém tenta registrar uma atualização sem nada:
# nem relato, nem prova, nem mudança de situação ou de acompanhamento. O aviso
# aparece dentro do modal, e a primeira etapa não avança.
AVISO_DE_ATUALIZACAO_VAZIA = (
    "Conte o que aconteceu, anexe uma prova ou mude a situação."
)


@login_required
@require_POST
def atualizar(request, pk):
    """Registra o que aconteceu com a demanda — por texto ou por fala.

    O relato é a entrada; a movimentação é a saída. Quem registra conta o que
    aconteceu, a leitura do próprio relato propõe a consequência que ele
    sustenta, e a etapa de conclusão mostra isso antes de tocar em coisa
    alguma. Nenhuma situação muda sem a confirmação de quem registrou: o
    movimento passa pelo serviço oficial do domínio, que grava situação e
    histórico na mesma transação.

    O caminho é o mesmo para o relato digitado e para o relato ditado — a fala
    vira texto antes de chegar aqui, e daí em diante não há duas rotas.
    """
    demanda = _demanda_autorizada(request, pk)
    permitidos = status_permitidos_para(request.user, demanda)
    pode_observar = pode_adicionar_observacao(request.user, demanda)
    if not permitidos and not pode_observar:
        raise PermissionDenied("Esta pessoa não pode atualizar esta demanda.")

    etapa = request.POST.get("etapa_atualizacao") or "informacoes"
    confirmacao = (request.POST.get("confirmacao") or "").strip()
    formulario_status = AcaoDeStatusForm(
        request.POST, permitidos=permitidos, demanda=demanda
    )
    campos_acompanhamento = AcompanhamentoDaDemandaForm.base_fields
    acompanhamento_enviado = any(
        campo in request.POST for campo in campos_acompanhamento
    )
    if acompanhamento_enviado and not pode_observar:
        raise PermissionDenied("Esta pessoa não pode atualizar o acompanhamento.")
    formulario_acompanhamento = AcompanhamentoDaDemandaForm(
        request.POST if acompanhamento_enviado else None,
        demanda=demanda,
    )
    texto = " ".join((request.POST.get("texto") or "").split())
    # O protocolo do fornecedor é um dado da demanda, não do relato: quando vem
    # preenchido, grava no campo e entra no histórico junto com a novidade.
    protocolo = " ".join((request.POST.get("protocolo_fornecedor") or "").split())
    # O texto que o morador vai ler é do aviso, e não do relato: são campos
    # separados, e o relato interno nunca é reaproveitado como aviso ao morador.
    texto_para_morador = " ".join(
        (request.POST.get("texto_para_morador") or "").split()
    )
    # A foto e o vídeo acompanham o relato: são a prova do que ele diz. Vêm
    # como arquivos, e não como campo do formulário, porque um envio pode
    # trazer vários sob a mesma chave.
    arquivos = [arquivo for arquivo in request.FILES.getlist("evidencias") if arquivo]
    tem_arquivos = bool(arquivos)
    # Tirar uma prova já escolhida, na revisão, é um envio curto: o próprio
    # formulário da revisão, com o identificador do rascunho. Ele não confirma
    # nada — só some com aquele arquivo —, e por isso a tela volta para a
    # revisão, com o resto do relato intacto.
    prova_a_remover = (request.POST.get("remover_rascunho") or "").strip()
    if prova_a_remover:
        if not pode_observar:
            raise PermissionDenied("Esta pessoa não pode atualizar esta demanda.")
        rascunhos.remover_rascunho(
            demanda=demanda, usuario=request.user, identificador=prova_a_remover
        )
        etapa = "informacoes"
    tem_rascunhos = rascunhos.rascunhos_de(demanda=demanda, usuario=request.user).exists()
    precisa_validar_observacao = bool(texto) or tem_arquivos
    if precisa_validar_observacao and not pode_observar:
        raise PermissionDenied("Esta pessoa não pode registrar observação nesta demanda.")

    formulario_observacao = (
        ObservacaoDaDemandaForm(request.POST)
        if bool(texto)
        else ObservacaoDaDemandaForm(initial={"texto": texto})
    )

    invalido = bool(permitidos) and not formulario_status.is_valid()
    invalido = invalido or (bool(texto) and not formulario_observacao.is_valid())
    invalido = invalido or (
        acompanhamento_enviado and not formulario_acompanhamento.is_valid()
    )
    if invalido:
        return _render_detalhe(
            request,
            demanda,
            formulario_status=formulario_status,
            formulario_observacao=formulario_observacao,
            formulario_acompanhamento=formulario_acompanhamento,
            modal="atualizar",
            aba=request.GET.get("aba") or "visao_geral",
            etapa_atualizacao="informacoes",
            status=400,
        )

    # O que o próprio relato sustenta. É leitura, não decisão: nada daqui toca
    # na demanda antes da confirmação.
    leitura = movimentacao.ler(texto, demanda=demanda)

    # A tela diz o que aconteceu; a situação é consequência. O botão de situação
    # manda quando houve um; depois, a ação do seletor; quando ninguém escolheu
    # nada, quem ainda pode mover a demanda é o próprio relato — e só até onde
    # esta pessoa alcança.
    situacao_pedida, motivo_da_espera = _situacao_do_relato(
        (request.POST.get("situacao") or "").strip()
    )
    if situacao_pedida and situacao_pedida not in permitidos:
        situacao_pedida, motivo_da_espera = "", ""
    proximo_status = demanda.status
    if situacao_pedida:
        proximo_status = situacao_pedida
    elif permitidos and formulario_status.is_valid():
        proximo_status = formulario_status.cleaned_data.get("acao") or demanda.status
    if (
        proximo_status == demanda.status
        and leitura.conclusao
        and StatusDemanda.CONCLUIDA in permitidos
    ):
        proximo_status = StatusDemanda.CONCLUIDA
    # A manutenção que a demanda gerou já terminou e não há outra em andamento:
    # é o que sustenta sugerir a conclusão. A sugestão é só isso — propõe a ação
    # na leitura, e nada é aplicado antes da confirmação de quem registrou.
    sugestao_por_manutencao = (
        proximo_status == demanda.status
        and not demanda.esta_encerrada
        and StatusDemanda.CONCLUIDA in permitidos
        and _conclusao_sugerida_pela_manutencao(demanda)
    )
    if sugestao_por_manutencao:
        proximo_status = StatusDemanda.CONCLUIDA
    # Registrar uma novidade numa demanda que ainda não começou a andar a põe em
    # andamento: contar o que aconteceu é operar a demanda. Vale só quando nada
    # mais já a moveu, e passa pelo mesmo serviço de sempre.
    if (
        proximo_status == demanda.status
        and demanda.status == StatusDemanda.ABERTA
        and texto
        and StatusDemanda.EM_ANDAMENTO in permitidos
    ):
        proximo_status = StatusDemanda.EM_ANDAMENTO
    proposta_acompanhamento = {}
    if pode_observar:
        proposta_acompanhamento = _proposta_de_acompanhamento(
            demanda,
            leitura,
            formulario_acompanhamento,
            enviado=acompanhamento_enviado,
        )
        # O botão de espera diz por quem a demanda espera, e isso é o mesmo
        # vocabulário do acompanhamento: o motivo escolhido viaja junto com a
        # situação, no campo que já existe.
        if situacao_pedida == StatusDemanda.AGUARDANDO and motivo_da_espera:
            proposta_acompanhamento["aguardando_tipo"] = motivo_da_espera
    resumo = _resumo_da_atualizacao(
        demanda,
        proximo_status,
        texto,
        leitura=leitura,
        sugestao_por_manutencao=sugestao_por_manutencao,
    )
    resumo["acompanhamento"] = _resumo_acompanhamento_para_tela(
        demanda, proposta_acompanhamento
    )
    # O que o campo mostra na revisão: o que a gestão escreveu, ou a sugestão da
    # regra. Só aparece quando a situação muda — nas outras, resta o "Avisar
    # agora" na tela da demanda.
    resumo["texto_morador"] = texto_para_morador or resumo["sugestao_morador"]

    # O que conta como atualização: relato, prova, mudança de situação ou de
    # acompanhamento. Sem nada disso não há o que registrar, e a primeira etapa
    # não pode avançar — a pessoa continua na janela, com o aviso à vista.
    mudou_status = proximo_status != demanda.status
    atualizacao_vazia = not (
        texto
        or tem_arquivos
        or tem_rascunhos
        or mudou_status
        or resumo["acompanhamento"]
    )

    if etapa == "informacoes":
        # O aviso vale para o Continuar de verdade — o envio da primeira etapa.
        # Tirar uma prova já escolhida também cai aqui, mas não é um passo: não
        # se cobra conteúdo de quem só está removendo um rascunho.
        if request.POST.get("etapa_atualizacao") == "informacoes" and atualizacao_vazia:
            return _render_detalhe(
                request,
                demanda,
                formulario_status=formulario_status,
                formulario_observacao=formulario_observacao,
                formulario_acompanhamento=formulario_acompanhamento,
                modal="atualizar",
                aba=request.GET.get("aba") or "visao_geral",
                etapa_atualizacao="informacoes",
                situacao_escolhida=(request.POST.get("situacao") or "").strip(),
                erro_atualizacao=AVISO_DE_ATUALIZACAO_VAZIA,
                status=400,
            )
        # O arquivo escolhido no relato sobe agora, junto com o Continuar, e
        # fica guardado como rascunho até a confirmação. É o que impede que ele
        # se perca ao atravessar as etapas — a etapa de revisão é outra página,
        # e sem esta passagem o arquivo escolhido no começo sumiria.
        try:
            if tem_arquivos:
                rascunhos.guardar_rascunhos(
                    demanda=demanda, arquivos=arquivos, usuario=request.user
                )
        except (ErroDeEvidencia, ErroDeStorage) as erro:
            # O arquivo recusado volta para o lugar onde foi escolhido — a
            # própria etapa do relato —, e nada ficou salvo: nem o rascunho,
            # nem a movimentação, que só nasce no Confirmar.
            formulario_evidencia = EvidenciaDaDemandaForm(request.POST, request.FILES)
            formulario_evidencia.is_valid()
            formulario_evidencia.add_error("evidencias", str(erro))
            return _render_detalhe(
                request,
                demanda,
                formulario_status=formulario_status,
                formulario_observacao=formulario_observacao,
                formulario_evidencia=formulario_evidencia,
                formulario_acompanhamento=formulario_acompanhamento,
                modal="atualizar",
                aba=request.GET.get("aba") or "visao_geral",
                etapa_atualizacao="informacoes",
                status=400,
            )
        return _render_detalhe(
            request,
            demanda,
            formulario_status=formulario_status,
            formulario_observacao=formulario_observacao,
            formulario_acompanhamento=formulario_acompanhamento,
            modal="atualizar",
            aba=request.GET.get("aba") or "visao_geral",
            etapa_atualizacao="conclusao",
            resumo_atualizacao=resumo,
            confirmacao=confirmacao or uuid.uuid4().hex,
            situacao_escolhida=(request.POST.get("situacao") or "").strip(),
        )

    if etapa == "corrigir":
        # Voltar ao relato não perde nada: o que já foi escolhido continua no
        # rascunho, esperando a próxima passagem pela revisão.
        rascunhos.rascunhos_de(demanda=demanda, usuario=request.user).update(
            etapa=EtapaDoRascunho.INFORMACOES
        )
        return _render_detalhe(
            request,
            demanda,
            formulario_status=formulario_status,
            formulario_observacao=formulario_observacao,
            formulario_acompanhamento=formulario_acompanhamento,
            modal="atualizar",
            aba=request.GET.get("aba") or "visao_geral",
            etapa_atualizacao="informacoes",
            confirmacao=confirmacao or uuid.uuid4().hex,
            situacao_escolhida=(request.POST.get("situacao") or "").strip(),
        )

    # O rascunho conta como conteúdo: escolher a prova na primeira etapa e
    # confirmar sem escrever nada é uma atualização legítima — o arquivo sozinho
    # já é a novidade. Vazio de tudo, o Confirmar recusa e devolve a pessoa à
    # primeira etapa, com o aviso dentro da própria janela.
    if atualizacao_vazia:
        return _render_detalhe(
            request,
            demanda,
            formulario_status=formulario_status,
            formulario_observacao=formulario_observacao,
            formulario_acompanhamento=formulario_acompanhamento,
            modal="atualizar",
            aba=request.GET.get("aba") or "visao_geral",
            etapa_atualizacao="informacoes",
            erro_atualizacao=AVISO_DE_ATUALIZACAO_VAZIA,
            status=400,
        )

    # O aviso ao morador passa pela recusa que protege os dados dele: CPF e
    # valor em reais bloqueiam, e a revisão reabre com o motivo à vista. Só faz
    # sentido quando a situação muda — é quando o campo é oferecido.
    if texto_para_morador and mudou_status:
        motivo_recusa = _texto_ao_morador_recusado(texto_para_morador)
        if motivo_recusa:
            return _render_detalhe(
                request,
                demanda,
                formulario_status=formulario_status,
                formulario_observacao=formulario_observacao,
                formulario_acompanhamento=formulario_acompanhamento,
                modal="atualizar",
                aba=request.GET.get("aba") or "visao_geral",
                etapa_atualizacao="conclusao",
                resumo_atualizacao=resumo,
                confirmacao=confirmacao or uuid.uuid4().hex,
                situacao_escolhida=(request.POST.get("situacao") or "").strip(),
                erro_atualizacao=motivo_recusa,
                status=400,
            )

    # Uma confirmação vale uma movimentação: o toque repetido no botão, ou a
    # página recarregada, reenviam o mesmo formulário. O histórico é a memória
    # da demanda — ele não ganha a mesma atualização duas vezes por acidente.
    if confirmacao and _confirmacao_ja_usada(request, confirmacao):
        messages.info(request, "Esta atualização já tinha sido registrada.")
        return redirect(f"{reverse('demandas:detalhe', args=[demanda.pk])}?aba=historico")

    # Relato, situação, acompanhamento e arquivos são uma coisa só: ou tudo
    # entra, ou nada entra. Sem a transação, um arquivo recusado deixaria a
    # situação já mudada e o relato já escrito — uma movimentação pela metade.
    try:
        with transaction.atomic():
            evento = None
            if mudou_status:
                evento = alterar_status(
                    demanda=demanda,
                    usuario=request.user,
                    novo_status=proximo_status,
                    texto_para_morador=texto_para_morador,
                )
            if texto:
                evento = registrar_observacao(
                    demanda=demanda,
                    usuario=request.user,
                    texto=texto,
                    # O relato lido como "feito" fica marcado no evento. Quem
                    # ainda não pode concluir (a operação) registra a novidade
                    # sem encerrar: a marca é o que a supervisão lê depois como
                    # "pronta para concluir".
                    conclusao=leitura.conclusao,
                )
            if protocolo:
                # O número do chamado no fornecedor, quando a gestão o recebeu.
                # Grava o campo e conta no histórico na mesma transação.
                registrar_protocolo(
                    demanda=demanda,
                    usuario=request.user,
                    protocolo=protocolo,
                )
            # O relato também pode dizer por quem a demanda passa a esperar, o
            # que vem depois e o que deixou de travar. Só o que ele sustenta é
            # proposto — e só agora, depois da confirmação, isso é aplicado ao
            # acompanhamento. Nada aqui move a situação da demanda.
            if proposta_acompanhamento:
                atualizar_acompanhamento(
                    demanda=demanda,
                    usuario=request.user,
                    **proposta_acompanhamento,
                )
            if tem_rascunhos:
                # A prova escolhida na primeira etapa vira evidência agora, no
                # mesmo envio que confirma: era rascunho só para não se perder
                # entre as duas telas. Sem relato, ela precisa do mesmo evento
                # próprio que os arquivos escolhidos na revisão.
                evento = evento or registrar_evidencia_anexada(
                    demanda=demanda, usuario=request.user
                )
                rascunhos.converter_em_evidencias(
                    demanda=demanda, usuario=request.user, evento=evento
                )
            if tem_arquivos:
                # Sem relato, a evidência precisa de um lugar próprio na linha
                # do tempo: o evento que diz que ela passou a existir.
                evento = evento or registrar_evidencia_anexada(
                    demanda=demanda, usuario=request.user
                )
                anexar_evidencias(
                    demanda=demanda,
                    arquivos=arquivos,
                    usuario=request.user,
                    evento=evento,
                )
    except (ErroDeDemanda, ErroDeEvidencia, ErroDeStorage) as erro:
        if isinstance(erro, ErroDeDemanda):
            messages.error(request, str(erro))
            return redirect(
                f"{reverse('demandas:detalhe', args=[demanda.pk])}?aba=historico"
            )
        # O arquivo recusado volta para o lugar onde ele foi escolhido, com o
        # relato e a situação ainda escritos: a atualização não ficou pela
        # metade, e ninguém precisa digitar de novo o que já tinha dito.
        formulario_evidencia = EvidenciaDaDemandaForm(request.POST, request.FILES)
        formulario_evidencia.is_valid()
        formulario_evidencia.add_error("evidencias", str(erro))
        return _render_detalhe(
            request,
            demanda,
            formulario_status=formulario_status,
            formulario_observacao=formulario_observacao,
            formulario_evidencia=formulario_evidencia,
            formulario_acompanhamento=formulario_acompanhamento,
            modal="atualizar",
            aba=request.GET.get("aba") or "visao_geral",
            etapa_atualizacao="conclusao",
            resumo_atualizacao=resumo,
            confirmacao=confirmacao or uuid.uuid4().hex,
            status=400,
        )

    if confirmacao:
        _lembrar_confirmacao(request, confirmacao)

    messages.success(request, "Atualização registrada.")
    # A situação mudou: a tela volta já com o painel "Avisar" aberto, para a
    # gestão decidir se avisa o morador ou o grupo. Sem mudança, nada é
    # oferecido sozinho — resta o "Avisar agora".
    aviso = "&aviso=1" if mudou_status else ""
    return redirect(
        f"{reverse('demandas:detalhe', args=[demanda.pk])}?aba=historico{aviso}"
    )


def _morador_do_aviso(demanda, pessoa_id):
    """Resolve, dentro da demanda, o morador que o aviso vai alcançar.

    O identificador vem do corpo do pedido, e por isso não vale como prova: só
    o solicitante da demanda ou quem tem acompanhamento nela é aceito. Fora
    disso, 404 — ninguém escreve para quem não é desta demanda.
    """
    if not pessoa_id:
        raise Http404("Morador não informado.")
    if demanda.solicitante_id and str(demanda.solicitante_id) == str(pessoa_id):
        return demanda.solicitante
    acompanhamento = (
        demanda.acompanhamentos.select_related("pessoa")
        .filter(pessoa_id=pessoa_id)
        .first()
    )
    if acompanhamento is None or acompanhamento.pessoa_id is None:
        raise Http404("Este morador não acompanha a demanda.")
    return acompanhamento.pessoa


@login_required
@require_POST
def avisar_morador(request, pk):
    """Abre o WhatsApp do morador com o aviso — e registra que foi aberto.

    Nada é enviado daqui: monta a mensagem com o texto da atualização e o link
    do acompanhamento do morador, registra no histórico que o aviso foi aberto e
    leva a gestão ao WhatsApp. Sem número ou sem autorização, a resposta é negar.
    """
    demanda = _demanda_para_editar(request, pk)
    pessoa = _morador_do_aviso(demanda, request.POST.get("pessoa"))
    if not (pessoa.whatsapp and pessoa.aceita_avisos_whatsapp):
        raise PermissionDenied("O morador não autoriza avisos por WhatsApp.")

    link = _link_do_acompanhamento(request, demanda, pessoa)
    mensagem = f"{_texto_do_aviso_agora(demanda)} {link}"
    _registrar_aviso_aberto(demanda, request.user, f"morador {pessoa}")
    return redirect(f"https://wa.me/55{pessoa.whatsapp}?text={quote(mensagem, safe='')}")


@login_required
@require_POST
def avisar_grupo(request, pk):
    """Abre o WhatsApp para o grupo do condomínio — e registra que foi aberto.

    O texto vai pronto, e a escolha do grupo é de quem manda, na própria tela do
    WhatsApp. Só a demanda de área comum que o morador pode ver chega aqui.
    """
    demanda = _demanda_para_editar(request, pk)
    if not _grupo_do_condominio_permitido(demanda):
        raise PermissionDenied("Esta demanda não vai ao grupo do condomínio.")

    texto = _texto_do_aviso_agora(demanda)
    _registrar_aviso_aberto(demanda, request.user, "o grupo do condomínio")
    return redirect(f"https://wa.me/?text={quote(texto, safe='')}")


@login_required
@require_POST
def gerar_card_do_aviso(request, pk):
    """Cria o comunicado a partir do aviso e abre a tela dele, ainda rascunho.

    O card nasce rascunho: a gestão revisa o texto e só depois gera a imagem. O
    ato de criar é registrado no histórico da demanda — nunca o de enviar.
    """
    demanda = _demanda_para_editar(request, pk)
    if not _grupo_do_condominio_permitido(demanda):
        raise PermissionDenied("Esta demanda não vai ao grupo do condomínio.")
    if not pode_criar_comunicacao(request.user, demanda.condominio):
        raise PermissionDenied("Esta pessoa não cria comunicado neste condomínio.")

    comunicacao = criar_comunicacao(
        condominio=demanda.condominio,
        criado_por=request.user,
        titulo=_assunto_do_cabecalho(demanda.titulo),
        mensagem=_texto_do_aviso_agora(demanda),
        publico=PublicoComunicado.TODOS,
        origem_tipo=OrigemComunicado.DEMANDA,
        origem_demanda=demanda,
    )
    registrar_comunicado(demanda, request.user, "Card de comunicação criado")
    return redirect("comunicacao:detalhe", pk=comunicacao.pk)


def _confirmacao_ja_usada(request, confirmacao: str) -> bool:
    """Se esta confirmação já produziu movimentação nesta sessão.

    A chave nasce quando a tela mostra o que vai acontecer e volta no envio;
    guardá-la é o que permite recusar o segundo envio do mesmo formulário sem
    inventar tabela nem mexer no domínio.
    """
    return confirmacao in (request.session.get(CHAVE_DAS_CONFIRMACOES) or [])


def _lembrar_confirmacao(request, confirmacao: str) -> None:
    """Lembra a confirmação executada, guardando só as últimas."""
    registradas = [
        chave
        for chave in (request.session.get(CHAVE_DAS_CONFIRMACOES) or [])
        if chave != confirmacao
    ]
    request.session[CHAVE_DAS_CONFIRMACOES] = (registradas + [confirmacao])[
        -LIMITE_DAS_CONFIRMACOES:
    ]


@login_required
@require_POST
def mudar_status(request, pk):
    """Registra a ação que move a demanda entre as que esta pessoa alcança."""
    demanda = _demanda_para_mudar_status(request, pk)
    permitidos = status_permitidos_para(request.user, demanda)
    formulario = AcaoDeStatusForm(request.POST, permitidos=permitidos, demanda=demanda)
    acao = formulario.cleaned_data.get("acao") if formulario.is_valid() else ""
    if not formulario.is_valid() or not acao:
        if formulario.is_valid():
            formulario.add_error("acao", "Diga o que aconteceu com a demanda.")
        return _render_detalhe(
            request, demanda, formulario_status=formulario, modal="status", status=400
        )

    try:
        alterar_status(
            demanda=demanda,
            usuario=request.user,
            novo_status=acao,
        )
    except ErroDeDemanda as erro:
        messages.error(request, str(erro))
        return redirect("demandas:detalhe", pk=demanda.pk)

    messages.success(request, "Situação atualizada.")
    return redirect("demandas:detalhe", pk=demanda.pk)


# Os alvos curtos do responsável, na ordem em que a tela os oferece. Cada um
# resolve para quem está pedindo ou para um papel do condomínio — nunca para um
# identificador que venha do navegador. "Ninguém" é a decisão de tirar o
# responsável: não aponta pessoa, e por isso é tratada à parte.
ALVOS_DE_RESPONSAVEL = (
    ("eu", "Eu"),
    ("administradora", "Administradora"),
    ("supervisao", "Supervisão"),
    ("ninguem", "Ninguém"),
)
PAPEIS_DE_ADMINISTRACAO = frozenset({Papel.ADMINISTRADORA, Papel.SINDICA})


def _pessoa_com_papel(condominio, papeis):
    """A primeira pessoa ativa com algum destes papéis no condomínio, ou nada.

    A escolha é determinística — os papéis estão ordenados por nome —, para a
    mesma demanda apontar sempre para a mesma pessoa enquanto o vínculo existir.
    """
    acesso = (
        AcessoUsuarioCondominio.objects.select_related("usuario")
        .filter(
            condominio=condominio,
            ativo=True,
            papel__in=papeis,
            usuario__is_active=True,
        )
        .order_by("usuario__full_name", "usuario__email")
        .first()
    )
    return acesso.usuario if acesso else None


def _pessoa_do_alvo(usuario, demanda, alvo):
    """A pessoa que o rótulo curto aponta, dentro deste condomínio."""
    if alvo == "eu":
        # Assumir só vale para quem já pode acompanhar este condomínio.
        if usuarios_elegiveis_como_responsavel(demanda.condominio).filter(
            pk=usuario.pk
        ).exists():
            return usuario
        return None
    if alvo == "administradora":
        return _pessoa_com_papel(demanda.condominio, PAPEIS_DE_ADMINISTRACAO)
    if alvo == "supervisao":
        return _pessoa_com_papel(demanda.condominio, {Papel.SUPERVISORA})
    return None


def _responsaveis_disponiveis(usuario, demanda):
    """Os chips de responsável que este condomínio oferece, com o atual marcado."""
    disponiveis = []
    for alvo, rotulo in ALVOS_DE_RESPONSAVEL:
        if alvo == "ninguem":
            # Tirar o responsável está sempre à mão: não depende de haver quem
            # ocupe um papel. É a escolha honesta de quem não quer apontar
            # ninguém agora.
            disponiveis.append(
                {
                    "alvo": alvo,
                    "rotulo": rotulo,
                    "nome": "Sem responsável",
                    "atual": demanda.responsavel_id is None,
                }
            )
            continue
        pessoa = _pessoa_do_alvo(usuario, demanda, alvo)
        if pessoa is None:
            continue
        disponiveis.append(
            {
                "alvo": alvo,
                "rotulo": rotulo,
                "nome": _nome_de(pessoa),
                "atual": pessoa.pk == demanda.responsavel_id,
            }
        )
    return disponiveis


@login_required
@require_POST
def mudar_responsavel(request, pk):
    """Troca quem responde pela demanda, em um toque.

    O alvo chega como um rótulo curto — "eu", "administradora", "supervisão" — e
    é resolvido aqui, pelos papéis que existem neste condomínio. Quem muda só o
    responsável não toca no resto: o histórico registra uma decisão, e não o ato
    de abrir e salvar a demanda.
    """
    # Trocar o responsável é editar a demanda: exige o mesmo direito, e o
    # OPERACIONAL — que atualiza mas não gerencia — fica de fora.
    demanda = _demanda_para_editar(request, pk)
    escolhido = request.POST.get("alvo", "")
    if escolhido == "ninguem":
        # Tirar o responsável é uma decisão, não um erro: a demanda fica sem
        # ninguém, e é isso que o histórico registra.
        alvo = None
    else:
        alvo = _pessoa_do_alvo(request.user, demanda, escolhido)
        if alvo is None:
            messages.error(request, "Não encontrei essa pessoa neste condomínio.")
            return redirect("demandas:detalhe", pk=demanda.pk)

    try:
        editar_demanda(
            demanda=demanda,
            usuario=request.user,
            titulo=demanda.titulo,
            descricao=demanda.descricao or "",
            prioridade=demanda.prioridade,
            responsavel=alvo,
            prazo=demanda.prazo,
            local=demanda.local,
        )
    except ErroDeDemanda as erro:
        messages.error(request, str(erro))
        return redirect("demandas:detalhe", pk=demanda.pk)

    messages.success(request, "Responsável atualizado.")
    return redirect("demandas:detalhe", pk=demanda.pk)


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
    """Conclui a demanda em uma etapa: o que foi feito e a prova, se houver.

    O ícone de concluir abre esta porta. Um clique registra o relato (quando há
    um), prende a evidência ao evento de conclusão e encerra a demanda pelo
    serviço oficial do domínio — nada muda de situação antes da confirmação.

    O serviço corretivo que a demanda abriu termina junto com ela: são um ato só,
    e não dois. A exceção é a conferência devida e ainda não aprovada — aí o
    serviço trava a conclusão, porque quem confere é que decide se ele acabou.
    """
    demanda = _demanda_para_concluir(request, pk)
    formulario = ConclusaoDaDemandaForm(request.POST, request.FILES)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            demanda,
            formulario_conclusao=formulario,
            modal="concluir",
            status=400,
        )

    texto = formulario.cleaned_data.get("texto") or ""
    arquivos = formulario.arquivos_enviados()

    # Os serviços corretivos que continuam abertos. A conferência devida e ainda
    # não aprovada trava: ninguém encerra o que falta conferir.
    abertas = list(
        demanda.manutencoes_geradas.abertas().filter(tipo=TipoManutencao.CORRETIVA)
    )
    travada = _servico_pendente_de_conferencia(demanda)
    if travada is not None:
        formulario.add_error(
            None, "Falta aprovar a conferência do serviço antes de concluir."
        )
        return _render_detalhe(
            request,
            demanda,
            formulario_conclusao=formulario,
            modal="concluir",
            status=400,
        )

    # A conclusão, o relato, as provas, o material e os serviços são uma coisa
    # só: ou tudo entra, ou nada entra. A prova acompanha o evento de conclusão
    # — é o instante que ela sustenta —, e o relato ganha o evento próprio de
    # sempre. Os serviços terminam antes da demanda, para o encerramento dela
    # encontrar o que ela abriu já resolvido.
    negativo = False
    try:
        with transaction.atomic():
            for servico in abertas:
                concluir_manutencao(
                    manutencao=servico,
                    usuario=request.user,
                    descricao_servico=(
                        texto
                        or servico.descricao_servico
                        or f"Concluída com a demanda: {demanda.titulo}"
                    ),
                )
            evento = alterar_status(
                demanda=demanda,
                usuario=request.user,
                novo_status=StatusDemanda.CONCLUIDA,
            )
            if texto:
                registrar_observacao(
                    demanda=demanda, usuario=request.user, texto=texto
                )
            if arquivos:
                evento = evento or registrar_evidencia_anexada(
                    demanda=demanda, usuario=request.user
                )
                anexar_evidencias(
                    demanda=demanda,
                    arquivos=arquivos,
                    usuario=request.user,
                    evento=evento,
                )
            negativo = _registrar_material(request, demanda)
    except (ErroDeDemanda, ErroDeEvidencia, ErroDeStorage, ErroDeManutencao) as erro:
        formulario.add_error(None, str(erro))
        return _render_detalhe(
            request,
            demanda,
            formulario_conclusao=formulario,
            modal="concluir",
            status=400,
        )

    messages.success(
        request, _mensagem_de_conclusao(request, "Demanda concluída.", demanda)
    )
    if negativo:
        messages.warning(request, "Estoque ficou negativo, confira na contagem.")
    # "Registrar compra agora" conclui e já abre o modal curto de compra da
    # demanda, no próprio detalhe. Quem não pediu isso segue para o histórico,
    # como sempre.
    if request.POST.get("registrar_compra"):
        return redirect(
            f"{reverse('demandas:detalhe', args=[demanda.pk])}?abrir=compra"
        )
    return redirect(f"{reverse('demandas:detalhe', args=[demanda.pk])}?aba=historico")


@login_required
@require_POST
def registrar_compra(request, pk):
    """Registra, da própria demanda, a compra que ela pediu.

    A nota é a entrada: quem tem o papel na mão fotografa ou anexa, e a leitura
    local preenche o que ela conseguir — a compra nasce em conferência, e nada é
    confirmado sozinho. Sem nota, bastam o valor e o fornecedor. Em qualquer dos
    caminhos a compra nasce ligada a esta demanda, e a confirmação já abre com o
    que a leitura identificou.
    """
    demanda = _demanda_autorizada(request, pk)
    if not pode_criar_compra(request.user, demanda.condominio):
        raise PermissionDenied(
            "Esta pessoa não pode registrar compras neste condomínio."
        )

    arquivo = request.FILES.get("arquivo")
    if arquivo is not None:
        try:
            compra, _documento = criar_compra_com_documento(
                condominio=demanda.condominio,
                criado_por=request.user,
                arquivo=arquivo,
                tipo_documento=TipoDocumentoCompra.NOTA_FISCAL,
                demanda_origem=demanda,
                manutencao_origem=_manutencao_da_demanda(demanda),
                observacao=demanda.titulo,
            )
        except (ErroDeEstoque, ErroDeStorage, ImproperlyConfigured) as erro:
            messages.error(request, str(erro))
            return redirect(
                f"{reverse('demandas:detalhe', args=[demanda.pk])}?abrir=compra"
            )
        messages.success(
            request,
            "Nota guardada. Confira o que a leitura identificou antes de confirmar.",
        )
        return redirect("compras:detalhe", pk=compra.pk)

    formulario = CompraForm(request.POST, condominio=demanda.condominio)
    if not formulario.is_valid():
        return _render_detalhe(
            request, demanda, formulario_compra=formulario, modal="compra", status=400
        )

    dados = formulario.cleaned_data
    try:
        compra = criar_compra(
            condominio=demanda.condominio,
            criado_por=request.user,
            data_compra=dados["data_compra"],
            fornecedor=dados["fornecedor"],
            forma_pagamento=dados["forma_pagamento"],
            numero_documento=dados["numero_documento"],
            observacao=dados["observacao"] or demanda.titulo,
            manutencao_origem=(
                dados["manutencao_origem"] or _manutencao_da_demanda(demanda)
            ),
            demanda_origem=demanda,
        )
    except ErroDeEstoque as erro:
        messages.error(request, str(erro))
        return _render_detalhe(
            request, demanda, formulario_compra=formulario, modal="compra", status=400
        )

    # Valor dito no modal: a compra nasce com uma linha só, de uso imediato, que
    # pode ser detalhada depois. Pago no cartão de quem registrou: entra direto
    # no controle de reembolso pendente.
    try:
        if dados.get("valor_total"):
            adicionar_item_compra(
                compra=compra,
                descricao=(dados["observacao"] or demanda.titulo or "Compra")[:200],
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

    messages.success(
        request, "Compra registrada. Confira e confirme quando tiver a nota."
    )
    return redirect("compras:detalhe", pk=compra.pk)


def _registrar_material(request, demanda):
    """Registra o material marcado no modal, se a pessoa alcança o estoque.

    Sem acesso ao estoque, o modal nem oferece material — e nada é gravado. O
    que voltar é o aviso de que alguma saída deixou o saldo negativo.
    """
    material = request.POST.get("material", "")
    if not material or not pode_ver_estoque(request.user, demanda.condominio):
        return False
    _, negativo = material_da_demanda(
        demanda=demanda, usuario=request.user, material=material
    )
    return negativo


@login_required
@require_POST
def concluir_em_lote(request):
    """Conclui várias demandas de uma vez, com uma observação comum.

    Em lote muda o esforço de quem clica, não a memória de cada demanda: cada
    uma recebe o próprio evento de conclusão — e a observação comum quando ela
    existe —, e o histórico guarda quem concluiu e quando, uma por uma.

    Só entram as demandas que esta pessoa alcança e pode concluir; as demais são
    ignoradas em silêncio, nunca concluídas por engano.
    """
    formulario = ConclusaoDaDemandaForm(request.POST)
    if not formulario.is_valid():
        messages.error(request, "Não foi possível concluir em lote. Revise o que foi informado.")
        return redirect("demandas:listagem")

    texto = formulario.cleaned_data.get("texto") or ""

    escolhidas = []
    for bruto in request.POST.getlist("demandas"):
        try:
            escolhidas.append(uuid.UUID(str(bruto)))
        except (ValueError, TypeError, AttributeError):
            continue

    condominios = condominios_para_ver(request.user)
    selecionadas = Demanda.objects.filter(
        pk__in=escolhidas, condominio__in=condominios, ativo=True
    )

    concluidas = 0
    for demanda in selecionadas:
        if StatusDemanda.CONCLUIDA not in status_permitidos_para(request.user, demanda):
            continue
        try:
            with transaction.atomic():
                alterar_status(
                    demanda=demanda,
                    usuario=request.user,
                    novo_status=StatusDemanda.CONCLUIDA,
                )
                if texto:
                    registrar_observacao(
                        demanda=demanda, usuario=request.user, texto=texto
                    )
        except ErroDeDemanda:
            continue
        concluidas += 1

    if concluidas:
        messages.success(request, f"{concluidas} demanda(s) concluída(s).")
    else:
        messages.error(request, "Nenhuma demanda selecionada pôde ser concluída.")
    return redirect("demandas:listagem")


@login_required
@require_POST
def mudar_status_alvo(request, pk, alvo_id):
    """Avança o andamento de um lugar da demanda, de um toque.

    O ícone da lista de lugares percorre os três estados honestos — pendente,
    feito, não precisou — e volta ao começo. É a mesma autorização de observar:
    quem diz o que sabe sobre a demanda é quem diz o que já se fez em cada
    lugar. O movimento vai para o histórico da demanda, para quem responde por
    ela reler.
    """
    demanda = _demanda_para_observar(request, pk)
    alvo = get_object_or_404(AlvoDemanda, pk=alvo_id, demanda=demanda)
    try:
        alterar_status_alvo(alvo=alvo, usuario=request.user)
    except ErroDeDemanda as erro:
        messages.error(request, str(erro))
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def observar(request, pk):
    """Registra o que se sabe sobre a demanda, sem mexer nos campos dela."""
    demanda = _demanda_para_observar(request, pk)
    formulario = ObservacaoDaDemandaForm(request.POST)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            demanda,
            formulario_observacao=formulario,
            modal="observacao",
            status=400,
        )

    try:
        registrar_observacao(
            demanda=demanda,
            usuario=request.user,
            texto=formulario.cleaned_data["texto"],
        )
        registrar_protocolo(
            demanda=demanda,
            usuario=request.user,
            protocolo=formulario.cleaned_data.get("protocolo_fornecedor") or "",
        )
    except ErroDeDemanda as erro:
        messages.error(request, str(erro))
        return redirect("demandas:detalhe", pk=demanda.pk)

    messages.success(request, "Observação registrada.")
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def acionar(request, pk):
    """Aciona o fornecedor responsável e registra o ato no histórico.

    O sistema prepara o link; o acionamento só existe quando alguém toca. Quem
    decide o direito é ``pode_acionar`` — a portaria chega só na emergência. A
    resposta é curta porque o navegador ainda vai abrir o canal escolhido.
    """
    demanda = _demanda_para_acionar(request, pk)
    meio = (request.POST.get("meio") or "").strip()
    acionamento.registrar_acionamento(
        demanda=demanda,
        usuario=request.user,
        fornecedor=acionamento.fornecedor_responsavel(demanda),
        meio=meio,
        pela_portaria=acionado_pela_portaria(request.user, demanda),
    )
    return JsonResponse({"ok": True})


@login_required
@require_POST
def acompanhar(request, pk):
    """Atualiza o acompanhamento operacional, sem tocar na situação.

    Aqui se responde a outra pergunta, diferente do ciclo da demanda: por quem
    ela espera, qual é o próximo passo, para quando foi prometida, o que a trava
    e quem a segue de perto. Salvar isto não move a demanda — previsão vencida
    não conclui, espera pelo fornecedor não altera situação, e tirar o
    impedimento não encerra nada. Quem acompanha a demanda é quem diz o que sabe
    sobre ela, e é essa a autorização que vale aqui.
    """
    demanda = _demanda_para_acompanhar(request, pk)
    formulario = AcompanhamentoDaDemandaForm(request.POST, demanda=demanda)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            demanda,
            formulario_acompanhamento=formulario,
            modal="acompanhamento",
            status=400,
        )

    try:
        atualizar_acompanhamento(
            demanda=demanda,
            usuario=request.user,
            **formulario.mudancas(),
        )
    except ErroDeDemanda as erro:
        messages.error(request, str(erro))
        return redirect("demandas:detalhe", pk=demanda.pk)

    messages.success(request, "Acompanhamento atualizado.")
    return redirect("demandas:detalhe", pk=demanda.pk)


@login_required
@require_POST
def adicionar_evidencia(request, pk):
    """Anexa foto ou vídeo à demanda sem mexer na situação dela.

    É a mesma evidência da atualização, por outra porta: quem só quer guardar a
    prova do que já sabe não precisa mover a demanda para isso. O arquivo ganha
    um evento próprio no histórico — o que diz que ele passou a existir — e
    nunca aparece solto, sem quando nem por quem. Anexar não conclui, não
    cancela e não cria demanda.
    """
    demanda = _demanda_para_observar(request, pk)
    formulario = EvidenciaDaDemandaForm(request.POST, request.FILES)
    if not formulario.is_valid():
        return _render_detalhe(
            request,
            demanda,
            formulario_evidencia=formulario,
            modal="evidencia",
            aba="historico",
            status=400,
        )

    # O arquivo e o evento que o anuncia entram juntos: se o arquivo for
    # recusado, o evento também não fica.
    try:
        with transaction.atomic():
            evento = registrar_evidencia_anexada(demanda=demanda, usuario=request.user)
            anexar_evidencias(
                demanda=demanda,
                arquivos=formulario.arquivos_enviados(),
                usuario=request.user,
                evento=evento,
            )
    except (ErroDeEvidencia, ErroDeStorage) as erro:
        formulario.add_error("evidencias", str(erro))
        return _render_detalhe(
            request,
            demanda,
            formulario_evidencia=formulario,
            modal="evidencia",
            aba="historico",
            status=400,
        )

    messages.success(request, "Evidência anexada.")
    return redirect(f"{reverse('demandas:detalhe', args=[demanda.pk])}?aba=historico")


@login_required
def evidencia_arquivo(request, pk, evidencia_id):
    """Entrega o arquivo de uma evidência a quem pode acompanhar a demanda.

    A autorização é a da própria demanda: quem não a acompanha não descobre que
    a evidência existe — a resposta é 404, e não uma negativa que confirmaria o
    arquivo. O endereço devolvido é temporário, gerado na hora: nunca fica
    guardado nem circula.
    """
    demanda = _demanda_autorizada(request, pk)
    evidencia = get_object_or_404(EvidenciaDemanda, pk=evidencia_id, demanda=demanda)
    try:
        destino = acesso_temporario(evidencia)
    except (ErroDeStorage, ImproperlyConfigured) as erro:
        raise Http404("O arquivo desta evidência não está disponível.") from erro
    return redirect(destino)


@login_required
def rascunho_arquivo(request, pk, rascunho_id):
    """Entrega o arquivo de um rascunho da atualização a quem o escolheu.

    O rascunho é trabalho em andamento de quem começou a atualização: além da
    autorização da demanda, o arquivo só chega a quem o escolheu. Um rascunho de
    outra pessoa — ou de outra demanda — não é encontrado, e a resposta é 404,
    sem confirmar que ele existe. Como na evidência, o endereço é temporário e
    nasce na hora.
    """
    demanda = _demanda_autorizada(request, pk)
    rascunho = get_object_or_404(
        RascunhoDeEvidencia,
        pk=rascunho_id,
        demanda=demanda,
        criado_por=request.user,
    )
    try:
        destino = acesso_temporario(rascunho)
    except (ErroDeStorage, ImproperlyConfigured) as erro:
        raise Http404("O arquivo deste rascunho não está disponível.") from erro
    return redirect(destino)


# -- Acompanhamento do morador pelo link ----------------------------------------
#
# O morador que pediu algo acompanha a demanda sem login, por um endereço com
# token. O token é a única credencial: quem tem o link vê, quem não tem não vê.
# O que a página mostra é um recorte do que a gestão enxerga — nunca o histórico
# interno inteiro —, para não expor quem trabalhou, o que foi observado nem a
# prova anexada.

# Os únicos eventos que a linha do tempo pública conta. Observação, evidência,
# edição e movimento de responsável ficam de fora: são a operação por dentro.
EVENTOS_DO_ACOMPANHAMENTO_PUBLICO = (
    TipoEventoDemanda.CRIADA,
    TipoEventoDemanda.STATUS,
    TipoEventoDemanda.CONCLUIDA,
    TipoEventoDemanda.COMUNICADO,
)

# Por quanto tempo o link continua valendo depois que a demanda é cancelada.
# Passado esse prazo, o endereço é esquecido — o morador já teve tempo de ver o
# desfecho.
DIAS_DE_VALIDADE_APOS_CANCELAMENTO = 30


def _acompanhamento_publico_ou_404(token):
    """O acompanhamento do token, ou 404 quando o endereço não vale mais.

    Um token que não existe não se anuncia: a resposta é a mesma para o link
    errado e para o que já caducou. A demanda cancelada continua legível por
    trinta dias — depois disso, o acompanhamento deixa de existir.
    """
    acompanhamento = (
        AcompanhamentoMorador.objects.select_related(
            "demanda", "demanda__condominio", "pessoa"
        )
        .filter(token=token)
        .first()
    )
    if acompanhamento is None:
        raise Http404("Acompanhamento não encontrado.")

    # A demanda de escritório não é assunto do morador: cobrança, contrato e
    # pessoal não aparecem nesta página, nem com o link na mão. A operacional
    # segue visível como sempre foi, e a administrativa que a síndica revelou
    # passa — a decisão é do domínio, e é ele que responde por ela.
    if not acompanhamento.demanda.pode_aparecer_para_morador:
        raise Http404("Acompanhamento não encontrado.")

    demanda = acompanhamento.demanda
    if (
        demanda.status == StatusDemanda.CANCELADA
        and demanda.cancelado_em is not None
        and demanda.cancelado_em
        < timezone.now() - timedelta(days=DIAS_DE_VALIDADE_APOS_CANCELAMENTO)
    ):
        raise Http404("Acompanhamento não encontrado.")
    return acompanhamento


def _acompanhamento_para_o_morador(acompanhamento):
    """O que a página pública mostra — e só isso.

    Título, situação em linguagem humana, previsão, as datas e a linha do tempo
    enxuta. Nada de nomes de funcionários, custos, observações ou evidências:
    o morador acompanha o que lhe diz respeito, não a operação por dentro.
    """
    demanda = acompanhamento.demanda
    hoje = timezone.localdate()
    rotulo, tom = _situacao_humana(demanda, hoje)
    eventos = [
        {
            "momento": _momento_por_extenso(evento.data_hora, hoje),
            "tipo": evento.get_tipo_evento_display(),
            "descricao": evento.descricao,
        }
        for evento in demanda.historico.filter(
            tipo_evento__in=EVENTOS_DO_ACOMPANHAMENTO_PUBLICO
        ).order_by("data_hora")
    ]
    return {
        "titulo": demanda.titulo,
        "condominio": demanda.condominio.nome,
        "situacao": rotulo,
        "situacao_tom": tom,
        "previsao": _prazo_por_extenso(demanda.previsao) if demanda.previsao else "",
        "aberta_em": _momento_por_extenso(demanda.criado_em, hoje),
        "concluida_em": (
            _momento_por_extenso(demanda.concluido_em, hoje)
            if demanda.concluido_em
            else ""
        ),
        "concluida": demanda.status == StatusDemanda.CONCLUIDA,
        "respondido": acompanhamento.respondido,
        "avaliacao": acompanhamento.avaliacao,
        "avaliacao_rotulo": (
            AvaliacaoMorador(acompanhamento.avaliacao).label
            if acompanhamento.avaliacao
            else ""
        ),
        "comentario": acompanhamento.comentario,
        "eventos": eventos,
    }


def _e_gestao_do_condominio(usuario, condominio) -> bool:
    """Diz se quem abre a página responde pela gestão deste condomínio.

    É o que distingue o morador de quem está pré-visualizando: a faixa de
    pré-visualização e a desativação da avaliação existem só para a gestão.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return False
    return condominios_para_gerenciar(usuario).filter(pk=condominio.pk).exists()


def acompanhar_publico(request, token):
    """A demanda como o morador a acompanha, sem login."""
    acompanhamento = _acompanhamento_publico_ou_404(token)
    gestao = _e_gestao_do_condominio(request.user, acompanhamento.demanda.condominio)
    return render(
        request,
        "pages/demandas/acompanhar_publico.html",
        {
            "acompanhamento": _acompanhamento_para_o_morador(acompanhamento),
            "logo_do_condominio": logo.endereco(acompanhamento.demanda.condominio),
            "token": acompanhamento.token,
            "limite_do_comentario": 500,
            # A gestão pode abrir este endereço para ver o que o morador vê. A
            # faixa avisa disso, e a avaliação fica desabilitada: quem responde
            # "Ficou resolvido?" é o morador, nunca quem opera a demanda.
            "previa_gestao": gestao,
        },
    )


@login_required
@require_POST
def pre_visualizar_acompanhamento(request, pk):
    """Leva a gestão à página pública, criando o acompanhamento se preciso.

    Quem responde pela demanda abre esta porta para ver exatamente o que o
    morador vê. Quando o acompanhamento ainda não existe, ele é criado aqui —
    com o morador que pediu, ou sem morador quando a demanda não tem solicitante
    —, e a página pública passa a existir. É um ato da gestão, e por isso o
    acesso é um POST protegido pela mesma permissão de editar a demanda.
    """
    demanda = _demanda_para_editar(request, pk)
    acompanhamento, _ = AcompanhamentoMorador.objects.get_or_create(
        demanda=demanda,
        pessoa=demanda.solicitante,
        defaults={"criado_por": request.user},
    )
    return redirect("demandas:acompanhar_publico", token=acompanhamento.token)


@require_POST
def avaliar(request, token):
    """Guarda a resposta do morador a "Ficou resolvido?".

    A resposta chega pelo link, sem login. Só uma vale: a segunda tentativa não
    reescreve o que o morador já disse. E responder "Não resolvido" não reabre a
    demanda — a resposta é dele, e o ciclo continua onde a operação o deixou.
    """
    acompanhamento = _acompanhamento_publico_ou_404(token)
    destino = reverse("demandas:acompanhar_publico", args=[acompanhamento.token])

    # A avaliação é do morador. Quem responde pela gestão pode ver a página como
    # ele a vê, mas não responde por ele: a tentativa não registra nada.
    if _e_gestao_do_condominio(request.user, acompanhamento.demanda.condominio):
        messages.info(
            request,
            "A avaliação é do morador. Esta é uma pré-visualização da gestão.",
        )
        return redirect(destino)

    if acompanhamento.demanda.status != StatusDemanda.CONCLUIDA:
        messages.error(request, "Esta demanda ainda não foi concluída.")
        return redirect(destino)

    if acompanhamento.respondido:
        messages.info(request, "Sua resposta já foi registrada.")
        return redirect(destino)

    avaliacao = (request.POST.get("avaliacao") or "").strip()
    try:
        registrar_avaliacao_do_morador(
            acompanhamento=acompanhamento,
            avaliacao=avaliacao,
            comentario=request.POST.get("comentario") or "",
        )
    except ErroDeDemanda:
        messages.error(request, "Escolha uma das duas respostas.")
        return redirect(destino)

    # A confirmação é a própria página: com o vínculo respondido, ela passa a
    # dizer "Obrigado! Sua resposta foi registrada.". Nada é repetido num aviso.
    return redirect(destino)


# -- Autorização ----------------------------------------------------------------
#
# Toda pergunta passa pelo domínio. Quem não enxerga o módulo não descobre que a
# demanda existe: a resposta é 404. Quem enxerga mas não responde por ela é
# recusado com 403 — a existência já é legítima, a decisão não é.


def _condominios_para_ver(request):
    """Condomínios cujas demandas esta pessoa acompanha, ou 404."""
    condominios = condominios_para_ver(request.user)
    if not condominios.exists():
        raise Http404("Nenhuma demanda disponível para consulta.")
    return condominios


def _demanda_autorizada(request, pk):
    """Resolve a demanda dentro dos condomínios que esta pessoa acompanha, ou 404."""
    condominios = _condominios_para_ver(request)
    return get_object_or_404(
        Demanda.objects.select_related(
            "condominio",
            "responsavel",
            "criado_por",
            "responsavel_acompanhamento",
            "local",
            "local__tipo_local",
            # A área sai do tipo do lugar onde o equipamento fica: trazer esse
            # caminho junto evita uma consulta por demanda só para ler o rótulo.
            "equipamento",
            "equipamento__local",
            "equipamento__local__tipo_local",
        ).filter(condominio__in=condominios),
        pk=pk,
    )


def _demanda_para_editar(request, pk):
    """Resolve a demanda e exige, no backend, o direito de editar o conteúdo."""
    demanda = _demanda_autorizada(request, pk)
    if not pode_editar_demanda(request.user, demanda):
        raise PermissionDenied("Esta pessoa não responde por esta demanda.")
    return demanda


def _demanda_para_acionar(request, pk):
    """Resolve a demanda para quem alcança o acionamento, ou 404.

    O recorte é mais largo que o de ver: a portaria aciona na emergência, e
    precisa chegar até a demanda. O morador fica de fora e recebe o mesmo 404 de
    sempre — quem só pede não descobre que a demanda existe.
    """
    condominios = condominios_para_acionar(request.user)
    if not condominios.exists():
        raise Http404("Nenhuma demanda disponível.")
    demanda = get_object_or_404(
        Demanda.objects.select_related("condominio", "equipamento", "local").filter(
            condominio__in=condominios
        ),
        pk=pk,
    )
    if not pode_acionar(request.user, demanda):
        raise PermissionDenied(
            "Esta pessoa não pode acionar o fornecedor desta demanda."
        )
    return demanda


def _acionar_para_tela(request, demanda):
    """Os links do acionamento e o que a faixa do detalhe precisa saber.

    A leitura é a mesma que o serviço usa, para a tela nunca oferecer um canal
    que o registro não reconhece. Nada aqui decide: só prepara.
    """
    fornecedor = acionamento.fornecedor_responsavel(demanda)
    return {
        "pode": pode_acionar(request.user, demanda),
        "fornecedor": fornecedor,
        "acoes": acionamento.acoes(demanda, fornecedor),
        "emergencia": acionamento.emergencia(f"{demanda.titulo} {demanda.descricao}"),
        "sem_contato": bool(
            fornecedor
            and not (
                fornecedor.telefone_24h
                or fornecedor.whatsapp_chamado
                or fornecedor.email
            )
        ),
        "pode_editar_cadastros": pode_gerenciar_cadastros(
            request.user, demanda.condominio
        ),
        "url": reverse("demandas:acionar", args=[demanda.pk]),
    }


def _demanda_para_mudar_status(request, pk):
    """Resolve a demanda e exige, no backend, o direito de mover a situação."""
    demanda = _demanda_autorizada(request, pk)
    if not pode_alterar_status(request.user, demanda):
        raise PermissionDenied("Esta pessoa não pode mudar a situação desta demanda.")
    return demanda


def _demanda_para_concluir(request, pk):
    """Resolve a demanda e exige, no backend, o direito de concluí-la.

    A régua é a mesma de sempre: concluir só é oferecido a quem tem a conclusão
    entre as situações que alcança. Quem não enxerga a demanda não descobre que
    ela existe — a resposta é 404; quem enxerga mas não pode concluir é recusado
    com 403.
    """
    demanda = _demanda_autorizada(request, pk)
    if StatusDemanda.CONCLUIDA not in status_permitidos_para(request.user, demanda):
        raise PermissionDenied("Esta pessoa não pode concluir esta demanda.")
    return demanda


def _demanda_para_observar(request, pk):
    """Resolve a demanda e exige, no backend, o direito de observar sobre ela."""
    demanda = _demanda_autorizada(request, pk)
    if not pode_adicionar_observacao(request.user, demanda):
        raise PermissionDenied("Esta pessoa não acompanha esta demanda.")
    return demanda


def _demanda_para_acompanhar(request, pk):
    """Resolve a demanda e exige o direito de dizer o que se sabe sobre ela.

    Acompanhar é a mesma autorização de observar: quem enxerga a demanda diz o
    que sabe dela. Quem não a acompanha não descobre que ela existe — a resposta
    é 404, e não uma negativa que confirmaria o registro.
    """
    return _demanda_para_observar(request, pk)


# -- Montagem das telas ---------------------------------------------------------


def _render_listagem(
    request,
    condominios,
    *,
    formulario=None,
    modal=None,
    registro_etapa="descricao",
    sugestoes=None,
    revisao=None,
    parecidas=None,
    formulario_conclusao=None,
    fora_de_uso=None,
    status=200,
):
    """Monta a lista com os filtros aplicados e o formulário de nova demanda."""
    filtros = FiltroDeDemandasForm(
        request.GET or None,
        condominios=condominios,
        responsaveis=usuarios_elegiveis_entre(condominios),
    )
    # O filtro rápido manda na aba quando está ativo: "Concluídas no mês" abre
    # as concluídas, os demais vivem na operação corrente.
    chip = _chip_da_listagem(request)
    aba = ABA_DO_CHIP.get(chip) if chip else _aba_da_listagem(request)
    chave, desce = _ordenacao_pedida(request)
    pagina_demandas = paginar_do_pedido(
        _demandas_filtradas(request, condominios, filtros, aba, chave, desce, chip),
        request.GET,
    )
    pode_criar_condominios = condominios_para_criar(request.user)
    pode_criar = pode_criar_condominios.exists()
    # As ações de cada linha saem da mesma régua do domínio que o resto do
    # sistema. "Concluir" não vive no menu da linha: ele tem o próprio ícone, e
    # a lista só o oferece — e só deixa selecionar para o lote — quando a pessoa
    # tem a conclusão entre as situações que alcança.
    linhas = [
        _demanda_para_tela(item, request.user, para_comprar=chip == "para_comprar")
        for item in pagina_demandas
    ]
    # O total estimado da lista "Para comprar": a soma do que foi estimado nas
    # demandas que o recorte mostra — não só na página. Só é calculado quando o
    # chip está ativo, porque é o único momento em que a tela o usa.
    total_estimado_para_comprar = None
    if chip == "para_comprar":
        total_estimado_para_comprar = (
            _demandas_filtradas(
                request, condominios, filtros, aba, chave, desce, chip
            ).aggregate(total=Sum("valor_estimado"))["total"]
            or 0
        )
    # Os grupos: a lista mostra demanda, e os dois lados que não são o dia a dia
    # — a obra e o escritório — têm porta e contador próprios. O serviço avulso
    # que nasceu sem demanda continua na lista dele, e o número aparece aqui
    # como o convite para ir vê-lo.
    base_sem_grupo = _base_sem_grupo(request, condominios, filtros)
    # O contador de cada porta segue a aba em vigor: a porta do grupo preserva a
    # aba no endereço, então o número tem que ser o que ela mostrará — aberto ou
    # encerrado, como a própria lista.
    if aba == "concluidas":
        base_do_grupo = base_sem_grupo.encerradas()
    elif aba == "no_plano":
        base_do_grupo = base_sem_grupo.no_plano().abertas()
    else:
        base_do_grupo = base_sem_grupo.fora_do_plano().abertas()
    contagem_obras = (
        base_do_grupo.filter(pk__in=_demandas_com_projeto_vivo()).distinct().count()
    )
    contagem_gestao = base_do_grupo.filter(area=AreaDemanda.ADMINISTRATIVA).count()
    contagem_avulsos = (
        Manutencao.objects.filter(
            condominio__in=condominios,
            tipo=TipoManutencao.CORRETIVA,
            demanda_origem__isnull=True,
        )
        .abertas()
        .count()
    )

    contexto = {
        "demandas": linhas,
        # Os filtros rápidos com o contador exato de cada recorte. Substituem os
        # antigos cartões de desempenho: em vez de sete números que não filtram,
        # quatro que abrem a lista já recortada.
        "chips": _chips_da_listagem(request, condominios, filtros, chip),
        "chip": chip,
        "grupo": _grupo_da_listagem(request),
        # As três portas ao lado dos filtros rápidos: a obra, o escritório e o
        # serviço avulso, cada uma com o próprio contador.
        "chips_de_grupo": _chips_de_grupo(
            request, contagem_obras, contagem_gestao, contagem_avulsos
        ),
        "contagem_obras": contagem_obras,
        "contagem_gestao": contagem_gestao,
        "contagem_avulsos": contagem_avulsos,
        "pagina_demandas": pagina_demandas,
        "filtros": filtros,
        "filtros_ativos": tem_filtros(filtros),
        "total": pagina_demandas.paginator.count,
        # O rodapé da lista "Para comprar": a soma dos valores estimados, já no
        # formato de dinheiro da tela. Vazio fora do recorte.
        "total_estimado_para_comprar": (
            _dinheiro(total_estimado_para_comprar)
            if total_estimado_para_comprar is not None
            else ""
        ),
        # O recorte em vigor e a ordenação — o que a tela precisa para marcar a
        # aba certa e desenhar o sinal no cabeçalho da coluna que está ordenando.
        "aba": aba,
        "abas": ABAS_DA_LISTAGEM,
        # As abas com o contador exato de cada recorte, para o número nunca
        # discordar das linhas que a aba mostra.
        "abas_da_listagem": _abas_da_listagem(request, condominios, filtros),
        "ordenacao": {
            "chave": chave,
            "valor": f"-{chave}" if desce else chave,
            "desc": desce,
            "colunas": _cabecalhos_ordenaveis(request, chave, desce),
        },
        "pode_criar": pode_criar,
        # A conclusão em lote só é oferecida quando há, na página, ao menos uma
        # demanda que esta pessoa possa concluir.
        "pode_concluir_alguma": any(linha["pode_concluir"] for linha in linhas),
        "formulario_demanda": formulario
        or (DemandaForm(condominios=pode_criar_condominios) if pode_criar else None),
        "formulario_conclusao": formulario_conclusao or ConclusaoDaDemandaForm(),
        "modal_aberto": modal,
        # O registro não guarda rascunho: cada etapa é a resposta do envio
        # anterior. Fechar uma etapa descarta o envio, e o lugar de onde a tela
        # volta a viver é a leitura limpa dela mesma.
        "descartar_url": reverse("demandas:listagem"),
        "registro_etapa": registro_etapa,
        "etapas_do_registro": _etapas_para_tela(ETAPAS_DO_REGISTRO, registro_etapa),
        "sugestoes": sugestoes,
        "revisao": revisao,
        # A marca "fora de uso" confirmada na etapa de informações atravessa a
        # revisão oculta: o que foi confirmado é o que será gravado.
        "fora_de_uso": bool(fora_de_uso),
        # As demandas abertas que parecem ser o mesmo problema que este relato.
        # Vazio quando não há com o que parecer — e a revisão não mostra nada.
        "parecidas": parecidas or [],
        "mostrar_condominio": condominios.count() > 1,
        # O que a tela pode dizer do arquivo de prova sem expor bytes nem termos
        # técnicos: os formatos aceitos e o tamanho de cada um. Vale para a
        # janela de conclusão de uma linha.
        "limites_evidencia": limites_legiveis(),
        # Falar é outra forma de preencher o relato. Sem serviço de
        # transcrição configurado, o botão não é oferecido e o registro por
        # texto continua exatamente como era.
        "voz_disponivel": audio.disponivel(),
    }
    return render(request, "pages/demandas/listagem.html", contexto, status=status)


def _propostas_da_demanda(request, demanda):
    """O bloco de propostas desta demanda, montado pela Governança.

    A leitura, a conferência e a comparação são do módulo de propostas. Aqui só
    se pergunta pelo bloco, para a tela da demanda mostrar a mesma lista que a
    etapa do projeto mostra.
    """
    from apps.governanca import propostas_tela

    return propostas_tela.bloco_da_demanda(request, demanda)


def _render_detalhe(
    request,
    demanda,
    *,
    formulario=None,
    formulario_status=None,
    formulario_observacao=None,
    formulario_evidencia=None,
    formulario_acompanhamento=None,
    formulario_conclusao=None,
    formulario_compra=None,
    modal=None,
    aba=None,
    etapa_atualizacao="informacoes",
    resumo_atualizacao=None,
    confirmacao=None,
    situacao_escolhida="",
    erro_atualizacao="",
    status=200,
):
    """Monta a tela da demanda com o que esta pessoa pode fazer com ela."""
    permitidos = status_permitidos_para(request.user, demanda)
    pode_editar = pode_editar_demanda(request.user, demanda)
    pode_observar = pode_adicionar_observacao(request.user, demanda)
    # Acompanhar é a mesma autorização de observar: quem enxerga a demanda diz o
    # que sabe dela — por quem espera, o próximo passo, o que a trava.
    pode_acompanhar = pode_observar
    # Concluir é oferecido a quem tem a conclusão entre as situações que
    # alcança. Não há régua paralela: é a mesma do domínio.
    pode_concluir = StatusDemanda.CONCLUIDA in permitidos
    # O sinal de "pronta para concluir": a operação já deu o trabalho por feito.
    pronta_para_concluir = pode_concluir and _pronta_para_concluir(demanda)
    manutencao = _manutencao_da_demanda(demanda)
    # Registrar a compra que a demanda pediu: quem pode abrir compra no
    # condomínio enxerga o atalho e o modal curto, no próprio detalhe.
    pode_registrar_compra = pode_criar_compra(request.user, demanda.condominio)
    aba_atual = _aba_da_demanda(aba)
    historico = _historico_para_tela(demanda)

    if (modal == "editar" and not pode_editar) or (
        modal == "status" and not permitidos
    ) or (modal == "observacao" and not pode_observar) or (
        modal == "evidencia" and not pode_observar
    ) or (modal == "acompanhamento" and not pode_acompanhar) or (
        modal == "concluir" and not pode_concluir
    ) or (
        modal == "atualizar" and not (permitidos or pode_observar)
    ) or (
        modal == "sugerir" and not pode_editar
    ) or (
        modal == "compra" and not pode_registrar_compra
    ):
        modal = None

    provas = [item for evento in historico for item in evento["evidencias"]]
    alvos = _alvos_para_tela(demanda)
    alvos_pendentes = sum(1 for item in alvos if item["pendente"])
    demanda_ctx = _demanda_para_detalhe(demanda, request.user)
    # As ações e os atalhos que o topo desenha como ícones. São calculados uma
    # vez, e o mesmo resultado alimenta o cabeçalho e a barra do celular.
    proximo_passo = _proximo_passo(demanda, request.user, manutencao)
    mais_acoes = _mais_acoes_da_demanda(demanda, request.user, permitidos, manutencao)
    acoes_rapidas = _acoes_rapidas(
        request, demanda, permitidos, tem_evidencias=bool(provas), pode_editar=pode_editar
    )
    aviso_ao_morador = _aviso_ao_morador(request, demanda, pode_editar)
    previa_do_morador = _previa_do_morador(request, demanda, pode_editar)
    topo = _topo_da_demanda(
        demanda_ctx,
        proximo_passo=proximo_passo,
        pode_concluir=pode_concluir,
        pronta_para_concluir=pronta_para_concluir,
        pode_atualizar=bool(permitidos or pode_observar),
        aviso_ao_morador=aviso_ao_morador,
        previa_do_morador=previa_do_morador,
        acoes_rapidas=acoes_rapidas,
        mais_acoes=mais_acoes,
        avisar_portaria=(
            {
                "sugestao": sugestao_de_aviso(demanda=demanda),
                "url": reverse("portaria:avisar"),
                "demanda": str(demanda.pk),
                "proximo": request.get_full_path(),
            }
            if pode_avisar_a_portaria(request.user, demanda.condominio)
            else None
        ),
    )
    # A linha do tempo mostra os fatos, não as provas: a foto vive na seção
    # Evidências, e não presa ao evento que a trouxe. A frase-resumo é lida do
    # histórico completo, antes de a prova sair dele.
    frase = _frase_da_demanda(demanda_ctx, historico)
    # Aberta e sem nenhum fato há dias: a frase vira faixa de atenção.
    frase_parada = ""
    if not demanda.esta_encerrada:
        ultimo = (
            demanda.historico.order_by("-data_hora")
            .values_list("data_hora", flat=True)
            .first()
        ) or demanda.criado_em
        frase_parada = frase_de_parada(dias_parado(ultimo))
    dados = _dados_da_demanda(demanda_ctx)
    historico = [dict(evento, evidencias=[]) for evento in historico]
    contexto = {
        "demanda": demanda_ctx,
        "aba": aba_atual,
        "historico": historico,
        "topo_chips": topo["chips"],
        "topo_acoes": topo["acoes"],
        "topo_menu": topo["menu"],
        "topo_avisar": topo.get("avisar"),
        "frase": frase_parada or frase,
        "frase_alerta": bool(frase_parada),
        "dados": dados,
        "dados_faltam": faltam_dos_dados(dados),
        # O que o "Completar" mostra: só os campos vazios, com o nome do campo
        # do formulário. O resto segue escondido, com o valor atual, para a
        # mesma gravação da edição completa.
        "campos_faltando": [
            item["campo"] for item in dados if item["vazio"] and item.get("campo")
        ],
        "evidencias": provas,
        # O acompanhamento dos lugares, quando a demanda alcança mais de um: cada
        # lugar com o próprio estado, e o ícone que o faz andar de um toque.
        "alvos": alvos,
        "pode_alterar_alvo": pode_observar,
        # O quanto dos lugares já andou — "Feito em 1 de 2" — e a oferta de
        # concluir a demanda quando não resta lugar pendente. A demanda só
        # encerra pelo serviço oficial, nunca sozinha.
        "alvos_total": len(alvos),
        "alvos_feitos": len(alvos) - alvos_pendentes,
        "oferecer_concluir_alvos": (
            pode_concluir
            and bool(alvos)
            and not alvos_pendentes
            and not demanda.esta_encerrada
        ),
        # As janelas de ampliação só existem quando há o que ampliar: sem prova
        # no histórico, nenhuma delas ocupa a página.
        "tem_evidencias": bool(provas),
        "tem_videos": any(item["eh_video"] for item in provas),
        # O que a Governança já sabe sobre o lugar e o equipamento desta demanda:
        # contrato vigente e garantia, quando existem. Vem do domínio de
        # Governança por consulta, sem criar vínculo novo aqui.
        "contexto_governanca": contexto_de_governanca(
            demanda=demanda, usuario=request.user
        ),
        # As pranchas do prédio que respondem por esta demanda: as ligadas ao
        # local e ao equipamento dela, o vínculo explícito e até três sugestões
        # pela disciplina do relato. Operacional abre o PDF; só a gestão liga.
        **(
            acervo.bloco_do_fato(
                condominio=demanda.condominio,
                documentos=acervo.documentos_da_demanda(demanda),
                ligados_ids=[
                    vinculo.documento_id
                    for vinculo in acervo.vinculos_do_fato(demanda=demanda)
                ],
                texto=f"{demanda.titulo} {demanda.descricao}",
                alvo_tipo="demanda",
                alvo_id=demanda.pk,
                voltar=request.get_full_path(),
                pode_ligar=pode_gerenciar_acervo(request.user, demanda.condominio),
            )
            if pode_ver_acervo(request.user, demanda.condominio)
            else {}
        ),
        # As propostas de fornecedor desta demanda: o que chegou em arquivo, o
        # que a leitura por regras conferiu e o toque de escolher uma. Vem da
        # Governança e só aparece para quem responde por lá.
        "propostas": _propostas_da_demanda(request, demanda),
        # O acionamento do fornecedor: quem responde por este lugar, os canais
        # prontos e a emergência lida do relato. A faixa só aparece para quem
        # pode acionar.
        "acionar": _acionar_para_tela(request, demanda),
        "relacionadas": _relacionadas_para_tela(demanda, manutencao),
        # O serviço que esta demanda abriu, com o que ele já consumiu do
        # estoque. A demanda é a porta: quem acompanha o pedido vê o que saiu
        # dele sem trocar de tela.
        "servicos": _servicos_para_tela(demanda),
        # A conferência devida e ainda não aprovada: o que trava a conclusão da
        # demanda, com o caminho para quem decide.
        "servico_a_conferir": _servico_pendente_de_conferencia(demanda),
        # Quem mais pediu por esta demanda, quando outros relatos foram juntados
        # a ela. É leitura da gestão: o morador nunca vê o nome dos outros.
        "pedidos_agrupados": _pedidos_agrupados_para_tela(demanda, pode_editar),
        "pode_editar": pode_editar,
        # Sem lugar nem equipamento, a correção oferece a ligação que o cadastro
        # faria — só para quem edita, e só para completar os campos com um toque.
        "sugestao_de_ligacao": _sugestao_de_ligacao(demanda) if pode_editar else None,
        # Ligar um pagamento do balanço a esta demanda é decidir pelo mês: a
        # mesma autoridade que corrige o balanço do condomínio.
        "pode_ligar_pagamentos": pode_corrigir_balanco(
            request.user, demanda.condominio
        ),
        "pode_observar": pode_observar,
        "pode_atualizar": bool(permitidos or pode_observar),
        # Acompanhar é dizer o que se sabe sobre a demanda — por quem ela espera,
        # o próximo passo, o que a trava. Não move a situação dela.
        "pode_acompanhar": pode_acompanhar,
        # Anexar uma prova é observar a demanda, não movê-la: quem acompanha
        # pode guardar a foto ou o vídeo sem mexer na situação.
        "pode_adicionar_evidencia": pode_observar,
        # Concluir é a ação de quem encerra a demanda: o ícone abre a janela de
        # uma etapa. O serviço corretivo que ela abriu fecha junto; só a
        # conferência devida trava, e o aviso na janela diz isso.
        "pode_concluir": pode_concluir,
        # Uma demanda que pede compra, ainda sem compra ligada, oferece registrar
        # a compra junto da conclusão. A demanda comum não muda de tela.
        "oferecer_compra_ao_concluir": (
            pode_concluir
            and _demanda_e_de_compra(demanda)
            and not demanda.compras.exists()
        ),
        # O modal curto de registrar compra, que começa pela nota. Só existe
        # para quem pode abrir compra no condomínio; a data já vem de hoje e a
        # observação é o título da demanda — nenhum dos dois aparece na tela.
        "pode_registrar_compra": pode_registrar_compra,
        "formulario_compra": (
            formulario_compra
            or CompraForm(
                condominio=demanda.condominio,
                initial={"data_compra": timezone.localdate()},
            )
        )
        if pode_registrar_compra
        else None,
        # Os fornecedores que mais aparecem nas compras do condomínio: um toque
        # para escolher quando a nota não chega.
        "fornecedores_sugeridos": (
            _fornecedores_sugeridos_da_demanda(demanda)
            if pode_registrar_compra
            else []
        ),
        # O caminho direto para o morador que pediu: um ícone de WhatsApp que
        # abre a conversa com a mensagem já escrita. Só existe quando há a quem
        # escrever e quem escreve pode editar a demanda.
        "aviso_ao_morador": aviso_ao_morador,
        # O caminho para a gestão ver a demanda como o morador a vê. Só existe
        # para quem pode editar a demanda.
        "previa_do_morador": previa_do_morador,
        # O painel "Avisar": para quem o aviso pode ir depois de uma atualização
        # que mudou a situação. Fechado, resta o botão discreto "Avisar agora".
        "painel_do_aviso": _painel_do_aviso(request, demanda, pode_editar, aba_atual),
        # A ação principal é contextual: acompanhar a manutenção em curso quando
        # ela existe; sem manutenção, o que sustenta o próximo passo é a própria
        # demanda — o próximo passo combinado ou registrar o que aconteceu.
        "proximo_passo": proximo_passo,
        "mais_acoes": mais_acoes,
        # Os atalhos do dia a dia: a barra do celular e os ícones ao lado do
        # título, os mesmos nos dois lugares, cada um só quando a pessoa pode
        # fazê-lo.
        "acoes_rapidas": acoes_rapidas,
        # As sugestões do momento — regras, não IA —, que aparecem acima da
        # barra quando a demanda pede um empurrão.
        "sugestoes_do_momento": _sugestoes_do_momento(
            request,
            demanda,
            permitidos,
            tem_evidencias=bool(provas),
            pode_observar=pode_observar,
        ),
        "formulario_demanda": formulario
        or DemandaForm(condominio=demanda.condominio, initial=_iniciais_da_demanda(demanda)),
        "formulario_status": formulario_status
        or AcaoDeStatusForm(
            permitidos=permitidos, demanda=demanda, initial=_acao_pedida(request)
        ),
        "formulario_observacao": formulario_observacao or ObservacaoDaDemandaForm(),
        "formulario_evidencia": formulario_evidencia or EvidenciaDaDemandaForm(),
        # As situações que o relato oferece como botões no "Contar novidade": o
        # que está acontecendo agora. A escolhida — ou a atual — vem marcada.
        "situacoes_do_relato": _situacoes_do_relato(
            demanda, permitidos, escolhida=situacao_escolhida
        ),
        # Os chips do próximo passo no "Contar novidade": o nome da espera e a
        # data. Não são um catálogo: o campo aceita qualquer texto.
        "passos_sugeridos": PASSOS_SUGERIDOS,
        "prazos_sugeridos": PRAZOS_SUGERIDOS,
        # Quando a data já passou, a janela abre dizendo isso em vez de só
        # perguntar de novo.
        "frase_do_passo_vencido": _frase_do_passo_vencido(demanda),
        # A janela de conclusão: o relato opcional do que foi feito e a prova que
        # o sustenta. Vazio, ela é a mesma leitura limpa de sempre.
        "formulario_conclusao": formulario_conclusao or ConclusaoDaDemandaForm(),
        "formulario_acompanhamento": formulario_acompanhamento
        or AcompanhamentoDaDemandaForm(demanda=demanda),
        # As sugestões de próxima ação que a janela do acompanhamento oferece.
        # São atalho de digitação, não catálogo: o campo aceita qualquer texto.
        "sugestoes_de_proxima_acao": SUGESTOES_DE_PROXIMA_ACAO,
        # O que a tela pode dizer sobre o arquivo sem expor bytes nem termos
        # técnicos: os formatos aceitos e o tamanho que cada um pode ter.
        "limites_evidencia": limites_legiveis(),
        "modal_aberto": modal,
        "etapa_atualizacao": etapa_atualizacao,
        # O que já foi escolhido na primeira etapa e ainda não confirmado, preso
        # a quem começou a atualização. Só entra quando a janela está aberta: a
        # página da demanda não tem por que consultar rascunho nenhum.
        "rascunhos_da_atualizacao": (
            [
                _rascunho_para_tela(item)
                for item in rascunhos.rascunhos_de(
                    demanda=demanda, usuario=request.user
                )
            ]
            if modal == "atualizar"
            else []
        ),
        # A situação escolhida nos botões do relato, para ela atravessar a
        # revisão sem se perder no caminho.
        "situacao_escolhida": situacao_escolhida,
        "etapas_da_atualizacao": _etapas_para_tela(
            ETAPAS_DA_ATUALIZACAO, etapa_atualizacao
        ),
        "resumo_atualizacao": resumo_atualizacao,
        # A marca que acompanha o formulário de atualização entre a revisão e a
        # confirmação. É o que impede o mesmo envio de virar duas movimentações.
        "confirmacao": confirmacao,
        # O aviso que a janela de atualização mostra dentro do próprio modal. A
        # mensagem da página fica atrás da janela; o que a pessoa precisa ler
        # tem de estar onde ela está olhando.
        "erro_atualizacao": erro_atualizacao,
        "voz_disponivel": audio.disponivel(),
    }
    if pode_gerenciar_acervo(request.user, demanda.condominio):
        from apps.cadastros import dependencias
        contexto.update(dependencias.para_a_demanda(demanda))
    return render(request, "pages/demandas/detalhe.html", contexto, status=status)


def _demandas_filtradas(
    request, condominios, filtros, aba=ABA_PADRAO, chave="", desce=False, chip=""
):
    """Aplica os filtros essenciais e devolve a lista já no recorte e na ordem.

    O recorte da aba é a fronteira do domínio — ativas ou encerradas — e vem
    depois dos filtros, para os dois valerem juntos. Quando um filtro rápido
    está ativo, ele é o recorte no lugar da aba. A ordenação, por fim: quem não
    pediu nenhuma recebe a ordem operacional, que é a leitura natural de quem
    abre a lista para decidir o que fazer agora.
    """
    queryset = _base_da_listagem(request, condominios, filtros)
    if chip:
        queryset = _recorte_do_chip(queryset, chip)
    elif aba == "concluidas":
        queryset = queryset.encerradas()
    elif aba == "no_plano":
        # Só o que ainda está aberto: uma demanda do plano que encerrou passa a
        # viver nas concluídas, como qualquer outra.
        queryset = queryset.no_plano().abertas()
    else:
        queryset = queryset.fora_do_plano().abertas()
    if chip == "para_comprar":
        # A lista "Para comprar" tem ordem própria: o que já está orçando vem
        # antes do que ainda é só pedido, e dentro de cada etapa o mais antigo
        # primeiro — quem espera há mais tempo aparece no topo.
        return _ordenar_para_comprar(queryset)
    return _ordenar(queryset, aba, chave, desce)


def _ordenar_para_comprar(queryset):
    """Orçando à frente do pedido; dentro da etapa, o mais antigo primeiro.

    A etapa é calculada, não guardada: a anotação reproduz aqui a mesma leitura
    da propriedade ``etapa_da_compra`` — espera pelo fornecedor, proposta
    recebida ou documento anexado põem a demanda em "Orçando".
    """
    orcando = (
        Q(aguardando_tipo=AguardandoTipo.FORNECEDOR)
        | Exists(PropostaFornecedor.objects.filter(demanda=OuterRef("pk")))
        | Exists(VinculoDocumentoTecnico.objects.filter(demanda=OuterRef("pk")))
    )
    return queryset.annotate(
        _etapa_da_compra=Case(
            When(orcando, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
    ).order_by("_etapa_da_compra", "criado_em")


def _base_da_listagem(request, condominios, filtros):
    """O universo visível já passado pelos filtros do formulário e pelo grupo.

    Filtro não é recorte de aba nem de chip: é o que a pessoa digitou ou
    escolheu. Fica separado para a lista e os contadores dos chips lerem a mesma
    base — assim o número do chip nunca discorda das linhas que ele mostra. O
    grupo entra depois, e não é filtro: é a porta por onde a lista é lida.
    """
    return _aplicar_grupo(_base_sem_grupo(request, condominios, filtros), request, filtros)


def _base_sem_grupo(request, condominios, filtros):
    """O universo visível já passado pelos filtros — sem o recorte de grupo.

    É a base que os contadores dos grupos consultam: para contar quantas obras
    ou quantas demandas de gestão existem, o recorte do grupo em vigor não pode
    estar aplicado.
    """
    queryset = Demanda.objects.filter(
        condominio__in=condominios, ativo=True
    ).select_related("condominio", "responsavel", "local", "equipamento").prefetch_related(
        "acompanhamentos", "projetos_vinculados__projeto"
    )

    if filtros.is_valid():
        dados = filtros.cleaned_data
        if dados["condominio"]:
            queryset = queryset.filter(condominio=dados["condominio"])
        if dados["status"]:
            queryset = queryset.filter(status=dados["status"])
        # A área separa o que acontece com o prédio do que se resolve no
        # escritório: é o primeiro recorte de quem quer só um dos dois lados.
        if dados["area"]:
            queryset = queryset.filter(area=dados["area"])
        if dados["prioridade"]:
            queryset = queryset.filter(prioridade=dados["prioridade"])
        if dados["local"]:
            queryset = queryset.filter(local=dados["local"])
        if dados["sem_local"]:
            queryset = queryset.filter(local__isnull=True)
        if dados["responsavel"]:
            queryset = queryset.filter(responsavel=dados["responsavel"])
        # A classificação entra como filtro pela mesma razão que o local: é o que
        # permite olhar só o que interessa naquele momento — o que está sem
        # equipamento, o que é infiltração, o que tem risco de segurança.
        if dados["equipamento"]:
            queryset = queryset.filter(equipamento=dados["equipamento"])
        if dados["projeto"]:
            queryset = queryset.filter(
                projetos_vinculados__projeto=dados["projeto"]
            ).distinct()
        if dados["tipo_problema"]:
            queryset = queryset.filter(tipo_problema=dados["tipo_problema"])
        if dados["impacto"]:
            queryset = queryset.filter(impacto=dados["impacto"])
        if dados["risco"]:
            queryset = queryset.filter(risco=dados["risco"])

        prazo = dados["prazo"]
        if prazo == "vencidas":
            queryset = queryset.vencidas()
        elif prazo == "hoje":
            queryset = queryset.vencendo_hoje()
        elif prazo == "proximas":
            queryset = queryset.proximas()
        elif prazo == "sem_prazo":
            queryset = queryset.sem_prazo()

        busca = dados["busca"]
        if busca:
            queryset = queryset.filter(
                Q(titulo__icontains=busca)
                | Q(descricao__icontains=busca)
                | Q(local__nome__icontains=busca)
                | Q(local_contexto__icontains=busca)
            )

        if dados["minhas"]:
            queryset = queryset.minhas(request.user)

    return queryset


def _demandas_com_projeto_vivo():
    """Os ids das demandas que ainda estão presas a uma obra de pé.

    O vínculo conta enquanto o projeto continua de pé. Um projeto cancelado
    deixa de segurar a demanda: ela volta à lista do dia a dia em vez de ficar
    escondida numa porta que não leva a nada. A demanda entregue ao plano fica
    de fora: ela vive na própria aba, com o projeto à vista, e não na porta
    "De obras" — que é o dia a dia da operação.
    """
    return (
        ProjetoDemanda.objects.exclude(projeto__status=StatusProjeto.CANCELADO)
        .exclude(demanda__sugestao_para_plano=True)
        .values("demanda_id")
    )


def _aplicar_grupo(queryset, request, filtros):
    """O recorte da porta por onde a lista está sendo lida.

    A lista de demandas mostra demanda. O que a obra acompanha e o que o
    escritório resolve têm porta própria — e é só por ela que aparecem. Quando a
    pessoa escolhe uma área ou um projeto no filtro, o grupo sai do caminho: o
    filtro é explícito, e a resposta tem que ser o recorte inteiro que ela pediu,
    não o cruzamento com a porta.
    """
    grupo = _grupo_da_listagem(request)
    com_obra = _demandas_com_projeto_vivo()
    if grupo == "obras":
        return queryset.filter(pk__in=com_obra).distinct()
    if grupo == "gestao":
        return queryset.filter(area=AreaDemanda.ADMINISTRATIVA)
    if filtros.is_valid() and (
        filtros.cleaned_data.get("area") or filtros.cleaned_data.get("projeto")
    ):
        return queryset
    return queryset.exclude(pk__in=com_obra).exclude(
        area=AreaDemanda.ADMINISTRATIVA
    )


def _grupo_da_listagem(request) -> str:
    """O grupo pedido no endereço, validado — ou vazio, sem nenhum."""
    grupo = (request.GET.get("grupo") or "").strip().lower()
    return grupo if grupo in GRUPOS_DA_LISTAGEM else ""


def _recorte_do_chip(queryset, chip):
    """O recorte que um filtro rápido aplica sobre a base visível.

    Cada chip reaproveita uma leitura que o domínio já sustenta: o atraso é o
    prazo ou a previsão vencidos, a espera é a demanda parada com fornecedor ou
    terceiro, a parada é o tempo sem atualização e o concluído é o que fechou
    neste mês. Nada nasce aqui — só a escolha de qual leitura mostrar.
    """
    hoje = timezone.localdate()
    if chip == "atrasadas":
        return (
            queryset.fora_do_plano()
            .abertas()
            .filter(Q(proximo_passo_ate__lt=hoje) | Q(previsao__lt=hoje))
        )
    if chip == "esperando":
        return queryset.fora_do_plano().abertas().filter(
            aguardando_tipo__in=(AguardandoTipo.FORNECEDOR, AguardandoTipo.TERCEIRO)
        )
    if chip == "paradas":
        limite = timezone.now() - timedelta(days=DIAS_PARA_ESTAR_PARADA)
        return queryset.fora_do_plano().abertas().filter(atualizado_em__lt=limite)
    if chip == "concluidas":
        inicio_mes = hoje.replace(day=1)
        return queryset.encerradas().filter(
            status=StatusDemanda.CONCLUIDA,
            concluido_em__date__gte=inicio_mes,
            concluido_em__date__lte=hoje,
        )
    if chip == "para_comprar":
        # As demandas marcadas como compra que ainda não foram concluídas nem
        # canceladas: é o que falta comprar. Reaproveita a leitura do domínio.
        return queryset.fora_do_plano().para_comprar()
    return queryset


def _chip_da_listagem(request) -> str:
    """O filtro rápido pedido no endereço, validado — ou vazio, sem nenhum."""
    chip = (request.GET.get("chip") or "").strip().lower()
    return chip if chip in CHIPS_DA_LISTAGEM else ""


def _chips_da_listagem(request, condominios, filtros, chip_ativo):
    """Os filtros rápidos com o número exato de linhas que cada um mostra.

    Cada contador sai da mesma base que a lista usa, com o mesmo recorte que o
    chip aplica — por isso o número nunca discorda do que aparece ao clicar. O
    chip ativo fica marcado e, clicado de novo, limpa o filtro. A aba de destino
    viaja no endereço, para "Concluídas no mês" abrir as concluídas.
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
                # O ativo aponta para a própria limpeza: clicar de novo tira o
                # filtro. Os demais aplicam o recorte e ajustam a aba.
                "url": _url_com(
                    request,
                    chip=None if ativo else chave,
                    aba=ABA_DO_CHIP.get(chave, ABA_PADRAO),
                    page=None,
                ),
            }
        )
    return chips


def _abas_da_listagem(request, condominios, filtros):
    """As abas da lista com o contador exato de cada recorte.

    São três fronteiras do domínio: a operação corrente ("Ativas"), o que já foi
    entregue ao plano do condomínio ("No plano") e o histórico encerrado
    ("Concluídas"). O número sai da mesma base que a lista usa — e com o mesmo
    recorte de cada aba —, para o contador nunca discordar das linhas.
    """
    base = _base_da_listagem(request, condominios, filtros)
    ativa = _aba_da_listagem(request)
    recortes = (
        ("ativas", "Ativas", base.fora_do_plano().abertas()),
        ("no_plano", "No plano", base.no_plano().abertas()),
        ("concluidas", "Concluídas", base.encerradas()),
    )
    return [
        {
            "chave": chave,
            "titulo": titulo,
            "total": queryset.count(),
            "ativo": chave == ativa,
            # Trocar de aba volta à primeira página e limpa o filtro rápido: o
            # recorte do chip não existe no outro lado da fronteira.
            "url": _url_com(request, aba=chave, chip=None, page=None),
        }
        for chave, titulo, queryset in recortes
    ]


def _chips_de_grupo(request, contagem_obras, contagem_gestao, contagem_avulsos):
    """As três portas que não são o dia a dia da lista.

    A lista mostra demanda; a obra, o escritório e o serviço avulso têm porta e
    contador próprios. Os dois primeiros filtram a mesma base por ``grupo``; o
    terceiro sai da lista de demandas e abre a lista de manutenções no recorte
    das corretivas que não vieram de demanda. O chip ativo, clicado de novo,
    limpa o recorte.
    """
    grupo = _grupo_da_listagem(request)
    avulsos = reverse("manutencoes:listagem") + "?tipo=corretiva&sem_demanda=1"
    return [
        {
            "titulo": "De obras",
            "icone": "bx-briefcase-alt-2",
            "tom": "muted",
            "total": contagem_obras,
            "ativo": grupo == "obras",
            "url": _url_com(
                request,
                grupo=None if grupo == "obras" else "obras",
                chip=None,
                page=None,
            ),
        },
        {
            "titulo": "Gestão",
            "icone": "bx-buildings",
            "tom": "muted",
            "total": contagem_gestao,
            "ativo": grupo == "gestao",
            "url": _url_com(
                request,
                grupo=None if grupo == "gestao" else "gestao",
                chip=None,
                page=None,
            ),
        },
        {
            "titulo": "Serviços avulsos",
            "icone": "bx-wrench",
            "tom": "muted",
            "total": contagem_avulsos,
            "ativo": False,
            "url": avulsos,
        },
    ]


# -- Recorte, ordenação e endereços da listagem --------------------------------


def _aba_da_listagem(request) -> str:
    """A aba pedida, validada — ou a operacional, quando não dá para ler."""
    aba = (request.GET.get("aba") or "").strip().lower()
    return aba if aba in ABAS_DA_LISTAGEM else ABA_PADRAO


def _ordenacao_pedida(request):
    """A coluna e a direção pedidas no endereço, já passadas pela whitelist.

    Só uma chave conhecida vira ordenação. Qualquer outra coisa — nome
    inventado, tentativa de escrever expressão — é ignorada, e a lista volta à
    ordem padrão. O valor bruto do endereço nunca chega ao `order_by`.
    """
    bruto = (request.GET.get("ordenar") or "").strip()
    if not bruto:
        return "", False
    desce = bruto.startswith("-")
    chave = bruto[1:] if desce else bruto
    if chave not in EXPRESSAO_DA_ORDEM:
        return "", False
    return chave, desce


def _expressao_da_situacao():
    """A situação na ordem do ciclo, para a coluna ordenar como a operação lê."""
    return Case(
        *[
            When(status=valor, then=Value(indice))
            for indice, valor in enumerate(ORDEM_DOS_STATUS)
        ],
        default=Value(len(ORDEM_DOS_STATUS)),
        output_field=IntegerField(),
    )


def _ordenar(queryset, aba, chave, desce):
    """Devolve o queryset na ordem pedida — ou na padrão, quando não há pedido."""
    if not chave:
        if aba == "concluidas":
            # O que fechou por último vem primeiro. Canceladas não têm data de
            # conclusão: entram depois, pela data em que foram canceladas, e o
            # registro antigo ainda desempata pela criação — nunca uma ordem
            # indefinida.
            return queryset.order_by(
                F("concluido_em").desc(nulls_last=True),
                F("cancelado_em").desc(nulls_last=True),
                "-criado_em",
            )
        return queryset.na_ordem_de_atencao()

    if chave == "prioridade":
        queryset = queryset.annotate(_peso_da_prioridade=peso_da_prioridade())
    elif chave == "status":
        queryset = queryset.annotate(_ordem_da_situacao=_expressao_da_situacao())

    campo = EXPRESSAO_DA_ORDEM[chave]
    expressao = F(campo)
    if campo in COLUNAS_QUE_ADMITEM_VAZIO:
        ordem = expressao.desc(nulls_last=True) if desce else expressao.asc(nulls_last=True)
    else:
        ordem = expressao.desc() if desce else expressao.asc()
    return queryset.order_by(ordem, "-criado_em")


def _url_com(request, **trocas) -> str:
    """O endereço atual com alguns parâmetros trocados, o resto preservado.

    É o que mantém busca, aba e ordenação juntas: mexer em uma não apaga as
    outras. Um valor `None` remove o parâmetro — é assim que voltar à primeira
    página não deixa `page` para trás.
    """
    parametros = request.GET.copy()
    for chave, valor in trocas.items():
        if valor is None:
            parametros.pop(chave, None)
        else:
            parametros[chave] = valor
    consulta = parametros.urlencode()
    return f"{request.path}?{consulta}" if consulta else request.path


def _cabecalhos_ordenaveis(request, chave, desce):
    """Cada coluna ordenável com o endereço do próximo clique e o sinal atual.

    O sinal só aparece na coluna que está ordenando. Clicar de novo nela inverte
    a direção; clicar em outra começa pela direção natural daquela coluna. O
    endereço de cada clique preserva busca e aba, e volta para a primeira página.
    """
    cabecalhos = {}
    for campo, _rotulo in COLUNAS_ORDENAVEIS:
        ativo = campo == chave
        proximo_desce = (not desce) if ativo else PRIMEIRA_DIRECAO_DESCE.get(campo, False)
        proximo = f"-{campo}" if proximo_desce else campo
        cabecalhos[campo] = {
            "url": _url_com(request, ordenar=proximo, page=None),
            "indicador": ("↓" if desce else "↑") if ativo else "",
            "aria": ("descending" if desce else "ascending") if ativo else "none",
            "ativo": ativo,
        }
    return cabecalhos


# -- Tradução para a tela -------------------------------------------------------


def _iniciais_da_demanda(demanda):
    """O que o formulário já deve trazer quando a demanda é aberta para edição."""
    return {
        "relato": demanda.descricao,
        "titulo": demanda.titulo,
        "descricao": demanda.descricao,
        # O peso atual vem selecionado: editar mostra o que a demanda vale hoje
        # e deixa quem tem permissão mudá-lo como qualquer outro campo.
        "prioridade": demanda.prioridade,
        "responsavel": demanda.responsavel_id,
        "solicitante": demanda.solicitante_id,
        "prazo": demanda.prazo,
        "proximo_passo": demanda.proximo_passo,
        "local": demanda.local_id,
        # O lugar é perguntado como busca: aparece o nome do cadastro e, quando
        # é tudo o que se sabe, o texto que ficou guardado do lugar.
        "local_texto": demanda.local_para_exibir,
        "equipamento": demanda.equipamento_id,
        "tipo_problema": demanda.tipo_problema or "",
        "impacto": demanda.impacto or "",
        "risco": demanda.risco or "",
        # Os lugares que a demanda alcança, quando alcança mais de um. O campo
        # simples continua sendo o primeiro; aqui vêm todos, para a edição
        # mostrar o conjunto inteiro.
        "alvos": chaves_dos_lugares(
            [alvo.lugar for alvo in demanda.alvos.all()]
        ),
    }


def _sugestao_de_ligacao(demanda) -> dict | None:
    """O lugar e o equipamento que o cadastro ligaria a esta demanda, se faltam.

    Só existe quando a demanda não tem nenhum dos dois — o caso em que a ligação
    automática ajuda a corrigir. Quem preenche está corrigindo o cadastro, e a
    sugestão é um atalho; [usar] só completa os campos, nada é gravado sozinho.
    """
    if demanda.local_id or demanda.equipamento_id:
        return None
    if not demanda.condominio_id:
        return None

    from apps.cadastros.ligacoes import sugerir_local_equipamento

    sugestao = sugerir_local_equipamento(
        demanda.condominio, f"{demanda.titulo} {demanda.descricao}"
    )
    if sugestao.local is None and sugestao.equipamento is None:
        return None
    return {
        "local": sugestao.local.nome if sugestao.local else "",
        "local_id": str(sugestao.local.pk) if sugestao.local else "",
        "equipamento": sugestao.equipamento.nome if sugestao.equipamento else "",
        "equipamento_id": str(sugestao.equipamento.pk) if sugestao.equipamento else "",
        "motivo": sugestao.motivo,
    }


def _etapa_do_registro_invalida(etapa: str) -> str:
    if etapa == "informacoes":
        return "informacoes"
    return "descricao"


def _formulario_da_informacao(formulario, condominios, usuario):
    """Monta a etapa de informações com o que o relato já sustentou."""
    dados = formulario.cleaned_data
    leitura = formulario.leitura

    responsavel = dados.get("responsavel") or formulario.responsavel_sugerido(usuario)
    local = dados.get("local") or leitura.local
    local_texto = dados.get("local_texto") or (local.nome if local else "")

    # O atalho dos andares: quando o relato cita uma lista ou um intervalo de
    # andares — "pintar os andares 1º ao 4º" —, a multi-seleção já abre com eles
    # marcados, para a gestão conferir em vez de escolher um por um.
    alvos = chaves_dos_lugares(dados.get("alvos"))
    if not alvos:
        alvos = chaves_dos_lugares(
            locais_do_relato(dados.get("relato"), dados["condominio"])
        )

    # O chip da compra abre marcado quando a linguagem da demanda sustenta a
    # leitura: quem registra confirma ou desfaz, nunca começa do zero.
    tipo = dados.get("tipo_problema")
    natureza = TipoProblema(tipo).label if tipo else ""
    e_compra_sugerida = parece_compra(dados["titulo"], natureza)

    return DemandaForm(
        condominios=condominios,
        initial={
            "condominio": dados["condominio"].pk,
            "relato": dados.get("relato") or "",
            "titulo": dados["titulo"],
            "descricao": dados.get("descricao") or "",
            # O peso chega calculado pela regra do domínio. A etapa já abre com
            # ele selecionado — a correção de quem tem permissão é o que muda
            # esse valor —, e é ele que segue adiante se ninguém tocar no campo.
            "prioridade": dados.get("prioridade") or leitura.prioridade,
            "responsavel": getattr(responsavel, "pk", None),
            "solicitante": getattr(dados.get("solicitante"), "pk", None),
            "prazo": dados.get("prazo"),
            "local": getattr(local, "pk", None),
            "local_texto": local_texto,
            # O que a leitura sustentou já vem escolhido, para a gestão conferir
            # em vez de preencher: o equipamento quando o cadastro o confirmou e
            # a classificação quando o relato a sustentou. O que ficou em aberto
            # continua em branco.
            "equipamento": getattr(dados.get("equipamento"), "pk", None),
            "tipo_problema": dados.get("tipo_problema") or "",
            "impacto": dados.get("impacto") or "",
            "risco": dados.get("risco") or "",
            # A marca da compra abre pelo que a linguagem sustentou; os detalhes
            # ficam em branco até quem registra os informar.
            "e_compra": e_compra_sugerida,
            "o_que_comprar": dados.get("o_que_comprar") or "",
            "quantidade": dados.get("quantidade") or "",
            "valor_estimado": dados.get("valor_estimado"),
            # Os lugares que o relato alcança — um só, ou vários andares — já
            # chegam marcados na multi-seleção.
            "alvos": alvos,
            # A área e o assunto administrativo atravessam as etapas sem
            # reabertura: o que a leitura fechou segue adiante e chega inteiro
            # ao registro.
            "area": dados.get("area") or "",
            "tipo_administrativo": dados.get("tipo_administrativo") or "",
        },
    )


def _resumo_da_revisao(formulario):
    """Mantido por compatibilidade com leituras antigas de contexto."""
    return _resumo_do_registro(formulario, None)


def _formulario_da_revisao(formulario, condominios, usuario):
    """Congela os dados finais para a etapa de revisão."""
    dados = formulario.cleaned_data
    leitura = formulario.leitura
    responsavel = dados.get("responsavel") or formulario.responsavel_sugerido(usuario)
    local = dados.get("local") or leitura.local
    local_texto = dados.get("local_texto") or (local.nome if local else "")
    return DemandaForm(
        condominios=condominios,
        initial={
            "condominio": dados["condominio"].pk,
            "relato": dados.get("relato") or "",
            "titulo": dados.get("titulo") or leitura.assunto,
            "descricao": dados.get("descricao") or "",
            # O peso calculado na etapa anterior atravessa a revisão sem ser
            # reaberto: a tela mostra o que será gravado, e o campo segue oculto
            # para chegar inteiro ao registro.
            "prioridade": dados.get("prioridade") or leitura.prioridade,
            "responsavel": getattr(responsavel, "pk", None),
            "solicitante": getattr(dados.get("solicitante"), "pk", None),
            "prazo": dados.get("prazo"),
            "local": getattr(local, "pk", None),
            "local_texto": local_texto,
            # A revisão não reabre a classificação: ela mostra o que foi
            # confirmado e o leva adiante sem perguntar de novo.
            "equipamento": getattr(dados.get("equipamento"), "pk", None),
            "tipo_problema": dados.get("tipo_problema") or "",
            "impacto": dados.get("impacto") or "",
            "risco": dados.get("risco") or "",
            # A marca e os detalhes da compra atravessam a revisão ocultos: o que
            # a etapa anterior confirmou é o que será gravado.
            "e_compra": bool(dados.get("e_compra")),
            "o_que_comprar": dados.get("o_que_comprar") or "",
            "quantidade": dados.get("quantidade") or "",
            "valor_estimado": dados.get("valor_estimado"),
            "alvos": chaves_dos_lugares(dados.get("alvos")),
            "area": dados.get("area") or "",
            "tipo_administrativo": dados.get("tipo_administrativo") or "",
        },
    )


# A classificação que a leitura sustenta e que a tela mostra como proposta, com
# o rótulo humano do campo e o vocabulário que o traduz. A área derivada do local
# não entra aqui: ela é derivada do tipo do local e aparece junto do lugar, onde
# é lida. A recorrência também não: é leitura do histórico, não classificação da
# demanda. O assunto administrativo entra porque é o que distingue a demanda de
# escritório — e é isso que a revisão precisa mostrar quando é o caso.
CLASSIFICACAO_PARA_TELA = (
    ("equipamento", "Equipamento", None),
    ("tipo_problema", "Tipo de problema", TipoProblema),
    ("tipo_administrativo", "Assunto administrativo", TipoAdministrativo),
    ("impacto", "Impacto", ImpactoDemanda),
    ("risco", "Risco", RiscoDemanda),
)


def _proposta_para_tela(proposta, escolhas=None, sem_proposta: str = "") -> dict:
    """Uma proposta da leitura como ela aparece ao lado do campo que sugeriu.

    Quando a leitura não sustentou nada, o que se mostra é a ausência — dita em
    linguagem humana —, e não um valor inventado.
    """
    if not proposta.existe:
        return {"valor": "", "origem": sem_proposta, "motivo": ""}
    return {
        "valor": escolhas(proposta.valor).label if escolhas else proposta.valor,
        "origem": OrigemSugestao(proposta.origem).label,
        "motivo": proposta.motivo,
    }


def _classificacao_identificada(leitura):
    """O que a leitura do relato identificou, com a origem de cada campo.

    Só entra o que ela sustentou de fato: campo sem proposta não vira linha
    vazia, e a tela não mostra o que não há. A origem acompanha cada item
    porque é ela que diz se aquilo veio do relato, do cadastro ou do histórico.
    """
    sugestoes = leitura.sugestoes
    itens = []
    for campo, rotulo, escolhas in CLASSIFICACAO_PARA_TELA:
        proposta = sugestoes[campo]
        if not proposta.existe:
            continue
        itens.append(
            {
                "rotulo": rotulo,
                "valor": escolhas(proposta.valor).label if escolhas else proposta.valor,
                "origem": OrigemSugestao(proposta.origem).label,
                "motivo": proposta.motivo,
            }
        )
    return itens


def _origem_do_prazo(prazo, leitura) -> str:
    """De onde veio a data prevista, na linguagem humana que a tela mostra.

    A data que é a mesma que a política derivou é regra; qualquer outra que
    esteja preenchida foi decidida por quem registrou. Não há terceiro caso: a
    leitura do relato não cria data.
    """
    if not prazo:
        return "Não identificado"
    if prazo == leitura.prazo:
        return "Derivado por regra"
    return "Definido por quem registrou"


def _sugestoes_para_tela(formulario, usuario):
    """O que a etapa de informações apresenta, já em linguagem humana.

    A etapa existe para revisar e corrigir, não para classificar: por isso ela
    traz o resultado da leitura montado — assunto, lugar e tipo de problema,
    prazo e responsável —, e o ajuste fica atrás de uma ação discreta. O peso
    também é calculado pelo motor e aparece como valor, sem rótulo de
    procedência. Cada campo guarda o motivo do domínio, para quem quiser saber
    de onde aquilo veio; a tela mostra o motivo onde ele ajuda, e não em cada
    linha.
    """
    leitura = formulario.leitura
    dados = formulario.cleaned_data
    responsavel = dados.get("responsavel") or formulario.responsavel_sugerido(usuario)
    prioridade = dados.get("prioridade") or ""
    propostas = leitura.sugestoes
    # A marca "fora de uso" pode nascer já ligada: quando o relato diz que algo
    # não pode ser usado E há equipamento ou lugar para apontar, o chip abre
    # marcado, para a gestão confirmar — ou desligar com um toque. A demanda de
    # compra nunca nasce assim: comprar não põe nada fora de uso.
    tipo = dados.get("tipo_problema")
    natureza = TipoProblema(tipo).label if tipo else ""
    e_compra_sugerida = parece_compra(dados.get("titulo") or "", natureza)
    tem_alvo = bool(
        dados.get("equipamento") or dados.get("local") or dados.get("local_texto")
    )
    texto_do_relato = " ".join(
        filter(None, (dados.get("titulo"), dados.get("descricao"), dados.get("relato")))
    )
    return {
        "assunto": {"valor": dados.get("titulo") or leitura.assunto},
        "fora_de_uso": {
            "proposto": bool(
                not e_compra_sugerida
                and tem_alvo
                and parece_fora_de_uso(texto_do_relato)
            ),
        },
        "local": {
            "valor": leitura.local.nome if leitura.local else dados.get("local_texto") or "",
            # Por que o lugar foi ligado ao relato, quando quem o encontrou foi a
            # ligação automática do cadastro. A tela mostra em texto pequeno.
            "motivo": leitura.motivo_da_ligacao,
        },
        # A área não é campo: é a leitura do tipo do lugar onde o problema está.
        # Vem pronta do backend, e some quando o cadastro não a sustenta.
        "area": _proposta_para_tela(propostas["area"]),
        "equipamento": _proposta_para_tela(propostas["equipamento"]),
        "tipo_problema": _proposta_para_tela(propostas["tipo_problema"], TipoProblema),
        "impacto": _proposta_para_tela(propostas["impacto"], ImpactoDemanda),
        "risco": _proposta_para_tela(propostas["risco"], RiscoDemanda),
        # O peso é calculado pelo motor e a tela mostra o valor operacional — o
        # que foi escolhido, quando há correção, e o que a regra sustentou
        # quando não há. Nada aqui diz de onde veio: a procedência fica guardada
        # para auditoria e não vira rótulo na tela.
        "prioridade": {
            "valor": PrioridadeDemanda(
                prioridade or leitura.prioridade
            ).label,
        },
        "prazo": {
            "valor": _prazo_por_extenso(dados.get("prazo")) if dados.get("prazo") else "",
            "texto": _prazo_da_sintese(dados.get("prazo"), leitura),
            "origem": _origem_do_prazo(dados.get("prazo"), leitura),
            "motivo": leitura.motivo_do_prazo if dados.get("prazo") == leitura.prazo else "",
        },
        "responsavel": {"valor": _nome_de(responsavel)},
        # A classificação, campo a campo, e a pergunta que o relato deixou em
        # aberto — no máximo uma. Quando nada ficou ambíguo, ela vem vazia e a
        # tela não pergunta nada.
        "identificados": _classificacao_identificada(leitura),
        "pergunta": leitura.pergunta,
    }


def _resumo_do_registro(formulario, usuario):
    """Resumo final do registro antes de persistir a demanda."""
    dados = formulario.cleaned_data
    leitura = formulario.leitura
    responsavel = dados.get("responsavel") or formulario.responsavel_sugerido(usuario)
    prioridade = dados.get("prioridade") or ""
    return {
        "referencia": _referencia_visual_temporaria(dados["condominio"], dados.get("titulo") or leitura.assunto),
        "assunto": dados.get("titulo") or leitura.assunto,
        "descricao_original": dados.get("descricao") or dados.get("relato") or "",
        "local": dados.get("local").nome if dados.get("local") else dados.get("local_texto") or "Sem local definido",
        # Quando a demanda alcança vários lugares, a revisão mostra a lista
        # inteira — e não só o primeiro, que é o que a linha do local já diz.
        "lugares": [lugar.nome for lugar in dados.get("alvos") or []],
        # O peso chega calculado pelo motor — ou corrigido por quem registra.
        # A revisão mostra o valor operacional e só ele: a procedência fica
        # guardada para auditoria e não vira rótulo na tela.
        "prioridade": {
            "valor": PrioridadeDemanda(
                prioridade or leitura.prioridade
            ).label,
        },
        "prazo": {
            "valor": _prazo_por_extenso(dados.get("prazo")),
            "origem": (
                _origem_do_prazo(dados.get("prazo"), leitura)
                if dados.get("prazo")
                else "Sem prazo definido"
            ),
        },
        # A mesma classificação que a etapa anterior mostrou: quem revisa
        # confere o que o EITHRA identificou antes de registrar, e não descobre
        # depois. Campo sem proposta não vira linha vazia.
        "identificados": _classificacao_identificada(leitura),
        "responsavel": _nome_de(responsavel),
        "situacao_inicial": StatusDemanda.ABERTA.label,
        "origem": OrigemDemanda.MANUAL.label,
        "registrado_por": _nome_de(usuario),
        "registrado_em": _momento_por_extenso(timezone.now(), timezone.localdate()),
    }


def _dias_aberta(demanda, hoje) -> str:
    """Há quantos dias a demanda está aberta, na linguagem da tela."""
    dias = (hoje - timezone.localtime(demanda.criado_em).date()).days
    if dias <= 0:
        return "aberta hoje"
    if dias == 1:
        return "aberta há 1 dia"
    return f"aberta há {dias} dias"


def _parecidas_para_tela(formulario):
    """As demandas abertas que a revisão oferece para juntar este relato.

    O casamento é do domínio — mesmo lugar e mesma natureza, sem IA. Aqui só se
    monta o que a tela precisa para perguntar: o assunto, há quanto tempo está
    aberta e o identificador que o botão "É a mesma" envia. Nada é agrupado sem
    o toque de quem registra.
    """
    dados = formulario.cleaned_data
    leitura = formulario.leitura
    local = dados.get("local") or leitura.local
    hoje = timezone.localdate()
    return [
        {
            "id": str(demanda.pk),
            "titulo": demanda.titulo,
            "aberta": _dias_aberta(demanda, hoje),
        }
        for demanda in demandas_parecidas(
            condominio=dados["condominio"],
            local=local,
            tipo_problema=dados.get("tipo_problema") or "",
            titulo=dados.get("titulo") or leitura.assunto,
        )
    ]


def _juntar_pedido_a_demanda(request, formulario, alvo_pk):
    """Junta o relato desta tela a uma demanda já aberta, sem criar outra.

    O alvo é conferido contra os condomínios que esta pessoa acompanha — o
    endereço nunca decide por ela — e precisa continuar aberto: juntar a uma
    demanda encerrada seria esconder a queixa. Sem alvo válido, é erro de
    domínio, e a revisão volta com a frase do ocorrido.
    """
    condominios = _condominios_para_ver(request)
    try:
        alvo = Demanda.objects.filter(condominio__in=condominios).abertas().get(pk=alvo_pk)
    except (Demanda.DoesNotExist, ValidationError, ValueError, TypeError):
        raise ErroDeDemanda("A demanda escolhida não está mais aberta para juntar.")

    dados = formulario.cleaned_data
    agrupar_pedido(
        demanda=alvo,
        usuario=request.user,
        relato=dados.get("descricao") or dados.get("relato") or dados.get("titulo"),
        solicitante=dados.get("solicitante"),
    )
    return alvo


def _fornecedores_sugeridos_da_demanda(demanda):
    """Os fornecedores que mais aparecem nas compras do condomínio.

    No modal curto da compra sem nota, eles viram chips de um toque: quem já
    comprou daquele fornecedor não precisa procurá-lo na lista.
    """
    return list(
        Fornecedor.objects.filter(
            condominio=demanda.condominio, ativo=True, compras__isnull=False
        )
        .annotate(vezes=Count("compras"))
        .order_by("-vezes", "nome_razao_social")[:3]
    )


def _manutencao_da_demanda(demanda):
    """A manutenção em andamento gerada por esta demanda, se houver alguma.

    Só a que continua aberta interessa ao próximo passo: a que já terminou é
    passado da demanda, e o histórico dela já conta essa parte.
    """
    return demanda.manutencoes_geradas.abertas().order_by("-criado_em").first()


def _servicos_para_tela(demanda):
    """Os serviços que esta demanda abriu, do mais recente para o mais antigo.

    A manutenção é do módulo dela — quem executa, confere e conclui continua lá.
    Aqui ela entra como serviço da demanda: o que ficou combinado, com quem, em
    que pé está, quanto custou e o que saiu do estoque para ela. As ações
    apontam para a tela do serviço, já aberta na janela certa.
    """
    from apps.estoque.models import MovimentacaoEstoque

    saida = []
    for manutencao in demanda.manutencoes_geradas.select_related("fornecedor").order_by(
        "-criado_em"
    ):
        fornecedor = manutencao.fornecedor
        saida.append(
            {
                "pk": manutencao.pk,
                "titulo": manutencao.titulo,
                "fornecedor": (
                    fornecedor.nome_fantasia or fornecedor.nome_razao_social
                    if fornecedor
                    else ""
                ),
                "situacao": manutencao.get_status_display(),
                "aberta": manutencao.status not in SITUACOES_ENCERRADAS,
                "custo_previsto": manutencao.custo_previsto,
                "custo_real": manutencao.custo_real,
                "execucao": manutencao.data_execucao,
                "conferencia": (
                    manutencao.get_status_conferencia_display()
                    if manutencao.exige_conferencia
                    else ""
                ),
                "materiais": list(
                    MovimentacaoEstoque.objects.filter(manutencao=manutencao)
                    .select_related("item")
                    .values_list("item__nome", "quantidade")[:10]
                ),
                "url": reverse("manutencoes:detalhe", args=[manutencao.pk]),
            }
        )
    return saida


def _servico_pendente_de_conferencia(demanda):
    """O serviço corretivo aberto que ainda deve conferência, se houver algum.

    É o que trava a conclusão da demanda: enquanto a conferência não for
    aprovada, o encerramento espera por quem confere. A mesma leitura alimenta o
    aviso da janela de conclusão e a recusa do POST.
    """
    return next(
        (
            servico
            for servico in demanda.manutencoes_geradas.abertas().filter(
                tipo=TipoManutencao.CORRETIVA
            )
            if servico.exige_conferencia
            and servico.status_conferencia != StatusConferencia.APROVADA
        ),
        None,
    )


def _conclusao_sugerida_pela_manutencao(demanda) -> bool:
    """Se o serviço que a demanda gerou terminou sem deixar nada em andamento.

    A manutenção vinculada teve desfecho e nenhuma outra continua aberta: é o
    que sustenta sugerir a conclusão da demanda na próxima atualização. A
    sugestão nunca decide sozinha — quem confirma é quem registrou.
    """
    geradas = demanda.manutencoes_geradas
    return geradas.exists() and not geradas.abertas().exists()


def _proximo_passo(demanda, usuario, manutencao):
    """A próxima ação que faz sentido para esta demanda, uma só.

    Quando já existe manutenção em andamento, o passo é acompanhar o que foi
    criado — é o desdobramento real da necessidade, e o único caso em que a
    tela empurra para frente. Sem manutenção, não há um passo único que sirva a
    toda demanda: a ação principal é o que a operação está fazendo agora (o
    ``next_action``) ou registrar o que aconteceu. Criar manutenção deixa de ser
    caminho universal e passa às demais ações, oferecida só quando o fluxo a
    sustenta.
    """
    if demanda.esta_encerrada:
        return None

    if manutencao is not None:
        return {
            "label": "Acompanhar manutenção",
            "detalhe": manutencao.get_status_display(),
            "icon": "bx-wrench",
            "url": reverse("manutencoes:detalhe", args=[manutencao.pk]),
        }

    return None


# As situações raras que continuam no menu de três pontos. "Andando" e as esperas
# passaram a ter botão próprio na janela do relato; concluir tem o ícone do dia a
# dia. O que sobra no menu é o que se faz de vez em quando — cancelar uma demanda
# ou devolvê-la à operação —, e cada item leva ao formulário na ação escolhida.
SITUACOES_RARAS_NO_MENU = frozenset({StatusDemanda.CANCELADA, StatusDemanda.ABERTA})


def _mais_acoes_da_demanda(demanda, usuario, permitidos, manutencao):
    """Ações secundárias do detalhe, preservando permissões do backend.

    Registrar uma atualização e adicionar evidência são as ações do dia a dia e
    já aparecem à vista — repeti-las aqui seria ruído; concluir também tem ícone
    próprio, e por isso não se repete. O que vive neste menu é o que se faz de
    vez em quando: criar a manutenção que leva o problema para quem executa,
    avisar os moradores, editar o conteúdo e cancelar a demanda. Cada item abre a
    janela que a tela já oferece: mover a situação é o mesmo formulário de
    atualização, aberto já na ação escolhida.
    """
    acoes = []
    destino = reverse("demandas:detalhe", args=[demanda.pk])

    # Criar manutenção não é o caminho universal da demanda: aparece aqui quando
    # o fluxo a sustenta — pessoa autorizada e nenhuma manutenção já em curso.
    if (
        not demanda.esta_encerrada
        and manutencao is None
        and pode_criar_manutencao(usuario, demanda.condominio)
    ):
        acoes.append(
            {
                "label": "Criar manutenção",
                "icon": "bx-wrench",
                "url": f"{reverse('manutencoes:listagem')}?demanda={demanda.pk}",
            }
        )

    # Registrar a compra que a demanda pediu: o modal curto abre no próprio
    # detalhe, começando pela nota. Aparece para quem pode abrir compra no
    # condomínio, logo depois de criar manutenção.
    if pode_criar_compra(usuario, demanda.condominio):
        acoes.append(
            {
                "label": "Registrar compra",
                "icon": "bx-cart",
                "url": f"{destino}?abrir=compra",
            }
        )

    # Comunicar aos moradores é uma capacidade transversal: a demanda é a origem,
    # e quem responde pelo condomínio é quem escreve o aviso. O comunicado nasce
    # apontando para esta demanda, e os dados dela continuam sendo dela.
    if pode_criar_comunicacao(usuario, demanda.condominio):
        acoes.append(
            {
                "label": "Gerar comunicado",
                "icon": "bx-broadcast",
                "url": f"{reverse('comunicacao:criar')}?demanda={demanda.pk}",
            }
        )
        acoes.append(
            {
                "label": "Criar aviso programado",
                "icon": "bx-calendar-event",
                "url": f"{reverse('comunicacao:criar')}?aviso=1&demanda={demanda.pk}",
            }
        )

    if pode_editar_demanda(usuario, demanda):
        acoes.append(
            {
                "label": "Editar demanda",
                "icon": "bx-pencil",
                "url": f"{destino}?abrir=editar",
            }
        )
        # A ponte com a assembleia: quem opera escolhe o assunto curto, e a
        # demanda sai da lista ativa — sem o texto livre nem a unidade de quem
        # pediu. De volta, ela retorna à operação. Nada é apagado: o histórico
        # guarda os dois sentidos.
        if demanda.sugestao_para_plano:
            acoes.append(
                {
                    "label": "Voltar para ativas",
                    "icon": "bx-undo",
                    "tipo": "post",
                    "url": reverse("demandas:voltar_para_ativas", args=[demanda.pk]),
                }
            )
        else:
            acoes.append(
                {
                    "label": "Sugerir para o plano do condomínio",
                    "icon": "bx-list-plus",
                    "url": f"{destino}?abrir=sugerir",
                }
            )

    # Fora de uso é uma marca explícita de quem responde pela demanda: diz que o
    # equipamento ou o lugar não pode ser usado — e o mesmo item desliga. Some
    # quando a demanda já encerrou, porque aí ela sai da lista sozinha.
    if pode_editar_demanda(usuario, demanda) and not demanda.esta_encerrada:
        if demanda.fora_de_uso:
            acoes.append(
                {
                    "label": "Voltou a funcionar",
                    "icon": "bx-check-circle",
                    "tipo": "post",
                    "url": reverse(
                        "demandas:definir_fora_de_uso", args=[demanda.pk]
                    ),
                }
            )
        else:
            acoes.append(
                {
                    "label": "Marcar fora de uso",
                    "icon": "bx-block",
                    "tipo": "post",
                    "url": reverse(
                        "demandas:definir_fora_de_uso", args=[demanda.pk]
                    ),
                }
            )

    # Só a situação rara sobra no menu, pelas mesmas ações que a pessoa alcança —
    # a lista é a do domínio, não uma segunda régua escrita aqui. O ícone é o da
    # situação que cada ação produz, para o menu falar a mesma língua da tela.
    for situacao, verbo in acoes_de_status(permitidos, demanda):
        if situacao not in SITUACOES_RARAS_NO_MENU:
            continue
        acoes.append(
            {
                "label": verbo,
                "icon": ICONE_DA_SITUACAO.get(situacao, "bx-circle"),
                "url": f"{destino}?abrir=atualizar&aba=visao_geral&acao={situacao}",
            }
        )
    return acoes


# As situações que a barra rápida oferece como chips: começar, esperar e
# encerrar. Cancelar e reabrir continuam no menu de sempre — são raras.
ROTULO_DA_SITUACAO_RAPIDA = {
    StatusDemanda.EM_ANDAMENTO: "Em andamento",
    StatusDemanda.AGUARDANDO: "Aguardando",
    StatusDemanda.CONCLUIDA: "Concluir",
}
SITUACOES_RAPIDAS = tuple(ROTULO_DA_SITUACAO_RAPIDA)

# A régua das sugestões — regras, não leitura de IA: quantos dias parada fazem
# a demanda pedir notícia, e quanto tempo esperando faz valer a cobrança.
DIAS_SEM_MOVIMENTO = 7
DIAS_ESPERANDO = 15


def _dias_desde_o_ultimo_movimento(demanda) -> int:
    """Há quantos dias a demanda não se move (ou desde que foi criada)."""
    evento = demanda.ultima_movimentacao
    momento = evento.data_hora if evento is not None else demanda.criado_em
    return max(0, (timezone.now() - momento).days)


def _situacoes_rapidas(permitidos, demanda) -> list[dict]:
    """Os chips de situação da barra rápida, na ordem do dia a dia."""
    if demanda.esta_encerrada:
        return []
    alcancaveis = {situacao for situacao, _ in acoes_de_status(permitidos, demanda)}
    return [
        {
            "valor": situacao,
            "rotulo": ROTULO_DA_SITUACAO_RAPIDA[situacao],
            "icone": ICONE_DA_SITUACAO.get(situacao, "bx-circle"),
            # Concluir não muda a situação de imediato: pede só a confirmação e o
            # anexo opcional, na janela de sempre.
            "conclui": situacao == StatusDemanda.CONCLUIDA,
        }
        for situacao in SITUACOES_RAPIDAS
        if situacao in alcancaveis
    ]


def _sugestoes_do_momento(
    request, demanda, permitidos, *, tem_evidencias, pode_observar
) -> list[dict]:
    """Até três atalhos por regra — sem IA —, conforme o estado da demanda.

    A ordem é a da urgência do que falta: assumir quem não tem dono, cobrar quem
    espera há tempo, dar notícia de uma demanda parada, anexar o orçamento do
    fornecedor e, por fim, concluir o que já anda. Cada sugestão é uma ação só.
    """
    if demanda.esta_encerrada:
        return []

    destino = reverse("demandas:detalhe", args=[demanda.pk])
    dias = _dias_desde_o_ultimo_movimento(demanda)
    sugestoes = []

    if (
        pode_observar
        and demanda.responsavel_id is None
        and _pessoa_do_alvo(request.user, demanda, "eu") is not None
    ):
        sugestoes.append(
            {
                "rotulo": "Assumir",
                "icone": "bx-user-plus",
                "tipo": "post",
                "valor": "eu",
                "url": reverse("demandas:mudar_responsavel", args=[demanda.pk]),
            }
        )

    if (
        pode_observar
        and demanda.status == StatusDemanda.AGUARDANDO
        and dias > DIAS_ESPERANDO
    ):
        sugestoes.append(
            {
                "rotulo": "Cobrar",
                "icone": "bx-time-five",
                "tipo": "link",
                "url": f"{destino}?abrir=atualizar&aba=visao_geral&rascunho="
                f"{quote('Cobrado em ' + timezone.localdate().strftime('%d/%m'))}",
            }
        )

    if pode_observar and dias > DIAS_SEM_MOVIMENTO:
        sugestoes.append(
            {
                "rotulo": "Dar notícia",
                "icone": "bx-message-rounded-dots",
                "tipo": "link",
                "url": f"{destino}?abrir=atualizar&aba=visao_geral",
            }
        )

    if (
        pode_observar
        and demanda.aguardando_tipo == AguardandoTipo.FORNECEDOR
        and not tem_evidencias
    ):
        sugestoes.append(
            {
                "rotulo": "Anexar orçamento",
                "icone": "bx-paperclip",
                "tipo": "modal",
                "modal": "#adicionar-evidencia",
            }
        )

    if pode_observar and StatusDemanda.CONCLUIDA in permitidos:
        sugestoes.append(
            {
                "rotulo": "Concluir",
                "icone": "bx-check-circle",
                "tipo": "modal",
                "modal": "#concluir-demanda",
            }
        )

    return sugestoes[:3]


def _acoes_rapidas(
    request, demanda, permitidos, *, tem_evidencias, pode_editar
) -> dict:
    """Os atalhos do dia a dia: a barra do celular e os ícones do cabeçalho.

    São as mesmas ações nos dois lugares — atualizar, anexar, mover a situação e
    trocar o responsável —, cada uma só quando a pessoa pode fazê-la. O que
    vive no menu de três pontos continua lá. Trocar o responsável é editar, e
    por isso só aparece para quem pode editar a demanda.
    """
    pode_observar = pode_adicionar_observacao(request.user, demanda)
    destino = reverse("demandas:detalhe", args=[demanda.pk])
    situacoes = _situacoes_rapidas(permitidos, demanda)
    responsaveis = (
        _responsaveis_disponiveis(request.user, demanda) if pode_editar else []
    )

    itens = []
    if pode_observar and not demanda.esta_encerrada:
        itens.append(
            {
                "chave": "atualizar",
                "rotulo": "Atualizar",
                "icone": "bx-message-rounded-add",
                "tipo": "link",
                "url": f"{destino}?abrir=atualizar&aba=visao_geral",
            }
        )
    if pode_observar:
        itens.append(
            {
                "chave": "anexar",
                "rotulo": "Anexar",
                "icone": "bx-paperclip",
                "tipo": "modal",
                "modal": "#adicionar-evidencia",
            }
        )
    if situacoes:
        itens.append(
            {
                "chave": "situacao",
                "rotulo": "Situação",
                "icone": "bx-transfer",
                "tipo": "modal",
                "modal": "#situacao-rapida",
            }
        )
    if responsaveis:
        itens.append(
            {
                "chave": "responsavel",
                "rotulo": "Responsável",
                "icone": "bx-user-check",
                "tipo": "modal",
                "modal": "#responsavel-rapido",
            }
        )

    return {
        "itens": itens,
        "situacoes": situacoes,
        "responsaveis": responsaveis,
        "tem_evidencias": tem_evidencias,
    }


def _link_do_acompanhamento(request, demanda, pessoa=None):
    """O endereço público do acompanhamento, criando o vínculo na primeira vez.

    O link é do morador, e por isso o token é dele: criado no primeiro pedido e
    reaproveitado depois — um morador por demanda, um endereço por morador. Só
    quem pode editar a demanda chega aqui, e é essa a permissão que sustenta a
    criação: o link é um ato da gestão, não do acaso.

    ``pessoa`` é o morador do endereço; sem ela, é o solicitante da demanda.
    """
    pessoa = pessoa or demanda.solicitante
    acompanhamento, _ = AcompanhamentoMorador.objects.get_or_create(
        demanda=demanda,
        pessoa=pessoa,
        defaults={"criado_por": request.user},
    )
    return request.build_absolute_uri(
        reverse("demandas:acompanhar_publico", args=[acompanhamento.token])
    )


def _previa_do_morador(request, demanda, pode_editar):
    """O ícone que abre a página do morador, para a gestão conferir o que ele vê.

    Só existe para quem pode editar a demanda. Quando o acompanhamento já
    existe, é um link direto para a página pública; quando ainda não existe, o
    clique é um POST que cria o acompanhamento e leva à página. O morador nunca
    passa por aqui: quem pré-visualiza responde pela demanda.
    """
    if not pode_editar:
        return None

    acompanhamento = (
        AcompanhamentoMorador.objects.filter(demanda=demanda)
        .order_by("criado_em")
        .first()
    )
    if acompanhamento is not None:
        return {
            "url": reverse(
                "demandas:acompanhar_publico", args=[acompanhamento.token]
            ),
            "post": False,
        }
    return {
        "url": reverse("demandas:pre_visualizar_acompanhamento", args=[demanda.pk]),
        "post": True,
    }


def _aviso_ao_morador(request, demanda, pode_editar):
    """O ícone de WhatsApp que fala com o morador que pediu — ou nada.

    Só existe quando a demanda tem morador identificado, ele autorizou os avisos
    por WhatsApp e tem número, e quem está olhando pode editar a demanda. A
    mensagem muda com o momento: aberta, convida a acompanhar; concluída, pede a
    resposta. O endereço leva a mensagem já escrita, pronta para enviar.
    """
    if not pode_editar or demanda.solicitante is None:
        return None
    pessoa = demanda.solicitante
    if not pessoa.whatsapp or not pessoa.aceita_avisos_whatsapp:
        return None

    link = _link_do_acompanhamento(request, demanda)
    primeiro = (str(pessoa).split() or [""])[0]
    if demanda.status == StatusDemanda.CONCLUIDA:
        tooltip = "Pedir avaliação ao morador"
        texto = (
            f'Olá, {primeiro}! Sua solicitação "{demanda.titulo}" foi concluída. '
            f"Ficou resolvido? Responda aqui: {link}"
        )
    else:
        tooltip = "Enviar acompanhamento ao morador"
        texto = (
            f'Olá, {primeiro}! Sua solicitação "{demanda.titulo}" foi registrada no '
            f"condomínio {demanda.condominio.nome}. Acompanhe aqui: {link}"
        )
    return {
        "tooltip": tooltip,
        "url": f"https://wa.me/55{pessoa.whatsapp}?text={quote(texto, safe='')}",
    }


# O que o morador vai ler não pode trazer CPF nem valor em reais: são dados da
# operação, e não do aviso. Só isto bloqueia; o resto é revisão de quem escreve.
PADRAO_DE_CPF = re.compile(r"\d{3}\.?\d{3}\.?\d{3}-?\d{2}")
AVISO_RECUSADO = "O texto para o morador não pode trazer CPF nem valor em reais (R$)."


def _texto_ao_morador_recusado(texto: str) -> str:
    """Devolve o motivo para recusar o texto, ou vazio quando ele pode ir."""
    if "R$" in texto or PADRAO_DE_CPF.search(texto):
        return AVISO_RECUSADO
    return ""


def _sugestao_para_morador(demanda, proximo_status):
    """O que a regra propõe ao morador a partir da mudança de situação.

    É sugestão, não decisão: a gestão ajusta antes de confirmar. Fala só da
    situação — nunca do relato interno, que não vai ao morador.
    """
    if proximo_status == StatusDemanda.CONCLUIDA:
        return "Concluído. Ficou resolvido?"
    if proximo_status == StatusDemanda.CANCELADA:
        return f'A solicitação "{demanda.titulo}" foi cancelada.'
    if proximo_status == StatusDemanda.AGUARDANDO:
        return "Aguardando a peça do fornecedor."
    if proximo_status == StatusDemanda.EM_ANDAMENTO:
        return f'O atendimento de "{demanda.titulo}" começou.'
    return ""


def _moradores_do_aviso(request, demanda, texto):
    """Os moradores que podem receber o aviso: o solicitante e quem acompanha.

    Cada um leva o próprio canal: com número e autorização, o texto mais o link
    do seu acompanhamento; sem isso, só o texto para copiar. Nada é enviado
    aqui — o painel apenas monta a mensagem.
    """
    candidatos = []
    if demanda.solicitante_id:
        candidatos.append(demanda.solicitante)
    # Quem teve o pedido juntado a esta demanda também recebe o retorno: a
    # queixa é dele, e ele não pode ficar sem saber o que aconteceu.
    for pedido in demanda.pedidos_agrupados.select_related("solicitante"):
        if pedido.solicitante_id:
            candidatos.append(pedido.solicitante)
    for acompanhamento in demanda.acompanhamentos.select_related("pessoa"):
        if acompanhamento.pessoa_id:
            candidatos.append(acompanhamento.pessoa)

    itens, vistos = [], set()
    for pessoa in candidatos:
        if pessoa.pk in vistos:
            continue
        vistos.add(pessoa.pk)
        permite = bool(pessoa.whatsapp and pessoa.aceita_avisos_whatsapp)
        mensagem = texto
        if permite:
            mensagem = f"{texto} {_link_do_acompanhamento(request, demanda, pessoa)}"
        itens.append(
            {
                "id": pessoa.pk,
                "nome": str(pessoa),
                "whatsapp": permite,
                "texto": mensagem,
            }
        )
    return itens


def _grupo_do_condominio_permitido(demanda) -> bool:
    """Se o aviso pode ir ao grupo do condomínio.

    Só a demanda operacional, de área comum, visível ao morador e sem assunto de
    escritório: o grupo é de todos, e não o lugar de cobrança nem de pessoa.
    """
    return bool(
        demanda.area == AreaDemanda.OPERACIONAL
        and demanda.impacto != ImpactoDemanda.UNIDADE
        and demanda.visivel_para_morador
        and demanda.tipo_administrativo not in TIPOS_ADMINISTRATIVOS_SEMPRE_OCULTOS
    )


def _painel_do_aviso(request, demanda, pode_editar, aba):
    """O painel 'Avisar' do detalhe: os destinatários e o que dá para fazer.

    Só existe para quem pode editar a demanda. O painel abre sozinho logo depois
    de uma atualização que mudou a situação — é o que o ``aviso=1`` no endereço
    diz —; nas outras horas, resta o botão discreto 'Avisar agora'. Nada é
    enviado aqui: o painel monta as mensagens, e cada clique é que registra.
    """
    if not pode_editar:
        return None

    if request.GET.get("aviso") != "1":
        return {
            "aberto": False,
            "aviso_agora_url": (
                f"{reverse('demandas:detalhe', args=[demanda.pk])}"
                f"?aba={aba}&aviso=1"
            ),
        }

    texto = _texto_do_aviso_agora(demanda)
    moradores = _moradores_do_aviso(request, demanda, texto)
    grupo = None
    if _grupo_do_condominio_permitido(demanda):
        grupo = {
            "whatsapp_url": f"https://wa.me/?text={quote(texto, safe='')}",
            "pode_card": pode_criar_comunicacao(request.user, demanda.condominio),
        }
    motivo = ""
    if not moradores and grupo is None:
        motivo = (
            "Não há morador vinculado a esta demanda e ela não pode ir ao grupo "
            "do condomínio."
        )
    return {
        "aberto": True,
        "texto": texto,
        "moradores": moradores,
        "grupo": grupo,
        "motivo": motivo,
    }


def _texto_do_aviso_agora(demanda) -> str:
    """O texto do aviso: o que a gestão escreveu na última vez, ou a sugestão.

    O texto vive no evento da atualização que mudou a situação, e não é
    reaproveitado do relato interno. Sem nenhum texto guardado, a regra propõe um
    a partir da situação atual.
    """
    evento = (
        demanda.historico.exclude(texto_para_morador="")
        .order_by("-data_hora")
        .first()
    )
    return (evento.texto_para_morador if evento is not None else "") or (
        _sugestao_para_morador(demanda, demanda.status)
    )


def _registrar_aviso_aberto(demanda, usuario, destino: str) -> None:
    """Anota, na demanda, que o aviso foi aberto — nunca que foi enviado.

    Abrir o WhatsApp ou criar o card não prova entrega: o histórico registra o
    ato da gestão, com quando e por quem, e nada afirma sobre o morador.
    """
    momento = timezone.localtime().strftime("%d/%m %H:%M")
    registrar_comunicado(
        demanda,
        usuario,
        f"Aviso aberto no WhatsApp para {destino} em {momento} por {_nome_de(usuario)}",
    )


def _acao_pedida(request) -> dict:
    """A ação de ciclo que a tela pediu para abrir já escolhida.

    O menu do detalhe abre a mesma janela de atualização em cada ação, e dizer
    qual delas é o que evita a escolha repetida. Nada é decidido aqui: o
    formulário confere a escolha contra o que a pessoa alcança antes de aceitar.
    """
    acao = (request.GET.get("acao") or "").strip()
    return {"acao": acao} if acao else {}


def _sinal_do_acompanhamento(demanda):
    """O sinal compacto do acompanhamento na lista, ou nada quando não há.

    A grade não é o lugar do acompanhamento inteiro: o que aparece aqui é o que
    muda uma decisão de quem olha a lista — o que está parado à espera de
    alguém, ou uma data prometida que já passou. Sem nada relevante, nenhum
    sinal ocupa a linha.
    """
    if demanda.esta_encerrada or not demanda.tem_acompanhamento:
        return "", ""
    # Três vencimentos diferentes, três leituras: a ação combinada que passou
    # (interna), a data prometida por terceiro que não chegou (externa) e a
    # espera em curso. Nenhum deles é o prazo formal da demanda.
    if demanda.proxima_acao_vencida:
        return "Próxima ação vencida", "danger"
    if demanda.previsao_vencida:
        return "Previsão vencida", "danger"
    if demanda.aguardando_tipo:
        return f"Aguardando {demanda.get_aguardando_tipo_display().lower()}", "warning"
    if demanda.aguardando_descricao:
        return f"Aguardando {demanda.aguardando_descricao}", "warning"
    return "", ""


def _acompanhamento_para_tela(demanda):
    """O acompanhamento como o bloco compacto do detalhe o lê.

    Só o que existe vira linha: campo sem resposta não aparece vazio. A previsão
    vem por extenso e, quando já passou, marcada como vencida — um sinal para
    quem acompanha, sem que isso mude nada na demanda.
    """
    linhas = []
    if demanda.proximo_passo:
        linhas.append(
            {"rotulo": "Esperando", "valor": demanda.proximo_passo, "tom": "primary"}
        )
    if demanda.proximo_passo_ate:
        vencida_passo = demanda.proximo_passo_ate < timezone.localdate()
        linhas.append(
            {
                "rotulo": "Até",
                "valor": _prazo_por_extenso(demanda.proximo_passo_ate),
                "nota": "Vencida" if vencida_passo else "",
                "tom": "danger" if vencida_passo else "",
            }
        )
    if demanda.aguardando_tipo or demanda.aguardando_descricao:
        linhas.append(
            {"rotulo": "Aguardando", "valor": demanda.aguardando_para_exibir, "tom": ""}
        )
    if demanda.proxima_acao:
        # O próximo passo combinado é o que a demanda tem a dizer sobre o agora:
        # ele vem destacado, porque é por ele que quem lê sabe o que sustenta a
        # demanda hoje — e não só o que já aconteceu com ela.
        linhas.append(
            {"rotulo": "Próxima ação", "valor": demanda.proxima_acao, "tom": "primary"}
        )
    # A urgência da ação tem data própria e é diferente do prazo de solução: a
    # linha só existe quando alguém combinou uma data para o próximo passo, e
    # vencê-la é um sinal de operação interna — não de descumprimento de prazo.
    if demanda.prazo_proxima_acao:
        vencida = demanda.proxima_acao_vencida
        linhas.append(
            {
                "rotulo": "Prazo da próxima ação",
                "valor": _prazo_por_extenso(demanda.prazo_proxima_acao),
                "nota": "Vencida" if vencida else "",
                "tom": "danger" if vencida else "",
            }
        )
    if demanda.previsao:
        vencida = demanda.previsao_vencida
        linhas.append(
            {
                "rotulo": "Previsão",
                "valor": _prazo_por_extenso(demanda.previsao),
                "nota": "Vencida" if vencida else "",
                "tom": "danger" if vencida else "",
            }
        )
    if demanda.impedimento:
        linhas.append(
            {"rotulo": "Impedimento", "valor": demanda.impedimento, "tom": "warning"}
        )
    if demanda.responsavel_acompanhamento_id:
        linhas.append(
            {
                "rotulo": "Quem acompanha",
                "valor": _nome_de(demanda.responsavel_acompanhamento),
                "tom": "",
            }
        )
    return linhas


def _inicio_da_espera(demanda):
    """Quando a demanda passou a esperar quem ela espera agora, se o histórico souber.

    A espera pode ter nascido com a demanda — aí não há evento que a marque, e o
    marco é a ausência dele. Se alguém a redefiniu depois, o marco é o último
    acompanhamento que mexeu em quem se espera: é o que separa um aviso novo de
    um comunicado antigo.
    """
    evento = (
        demanda.historico.filter(
            tipo_evento=TipoEventoDemanda.ACOMPANHAMENTO,
            dados_novos__has_any_keys=["aguardando_tipo", "aguardando_descricao"],
        )
        .order_by("-data_hora")
        .first()
    )
    return evento.data_hora if evento is not None else None


def _retorno_para_tela(demanda):
    """A leitura do retorno à parte interessada, derivada do que a demanda já tem.

    Quem espera está em ``aguardando_tipo``/``aguardando_descricao``; o retorno é
    o comunicado que a demanda já registra no próprio histórico — o único aviso
    que existe hoje. Nada é gravado por causa desta leitura: não necessário,
    pendente e enviado são calculados na hora, do mesmo jeito que a exceção da
    Home. "Canal de envio" e "dispensado" ainda não têm sinal no domínio e por
    isso não aparecem aqui — inventá-los seria prometer o que o sistema não sabe.
    """
    if not (demanda.aguardando_tipo or demanda.aguardando_descricao):
        return {
            "estado": "nao_necessario",
            "rotulo": "Não necessário",
            "tom": "",
            "quem": "",
            "retorno": None,
        }

    quem = demanda.aguardando_para_exibir
    ultimo = (
        demanda.historico.filter(tipo_evento=TipoEventoDemanda.COMUNICADO)
        .select_related("usuario")
        .order_by("-data_hora")
        .first()
    )
    inicio = _inicio_da_espera(demanda)
    if ultimo is not None and (inicio is None or ultimo.data_hora >= inicio):
        return {
            "estado": "enviado",
            "rotulo": "Enviado",
            "tom": "success",
            "quem": quem,
            "retorno": {
                "quando": _momento_por_extenso(
                    ultimo.data_hora, timezone.localdate()
                ),
                "quem": _nome_de(ultimo.usuario),
            },
        }
    return {
        "estado": "pendente",
        "rotulo": "Pendente",
        "tom": "warning",
        "quem": quem,
        "retorno": None,
    }


def _nome_de(usuario) -> str:
    """O nome pelo qual a pessoa é reconhecida na tela."""
    return (
        getattr(usuario, "full_name", "")
        or getattr(usuario, "email", "")
        or "Sem responsável"
    )


def _prazo_por_extenso(prazo) -> str:
    return prazo.strftime("%d/%m/%Y") if prazo else "Sem prazo"


def _data_curta(momento) -> str:
    """A data como a lista a lê: dia, mês e ano — sem hora, que aqui só pesa."""
    return timezone.localtime(momento).strftime("%d/%m/%Y") if momento else ""


def _tempo_relativo(momento, hoje) -> str:
    """Quando, dito pela distância até hoje: "hoje", "ontem", "há 32 dias".

    A lista situa o registro no tempo; a data crua obriga à conta de cabeça e
    não responde à pergunta que importa — há quanto tempo aquilo está ali.
    """
    if momento is None:
        return ""
    dia = timezone.localtime(momento).date()
    dias = (hoje - dia).days
    if dias <= 0:
        return "hoje"
    if dias == 1:
        return "ontem"
    return f"há {dias} dias"


def _situacao_humana(demanda, hoje):
    """A situação dita em uma frase, com o tom que a pinta.

    O atraso vem do próximo passo: a data que o sistema esperava e não veio.
    Vencida, é "Retirada atrasada 3 dias"; em curso, é "Esperando orçamento ·
    até 06/01". Sem passo, a data fala sozinha. Encerrada, é a própria
    situação.
    """
    if demanda.esta_encerrada:
        return demanda.get_status_display(), TOM_POR_STATUS.get(
            demanda.status, "secondary"
        )
    ate = demanda.proximo_passo_ate
    passo = (demanda.proximo_passo or "").strip()
    if ate and ate < hoje:
        dias = (hoje - ate).days
        plural = "s" if dias != 1 else ""
        if passo:
            return f"{passo} atrasado {dias} dia{plural}", "danger"
        return f"Atrasada {dias} dia{plural}", "danger"
    if passo and ate:
        return f"Esperando {passo.lower()} · até {ate.strftime('%d/%m')}", "warning"
    if ate:
        return f"Até {ate.strftime('%d/%m')}", "warning"
    if passo:
        return f"Esperando {passo.lower()}", "warning"
    if demanda.aguardando_descricao:
        return f"Aguardando {demanda.aguardando_descricao}", "warning"
    if demanda.aguardando_tipo:
        return f"Aguardando {demanda.get_aguardando_tipo_display().lower()}", "warning"
    return demanda.get_status_display(), TOM_POR_STATUS.get(demanda.status, "secondary")


def _passo_para_exibir(demanda) -> str:
    """O próximo passo como a lista e o detalhe o mostram.

    "Esperando orçamento · até 06/01" quando há passo e data; "Até 06/01"
    quando só há data; "Sem prazo" quando não há nem um nem outro.
    """
    ate = demanda.proximo_passo_ate
    passo = (demanda.proximo_passo or "").strip()
    if passo and ate:
        return f"Esperando {passo.lower()} · até {ate.strftime('%d/%m')}"
    if ate:
        return f"Até {ate.strftime('%d/%m')}"
    if passo:
        return f"Esperando {passo.lower()}"
    return "Sem prazo"


def _prazo_da_sintese(prazo, leitura) -> str:
    """O prazo como a síntese do registro o diz.

    A data só existe quando quem registra a informa: não há prazo derivado por
    regra no fluxo atual. Sem data, a resposta é a ausência dita em linguagem
    humana — o registro segue sem prazo, e ninguém precisa escolher uma data
    para continuar.
    """
    if not prazo:
        return "Sem prazo definido"
    return f"Prazo {_prazo_por_extenso(prazo)}"


def _situacao_do_prazo(prazo, encerrada: bool, hoje):
    """Como o prazo deve ser lido: vencida, vence hoje, próxima ou nada."""
    if prazo is None or encerrada:
        return "", ""
    if prazo < hoje:
        return "Vencida", "danger"
    if prazo == hoje:
        return "Vence hoje", "warning"
    if prazo <= hoje + timedelta(days=7):
        return "Próxima", "secondary"
    return "", ""


def _momento_por_extenso(momento, hoje) -> str:
    """O momento como a gestão o lê: hoje, ontem ou a data, com a hora."""
    local = timezone.localtime(momento)
    dia = local.date()
    if dia == hoje:
        prefixo = "Hoje"
    elif dia == hoje - timedelta(days=1):
        prefixo = "Ontem"
    else:
        prefixo = local.strftime("%d/%m/%Y")
    return f"{prefixo} {local.strftime('%H:%M')}"


def _momento_da_ultima_movimentacao(demanda) -> str:
    """Quando a demanda se moveu pela última vez, como a gestão lê.

    A fonte é o histórico — a memória do que mudou. Nunca o carimbo de
    atualização, que anda por qualquer gravação e por isso não responde a esta
    pergunta.
    """
    evento = demanda.ultima_movimentacao
    if evento is None:
        return ""
    return _momento_por_extenso(evento.data_hora, timezone.localdate())


def _avaliacao_do_morador_para_tela(demanda):
    """A resposta do morador como a lista a mostra — ou nada, quando não houve.

    A demanda pode ter mais de um acompanhamento (um por morador); a leitura da
    lista é a resposta mais recente. O ícone é discreto de propósito: é um sinal
    ao lado da situação, não uma coluna nova.
    """
    respondidos = [item for item in demanda.acompanhamentos.all() if item.avaliacao]
    if not respondidos:
        return None
    ultima = max(respondidos, key=lambda item: item.avaliado_em or item.criado_em)
    if ultima.avaliacao == AvaliacaoMorador.RESOLVIDO:
        return {"tom": "success", "icone": "bx-like", "rotulo": "O morador disse: resolvido"}
    return {
        "tom": "danger",
        "icone": "bx-dislike",
        "rotulo": "O morador disse: não resolvido",
    }


def _projeto_do_vinculo(demanda, usuario=None):
    """O projeto a que a demanda pertence, quando houver.

    Uma demanda pode alimentar mais de um projeto; na tela cabe o primeiro, sem
    virar coluna — é um chip discreto, ao lado do resto. Nada aparece quando não
    há vínculo.

    O chip é uma porta para a tela do projeto, e essa tela só existe para quem
    acompanha projetos. Para quem não acompanha — o operacional, por exemplo —
    o vínculo não vira porta: sem chip, não há clique que leve a um 403.

    Projeto cancelado também não vira chip: a demanda já voltou à lista do dia
    a dia, e não faz sentido abrir a porta de uma obra que não vai acontecer.
    """
    if not usuario or not pode_ver_governanca(usuario, demanda.condominio):
        return None
    vinculo = next(
        (
            item
            for item in demanda.projetos_vinculados.all()
            if item.projeto.status != StatusProjeto.CANCELADO
        ),
        None,
    )
    if vinculo is None:
        return None
    return {
        "nome": vinculo.projeto.nome,
        "url": reverse("projetos:detalhe", args=[vinculo.projeto_id]),
    }


def _projeto_do_plano(demanda, usuario=None):
    """O projeto da demanda que está no plano, com a classe e o estado da obra.

    A aba "No plano" mostra a obra a que a demanda foi ligada e a classe dela —
    crítica, necessária, melhoria ou pedido. Projeto cancelado continua visível:
    a demanda segue no plano, e a etiqueta avisa que a obra não vai acontecer. O
    endereço só é oferecido a quem acompanha projetos — sem porta para um 403.
    """
    vinculo = next(iter(demanda.projetos_vinculados.all()), None)
    if vinculo is None:
        return None
    projeto = vinculo.projeto
    pode_ver = bool(usuario) and pode_ver_governanca(usuario, demanda.condominio)
    return {
        "nome": projeto.nome,
        "classe": projeto.get_classe_display(),
        "cancelado": projeto.status == StatusProjeto.CANCELADO,
        "url": reverse("projetos:detalhe", args=[projeto.pk]) if pode_ver else "",
    }


def _pronta_para_concluir(demanda) -> bool:
    """Diz se a demanda está pronta para a supervisão concluir.

    A operação não conclui: quem encerra é a supervisão, a síndica ou a
    administradora. Mas quando ela dá o trabalho por feito — muda a situação
    para "Aguardando" ou conta a novidade que o domínio lê como "feito" —, a
    demanda ganha um sinal para quem pode fechar o ciclo. Não há campo novo: o
    sinal vem do último fato do histórico — quem o registrou e o que ele diz.
    """
    if demanda.esta_encerrada:
        return False
    evento = demanda.ultima_movimentacao
    if evento is None or evento.usuario_id is None:
        return False
    # Só a operação acende o sinal: se a gestão mexeu por último, não é o caso.
    eh_operacao = AcessoUsuarioCondominio.objects.filter(
        usuario_id=evento.usuario_id,
        condominio_id=demanda.condominio_id,
        ativo=True,
        papel=Papel.OPERACIONAL,
    ).exists()
    if not eh_operacao:
        return False
    if evento.tipo_evento == TipoEventoDemanda.OBSERVACAO:
        return bool((evento.dados_novos or {}).get("conclusao"))
    if evento.tipo_evento == TipoEventoDemanda.STATUS:
        return (evento.dados_novos or {}).get("status") == StatusDemanda.AGUARDANDO
    return False


def _demanda_para_tela(demanda, usuario=None, *, para_comprar=False):
    """A demanda como a linha da lista precisa dela.

    As ações por linha saem da mesma regra do domínio que o resto do sistema:
    a interface só desenha o que a pessoa já poderia fazer.

    ``para_comprar`` liga a leitura da lista "Para comprar": só ali a etapa da
    compra é calculada, porque é a única tela que a mostra — assim a lista
    comum não paga por três consultas que não usa.
    """
    hoje = timezone.localdate()
    situacao, tom = _situacao_do_prazo(
        demanda.proximo_passo_ate, demanda.esta_encerrada, hoje
    )
    rotulo_situacao, tom_situacao = _situacao_humana(demanda, hoje)
    sinal = _sinal_do_acompanhamento(demanda)
    # O chip já diz "Aguardando fornecedor": o mesmo texto embaixo só repete.
    if sinal[0] and sinal[0].casefold() == str(rotulo_situacao).casefold():
        sinal = ("", "")
    # Concluir não vive no menu da linha: ele tem o próprio ícone, e só aparece
    # para quem tem a conclusão entre as situações que alcança. A mesma marca
    # decide se a linha entra na conclusão em lote. O aviso de manutenção aberta
    # só é consultado de quem já pode concluir — é para essa janela que ele vale.
    pode_concluir = bool(usuario) and StatusDemanda.CONCLUIDA in status_permitidos_para(
        usuario, demanda
    )
    # "Contar novidade" é a porta do dia a dia: abre a janela de registrar
    # atualização, que já aceita evidência. Só é oferecida a quem pode observar
    # a demanda — a mesma régua do detalhe.
    pode_contar = bool(usuario) and pode_adicionar_observacao(usuario, demanda)
    # A descrição só ocupa a segunda linha quando acrescenta leitura: repetir o
    # título é ruído, e o registro de e-mail não é texto, é procedência.
    email = _registro_por_email(demanda.descricao)
    if email["veio_por_email"] or _repete_o_titulo(demanda.descricao, demanda.titulo):
        descricao_curta = ""
    else:
        descricao_curta = _contexto_curto(demanda.descricao)
    return {
        "pk": demanda.pk,
        "referencia": _referencia_curta(demanda),
        "titulo": demanda.titulo,
        # A data em que a demanda entrou no sistema. A lista já não mostra a data
        # crua: mostra há quanto tempo ela está ali — a distância diz o que a
        # data sozinha obrigava a contar de cabeça.
        "registrada_em": _data_curta(demanda.criado_em),
        "registrada_relativa": _tempo_relativo(demanda.criado_em, hoje),
        "descricao_curta": descricao_curta,
        # O corte acima é de exibição: a lista mostra uma linha, e o texto
        # completo fica disponível no title. O que está guardado não muda.
        "descricao_completa": demanda.descricao,
        # A procedência do registro: quando veio por e-mail, a lista troca o
        # texto factual por um ícone com a natureza na dica.
        "veio_por_email": email["veio_por_email"],
        "email_natureza": email["email_natureza"],
        "condominio": demanda.condominio.nome,
        "responsavel": _nome_de(demanda.responsavel),
        "prazo": _passo_para_exibir(demanda),
        "prazo_situacao": situacao,
        "prazo_tom": tom,
        # O que merece parada no olho: prazo vencido ou vencendo hoje. O resto
        # já está dito pela própria data.
        "prazo_destaque": situacao if tom in ("danger", "warning") else "",
        "prioridade": demanda.get_prioridade_display(),
        "prioridade_tom": TOM_POR_PRIORIDADE.get(demanda.prioridade, "secondary"),
        # Peso só aparece quando pesa: demanda comum não precisa se anunciar.
        "prioridade_em_destaque": (
            demanda.prioridade in (PrioridadeDemanda.ALTA, PrioridadeDemanda.URGENTE)
            and not demanda.esta_encerrada
        ),
        # O selo da situação dito em linguagem humana: "Atrasada 5 dias",
        # "Aguardando fornecedor". Prazo e situação deixaram de ser colunas
        # separadas — a leitura de uma só frase basta.
        "situacao_rotulo": rotulo_situacao,
        "situacao_tom": tom_situacao,
        "status": demanda.get_status_display(),
        "status_tom": TOM_POR_STATUS.get(demanda.status, "secondary"),
        "status_chip": CHIP_POR_STATUS.get(demanda.status, "neutro"),
        "encerrada": demanda.esta_encerrada,
        # A borda colorida da linha: o sinal mais forte entre situação e
        # prioridade, para a grade mostrar de longe o que pede ação.
        "destaque": destaque_da_linha(
            tom_situacao,
            TOM_POR_PRIORIDADE.get(demanda.prioridade, "secondary"),
            encerrada=demanda.esta_encerrada,
        ),
        "local": demanda.local_para_exibir or "Sem local",
        # O acompanhamento não ocupa coluna própria na lista: o que muda uma
        # decisão de quem olha a grade cabe em um sinal discreto ao lado da
        # situação. O resto vive no detalhe da demanda.
        "sinal_acompanhamento": sinal[0],
        "sinal_acompanhamento_tom": sinal[1],
        # A resposta do morador, quando já houve: um ícone ao lado da situação,
        # sem virar coluna. É o que a gestão quer ver de relance na grade.
        "avaliacao_morador": _avaliacao_do_morador_para_tela(demanda),
        # Concluir não vive no menu da linha: ele tem o próprio ícone, e só
        # aparece para quem tem a conclusão entre as situações que alcança. A
        # mesma marca decide se a linha entra na conclusão em lote.
        "pode_concluir": pode_concluir,
        # O sinal para quem fecha o ciclo: a operação deu o trabalho por feito,
        # mas não concluiu. Só faz sentido para quem pode concluir a demanda.
        "pronta_para_concluir": pode_concluir and _pronta_para_concluir(demanda),
        # A outra ação direta da linha: contar novidade. A janela que ela abre é
        # a mesma de registrar atualização, e é lá que a evidência entra.
        "contar_novidade": pode_contar,
        "url_contar_novidade": (
            f"{reverse('demandas:detalhe', args=[demanda.pk])}"
            "?abrir=atualizar&aba=visao_geral"
        ),
        # O aviso da janela de conclusão: há serviço em curso ligado à demanda.
        "manutencao_aberta": pode_concluir and _manutencao_da_demanda(demanda) is not None,
        # O projeto a que a demanda pertence, quando houver: um chip discreto
        # na linha e no topo do detalhe, e o endereço para abri-lo — só para
        # quem acompanha projetos.
        "projeto": _projeto_do_vinculo(demanda, usuario),
        # A demanda sugerida ao plano do condomínio: a data da sugestão, o
        # projeto a que foi ligada (mesmo cancelado, com a classe) e a porta da
        # assembleia para quem a acompanha. É o que a aba "No plano" lê.
        "no_plano": demanda.sugestao_para_plano,
        "sugerida_em": _data_curta(demanda.sugerida_em) if demanda.sugerida_em else "",
        "plano_projeto": _projeto_do_plano(demanda, usuario),
        "plano_url_assembleia": (
            reverse("governanca:assembleia")
            if usuario and pode_ver_governanca(usuario, demanda.condominio)
            else ""
        ),
        # O menu de três pontos guarda só o que é raro — as mesmas ações, com os
        # mesmos ícones, do topo do detalhe.
        "acoes": _acoes_da_linha(demanda, usuario),
        **_compra_para_tela(demanda, usuario, hoje, para_comprar),
    }


def _compra_para_tela(demanda, usuario, hoje, para_comprar):
    """O que a lista "Para comprar" mostra de cada demanda.

    Fora dessa lista a leitura fica vazia: o chip não está ativo, e nada disso
    aparece na tela comum. A etapa é calculada sob demanda, para não custar três
    consultas por linha na listagem inteira.
    """
    if not para_comprar:
        return {}
    etapa = demanda.etapa_da_compra_na_tela
    texto_orcamento = _texto_do_orcamento(demanda, hoje)
    return {
        "e_compra": demanda.e_compra,
        "o_que_comprar": demanda.o_que_comprar or demanda.titulo,
        "quantidade": demanda.quantidade,
        # O valor vazio vira um traço: "sem valor" é resposta, não pendência.
        "valor_estimado_texto": (
            _dinheiro(demanda.valor_estimado)
            if demanda.valor_estimado is not None
            else "—"
        ),
        "etapa_compra": etapa,
        "pedido_em": _data_curta(demanda.criado_em),
        "pode_criar_compra": bool(usuario)
        and pode_criar_compra(usuario, demanda.condominio),
        "url_registrar_compra": (
            f"{reverse('demandas:detalhe', args=[demanda.pk])}?abrir=compra"
        ),
        "orcamento_texto": texto_orcamento,
        # O wa.me vai sem número: quem escolhe o contato é quem pede o orçamento.
        "orcamento_whatsapp": "https://wa.me/?text=" + quote(texto_orcamento),
    }


# Quantos dias de prazo entram no pedido de orçamento, quando o texto sai pronto.
DIAS_PARA_RESPONDER_ORCAMENTO = 5


def _texto_do_orcamento(demanda, hoje) -> str:
    """O pedido de orçamento pronto, para copiar ou mandar por WhatsApp.

    Sai do que a demanda já sabe: o condomínio, o que é preciso comprar, o
    quanto e o local. O que não foi anotado vira uma ausência honesta, nunca um
    dado inventado.
    """
    o_que = (demanda.o_que_comprar or demanda.titulo or "").strip()
    quantidade = (demanda.quantidade or "").strip()
    item = f"{o_que}, {quantidade}" if quantidade else o_que
    local = demanda.local_para_exibir or "não informado"
    prazo = (hoje + timedelta(days=DIAS_PARA_RESPONDER_ORCAMENTO)).strftime("%d/%m/%Y")
    return (
        f"Bom dia! Somos o Condomínio {demanda.condominio.nome}. "
        f"Precisamos de orçamento para: {item}. "
        f"Local: {local}. Fotos em anexo. "
        f"Prazo para resposta: {prazo}."
    )


def _acoes_da_linha(demanda, usuario):
    """O que a lista oferece no menu de três pontos: só o que é raro.

    As ações do dia a dia — concluir e contar novidade — têm o próprio ícone na
    linha e não se repetem aqui. O que vive no menu é o que se faz de vez em
    quando: criar a manutenção, avisar os moradores, editar o conteúdo e a
    situação rara — cancelar a demanda, ou devolvê-la à operação. São as mesmas
    ações, com os mesmos ícones, do topo do detalhe; a lista não inventa caminho
    que a demanda já não ofereça.
    """
    if usuario is None:
        return []
    permitidos = status_permitidos_para(usuario, demanda)
    manutencao = _manutencao_da_demanda(demanda)
    return _mais_acoes_da_demanda(demanda, usuario, permitidos, manutencao)


# Como cada estado de um lugar aparece na lista de lugares: o ícone e o tom
# dizem, sem texto, o que já foi feito. O toque percorre os três.
ICONE_DO_ALVO = {
    StatusAlvo.PENDENTE: "bx-circle",
    StatusAlvo.FEITO: "bx-check-circle",
    StatusAlvo.NAO_PRECISOU: "bx-minus-circle",
}
TOM_DO_ALVO = {
    StatusAlvo.PENDENTE: "neutro",
    StatusAlvo.FEITO: "sucesso",
    StatusAlvo.NAO_PRECISOU: "teal",
}


def _alvos_para_tela(demanda):
    """Os lugares que a demanda alcança, com o estado de cada um.

    Só aparece o que existe: uma demanda de um lugar só não tem lista de lugares
    — o local dela já responde por si. A lista existe para a demanda que alcança
    vários, e é ali que o andamento de cada um precisa ser lido de relance.
    """
    alvos = []
    for alvo in demanda.alvos.all():
        alvos.append(
            {
                "id": alvo.pk,
                "rotulo": alvo.rotulo,
                "status": alvo.status,
                "status_label": StatusAlvo(alvo.status).label,
                "icone": ICONE_DO_ALVO.get(alvo.status, "bx-circle"),
                "tom": TOM_DO_ALVO.get(alvo.status, "neutro"),
                "pendente": alvo.status == StatusAlvo.PENDENTE,
            }
        )
    return alvos


# O tom do badge traduzido para a cor do chip da tela.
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


def _topo_da_demanda(
    demanda,
    *,
    proximo_passo,
    pode_concluir,
    pronta_para_concluir=False,
    pode_atualizar,
    aviso_ao_morador,
    previa_do_morador,
    acoes_rapidas,
    mais_acoes,
    avisar_portaria=None,
):
    """O topo do detalhe: chips do contexto e as ações como ícones.

    O dia a dia fica à vista — acompanhar, concluir, contar novidade, falar com
    o morador e ver como ele vê. O que é raro vive no menu ⋮. Encerrada, a
    demanda mostra só o ⋮ e o olho de pré-visualização: sem concluir de novo e
    sem os atalhos de quem ainda está na operação.
    """
    chips = [
        {
            "icone": "bx-circle",
            "texto": demanda["status"],
            "tom": demanda.get("status_chip") or _chip_tom(demanda["status_tom"]),
        },
        {
            "icone": "bx-calendar",
            "texto": demanda["prazo"],
            "tom": _chip_tom(demanda["prazo_tom"]),
        },
    ]
    # Prioridade só aparece quando foge do comum: "média" não diz nada.
    if demanda["prioridade_tom"] not in ("secondary", ""):
        chips.insert(
            1,
            {
                "icone": "bx-flag",
                "texto": f"Prioridade {demanda['prioridade'].lower()}",
                "tom": _chip_tom(demanda["prioridade_tom"]),
            },
        )
    # A operação deu o trabalho por feito e não concluiu: o chip lembra quem
    # pode fechar o ciclo de que a demanda está esperando só a conclusão.
    if pronta_para_concluir:
        chips.append(
            {
                "icone": "bx-check-double",
                "texto": "Pronta para concluir",
                "tom": "teal",
            }
        )
    if demanda["local_detalhe"]:
        chips.append(
            {"icone": "bx-map-pin", "texto": demanda["local_detalhe"], "tom": "neutro"}
        )
    if demanda["equipamento"]:
        chips.append(
            {"icone": "bx-cog", "texto": demanda["equipamento"], "tom": "neutro"}
        )
    if demanda["projeto"]:
        chips.append(
            {
                "icone": "bx-briefcase-alt-2",
                "texto": f"Projeto: {demanda['projeto']['nome']}",
                "tom": "neutro",
                "url": demanda["projeto"]["url"],
            }
        )
    # A demanda entregue ao plano do condomínio: o chip diz onde ela está e abre
    # a porta certa — o projeto, quando há, ou a tela da assembleia.
    if demanda.get("no_plano"):
        projeto_do_plano = demanda.get("plano_projeto") or {}
        if projeto_do_plano.get("url") and not projeto_do_plano.get("cancelado"):
            url_do_plano = projeto_do_plano["url"]
        else:
            url_do_plano = demanda.get("plano_url_assembleia") or ""
        chips.append(
            {
                "icone": "bx-list-check",
                "texto": "No plano",
                "tom": "lilas",
                "url": url_do_plano,
            }
        )

    acoes = []
    if not demanda["encerrada"]:
        if proximo_passo:
            acoes.append(
                {
                    "tipo": "link",
                    "icone": proximo_passo["icon"],
                    "rotulo": proximo_passo["label"],
                    "url": proximo_passo["url"],
                }
            )
        if pode_concluir:
            acoes.append(
                {
                    "tipo": "modal",
                    "icone": "bx-check-circle",
                    "rotulo": "Concluir demanda",
                    "alvo": "#concluir-demanda",
                }
            )
        if pode_atualizar:
            acoes.append(
                {
                    "tipo": "link",
                    "icone": "bx-message-rounded-dots",
                    "rotulo": "Contar novidade",
                    "url": (
                        f"{reverse('demandas:detalhe', args=[demanda['pk']])}"
                        "?abrir=atualizar&aba=visao_geral"
                    ),
                }
            )
        for item in acoes_rapidas["itens"]:
            if item["chave"] == "atualizar":
                continue
            if item["tipo"] == "link":
                acoes.append(
                    {
                        "tipo": "link",
                        "icone": item["icone"],
                        "rotulo": item["rotulo"],
                        "url": item["url"],
                    }
                )
            else:
                acoes.append(
                    {
                        "tipo": "modal",
                        "icone": item["icone"],
                        "rotulo": item["rotulo"],
                        "alvo": item["modal"],
                    }
                )
    # O aviso ao morador acompanha a demanda em qualquer estado: aberta, convida
    # a acompanhar; concluída, pede a avaliação. É a única ação fora do dia a dia
    # que continua à vista depois que a demanda encerra.
    if aviso_ao_morador:
        acoes.append(
            {
                "tipo": "link",
                "icone": "bxl-whatsapp",
                "rotulo": aviso_ao_morador["tooltip"],
                "url": aviso_ao_morador["url"],
                "alvo_blank": True,
            }
        )
    if previa_do_morador:
        acoes.append(
            {
                "tipo": "post" if previa_do_morador["post"] else "link",
                "icone": "bx-show",
                "rotulo": "Ver como o morador vê",
                "url": previa_do_morador["url"],
                "alvo_blank": not previa_do_morador["post"],
            }
        )

    menu = [
        {
            "tipo": acao.get("tipo", "link"),
            "icone": acao["icon"],
            "rotulo": acao["label"],
            "url": acao["url"],
        }
        for acao in mais_acoes
    ]
    # Avisar a portaria: o recado curto que a guarita precisa saber agora. Fica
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


def _dados_da_demanda(demanda):
    """Os dados do documento, uma vez cada.

    O local, o prazo, a prioridade e o equipamento já são chips no topo: aqui
    ficam só os dados que não se repetem — quem responde, quando entrou, de onde
    veio e o que qualifica o problema.
    """
    itens = [
        {
            "rotulo": "Responsável",
            "campo": "responsavel",
            "valor": demanda["responsavel"],
            # Sem responsável, o valor chega como "Sem responsável": é falta,
            # e vira botão no "Completar" em vez de fato preenchido.
            "vazio": demanda["responsavel"] in ("", "Ninguém", "Sem responsável"),
        },
        {
            "rotulo": "Registrada em",
            "valor": demanda["criada_em"],
            "vazio": not demanda["criada_em"],
        },
        {
            "rotulo": "Origem",
            "valor": demanda["origem"],
            "vazio": not demanda["origem"],
        },
    ]
    if demanda["e_administrativa"]:
        itens.append(
            {
                "rotulo": "Área",
                "valor": demanda["area_demanda"],
                "vazio": not demanda["area_demanda"],
            }
        )
        if demanda["assunto_administrativo"]:
            itens.append(
                {
                    "rotulo": "Assunto",
                    "valor": demanda["assunto_administrativo"],
                    "vazio": False,
                }
            )
    elif demanda["area"]:
        itens.append({"rotulo": "Área", "valor": demanda["area"], "vazio": False})
    if demanda["tipo_problema"]:
        itens.append(
            {
                "rotulo": "Tipo",
                "campo": "tipo_problema",
                "valor": demanda["tipo_problema"],
                "vazio": False,
            }
        )
    if demanda["impacto"]:
        itens.append(
            {
                "rotulo": "Impacto",
                "campo": "impacto",
                "valor": demanda["impacto"],
                "vazio": False,
            }
        )
    if demanda["risco"]:
        itens.append(
            {
                "rotulo": "Risco",
                "campo": "risco",
                "valor": demanda["risco"],
                "vazio": False,
            }
        )
    # O "Pago" só existe quando os balanços ligaram algo a esta demanda: campo
    # vazio não aparece.
    if demanda["tem_pago"]:
        itens.append({"rotulo": "Pago", "valor": demanda["pago"], "vazio": False})
    return itens


def _frase_da_demanda(demanda, historico) -> str:
    """A frase que resume o estado atual, no idioma de quem acompanha."""
    if demanda["encerrada"]:
        rotulo = TipoEventoDemanda.CONCLUIDA.label
        indice = next(
            (
                posicao
                for posicao, item in enumerate(historico)
                if item["tipo"] == rotulo
            ),
            None,
        )
        if indice is None:
            return ""
        evento = historico[indice]
        # O relato do que foi feito vive na observação que a conclusão registra
        # logo depois do próprio evento de conclusão; no histórico — do mais
        # recente para o mais antigo —, ela aparece imediatamente antes dele.
        observacao = ""
        if indice > 0 and historico[indice - 1]["tipo"] == (
            TipoEventoDemanda.OBSERVACAO.label
        ):
            observacao = historico[indice - 1]["descricao"]
        frase = f"Concluída em {evento['momento']}"
        if evento["quem"]:
            frase = f"{frase} por {evento['quem']}"
        if observacao:
            frase = f"{frase}: {observacao}"
        return f"{frase}."
    # O histórico vem do mais recente para o mais antigo; a novidade é o
    # primeiro fato que não seja o próprio registro de criação.
    novidades = [
        item for item in historico if item["tipo"] != TipoEventoDemanda.CRIADA.label
    ]
    if novidades:
        return f"Última novidade: {novidades[0]['descricao'] or novidades[0]['tipo']}."
    return f"Ninguém registrou novidade desde {demanda['criada_em']}."


def _demanda_para_detalhe(demanda, usuario=None):
    """A demanda como a página dela precisa: os dados e o que dá para fazer.

    Além do que a lista mostra, entra o contexto que qualifica o problema — onde
    fica, sobre o que é e o que ele significa. Só o que existe aparece: campo
    sem resposta não vira linha vazia na tela.
    """
    area = area_do_contexto(demanda.local, demanda.equipamento)
    dados = _demanda_para_tela(demanda, usuario)
    # O que os balanços já pagaram por esta demanda. O pagamento liga à demanda
    # ou à manutenção que ela gerou — nunca aos dois —, então não há soma dupla:
    # o valor da manutenção é mostrado à parte, só para a gestão saber onde está.
    pago = vinculos.pago_da_demanda(demanda)
    manutencao_gerada = _manutencao_da_demanda(demanda)
    pago_na_manutencao = vinculos.pago_da_manutencao(manutencao_gerada) if manutencao_gerada else None
    dados.update(
        {
            "descricao": demanda.descricao,
            "assunto_curto": _assunto_do_cabecalho(demanda.titulo),
            "origem": demanda.get_origem_display(),
            "criado_por": _nome_de(demanda.criado_por),
            "criada_em": _momento_por_extenso(demanda.criado_em, timezone.localdate()),
            # Derivada, não guardada: a área sai do tipo do lugar cadastrado e,
            # quando só o equipamento se sabe, do lugar onde ele fica.
            "area": area.valor if area.existe else "",
            "area_motivo": area.motivo if area.existe else "",
            # A demanda administrativa tem a sua própria área — a do escritório,
            # e não a do lugar. É ela que a ficha mostra no lugar do local, junto
            # do assunto, para que a demanda de escritório não apareça vazia.
            "e_administrativa": demanda.e_administrativa,
            "area_demanda": demanda.get_area_display(),
            "assunto_administrativo": _rotulo_de(
                TipoAdministrativo, demanda.tipo_administrativo
            ),
            "visivel_para_morador": demanda.pode_aparecer_para_morador,
            # No cabeçalho o local só aparece quando existe: ali ele identifica a
            # ocorrência, ao lado do equipamento, e "sem local" não acrescenta. O
            # rótulo "Sem local" continua tendo valor na lista, não aqui.
            "local_detalhe": demanda.local_para_exibir or "",
            "equipamento": demanda.equipamento.nome if demanda.equipamento_id else "",
            "tipo_problema": _rotulo_de(TipoProblema, demanda.tipo_problema),
            "impacto": _rotulo_de(ImpactoDemanda, demanda.impacto),
            "risco": _rotulo_de(RiscoDemanda, demanda.risco),
            # O acompanhamento operacional: outra pergunta que não a situação.
            # Só o que existe vira linha no bloco compacto da tela.
            "acompanhamento": _acompanhamento_para_tela(demanda),
            # O retorno à parte interessada: quem espera, se já foi avisado e
            # por quem. Derivado do aguardando e do histórico — nada novo é
            # guardado, e nada é perguntado de novo a quem já registrou.
            "retorno": _retorno_para_tela(demanda),
            "ultima_movimentacao": _momento_da_ultima_movimentacao(demanda),
            # A ponte com a assembleia: marcada, a demanda entra no plano do
            # condomínio pelo assunto curto — nunca pelo título nem pela
            # unidade de quem pediu. Sem a marca, ela continua só da operação.
            "sugestao_para_plano": demanda.sugestao_para_plano,
            "assunto_do_plano": demanda.assunto_curto_do_plano,
            # O "Pago" desta demanda e o que os balanços ligaram à manutenção que
            # ela gerou, quando houver — o dinheiro aparece uma vez só.
            "pago": _dinheiro(pago),
            "tem_pago": pago > 0,
            "pagamentos": vinculos.pagamentos_para_tela(demanda, "demanda"),
            "pago_na_manutencao": (
                {
                    "titulo": manutencao_gerada.titulo,
                    "valor": _dinheiro(pago_na_manutencao),
                    "pk": manutencao_gerada.pk,
                }
                if pago_na_manutencao
                else None
            ),
        }
    )
    return dados


def _rotulo_de(escolhas, valor) -> str:
    """O rótulo humano de um valor guardado, ou nada quando não há valor."""
    if not valor:
        return ""
    try:
        return escolhas(valor).label
    except ValueError:
        return valor


# Os campos do histórico que a gestão lê melhor como dois valores lado a lado.
# O que fica de fora — local, equipamento, responsável — aparece pelo nome na
# própria frase do evento: identificador de cadastro não sobe para a tela.
ROTULOS_DO_HISTORICO = (
    ("status", "Situação"),
    ("prioridade", "Prioridade"),
    ("tipo_problema", "Tipo de problema"),
    ("impacto", "Impacto"),
    ("risco", "Risco"),
    ("prazo", "Prazo"),
    # O acompanhamento também aparece com o antes e o depois: por quem se
    # espera, o próximo passo, a data prometida, o que trava e quem acompanha.
    ("aguardando_tipo", "Aguardando"),
    ("aguardando_descricao", "O que se espera"),
    ("proxima_acao", "Próxima ação"),
    ("prazo_proxima_acao", "Prazo da próxima ação"),
    ("previsao", "Previsão"),
    ("impedimento", "Impedimento"),
)

ESCOLHAS_DO_HISTORICO = {
    "status": StatusDemanda,
    "prioridade": PrioridadeDemanda,
    "tipo_problema": TipoProblema,
    "impacto": ImpactoDemanda,
    "risco": RiscoDemanda,
    "aguardando_tipo": AguardandoTipo,
}


def _valor_do_historico(campo, valor) -> str:
    """Um valor guardado, como a gestão o lê agora — ou a ausência dele."""
    if campo == "aguardando_tipo":
        return _rotulo_de(AguardandoTipo, valor) or "ninguém"
    if not valor:
        return "não informado"
    if campo in ("prazo", "previsao", "prazo_proxima_acao"):
        try:
            return _prazo_por_extenso(date.fromisoformat(valor))
        except (TypeError, ValueError):
            return str(valor)
    escolhas = ESCOLHAS_DO_HISTORICO.get(campo)
    return _rotulo_de(escolhas, valor) if escolhas else str(valor)


def _mudancas_do_evento(evento):
    """O antes e o depois de cada campo, na língua da tela."""
    anteriores = evento.dados_anteriores or {}
    novos = evento.dados_novos or {}
    mudancas = []
    for campo, rotulo in ROTULOS_DO_HISTORICO:
        if campo not in anteriores and campo not in novos:
            continue
        mudancas.append(
            {
                "rotulo": rotulo,
                "antes": _valor_do_historico(campo, anteriores.get(campo)),
                "depois": _valor_do_historico(campo, novos.get(campo)),
            }
        )
    return mudancas


def _historico_para_tela(demanda):
    """O que aconteceu com a demanda, do começo para o fim.

    Cada evento vem com a frase que o descreve e, quando a mudança foi de um
    campo com vocabulário próprio, com o antes e o depois já traduzidos. As
    evidências que aquele evento trouxe aparecem presas a ele: a foto fica onde
    o relato ficou, e não numa galeria à parte.
    """
    hoje = timezone.localdate()
    eventos = (
        demanda.historico.select_related("usuario")
        .prefetch_related("evidencias")
        .order_by("-data_hora")
    )
    return [
        {
            "momento": _momento_por_extenso(evento.data_hora, hoje),
            "tipo": evento.get_tipo_evento_display(),
            "descricao": evento.descricao,
            "quem": _nome_de(evento.usuario),
            "mudancas": _mudancas_do_evento(evento),
            "evidencias": [
                _evidencia_para_tela(item) for item in evento.evidencias.all()
            ],
        }
        for evento in eventos
    ]


def _evidencia_para_tela(evidencia):
    """O mínimo para a tela: o que é e como pedir o arquivo.

    O endereço do arquivo não é resolvido aqui — quem o entrega é a view que
    confere a autorização. Guardar o endereço temporário no contexto só criaria
    uma URL assinada a mais para expirar sem uso.
    """
    return {
        "pk": evidencia.pk,
        "eh_video": evidencia.tipo_midia == TipoMidiaEvidencia.VIDEO,
        "eh_documento": evidencia.tipo_midia == TipoMidiaEvidencia.DOCUMENTO,
        "tipo": evidencia.get_tipo_midia_display(),
        "nome": evidencia.nome_original,
        "tamanho": formatar_tamanho(evidencia.tamanho_bytes),
    }


def _rascunho_para_tela(rascunho):
    """O que a revisão precisa saber sobre um arquivo ainda não confirmado.

    Como na evidência, o endereço do arquivo não mora aqui: a tela aponta para a
    view que confere a autorização e assina na hora. O que basta é o tipo, para
    escolher entre a miniatura da foto e o ícone do arquivo.
    """
    eh_imagem = rascunho.tipo_midia == TipoMidiaEvidencia.FOTO
    return {
        "pk": rascunho.pk,
        "eh_imagem": eh_imagem,
        "eh_video": rascunho.tipo_midia == TipoMidiaEvidencia.VIDEO,
        "eh_documento": rascunho.tipo_midia == TipoMidiaEvidencia.DOCUMENTO,
        "tipo": rascunho.get_tipo_midia_display(),
        "nome": rascunho.nome_original,
        "tamanho": formatar_tamanho(rascunho.tamanho_bytes),
    }


def _etapas_para_tela(etapas, atual):
    """Etapas com estado visual para o wizard."""
    indice_atual = next(
        (indice for indice, (chave, _, inativo) in enumerate(etapas) if chave == atual and not inativo),
        0,
    )
    return [
        {
            "chave": chave,
            "titulo": titulo,
            "numero": indice + 1,
            "ativa": chave == atual,
            "concluida": indice < indice_atual,
            "inativa": inativo,
        }
        for indice, (chave, titulo, inativo) in enumerate(etapas)
    ]


def _aba_da_demanda(aba):
    disponiveis = {chave for chave, _, inativa in ABAS_DA_DEMANDA if not inativa}
    return aba if aba in disponiveis else "visao_geral"


def _relacionadas_para_tela(demanda, manutencao):
    relacionadas = []
    if manutencao is not None:
        relacionadas.append(
            {
                "titulo": manutencao.titulo,
                "tipo": "Manutenção vinculada",
                "status": manutencao.get_status_display(),
                "url": reverse("manutencoes:detalhe", args=[manutencao.pk]),
            }
        )
    compra = _compra_da_demanda(demanda)
    if compra is not None:
        relacionadas.append(
            {
                "titulo": (
                    f"Compra: {_dinheiro_da_compra(compra)} · "
                    f"{_fornecedor_da_compra(compra)}"
                ),
                "tipo": "Compra registrada",
                "status": compra.get_status_display(),
                "url": reverse("compras:detalhe", args=[compra.pk]),
            }
        )
    return relacionadas


def _compra_da_demanda(demanda):
    """A compra mais recente ligada a esta demanda, quando existe uma."""
    return demanda.compras.order_by("-criado_em").first()


def _pedidos_agrupados_para_tela(demanda, pode_editar):
    """Quem pediu por esta demanda, somando o pedido original e os agrupados.

    É leitura da gestão: a tela do morador nunca recebe esta lista, porque nela
    estão os nomes de outras pessoas. Sem pedidos agrupados, não há bloco — uma
    demanda pedida por uma pessoa só não precisa dizer isso.
    """
    if not pode_editar:
        return None
    pedidos = list(demanda.pedidos_agrupados.select_related("solicitante"))
    if not pedidos:
        return None

    moradores, vistos = [], set()
    if demanda.solicitante_id:
        moradores.append(str(demanda.solicitante))
        vistos.add(demanda.solicitante_id)
    for pedido in pedidos:
        if pedido.solicitante_id:
            if pedido.solicitante_id in vistos:
                continue
            vistos.add(pedido.solicitante_id)
            moradores.append(str(pedido.solicitante))
        else:
            moradores.append("Morador não identificado")
    return {"total": len(moradores), "moradores": moradores}


def _dinheiro_da_compra(compra) -> str:
    """O total da compra como a gestão o lê."""
    return f"R$ {number_format(compra.total_calculado(), decimal_pos=2, force_grouping=True)}"


def _dinheiro(valor) -> str:
    """O dinheiro como a gestão o lê, ou a ausência dele."""
    if valor is None:
        return "Sem valor"
    return f"R$ {number_format(valor, decimal_pos=2, force_grouping=True)}"


def _fornecedor_da_compra(compra) -> str:
    """O fornecedor da compra, ou a ausência dele."""
    if not compra.fornecedor_id:
        return "Sem fornecedor"
    return compra.fornecedor.nome_razao_social


# Os termos que dizem que a demanda pede uma compra, na fala de quem a abriu.
# A regra mora no modelo (``parece_compra``) e é reaproveitada aqui.


def _demanda_e_de_compra(demanda) -> bool:
    """Se a demanda pede uma compra, pela linguagem do título e da natureza.

    A leitura é intencionalmente simples: basta o título ou a natureza falar de
    compra. Ela nunca bloqueia nada — só decide se a tela oferece registrar a
    compra junto da conclusão.
    """
    return parece_compra(demanda.titulo, demanda.get_tipo_problema_display())


def _resumo_da_atualizacao(
    demanda, proximo_status, texto, *, leitura=None, sugestao_por_manutencao=False
):
    """O que a tela mostra entre o relato e a confirmação.

    É um retrato do que aconteceria se esta pessoa confirmasse: o que o próprio
    relato sustentou e a consequência que ele teria. Nada aqui foi aplicado à
    demanda — a leitura propõe, a tela mostra, e só a confirmação chama o
    serviço oficial.

    ``sugestao_por_manutencao`` diz que a conclusão proposta não veio do relato,
    e sim do desfecho da manutenção vinculada — a tela explica essa origem para
    que a proposta não pareça ter saído do que foi escrito.
    """
    mudou_status = proximo_status != demanda.status
    situacao = StatusDemanda(proximo_status).label
    conclui = mudou_status and proximo_status == StatusDemanda.CONCLUIDA

    if not mudou_status:
        consequencia, tom = "A demanda continua na mesma situação.", "secondary"
    elif conclui:
        consequencia, tom = "A demanda será concluída.", "success"
    else:
        consequencia, tom = f"A demanda passará para {situacao}.", "info"

    return {
        "situacao": situacao,
        "mudou_status": mudou_status,
        "observacao": texto or "Sem observação adicional.",
        "identificado": list(leitura.identificado) if leitura else [],
        "consequencia": consequencia,
        "consequencia_tom": tom,
        "propoe_conclusao": conclui,
        "sugestao_por_manutencao": conclui and sugestao_por_manutencao,
        # O texto que o morador vai ler é oferecido só quando a situação muda.
        # Vem pré-preenchido pela regra, e a gestão ajusta antes de confirmar.
        "sugestao_morador": (
            _sugestao_para_morador(demanda, proximo_status) if mudou_status else ""
        ),
    }


def _proposta_de_acompanhamento(
    demanda, leitura, formulario_acompanhamento, *, enviado
):
    """Combina o que o relato sustenta com as correções explícitas da pessoa."""
    proposta = dict(leitura.acompanhamento_proposto())
    if enviado:
        enviados = formulario_acompanhamento.data
        for campo, valor in formulario_acompanhamento.cleaned_data.items():
            # Só o que a tela perguntou pode mudar: um campo ausente do envio não
            # é uma decisão de limpá-lo.
            if campo not in enviados:
                continue
            atual = getattr(demanda, campo)
            if campo == "responsavel_acompanhamento":
                atual = getattr(atual, "pk", None)
                valor = getattr(valor, "pk", None)
            if valor != atual:
                proposta[campo] = formulario_acompanhamento.cleaned_data[campo]
        # A data do próximo passo vencida é reafirmada mesmo sem troca: o
        # domínio registra "Data vencida mantida", e a demanda para de mentir.
        if (
            demanda.proximo_passo_ate
            and demanda.proximo_passo_ate < timezone.localdate()
            and "proximo_passo_ate" in enviados
            and "proximo_passo_ate" not in proposta
        ):
            proposta["proximo_passo_ate"] = formulario_acompanhamento.cleaned_data.get(
                "proximo_passo_ate"
            )
            proposta["proximo_passo"] = (
                formulario_acompanhamento.cleaned_data.get("proximo_passo") or ""
            )
    return proposta


def _resumo_acompanhamento_para_tela(demanda, proposta):
    """Traduz só as mudanças efetivas de acompanhamento para a revisão."""
    rotulos = {
        "aguardando_tipo": "Aguardando",
        "aguardando_descricao": "O que se espera",
        "proxima_acao": "Próxima ação",
        "prazo_proxima_acao": "Prazo da próxima ação",
        "previsao": "Previsão",
        "impedimento": "Impedimento",
        "responsavel_acompanhamento": "Quem acompanha",
        "proximo_passo": "Esperando",
        "proximo_passo_ate": "Até quando",
    }
    tipos_aguardados = dict(AguardandoTipo.choices)
    linhas = []
    for campo, valor in proposta.items():
        atual = getattr(demanda, campo)
        atual_comparavel = getattr(atual, "pk", atual)
        valor_comparavel = getattr(valor, "pk", valor)
        if atual_comparavel == valor_comparavel:
            # A data vencida reafirmada não muda, mas é uma decisão: aparece.
            if (
                campo == "proximo_passo_ate"
                and atual
                and atual < timezone.localdate()
            ):
                linhas.append({"rotulo": rotulos[campo], "valor": "Data vencida mantida"})
            continue

        if campo == "aguardando_tipo":
            exibicao = tipos_aguardados.get(valor, valor) if valor else "Remover definição"
        elif campo in {"prazo_proxima_acao", "previsao", "proximo_passo_ate"}:
            exibicao = valor.strftime("%d/%m/%Y") if valor else "Remover data"
        elif campo == "responsavel_acompanhamento":
            exibicao = str(valor) if valor else "Remover definição"
        elif campo == "impedimento" and not valor:
            exibicao = "Sem impedimento"
        else:
            exibicao = valor or "Remover definição"
        linhas.append({"rotulo": rotulos[campo], "valor": exibicao})
    return linhas


def _assunto_do_cabecalho(titulo):
    """O que o cabeçalho mostra quando o assunto guardado é um relato inteiro.

    Três coisas diferentes convivem aqui e não podem ser confundidas: o assunto
    real, escrito no campo de assunto; a descrição original, que é o relato
    inteiro; e este caso — registro antigo que guardou o relato no lugar do
    assunto. O que sai daqui é o terceiro: um começo de relato cortado para o
    cabeçalho não virar parágrafo. O corte é de apresentação e não produz
    assunto; não é derivação de assunto.

    É só leitura: o texto guardado continua íntegro e aparece por inteiro no
    título da aba e na descrição logo abaixo.

    Dívida controlada: demandas antigas podem possuir relato completo salvo no
    campo de assunto. Nada é reescrito automaticamente — sem limpeza em massa e
    sem migration de dados. A correção será uma rodada assistida: descrição
    original → sugestão de assunto curto → revisão humana → atualização.
    """
    return assunto_do_relato(titulo, limite=LIMITE_DO_ASSUNTO_NO_CABECALHO)


def _referencia_curta(demanda):
    """Identificador visual estável derivado do UUID, sem persistir novo número."""
    return f"D-{str(demanda.pk).split('-')[0].upper()}"


def _referencia_visual_temporaria(condominio, assunto):
    """Referência temporária da revisão, sem inventar número de domínio."""
    base = (assunto or str(condominio.pk)).encode("utf-8", errors="ignore")
    return f"Prévia {base.hex()[:6].upper()}"


def _contexto_curto(texto):
    """Trecho curto para a linha secundária da tabela."""
    linha = " ".join((texto or "").replace("\n", " ").split())
    if not linha:
        return "Sem contexto adicional."
    if len(linha) <= 72:
        return linha
    return f"{linha[:69].rstrip()}..."


PREFIXO_DO_REGISTRO_POR_EMAIL = "Registro recebido por e-mail."


def _registro_por_email(descricao):
    """A procedência de um registro que veio por e-mail, quando a descrição é isso.

    "Registro recebido por e-mail. Natureza: X." é forma de carga, não leitura:
    na lista vira um ícone com a natureza na dica. Só esse prefixo é reconhecido;
    qualquer outro texto é descrição comum.
    """
    texto = (descricao or "").strip()
    if not texto.startswith(PREFIXO_DO_REGISTRO_POR_EMAIL):
        return {"veio_por_email": False, "email_natureza": ""}
    natureza = ""
    if "Natureza:" in texto:
        natureza = texto.split("Natureza:", 1)[1].split(".", 1)[0].strip()
    return {"veio_por_email": True, "email_natureza": natureza}


def _repete_o_titulo(descricao, titulo):
    """A descrição que só repete o título não vira segunda linha na lista."""
    descricao = (descricao or "").strip()
    titulo = (titulo or "").strip()
    if not descricao or not titulo:
        return False
    return descricao == titulo or descricao.startswith(titulo)
