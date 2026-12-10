"""Views do núcleo: o painel e a decisão sobre as mensagens lidas.

O painel responde à pergunta que abre o sistema: *o que precisa da minha atenção
agora?* A resposta reúne origens que não se misturam: as manutenções cujo estado
real derivou uma atenção — lidas por ``apps.manutencoes.atencao`` e aqui apenas
agrupadas, nunca recalculadas; as demandas em aberto, lidas pelo próprio domínio
(``DemandaQuerySet.na_ordem_de_atencao``); e as mensagens que a leitura
identificou e não pôde seguir sozinha. Não existe caixa de entrada paralela, nem
menu de e-mail.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.balancos.constants import LayoutBalanco, StatusBalanco
from apps.balancos.models import BalancoMensal
from apps.balancos.services import saldo_final_conferido, saldo_final_gravado
from apps.balancos.permissoes import (
    condominios_para_ler,
    condominios_para_ler_publicados,
)
from apps.balancos.privacidade import (
    ROTULO_PRIVADO,
    linha_privada,
    linha_para_o_morador,
)
from apps.cadastros.permissoes import condominios_para_ver, pode_ver_cadastros
from apps.comunicacao.permissoes import pode_criar_comunicacao
from apps.condominios import logo
from apps.condominios.acesso import condominios_com_papel
from apps.core import audio, economia, email_acoes
from apps.core import pergunte as pergunte_servico
from apps.core.predio import niveis_do_predio
from apps.core.acompanhamento import (
    GESTO_ATUALIZAR,
    GESTO_ENCERRAR,
    GESTO_INICIAR,
    encerrar,
    iniciar,
    obter_acompanhamento,
    registrar_atualizacao,
)
from apps.core.email_interpretacao import Consequencia
from apps.core.meu_dia import (
    PAPEIS_DO_MEU_DIA,
    condominios_do_meu_dia,
    equipe_do_condominio,
    itens_do_meu_dia,
    perfil_so_operacional,
    pode_acompanhar_o_dia,
)
from apps.core.resumo_da_manha import (
    FRASE_SEM_URGENCIA,
    montar_resumo,
    pode_ver_resumo,
)
from apps.core.supervisao import (
    ORIGEM_DEMANDA,
    ORIGEM_MANUTENCAO,
    ORIGEM_ROTINA,
    BlocoDaSupervisao,
    obter_acoes_da_supervisao,
    pode_ver_acoes_da_supervisao,
)
from apps.demandas.excecoes import obter_excecoes_de_demandas
from apps.demandas.models import Demanda
from apps.demandas.permissoes import (
    condominios_para_criar,
    condominios_para_ver,
    pode_gerenciar_em_algum_condominio,
)
from apps.demandas.services import ErroDeDemanda, retorno_dos_moradores
from apps.estoque.permissoes import pode_ver_estoque
from apps.governanca.constants import PeriodicidadeCobranca
from apps.governanca.models import ContratoFornecedor
from apps.governanca.permissoes import condominios_para_gerenciar
from apps.governanca.vencimentos import vencimentos_proximos
from apps.inspecao.permissoes import condominios_para_gerenciar as condominios_do_inspetor
from apps.inspecao.servicos import resumo_para_home as resumo_do_inspetor
from apps.manutencoes.atencao import (
    ResumoDeAtencoes,
    TipoAtencao,
    obter_atencoes_de_manutencoes,
)
from apps.manutencoes.services import ErroDeManutencao
from apps.rotinas.constants import SITUACOES_PENDENTES
from apps.rotinas.models import ExecucaoRotina
from apps.rotinas.services import ErroDeRotina

# Quantas manutenções a Home mostra antes de oferecer "Ver todas". A lista
# inteira continua a um clique; a Home não vira painel.
LIMITE_DE_ATENCOES_NA_HOME = 5

# Mesmo corte para as demandas em aberto. A Home apresenta o topo da ordem de
# atenção; a lista inteira continua a um clique.
LIMITE_DE_DEMANDAS_NA_HOME = 5

# Mesmo corte para as exceções que pedem decisão de quem responde pelo
# condomínio. A Home mostra o que é mais imediato; o resto continua a um clique.
LIMITE_DE_EXCECOES_NA_HOME = 5

# O mesmo corte para os vencimentos que a gestão precisa lembrar de renovar.
LIMITE_DE_VENCIMENTOS_NA_HOME = 5

# O "Meu dia" na Home é só um aperitivo: os três primeiros itens e o atalho
# para a tela. A lista inteira continua a um clique.
LIMITE_DO_MEU_DIA_NA_HOME = 3

# O retorno dos moradores também é um aperitivo: as respostas "Não resolvido"
# mais recentes, com o percentual do mês. O resto continua no módulo.
LIMITE_DO_RETORNO_NA_HOME = 3

# O que já venceu ou vence hoje abre o painel. A lista mostra oito itens; o
# resto é revelado na própria Home, num "Ver mais" — nunca noutra página.
LIMITE_DO_PRECISA_NA_HOME = 8

# O que a tela mostra das leituras: só o que tem nome humano. Remetente,
# assunto e momento já estão no cabeçalho; o resto vira linha rotulada.
ROTULO_DO_FATO = {
    "anexo": "Arquivo recebido",
    "ordem_de_servico": "Ordem de serviço",
    "orcamento": "Orçamento",
    "contrato": "Contrato",
    "documento": "Documento",
    "valor": "Valor citado",
    "data_citada": "Data citada",
    "unidade": "Unidade",
    "equipamento": "Equipamento",
    "local": "Local",
    "fornecedor": "Fornecedor",
    "nome": "Nome",
    "placa": "Placa",
}


@login_required
def home(request):
    """Ponto de entrada do sistema depois do acesso.

    A seção operacional responde à mesma pergunta do painel — *o que precisa da
    minha atenção agora?* — reutilizando a leitura derivada das manutenções. A
    view não decide o que é atraso, conferência ou conclusão: recebe a lista
    pronta, corta o que é só "próxima" para um bloco próprio e limita o que
    cabe na tela. A regra mora em ``apps.manutencoes.atencao`` — aqui ela não se
    repete.

    As demandas seguem a mesma ideia: a Home não decide prioridade nem prazo —
    pede ao domínio a lista em aberto já na ordem de atenção, no escopo que a
    pessoa enxerga, e mostra só o topo. Nada é copiado para outra tabela.

    Quem responde pelo condomínio ganha ainda a leitura que pede uma decisão:
    as exceções derivadas das demandas em aberto (urgência, risco, aprovação,
    prazo vencido, falta de próximo passo). A derivação mora em
    ``apps.demandas.excecoes`` — a Home só apresenta. A supervisão e a operação
    não recebem este bloco: elas conduzem, quem decide é a gestão.

    Quem responde pela supervisão operacional ganha a área "O que precisa de
    você": as ações que a operação do dia pede, reunidas de manutenções, de
    ocorrências de rotina e de demandas com próximo passo combinado. A leitura
    derivada mora em ``apps.core.supervisao`` — a Home só agrupa por bloco e
    apresenta. Quem não tem o papel não recebe a área.
    """
    condominios_financeiros = list(
        (condominios_para_ler(request.user) | condominios_para_ler_publicados(
            request.user
        )).order_by("nome")
    )
    condominio_home = _condominio_da_home(request, condominios_financeiros)
    financeiro = _resumo_financeiro_da_home(request.user, condominio_home)
    experiencia_morador = bool(financeiro.get("morador"))

    # O perfil da operação vê um painel enxuto: só o que leva às Demandas e ao
    # "Meu dia", mais o atalho grande de registrar demanda por voz. Nada de
    # manutenção, vencimento, inspetor, financeiro, rotina ou portaria. Quem
    # responde pelo condomínio ou supervisiona segue com a home completa.
    so_operacional = perfil_so_operacional(request.user)

    atencao = (
        []
        if so_operacional
        else obter_atencoes_de_manutencoes(usuario=request.user)
    )
    resumo = ResumoDeAtencoes.de(atencao)

    # "Hoje" reúne o que exige ação; "Próximos dias" guarda o que ainda está por
    # vir. O único corte é o de "próxima" — precedência e texto vêm do domínio.
    do_agora = [item for item in atencao if item.tipo != TipoAtencao.PROXIMA]
    proximas = [item for item in atencao if item.tipo == TipoAtencao.PROXIMA]

    # A ordem é do domínio; aqui só se busca um item a mais para saber se há
    # excedente, sem uma contagem à parte. Com um condomínio só, o nome dele não
    # se repete na lista: não distingue nada.
    condominios_de_demanda = condominios_para_ver(request.user)
    um_condominio = condominios_de_demanda.count() <= 1
    demandas = (
        Demanda.objects.filter(condominio__in=condominios_de_demanda, ativo=True)
        .abertas()
        .na_ordem_de_atencao()
        .select_related("condominio", "local")
    )
    linhas_de_demanda = [
        _linha_de_demanda(item, com_condominio=not um_condominio)
        for item in demandas[: LIMITE_DE_DEMANDAS_NA_HOME + 1]
    ]

    # As exceções só fazem sentido para quem decide. A derivação é do domínio;
    # busca-se um item a mais apenas para saber se há excedente.
    excecoes = []
    if pode_gerenciar_em_algum_condominio(request.user):
        excecoes = [
            _linha_de_excecao(item, com_condominio=not um_condominio)
            for item in obter_excecoes_de_demandas(usuario=request.user)[
                : LIMITE_DE_EXCECOES_NA_HOME + 1
            ]
        ]

    # A área da supervisão operacional reúne o que pede a operação do dia. A
    # leitura é derivada em apps.core.supervisao; aqui só se agrupa por bloco.
    # Sem o papel, `None` — a área não existe para quem não a conduz.
    blocos_da_supervisao = _blocos_da_supervisao(request.user)

    # Os vencimentos que pedem uma decisão de renovação. Só quem responde pelo
    # condomínio recebe o bloco — a supervisão acompanha os registros, mas a
    # decisão de renovar não é dela. A leitura mora em apps.governanca.vencimentos;
    # aqui só se resolve o condomínio em vista e se corta o topo.
    vencimentos_de_hoje = []
    tem_mais_vencimentos = False
    condominios_geridos = list(condominios_para_gerenciar(request.user).order_by("nome"))

    # O uso da IA paga no mês: leitura de quem responde pelo condomínio — a
    # administradora e a síndica. O contador não guarda conteúdo nenhum, por
    # isso o bloco pode ser mostrado à gestão sem expor nada de ninguém.
    uso_de_ia = (
        economia.resumo_do_mes(condominios_geridos) if condominios_geridos else None
    )

    if condominios_geridos:
        proximos_vencimentos = vencimentos_proximos(
            _condominio_da_home(request, condominios_geridos)
        )
        vencimentos_de_hoje = proximos_vencimentos[:LIMITE_DE_VENCIMENTOS_NA_HOME]
        tem_mais_vencimentos = len(proximos_vencimentos) > LIMITE_DE_VENCIMENTOS_NA_HOME

    # O Inspetor na Home: quantos achados urgentes e os primeiros da lista, para
    # quem responde pelo condomínio. A leitura é do próprio app de inspeção —
    # aqui só se corta o topo. A supervisão não recebe o bloco.
    inspetor = None
    condominios_da_inspecao = list(
        condominios_do_inspetor(request.user).order_by("nome")
    )
    if condominios_da_inspecao:
        inspetor = resumo_do_inspetor(
            _condominio_da_home(request, condominios_da_inspecao)
        )

    # O que "precisa de você": o que já venceu ou vence hoje. Reúne, sem repetir
    # regra, o que cada módulo já responde — vencimentos próximos da governança,
    # demandas com prazo (ou próxima ação) até hoje e atividades programadas
    # atrasadas. Abre o painel para quem responde pelo condomínio; a lista
    # completa fica na própria Home, num "Ver mais".
    hoje = timezone.localdate()
    precisa_de_voce = (
        _precisa_de_voce(condominios_geridos, hoje) if condominios_geridos else []
    )

    # O "Meu dia" na Home é o aperitivo de quem conduz a operação do dia: os
    # três primeiros itens do condomínio em vista. A leitura é a mesma da tela
    # (apps.core.meu_dia); aqui só se corta o topo. Só quem conduz o próprio dia
    # recebe o bloco — a administradora e a síndica acompanham o dia da equipe
    # na tela, mas o bloco da Home continua sendo de quem executa.
    meu_dia_condominios = list(
        condominios_com_papel(request.user, PAPEIS_DO_MEU_DIA).order_by("nome")
    )
    meu_dia_itens = []
    meu_dia_total = 0
    tem_mais_meu_dia = False
    if meu_dia_condominios:
        itens_do_dia = itens_do_meu_dia(
            request.user, _condominio_da_home(request, meu_dia_condominios)
        )
        meu_dia_itens = itens_do_dia[:LIMITE_DO_MEU_DIA_NA_HOME]
        meu_dia_total = len(itens_do_dia)
        tem_mais_meu_dia = len(itens_do_dia) > LIMITE_DO_MEU_DIA_NA_HOME

    # O retorno dos moradores é a voz de quem pediu, e não a leitura da
    # operação. Quem responde pelo condomínio — administradora, síndica e
    # supervisão — recebe as respostas "Não resolvido" recentes e o percentual
    # do mês. A leitura mora em apps.demandas.services; aqui só se resolve o
    # condomínio em vista e se corta o topo.
    retorno_dos_moradores_do_dia = {
        "disponivel": False,
        "nao_resolvidos": [],
        "percentual_resolvido": None,
        "total_no_mes": 0,
    }
    tem_mais_retorno = False
    condominios_do_retorno = (
        []
        if so_operacional
        else list(condominios_para_criar(request.user).order_by("nome"))
    )
    if condominios_do_retorno:
        retorno = retorno_dos_moradores(
            _condominio_da_home(request, condominios_do_retorno)
        )
        tem_mais_retorno = len(retorno["nao_resolvidos"]) > LIMITE_DO_RETORNO_NA_HOME
        retorno["nao_resolvidos"] = retorno["nao_resolvidos"][:LIMITE_DO_RETORNO_NA_HOME]
        retorno["disponivel"] = True
        retorno_dos_moradores_do_dia = retorno

    # O marcador do topo conta o que precisa de atenção. Para a supervisão, esse
    # número é o das ações dela — os blocos já cobrem tudo. Para quem responde
    # pelo condomínio, soma-se ao que as manutenções já contam o que ainda faltava
    # entrar: vencimentos próximos, prazos de hoje e atividades atrasadas.
    total_de_hoje = resumo.total - resumo.proximas
    if blocos_da_supervisao is not None:
        total_de_hoje = sum(len(bloco["itens"]) for bloco in blocos_da_supervisao)
    elif condominios_geridos:
        total_de_hoje += len(precisa_de_voce)

    return render(
        request,
        "pages/home.html",
        {
            "home_condominio": condominio_home,
            "condominios_financeiros": condominios_financeiros,
            "financeiro": financeiro,
            "experiencia_morador": experiencia_morador,
            "so_operacional": so_operacional,
            "pendencias": (
                email_acoes.pendencias_para(request.user)
                if not experiencia_morador and not so_operacional
                else []
            ),
            "atencao_de_hoje": [
                _linha_de_atencao(item)
                for item in do_agora[:LIMITE_DE_ATENCOES_NA_HOME]
            ],
            # Tudo o que merece atenção menos o que é apenas futuro.
            "total_de_hoje": total_de_hoje,
            "tem_mais_atencao": len(do_agora) > LIMITE_DE_ATENCOES_NA_HOME,
            "atencao_proxima": [_linha_de_atencao(item) for item in proximas],
            "blocos_da_supervisao": blocos_da_supervisao or [],
            "demandas_de_hoje": linhas_de_demanda[:LIMITE_DE_DEMANDAS_NA_HOME],
            "tem_mais_demandas": len(linhas_de_demanda) > LIMITE_DE_DEMANDAS_NA_HOME,
            "excecoes": excecoes[:LIMITE_DE_EXCECOES_NA_HOME],
            "tem_mais_excecoes": len(excecoes) > LIMITE_DE_EXCECOES_NA_HOME,
            "vencimentos_de_hoje": vencimentos_de_hoje,
            "tem_mais_vencimentos": tem_mais_vencimentos,
            "inspetor": inspetor,
            "precisa_de_voce": precisa_de_voce[:LIMITE_DO_PRECISA_NA_HOME],
            "precisa_de_voce_restante": precisa_de_voce[LIMITE_DO_PRECISA_NA_HOME:],
            "precisa_de_voce_excedente": max(
                0, len(precisa_de_voce) - LIMITE_DO_PRECISA_NA_HOME
            ),
            "meu_dia_itens": meu_dia_itens,
            "meu_dia_total": meu_dia_total,
            "tem_mais_meu_dia": tem_mais_meu_dia,
            "retorno_moradores": retorno_dos_moradores_do_dia,
            "tem_mais_retorno": tem_mais_retorno,
            "uso_de_ia": uso_de_ia,
        },
    )


@login_required
def meu_dia(request):
    """O que a pessoa logada precisa fazer hoje, num só lugar.

    A tela não decide o que conta como atraso nem o que é "meu": cada módulo
    responde com o que já responde e a leitura reúne (``apps.core.meu_dia``).
    Aqui só se resolve o condomínio em vista — o mesmo do resto do sistema, com
    a escolha do endereço conferida contra a lista autorizada — e se apresenta.

    Quem responde pelo condomínio — administradora e síndica — pode ver o dia de
    alguém da equipe pelo parâmetro ``?pessoa=``. Para os demais, o parâmetro é
    ignorado e a tela mostra o próprio dia: ninguém lê o dia alheio por engano.
    """
    condominios = list(condominios_do_meu_dia(request.user))
    condominio = _condominio_da_home(request, condominios)

    # A escolha de quem ver só existe para quem acompanha o dia da equipe neste
    # condomínio; os demais nunca saem do próprio dia.
    pode_acompanhar = pode_acompanhar_o_dia(request.user, condominio)
    equipe = equipe_do_condominio(condominio) if pode_acompanhar else []
    pessoa_escolhida = (
        _pessoa_do_dia_escolhida(request, equipe) if pode_acompanhar else None
    )
    pessoa_vista = request.user
    if pessoa_escolhida is not None:
        pessoa_vista = get_object_or_404(
            get_user_model(), pk=pessoa_escolhida["id"]
        )

    itens = itens_do_meu_dia(pessoa_vista, condominio)
    return render(
        request,
        "pages/core/meu_dia.html",
        {
            "condominios": condominios,
            "condominio_atual": condominio,
            "logo_do_condominio": logo.endereco(condominio),
            "mostrar_seletor": len(condominios) > 1,
            "itens": itens,
            "total": len(itens),
            "saudacao": _saudacao_do_dia(),
            # O seletor e a faixa de pré-visualização existem só para quem
            # acompanha o dia da equipe.
            "pode_acompanhar": pode_acompanhar,
            "equipe": equipe,
            "pessoa_escolhida": pessoa_escolhida,
            # A retirada rápida só aparece para quem alcança o estoque deste
            # condomínio. O ícone é do dia a dia: pegar material sem trabalho.
            "pode_retirar_material": pode_ver_estoque(request.user, condominio),
            # A prévia do resumo da manhã só aparece para quem o recebe.
            "pode_ver_resumo": pode_ver_resumo(request.user, condominio),
        },
    )


@login_required
def resumo_da_manha(request):
    """A prévia, na tela, do mesmo resumo que a síndica e a supervisão recebem.

    Não decide o que é urgente: lê pela mesma regra do e-mail
    (``apps.core.resumo_da_manha``) e só apresenta. Quem abre é quem recebe —
    a síndica e a supervisão do condomínio em vista; os demais não entram.
    """
    condominios = list(condominios_do_meu_dia(request.user))
    condominio = _condominio_da_home(request, condominios)
    if not pode_ver_resumo(request.user, condominio):
        raise PermissionDenied("Esta pessoa não recebe o resumo da manhã.")

    resumo = montar_resumo(condominio)
    return render(
        request,
        "pages/core/resumo_da_manha.html",
        {
            "condominios": condominios,
            "condominio_atual": condominio,
            "logo_do_condominio": logo.endereco(condominio),
            "mostrar_seletor": len(condominios) > 1,
            "resumo": resumo,
            "blocos": resumo.blocos,
            "frase_vazio": FRASE_SEM_URGENCIA,
        },
    )


def _pessoa_do_dia_escolhida(request, equipe):
    """A pessoa cujo dia a gestão quer ver, ou None quando é o próprio dia.

    Um id fora da equipe do condomínio — e que não seja o próprio pedinte — não
    existe para esta tela: a resposta é 404, para não revelar quem está fora do
    alcance de quem pergunta. Um parâmetro vazio ou ilegível não escolhe
    ninguém: a tela segue no próprio dia.
    """
    pedido = (request.GET.get("pessoa") or "").strip()
    if not pedido or pedido == str(request.user.pk):
        return None
    membro = next((item for item in equipe if item["id"] == pedido), None)
    if membro is None:
        raise Http404("Pessoa não encontrada na equipe do condomínio.")
    return membro


def _saudacao_do_dia() -> str:
    """A saudação do topo, pelo horário do servidor."""
    hora = timezone.localtime().hour
    if hora < 12:
        return "Bom dia"
    if hora < 18:
        return "Boa tarde"
    return "Boa noite"


@login_required
def predio(request):
    """O prédio visto por dentro, com o estado vivo de cada nível.

    A tela lê o mesmo condomínio em vista que o resto do sistema — pela escolha
    do endereço conferida contra a lista autorizada — e barra quem não enxerga os
    cadastros: o mapa é a operação do condomínio, e o morador não entra nele.

    O status de cada nível e o que há dentro dele vêm prontos de
    ``apps.core.predio``: a tela não recalcula nada, só desenha.
    """
    condominios = list(condominios_para_ver(request.user))
    condominio = _condominio_da_home(request, condominios)
    if not pode_ver_cadastros(request.user, condominio):
        raise PermissionDenied("Esta pessoa não pode ver o prédio.")

    leitura = niveis_do_predio(condominio)
    return render(
        request,
        "pages/predio/predio.html",
        {
            "condominios": condominios,
            "condominio_atual": condominio,
            "logo_do_condominio": logo.endereco(condominio),
            "mostrar_seletor": len(condominios) > 1,
            "niveis": leitura.niveis,
            "niveis_lista": leitura.lista,
            "sem_local": leitura.sem_local,
        },
    )


# -- Pergunte ao prédio ---------------------------------------------------------
#
# A pergunta em voz ou texto é respondida por consultas do sistema, não pela IA:
# a IA local só escolhe qual consulta roda. Quem pergunta é quem responde pelo
# condomínio — síndica, administradora e supervisão. O histórico recente fica na
# sessão da própria pessoa e nunca guarda a resposta.

PAPEIS_DA_PERGUNTA = pergunte_servico.PAPEIS_DA_PERGUNTA
CHAVE_HISTORICO = "pergunte_ao_predio_historico"
LIMITE_HISTORICO = 20


@login_required
def pergunte(request):
    """A caixa de perguntas do prédio, respondida com as consultas do sistema.

    A tela resolve o condomínio em vista pela mesma regra do resto — a escolha
    do endereço conferida contra a lista autorizada — e barra quem não responde
    pelo condomínio. A pergunta chega por texto ou por voz e é lida pelo
    catálogo de ``apps.core.pergunte``; a resposta vem com os links de origem.
    """
    condominios = list(condominios_com_papel(request.user, PAPEIS_DA_PERGUNTA))
    condominio = _condominio_da_home(request, condominios)
    if condominio is None:
        raise PermissionDenied("Esta pessoa não pode perguntar ao prédio.")

    pergunta = (request.GET.get("q") or "").strip()
    resultado = None
    if pergunta:
        resultado = pergunte_servico.escolher(pergunta, condominio)
        pergunte_servico.registrar_escolha(pergunta, resultado, condominio)
        _anotar_no_historico(request, pergunta, resultado.get("funcao") or "")

    return render(
        request,
        "pages/core/pergunte.html",
        {
            "condominios": condominios,
            "condominio_atual": condominio,
            "logo_do_condominio": logo.endereco(condominio),
            "mostrar_seletor": len(condominios) > 1,
            "termo": pergunta,
            "resultado": resultado,
            "historico": request.session.get(CHAVE_HISTORICO, []),
            "exemplos": [
                "Quanto gastamos com a piscina em 2025?",
                "Quando foi a última limpeza da caixa d'água?",
                "O que a AGE decidiu sobre a fachada?",
            ],
        },
    )


@login_required
@require_POST
def pergunte_transcrever(request):
    """Transforma a fala em texto da pergunta — e para aí.

    É a mesma porta de áudio das outras telas, com a permissão da pergunta:
    quem pergunta, dita. O texto cai no campo que a pessoa digitaria e o áudio é
    descartado; interpretar a pergunta segue sendo trabalho do catálogo.
    """
    autorizados = condominios_com_papel(request.user, PAPEIS_DA_PERGUNTA)
    if not autorizados.exists():
        raise Http404("Nenhum condomínio disponível.")
    escolhido = (request.POST.get("condominio") or "").strip()
    condominio = autorizados.first()
    if escolhido:
        try:
            condominio = autorizados.filter(pk=escolhido).first()
        except (ValueError, TypeError):
            condominio = None
    if condominio is None:
        raise Http404("Condomínio não autorizado.")

    arquivo = request.FILES.get("audio")
    resultado = audio.transcrever(
        audio.PedidoDeAudio(
            conteudo=audio.ler_conteudo(arquivo),
            nome_do_arquivo=getattr(arquivo, "name", ""),
            content_type=getattr(arquivo, "content_type", ""),
            condominio=condominio,
            usuario=request.user,
            contexto="pergunte",
        )
    )
    if resultado.obtida:
        return JsonResponse({"texto": resultado.texto})
    return JsonResponse({"mensagem": resultado.erro})


def _anotar_no_historico(request, pergunta: str, funcao: str) -> None:
    """Guarda a pergunta no histórico da própria pessoa, sem repetição.

    A pergunta repetida sobe para o topo, em vez de aparecer duas vezes. Nada
    da resposta entra aqui: o histórico guarda o que foi perguntado e a consulta
    usada, e só as últimas são mantidas.
    """
    historico = [
        item
        for item in request.session.get(CHAVE_HISTORICO, [])
        if item.get("pergunta") != pergunta
    ]
    historico.insert(
        0,
        {
            "pergunta": pergunta,
            "funcao": funcao,
            "quando": timezone.localtime().strftime("%d/%m/%Y %H:%M"),
        },
    )
    request.session[CHAVE_HISTORICO] = historico[:LIMITE_HISTORICO]


@login_required
def transparencia(request, pk):
    """Transparência agregada, sem arquivos nem detalhes administrativos."""
    balanco = _balanco_para_transparencia(request.user, pk)
    competencia_solicitada = (request.GET.get("periodo") or "").strip()
    if competencia_solicitada:
        selecionado = _balanco_para_transparencia(
            request.user, competencia_solicitada
        )
        if selecionado.condominio_id != balanco.condominio_id:
            raise Http404
        return redirect("core:transparencia", pk=selecionado.pk)

    dados_validados = _dados_validados_do_balanco(balanco)
    leitura = dados_validados.get("leitura")
    leitura = leitura if isinstance(leitura, dict) else {}
    categorias = _categorias_publicas(leitura)
    valores_das_categorias = [
        _decimal_financeiro(item.get("total"))
        for item in leitura.get("categorias") or []
        if isinstance(item, dict)
    ]
    total_categorias = (
        sum(valores_das_categorias, start=Decimal("0.00"))
        if all(valor is not None for valor in valores_das_categorias)
        else None
    )
    pode_ver_lancamentos = condominios_para_ler(request.user).filter(
        pk=balanco.condominio_id
    ).exists()
    lancamentos = (
        _lancamentos_publicos(
            leitura, numeros=_numeros_de_comprovante(balanco)
        )
        if pode_ver_lancamentos
        else []
    )
    categorias_disponiveis = sorted(
        {
            (item["categoria"], item["categoria_nome"])
            for item in lancamentos
        },
        key=lambda item: item[1].casefold(),
    )
    categoria_selecionada = (request.GET.get("categoria") or "").strip()
    fornecedor_busca = (request.GET.get("fornecedor") or "").strip()[:80]
    lancamentos_filtrados = [
        item
        for item in lancamentos
        if (
            not categoria_selecionada
            or item["categoria"] == categoria_selecionada
        )
        and (
            not fornecedor_busca
            or fornecedor_busca.casefold() in item["fornecedor"].casefold()
        )
    ]
    lancamentos_filtrados.sort(
        key=lambda item: item["_valor"], reverse=True
    )
    lancamentos_identificados = sum(
        (item["_valor"] for item in lancamentos), start=Decimal("0.00")
    )
    total_declarado = _decimal_financeiro(
        dados_validados.get("despesas_total")
    )
    diferenca_categorias = (
        total_declarado - total_categorias
        if total_declarado is not None and total_categorias is not None
        else None
    )
    diferenca_detalhamento = (
        total_declarado - lancamentos_identificados
        if total_declarado is not None
        else None
    )
    balancos_visiveis = _balancos_visiveis(
        request.user, balanco.condominio
    )
    # A categoria é a fatia principal da despesa. Ao lado do mês vai a média da
    # própria categoria nos últimos doze meses: é contra o seu normal que o mês
    # ganha sentido. Só a gestão vê essa régua.
    if pode_ver_lancamentos:
        medias_por_categoria = _medias_de_categorias(
            balancos_visiveis, balanco.competencia
        )
        categorias = [
            {
                **categoria,
                "media": _moeda_da_home(
                    medias_por_categoria.get(categoria["codigo"])
                ),
            }
            for categoria in categorias
        ]
    periodos = list(
        balancos_visiveis.order_by("-competencia", "-versao")[:12]
    )
    if all(periodo.pk != balanco.pk for periodo in periodos):
        periodos.append(balanco)
        periodos.sort(key=lambda periodo: (periodo.competencia, periodo.versao))
        periodos.reverse()
    evolucao = _evolucao_financeira(balancos_visiveis, balanco)
    anterior = _balanco_do_mes_anterior(request.user, balanco)
    atual_receitas = _decimal_financeiro(
        dados_validados.get("receitas_total")
    )
    atual_despesas = _decimal_financeiro(
        dados_validados.get("despesas_total")
    )
    despesas_anteriores = (
        _decimal_financeiro(
            _dados_validados_do_balanco(anterior).get("despesas_total")
        )
        if anterior
        else None
    )
    # Compromisso, fornecedores, natureza e receitas são outras leituras do mesmo
    # balanço — nenhuma delas contabiliza o período de novo. O compromisso vem
    # dos contratos com cobrança mensal em vigor, que são obrigação assumida, não
    # pagamento; por isso aparece ao lado do saldo, sem entrar nele.
    compromisso = _contratos_mensais_vigentes(balanco.condominio)
    fornecedores = (
        _fornecedores_do_periodo(lancamentos) if pode_ver_lancamentos else []
    )
    naturezas = _naturezas_agregadas(leitura)
    receitas_por_tipo = _receitas_por_tipo(leitura)
    gasto_por_unidade = _gasto_por_unidade(atual_despesas, balanco.condominio)

    variacao = None
    if atual_despesas is not None and despesas_anteriores is not None:
        diferenca = atual_despesas - despesas_anteriores
        variacao = {
            "diferenca": _moeda_da_home(abs(diferenca)),
            "direcao": (
                "aumentaram"
                if diferenca > 0
                else "diminuíram"
                if diferenca < 0
                else "permaneceram iguais"
            ),
            "percentual": (
                _decimal_para_tela((abs(diferenca) / despesas_anteriores) * 100)
                if despesas_anteriores and diferenca
                else None
            ),
        }

    # A visão de conjunto é da gestão: caixa do último mês, resultado de doze
    # meses, a série do saldo conferido e os avisos de conferência. O morador
    # continua vendo só o mês publicado, sem esta camada.
    da_gestao = pode_ver_lancamentos
    visao_geral = (
        _visao_geral_do_periodo(balancos_visiveis) if da_gestao else {}
    )
    avisos = _avisos_do_financeiro(balanco, balancos_visiveis) if da_gestao else []

    return render(
        request,
        "pages/core/transparencia.html",
        {
            "balanco": balanco,
            "pode_ver_lancamentos": pode_ver_lancamentos,
            "da_gestao": da_gestao,
            "competencia": _competencia_para_tela(balanco.competencia),
            "receitas": _moeda_da_home(
                atual_receitas
            ),
            "despesas": _moeda_da_home(atual_despesas),
            "saldo_periodo": _moeda_da_home(
                atual_receitas - atual_despesas
                if atual_receitas is not None and atual_despesas is not None
                else None
            ),
            "saldo_conferido": _moeda_da_home(saldo_final_conferido(balanco)),
            "visao_geral": visao_geral,
            "avisos": avisos,
            "categorias": categorias,
            "total_categorias": _moeda_da_home(total_categorias),
            "diferenca_categorias": _moeda_da_home(
                abs(diferenca_categorias)
                if diferenca_categorias is not None
                else None
            ),
            "categorias_incompletas": (
                diferenca_categorias is not None and diferenca_categorias != 0
            ),
            "categorias_excedem_total": (
                diferenca_categorias is not None and diferenca_categorias < 0
            ),
            "periodos": periodos,
            "evolucao": evolucao,
            "categorias_disponiveis": categorias_disponiveis,
            "categoria_selecionada": categoria_selecionada,
            "fornecedor_busca": fornecedor_busca,
            "lancamentos": [
                {key: value for key, value in item.items() if key != "_valor"}
                for item in lancamentos_filtrados
            ],
            "principais_gastos": [
                {key: value for key, value in item.items() if key != "_valor"}
                for item in lancamentos_filtrados[:3]
            ],
            "total_detalhado": _moeda_da_home(lancamentos_identificados),
            "diferenca_detalhamento": _moeda_da_home(
                abs(diferenca_detalhamento)
                if diferenca_detalhamento is not None
                else None
            ),
            "detalhamento_incompleto": (
                diferenca_detalhamento is not None
                and diferenca_detalhamento != 0
            ),
            "detalhamento_excede_total": (
                diferenca_detalhamento is not None
                and diferenca_detalhamento < 0
            ),
            "balanco_anterior": anterior,
            "competencia_anterior": (
                _competencia_para_tela(anterior.competencia) if anterior else ""
            ),
            "despesas_anteriores": _moeda_da_home(despesas_anteriores),
            "variacao": variacao,
            "compromisso": compromisso,
            "fornecedores": fornecedores,
            "naturezas": naturezas,
            "receitas_por_tipo": receitas_por_tipo,
            "gasto_por_unidade": gasto_por_unidade,
            "fonte_do_balanco": _fonte_do_balanco(balanco),
        },
    )


def _condominio_da_home(request, condominios):
    """Resolve o condomínio pedido dentro do escopo financeiro da pessoa."""
    escolhido = (request.GET.get("condominio") or "").strip()
    try:
        escolhido = UUID(escolhido)
    except (ValueError, TypeError, AttributeError):
        escolhido = None
    if escolhido:
        return next(
            (condominio for condominio in condominios if condominio.pk == escolhido),
            None,
        ) or (condominios[0] if condominios else None)
    return condominios[0] if condominios else None


def _resumo_financeiro_da_home(usuario, condominio) -> dict:
    """Lê totais apenas de balanço oficial e permitido para este perfil."""
    vazio = {"disponivel": False, "morador": False}
    if condominio is None:
        return vazio

    if condominios_para_ler(usuario).filter(pk=condominio.pk).exists():
        balancos = BalancoMensal.objects.filter(
            condominio=condominio,
            status__in=(StatusBalanco.VALIDADO, StatusBalanco.PUBLICADO),
        )
        morador = False
    elif condominios_para_ler_publicados(usuario).filter(pk=condominio.pk).exists():
        balancos = BalancoMensal.objects.filter(
            condominio=condominio, status=StatusBalanco.PUBLICADO
        )
        morador = True
    else:
        return vazio

    balanco = balancos.order_by("-competencia", "-versao").first()
    compromissos = _contratos_mensais_vigentes(condominio)
    if balanco is None:
        return {
            "disponivel": True,
            "morador": morador,
            "sem_balanco": True,
            "condominio": condominio,
            "contratos_mensais": compromissos,
        }

    validado = _dados_validados_do_balanco(balanco)
    receitas = _decimal_financeiro(validado.get("receitas_total"))
    despesas = _decimal_financeiro(validado.get("despesas_total"))
    saldo_periodo = receitas - despesas if receitas is not None and despesas is not None else None
    return {
        "disponivel": True,
        "morador": morador,
        "sem_balanco": False,
        "balanco": balanco,
        "competencia": _competencia_para_tela(balanco.competencia),
        "receitas": _moeda_da_home(receitas),
        "despesas": _moeda_da_home(despesas),
        "saldo_periodo": _moeda_da_home(saldo_periodo),
        "contratos_mensais": compromissos,
    }


def _contratos_mensais_vigentes(condominio) -> dict | None:
    """Resume obrigações de contrato sem tratá-las como pagamento pendente."""
    contratos = ContratoFornecedor.objects.filter(
        condominio=condominio,
        periodicidade_cobranca=PeriodicidadeCobranca.MENSAL,
    ).vigentes()
    agregado = contratos.aggregate(
        quantidade=Count("pk"),
        sem_valor=Count("pk", filter=Q(valor__isnull=True)),
        total=Sum("valor"),
    )
    if not agregado["quantidade"]:
        return None
    return {
        "quantidade": agregado["quantidade"],
        "valor": (
            _moeda_da_home(agregado["total"])
            if not agregado["sem_valor"] and agregado["total"] is not None
            else None
        ),
    }


def _dados_validados_do_balanco(balanco) -> dict:
    dados = balanco.dados_validados
    return dados if isinstance(dados, dict) else {}


def _fonte_do_balanco(balanco) -> str:
    """De onde veio este mês, dito numa linha para quem lê o demonstrativo.

    O balancete antigo da administradora anterior e o mês lançado à mão não
    podem se apresentar ao morador como o balanço mensal de sempre: a frase de
    fonte diz o que aquele número é.
    """
    if balanco.layout_detectado == LayoutBalanco.LEGADO:
        return "Fonte: balancete da administradora anterior"
    if balanco.layout_detectado == LayoutBalanco.DESCONHECIDO:
        return "Lançado pela síndica"
    return "Fonte: balanço mensal confirmado pela gestão"


def _balanco_para_transparencia(usuario, pk):
    """Autoriza gestão em dados confirmados e moradores só no que foi publicado."""
    return get_object_or_404(_balancos_visiveis(usuario), pk=pk)


def _balancos_visiveis(usuario, condominio=None):
    """Queryset de balanços no escopo financeiro permitido à pessoa."""
    gerenciaveis = condominios_para_ler(usuario)
    publicos = condominios_para_ler_publicados(usuario)
    balancos = BalancoMensal.objects.select_related("condominio").filter(
        Q(
            condominio__in=gerenciaveis,
            status__in=(StatusBalanco.VALIDADO, StatusBalanco.PUBLICADO),
        )
        | Q(condominio__in=publicos, status=StatusBalanco.PUBLICADO)
    )
    if condominio is not None:
        balancos = balancos.filter(condominio=condominio)
    return balancos


def _balanco_do_mes_anterior(usuario, balanco):
    """Retorna apenas a competência imediatamente anterior, no mesmo acesso."""
    competencia = balanco.competencia
    anterior = date(
        competencia.year - (competencia.month == 1),
        12 if competencia.month == 1 else competencia.month - 1,
        1,
    )
    return (
        _balancos_visiveis(usuario, balanco.condominio)
        .filter(competencia=anterior)
        .order_by("-versao")
        .first()
    )


def _lancamentos_publicos(leitura, *, numeros=()) -> list[dict]:
    """Prepara detalhes do demonstrativo sem expor o fluxo técnico do PDF."""
    from apps.balancos import correcoes
    from apps.balancos.categorias import rotulo

    efetivas = correcoes.despesas_efetivas(leitura)
    originais = {
        item.get("id"): item
        for item in leitura.get("despesas") or []
        if isinstance(item, dict)
    }
    resultado = []
    for item in efetivas:
        valor = _decimal_financeiro(item.get("valor"))
        if valor is None:
            continue
        original = originais.get(item.get("id"), {})
        pagina = ((original.get("procedencia") or {}).get("pagina"))
        data = item.get("data") or ""
        try:
            data = date.fromisoformat(data).strftime("%d/%m/%Y") if data else ""
        except (TypeError, ValueError):
            data = ""
        categoria = item.get("categoria_eithra") or "nao_classificado"
        resultado.append(
            {
                # A linha que identifica pessoa ou unidade não vai ao morador
                # como está: o valor continua, o nome vira "Outras despesas".
                "descricao": (
                    linha_para_o_morador(item.get("descricao"))
                    or "Despesa sem descrição"
                ),
                "valor": _moeda_da_home(valor),
                "data": data,
                "fornecedor": item.get("fornecedor") or "",
                "categoria": categoria,
                "categoria_nome": rotulo(categoria),
                "origem": (
                    "Incluído pela gestão"
                    if item.get("manual")
                    else "Demonstrativo mensal"
                ),
                "pagina": pagina if isinstance(pagina, int) else None,
                # O clipe da linha: o comprovante existe quando o número da
                # linha é o de um comprovante anexo ao balancete.
                "tem_comprovante": bool(numeros)
                and (item.get("documento") or "") in numeros,
                "_valor": valor,
            }
        )
    return resultado


def _numeros_de_comprovante(balanco) -> set[str]:
    """Os números dos comprovantes anexos ao balanço, lidos do próprio PDF.

    A leitura é de conferência e não pode derrubar a transparência: sem o
    arquivo acessível, nenhuma linha ganha o clipe.
    """
    from apps.balancos.comprovantes import extrair_comprovantes

    try:
        return {comprovante.numero for comprovante in extrair_comprovantes(balanco)}
    except Exception:  # pragma: no cover - depende do arquivo guardado
        return set()


# A folga da conferência. Um centavo de arredondamento não é erro; daí para
# cima, a gestão precisa saber onde olhar.
TOLERANCIA_DO_SALDO = Decimal("1.00")
TOLERANCIA_DA_CADEIA = Decimal("0.50")


def _mes_curto(competencia: date) -> str:
    """O mês em três letras e dois dígitos, para caber no eixo do gráfico."""
    meses = (
        "jan", "fev", "mar", "abr", "mai", "jun",
        "jul", "ago", "set", "out", "nov", "dez",
    )
    return f"{meses[competencia.month - 1]}/{competencia.year % 100:02d}"


def _meses_vigentes(balancos, limite: int = 12, ate: date | None = None):
    """Um balanço por mês — a versão vigente —, do mais novo para o mais antigo.

    O mesmo mês pode ter mais de uma versão; a que corrige tem número maior e é
    a única que vale. Assim a lista não repete um mês nem soma a versão antiga.
    """
    consulta = balancos
    if ate is not None:
        consulta = consulta.filter(competencia__lte=ate)
    vistos = set()
    meses = []
    for mes in consulta.order_by("-competencia", "-versao"):
        if mes.competencia in vistos:
            continue
        vistos.add(mes.competencia)
        meses.append(mes)
        if len(meses) == limite:
            break
    return meses


def _medias_de_categorias(balancos, ate: date | None = None) -> dict:
    """Média mensal de cada categoria nos últimos doze meses.

    Mês sem a categoria conta como zero: é a média do período, não a média do
    que apareceu. Categoria que não apareceu em nenhum mês não entra.
    """
    meses = _meses_vigentes(balancos, limite=12, ate=ate)
    if not meses:
        return {}
    acumulado: dict[str, Decimal] = {}
    for mes in meses:
        leitura = _dados_validados_do_balanco(mes).get("leitura")
        leitura = leitura if isinstance(leitura, dict) else {}
        for item in leitura.get("categorias") or []:
            if not isinstance(item, dict):
                continue
            valor = _decimal_financeiro(item.get("total"))
            if valor is None or valor <= 0:
                continue
            codigo = item.get("categoria", "")
            acumulado[codigo] = acumulado.get(codigo, Decimal("0.00")) + valor
    divisor = Decimal(len(meses))
    return {codigo: total / divisor for codigo, total in acumulado.items()}


def _mes_seguinte(competencia: date) -> date:
    """O primeiro dia do mês seguinte, para varrer o intervalo mês a mês."""
    if competencia.month == 12:
        return date(competencia.year + 1, 1, 1)
    return date(competencia.year, competencia.month + 1, 1)


def _visao_geral_do_periodo(balancos) -> dict:
    """O retrato do condomínio no topo da transparência, só para a gestão.

    Três leituras do mesmo conjunto de meses: o caixa ao fim do mês mais novo, o
    resultado somado de doze meses e a série do saldo conferido no tempo. A série
    cobre todo o intervalo, mês a mês: mês sem balanço é um vazio na linha —
    nunca um zero, que afirmaria um saldo que não existe.
    """
    meses = _meses_vigentes(balancos, limite=12)
    if not meses:
        return {}
    presentes = {mes.competencia: mes for mes in meses}
    ultimo = meses[0]
    inicio = min(presentes)
    fim = max(presentes)
    resultado = Decimal("0.00")
    houve_resultado = False
    serie = []
    cursor = inicio
    while cursor <= fim:
        mes = presentes.get(cursor)
        saldo = None
        if mes is not None:
            dados = _dados_validados_do_balanco(mes)
            receitas = _decimal_financeiro(dados.get("receitas_total"))
            despesas = _decimal_financeiro(dados.get("despesas_total"))
            if receitas is not None and despesas is not None:
                resultado += receitas - despesas
                houve_resultado = True
            saldo = saldo_final_conferido(mes)
        serie.append({"competencia": _mes_curto(cursor), "saldo": saldo})
        cursor = _mes_seguinte(cursor)
    return {
        "caixa": _moeda_da_home(saldo_final_conferido(ultimo)),
        "competencia_caixa": _competencia_para_tela(ultimo.competencia),
        "resultado": _moeda_da_home(resultado) if houve_resultado else None,
        "grafico": _grafico_do_saldo(serie),
    }


def _grafico_do_saldo(serie: list[dict]) -> dict:
    """Coordenadas do gráfico de linha do saldo conferido, prontas para o template.

    A geometria fica aqui para o template só desenhar o SVG. Mês sem saldo
    quebra a linha: dois trechos separados, e nunca um traço ligando dois meses
    conhecidos por cima de um vazio.
    """
    valores = [ponto["saldo"] for ponto in serie if ponto["saldo"] is not None]
    total = len(serie)
    if not valores or total == 0:
        return {}
    largura, altura = 720, 200
    esquerda, topo = 56, 24
    util_largura = largura - esquerda - 16
    util_altura = altura - topo - 40
    maximo = max(valores)
    minimo = min(valores)
    amplitude = (maximo - minimo) or Decimal("1")

    def posicao_x(indice: int) -> float:
        if total == 1:
            return esquerda + util_largura / 2
        return esquerda + util_largura * indice / (total - 1)

    def posicao_y(valor: Decimal) -> float:
        return topo + util_altura * float((maximo - valor) / amplitude)

    pontos = []
    segmentos = []
    trecho = []
    for indice, ponto in enumerate(serie):
        if ponto["saldo"] is None:
            if len(trecho) > 1:
                segmentos.append(trecho)
            trecho = []
            continue
        item = {
            "x": round(posicao_x(indice), 1),
            "y": round(posicao_y(ponto["saldo"]), 1),
            "competencia": ponto["competencia"],
            "valor": _moeda_da_home(ponto["saldo"]),
        }
        pontos.append(item)
        trecho.append(item)
    if len(trecho) > 1:
        segmentos.append(trecho)

    return {
        "largura": largura,
        "altura": altura,
        "base_y": round(topo + util_altura, 1),
        "esquerda": esquerda,
        "fim_x": largura - 16,
        "linha_do_tempo": [
            {
                "x": round(posicao_x(indice), 1),
                "competencia": serie[indice]["competencia"],
                "vazio": serie[indice]["saldo"] is None,
            }
            for indice in range(total)
        ],
        "pontos": pontos,
        "segmentos": [
            " ".join(f"{item['x']},{item['y']}" for item in trecho)
            for trecho in segmentos
        ],
    }


def _avisos_do_financeiro(balanco, balancos) -> list[dict]:
    """O que a gestão precisa olhar no financeiro, em frases curtas.

    Três conferências: a conta do mês contra o saldo que o balancete declarou, a
    cadeia entre o saldo inicial de cada mês e o final conferido do mês anterior,
    e o saldo que a administradora informou. Nenhuma delas trava a tela; elas
    apontam onde olhar.
    """
    avisos = []
    conferido = saldo_final_conferido(balanco)
    gravado = saldo_final_gravado(balanco)
    if (
        conferido is not None
        and gravado is not None
        and abs(conferido - gravado) > TOLERANCIA_DO_SALDO
    ):
        avisos.append(
            {
                "tom": "atencao",
                "texto": (
                    f"O balancete diz {_moeda_da_home(gravado)}; pela conta do "
                    f"mês dá {_moeda_da_home(conferido)}."
                ),
                "link": reverse("balancos:balanco", args=[balanco.pk]),
                "link_texto": "Corrigir o balanço",
            }
        )

    meses = list(reversed(_meses_vigentes(balancos, limite=12)))
    anterior = None
    for mes in meses:
        if anterior is not None:
            inicial = _decimal_financeiro(
                _dados_validados_do_balanco(mes).get("saldo_anterior")
            )
            final_anterior = saldo_final_conferido(anterior)
            if (
                inicial is not None
                and final_anterior is not None
                and abs(inicial - final_anterior) > TOLERANCIA_DA_CADEIA
            ):
                avisos.append(
                    {
                        "tom": "atencao",
                        "texto": (
                            "Saldo inicial de "
                            f"{_competencia_para_tela(mes.competencia)} não bate "
                            "com o final de "
                            f"{_competencia_para_tela(anterior.competencia)}: "
                            f"diferença de "
                            f"{_moeda_da_home(abs(inicial - final_anterior))}."
                        ),
                        "link": reverse("balancos:balanco", args=[mes.pk]),
                        "link_texto": "Conferir o balanço",
                    }
                )
        anterior = mes

    administradora = balanco.saldo_administradora
    if (
        administradora is not None
        and conferido is not None
        and abs(conferido - administradora) > TOLERANCIA_DO_SALDO
    ):
        avisos.append(
            {
                "tom": "ambar",
                "texto": (
                    f"A administradora informou "
                    f"{_moeda_da_home(administradora)}; pela conta do mês dá "
                    f"{_moeda_da_home(conferido)} — diferença de "
                    f"{_moeda_da_home(abs(conferido - administradora))}. Procure "
                    "em três lugares: meses com aviso de cadeia, lançamentos não "
                    "identificados e movimentação entre contas."
                ),
                "link": None,
                "link_texto": None,
            }
        )
    return avisos


def _evolucao_financeira(balancos, balanco_atual) -> list[dict]:
    """Desenha até doze meses, cada mês na versão vigente.

    Meses ausentes não são preenchidos: o que não existe não vira zero.
    """
    meses = _meses_vigentes(
        balancos, limite=12, ate=balanco_atual.competencia
    )
    meses.reverse()
    valores = []
    for mes in meses:
        dados = _dados_validados_do_balanco(mes)
        receitas = _decimal_financeiro(dados.get("receitas_total"))
        despesas = _decimal_financeiro(dados.get("despesas_total"))
        if receitas is None or despesas is None:
            continue
        valores.append((mes, receitas, despesas))
    maximo = max(
        (max(receitas, despesas) for _, receitas, despesas in valores),
        default=Decimal("0"),
    )
    return [
        {
            "competencia": _competencia_para_tela(mes.competencia),
            "receitas": _moeda_da_home(receitas),
            "despesas": _moeda_da_home(despesas),
            "largura_receitas": (
                int(receitas / maximo * 100) if maximo > 0 else 0
            ),
            "largura_despesas": (
                int(despesas / maximo * 100) if maximo > 0 else 0
            ),
        }
        for mes, receitas, despesas in valores
    ]


def _categorias_publicas(leitura) -> list[dict]:
    """Mostra categorias agregadas, sem revelar lançamentos ou documentos.

    A linha que identifica pessoa ou unidade não vira rótulo privado: o valor
    dela sai da categoria de origem e entra em "Outras despesas". O dinheiro
    continua no total — o que muda é o nome que o morador lê.
    """
    from apps.balancos import correcoes
    from apps.balancos.categorias import rotulo

    acumulado: dict[str, Decimal] = {}
    for item in leitura.get("categorias") or []:
        valor = _decimal_financeiro(item.get("total"))
        if valor is None or valor <= 0:
            continue
        codigo = item.get("categoria", "")
        acumulado[codigo] = acumulado.get(codigo, Decimal("0.00")) + valor

    retirado = Decimal("0.00")
    for item in correcoes.despesas_efetivas(leitura):
        if not linha_privada(item.get("descricao")):
            continue
        valor = _decimal_financeiro(item.get("valor"))
        if valor is None or valor <= 0:
            continue
        codigo = item.get("categoria_eithra") or "outros"
        disponivel = acumulado.get(codigo, Decimal("0.00"))
        parcial = min(disponivel, valor)
        if parcial > 0:
            acumulado[codigo] = disponivel - parcial
            if acumulado[codigo] <= 0:
                del acumulado[codigo]
            retirado += parcial
    if retirado > 0:
        chave = "outras_despesas"
        acumulado[chave] = acumulado.get(chave, Decimal("0.00")) + retirado

    categorias = [
        {
            "codigo": codigo,
            "nome": ROTULO_PRIVADO if codigo == "outras_despesas" else rotulo(codigo),
            "_valor": valor,
        }
        for codigo, valor in acumulado.items()
        if valor > 0
    ]
    categorias.sort(key=lambda item: item["_valor"], reverse=True)
    return [
        {
            "codigo": item["codigo"],
            "nome": item["nome"],
            "valor": _moeda_da_home(item["_valor"]),
        }
        for item in categorias[:6]
    ]


def _fornecedores_do_periodo(lancamentos: list[dict]) -> list[dict]:
    """Outro ângulo sobre as mesmas despesas: com quem mais se gastou.

    Não é uma segunda contabilização — é o mesmo conjunto lido por fornecedor,
    por isso não entra em total nenhum. Fornecedor sem nome no demonstrativo não
    vira linha: inventar um rótulo seria pior do que omitir.
    """
    acumulado: dict[str, Decimal] = {}
    for item in lancamentos:
        nome = (item.get("fornecedor") or "").strip()
        if not nome:
            continue
        acumulado[nome] = acumulado.get(nome, Decimal("0.00")) + item["_valor"]
    ordenados = sorted(
        acumulado.items(), key=lambda par: (-par[1], par[0].casefold())
    )
    return [
        {"nome": nome, "valor": _moeda_da_home(valor)}
        for nome, valor in ordenados[:5]
    ]


def _naturezas_agregadas(leitura) -> list[dict]:
    """Separa as despesas entre 'do dia a dia' e 'extraordinárias'.

    Lê a separação que a leitura já produziu por categoria — nada é
    reclassificado aqui. Sem valor classificado, a seção não aparece: é
    preferível à classificação inventada.
    """
    totais = {
        "dia_a_dia": Decimal("0.00"),
        "extraordinaria": Decimal("0.00"),
        "a_classificar": Decimal("0.00"),
    }
    for item in leitura.get("categorias") or []:
        if not isinstance(item, dict):
            continue
        for chave, destino in (
            ("recorrente", "dia_a_dia"),
            ("extraordinaria", "extraordinaria"),
            ("nao_determinada", "a_classificar"),
        ):
            valor = _decimal_financeiro(item.get(chave))
            if valor:
                totais[destino] += valor
    rotulos = (
        ("dia_a_dia", "Despesas do dia a dia"),
        ("extraordinaria", "Obras e gastos extraordinários"),
        ("a_classificar", "Ainda sem classificação"),
    )
    return [
        {"rotulo": rotulo, "valor": _moeda_da_home(totais[chave])}
        for chave, rotulo in rotulos
        if totais[chave] > 0
    ]


def _receitas_por_tipo(leitura) -> list[dict]:
    """Agrupa as entradas pelo agrupamento do próprio demonstrativo.

    Reaproveita o que o documento já separou; o que não vem agrupado entra como
    'Outras receitas'. Não há classificador de receita no domínio, e inventar um
    seria criar regra onde não existe fonte.
    """
    acumulado: dict[str, Decimal] = {}
    for item in leitura.get("receitas") or []:
        if not isinstance(item, dict):
            continue
        valor = _decimal_financeiro(item.get("valor"))
        if valor is None:
            continue
        nome = (item.get("categoria_original") or "").strip() or "Outras receitas"
        acumulado[nome] = acumulado.get(nome, Decimal("0.00")) + valor
    ordenados = sorted(
        acumulado.items(), key=lambda par: (-par[1], par[0].casefold())
    )
    return [
        {"nome": nome, "valor": _moeda_da_home(valor)}
        for nome, valor in ordenados[:6]
        if valor > 0
    ]


def _gasto_por_unidade(despesas: Decimal | None, condominio) -> str | None:
    """Média simples por unidade — nunca rateio nem fração ideal.

    O condomínio tem N unidades; dividir o total por N é uma leitura grosseira, e
    a tela diz isso. Sem o número de unidades cadastrado, não se estima.
    """
    unidades = getattr(condominio, "quantidade_unidades", None)
    if despesas is None or not unidades or unidades <= 0:
        return None
    return _moeda_da_home(despesas / Decimal(unidades))


def _decimal_financeiro(valor) -> Decimal | None:
    if valor is None or isinstance(valor, bool):
        return None
    try:
        numero = Decimal(str(valor))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return numero if numero.is_finite() else None


def _moeda_da_home(valor: Decimal | None) -> str | None:
    if valor is None:
        return None
    formatado = f"{valor:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"R$ {formatado}"


def _decimal_para_tela(valor: Decimal) -> str:
    return f"{valor.quantize(Decimal('0.1')):f}".replace(".", ",")


def _competencia_para_tela(competencia: date) -> str:
    meses = (
        "janeiro", "fevereiro", "março", "abril", "maio", "junho",
        "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
    )
    return f"{meses[competencia.month - 1].capitalize()} de {competencia.year}"


@login_required
def confirmacao(request, pk):
    """A leitura de uma mensagem, para decisão humana.

    A leitura é refeita a cada visita: o que a tela mostra é o que o sistema
    entende agora, não o que entendia quando alguém abriu a mesma página ontem.
    """
    item = _item_para_decidir(request, pk)
    leitura, falha = email_acoes.leitura_atual(item)
    acao = email_acoes.acao_disponivel(leitura) if leitura is not None else ""
    return render(
        request,
        "pages/core/confirmacao.html",
        {
            "item": item,
            "leitura": leitura,
            "falha_de_leitura": bool(falha),
            "consequencia": _rotulo_da_consequencia(leitura),
            "fatos": _fatos_da_leitura(leitura),
            "contexto": _contexto_da_leitura(leitura),
            "acao": acao,
            "rotulo_da_acao": email_acoes.rotulo_da_acao(acao),
        },
    )


@login_required
@require_POST
def confirmar(request, pk):
    """Executa a ação escolhida — sempre por POST, sempre reconstruindo tudo."""
    item = _item_para_decidir(request, pk)
    acao = (request.POST.get("acao") or "").strip()

    try:
        resultado = email_acoes.confirmar_acao_email(item, acao, usuario=request.user)
    except email_acoes.PermissaoNegada:
        raise Http404("Esta confirmação não está disponível.")
    except email_acoes.ErroConfirmacaoEmail:
        messages.error(request, "Não conseguimos confirmar esta ação agora.")
        return redirect("core:home")

    if resultado.contexto_mudou:
        # Nada foi executado: a leitura nova volta para ser revista.
        messages.warning(request, resultado.mensagem)
        return redirect("core:confirmacao", pk=item.pk)

    if resultado.executado:
        messages.success(request, resultado.mensagem)
    elif resultado.falha:
        messages.error(request, resultado.mensagem)
    else:
        messages.info(request, resultado.mensagem)
    return redirect("core:home")


@login_required
def acompanhamento(request, origem, pk):
    """A visita aberta: o registro canônico e os gestos da jornada.

    A tela não cadastra nada novo — mostra o registro original (a manutenção, a
    ocorrência, a demanda) e oferece começar, atualizar e encerrar, sempre pelo
    serviço do próprio domínio. Um identificador fora do escopo da pessoa não
    chega até aqui: a leitura já o recusa como inexistente.
    """
    registro = obter_acompanhamento(origem=origem, pk=pk, usuario=request.user)
    return render(
        request,
        "pages/core/acompanhamento.html",
        {"acompanhamento": registro},
    )


@login_required
@require_POST
def acompanhar(request, origem, pk):
    """Executa o gesto escolhido — sempre revalidando tudo no backend.

    O gesto e o registro são reconferidos aqui: o que veio do navegador não é
    autoridade nem sobre a permissão nem sobre o que mudar. O momento do início
    é o do servidor, gravado pelo serviço do domínio — nunca o relógio da tela.
    """
    registro = obter_acompanhamento(origem=origem, pk=pk, usuario=request.user)
    gesto = (request.POST.get("gesto") or "").strip()
    texto = (request.POST.get("texto") or "").strip()
    resultado = (request.POST.get("resultado") or "").strip()

    try:
        if gesto == GESTO_INICIAR:
            iniciar(registro, usuario=request.user)
            messages.success(request, "Acompanhamento iniciado.")
        elif gesto == GESTO_ATUALIZAR:
            registrar_atualizacao(registro, usuario=request.user, texto=texto)
            messages.success(request, "Atualização registrada.")
        elif gesto == GESTO_ENCERRAR:
            encerrar(
                registro, usuario=request.user, texto=texto, resultado=resultado
            )
            messages.success(request, "Acompanhamento encerrado.")
        else:
            raise Http404("Gesto de acompanhamento desconhecido.")
    except (ErroDeManutencao, ErroDeRotina, ErroDeDemanda) as erro:
        messages.error(request, str(erro))
    except PermissionDenied as erro:
        messages.error(request, str(erro) or "Você não pode fazer isto.")

    return redirect("core:acompanhamento", origem=origem, pk=pk)


# ---------------------------------------------------------------------------
# Apoio da tela
# ---------------------------------------------------------------------------

# O ícone de cada tipo de vencimento. A lista "Precisa de você" mostra o tipo
# pelo desenho, não por uma palavra repetida na linha.
_ICONE_DO_VENCIMENTO = {
    "Contrato": "bx-file",
    "Garantia": "bx-shield",
    "Documento": "bx-file-blank",
}


def _quando_do_prazo(dias: int) -> str:
    """"prazo hoje" quando é hoje; "venceu há X dias" quando já passou."""
    if dias == 0:
        return "prazo hoje"
    if dias == -1:
        return "venceu ontem"
    return f"venceu há {abs(dias)} dias"


def _precisa_de_voce(condominios, hoje) -> list[dict]:
    """O que já venceu ou vence hoje, vencidos primeiro.

    Reúne, sem repetir regra, o que cada módulo já responde: os vencimentos
    próximos (contrato, garantia e documento), as demandas com prazo — ou prazo
    da próxima ação — até hoje, e as atividades programadas atrasadas. Ordena
    pelo que venceu primeiro; a tela só corta o topo.
    """
    itens = []
    for condominio in condominios:
        itens.extend(_precisa_de_voce_do_condominio(condominio, hoje))
    itens.sort(key=lambda item: (item["dias"] >= 0, item["dias"], item["titulo"]))
    return itens


def _precisa_de_voce_do_condominio(condominio, hoje) -> list[dict]:
    """Os itens de "Precisa de você" de um condomínio, já na linha da tela."""
    itens = []

    for vencimento in vencimentos_proximos(condominio):
        dias = vencimento["dias"]
        itens.append(
            _item_do_precisa(
                icone=_ICONE_DO_VENCIMENTO.get(vencimento["tipo"], "bx-file"),
                titulo=vencimento["titulo"],
                quando=vencimento["quando"],
                dias=dias,
                url=vencimento["destino"],
            )
        )

    demandas = (
        Demanda.objects.filter(condominio=condominio, ativo=True)
        .abertas()
        .filter(Q(prazo__lte=hoje) | Q(prazo_proxima_acao__lte=hoje))
    )
    for demanda in demandas:
        datas = [
            data
            for data in (demanda.prazo, demanda.prazo_proxima_acao)
            if data is not None and data <= hoje
        ]
        dias = (min(datas) - hoje).days if datas else 0
        itens.append(
            _item_do_precisa(
                icone="bx-task",
                titulo=demanda.titulo,
                quando=_quando_do_prazo(dias),
                dias=dias,
                url=reverse("demandas:detalhe", args=[demanda.pk]),
            )
        )

    atividades = ExecucaoRotina.objects.filter(
        status__in=SITUACOES_PENDENTES,
        condominio=condominio,
        data_prevista__lt=hoje,
    ).select_related("rotina")
    for execucao in atividades:
        dias = (execucao.data_prevista - hoje).days
        itens.append(
            _item_do_precisa(
                icone="bx-calendar-check",
                titulo=execucao.rotina.titulo,
                quando=f"atrasada há {abs(dias)} dias",
                dias=dias,
                url=reverse("rotinas:execucao", args=[execucao.pk]),
            )
        )

    return itens


def _item_do_precisa(*, icone, titulo, quando, dias, url) -> dict:
    """Uma linha da lista "Precisa de você", já pronta para o template.

    O tom acompanha a urgência: o que já venceu pesa mais que o que vence hoje.
    """
    return {
        "icone": icone,
        "titulo": titulo,
        "quando": quando,
        "classe": (
            "eithra-precisa-quando--vencido"
            if dias < 0
            else "eithra-precisa-quando--hoje"
        ),
        "dias": dias,
        "url": url,
    }


def _linha_de_atencao(item) -> dict:
    """O pouco que a Home mostra de uma atenção, sem repetir o que a frase já diz.

    O título e a mensagem vêm derivados do domínio; o contexto situa a
    manutenção — onde e com quem — e só acrescenta a data quando a própria
    mensagem não a informa, como ocorre com o que ainda está por vir. É
    apresentação: nenhuma regra de atenção é lida aqui.
    """
    manutencao = item.manutencao
    contexto = []
    if manutencao.local_id:
        contexto.append(manutencao.local.nome)
    if manutencao.fornecedor_id:
        contexto.append(manutencao.fornecedor.nome_razao_social)
    if manutencao.data_prevista and item.tipo != TipoAtencao.PROXIMA:
        contexto.append(f"previsto para {manutencao.data_prevista:%d/%m/%Y}")

    return {
        "id": manutencao.pk,
        "titulo": manutencao.titulo,
        "mensagem": item.mensagem,
        "contexto": " · ".join(contexto),
    }


def _linha_de_demanda(demanda, *, com_condominio=True) -> dict:
    """O pouco que a Home mostra de uma demanda em aberto.

    A ordem e o corte vêm do domínio; aqui só se apresenta o que a linha
    precisa — o título e, em uma linha, onde a demanda acontece e o prazo,
    quando há. Nenhuma regra de prioridade ou de prazo é recalculada aqui: o
    prazo aparece como a data registrada, sem juízo de atraso. Com um condomínio
    só, o nome dele não entra: não distingue nada.
    """
    contexto = [demanda.condominio.nome] if com_condominio else []
    local = demanda.local_para_exibir
    if local:
        contexto.append(local)
    if demanda.prazo:
        contexto.append(f"prazo {demanda.prazo:%d/%m/%Y}")

    return {
        "id": demanda.pk,
        "titulo": demanda.titulo,
        "contexto": " · ".join(contexto),
    }


def _linha_de_excecao(item, *, com_condominio=True) -> dict:
    """O pouco que a Home mostra de uma exceção que pede decisão.

    O motivo e a ação vêm do domínio (``apps.demandas.excecoes``); aqui só se
    monta a linha — o título da demanda, o motivo, onde ela acontece e o que
    fazer. Nada aqui promete um botão que o domínio ainda não oferece: o único
    destino é o contexto da demanda, onde a decisão acontece. Com um condomínio
    só, o nome dele não entra.
    """
    demanda = item.demanda
    contexto = [demanda.condominio.nome] if com_condominio else []
    local = demanda.local_para_exibir
    if local:
        contexto.append(local)

    return {
        "id": demanda.pk,
        "titulo": demanda.titulo,
        "motivo": item.titulo,
        "acao": item.acao_sugerida,
        "tom": item.tom,
        "contexto": " · ".join(contexto),
    }


# Para onde o clique da área leva: a tela enxuta de acompanhamento, que resolve
# o registro canônico de cada origem e oferece ali os gestos do domínio. É o
# único destino da área — a leitura derivada diz o que fazer, não para onde ir.
_DESTINO_DA_ACAO = "core:acompanhamento"


def _local_da_acao(item) -> str:
    """Onde a ação acontece, quando o registro sabe dizer.

    Cada origem guarda o lugar de um jeito — a manutenção e a demanda têm um
    local próprio, a ocorrência de rotina herda o da rotina. Aqui só se lê, sem
    inventar um lugar que o registro não tem.
    """
    if item.origem == ORIGEM_MANUTENCAO:
        return item.objeto.local.nome if item.objeto.local_id else ""
    if item.origem == ORIGEM_ROTINA:
        local = item.objeto.rotina.local
        return local.nome if local else ""
    return item.objeto.local_para_exibir


def _linha_da_acao(item) -> dict:
    """O pouco que a Home mostra de uma ação da supervisão.

    O nome, o rótulo, a mensagem e o tom vêm da leitura derivada
    (``apps.core.supervisao``); aqui só se monta a linha — onde acontece e para
    onde o clique leva. Nenhuma regra de bloco ou de ordem é recalculada aqui.
    """
    condominio = getattr(item.objeto, "condominio", None)
    contexto = [condominio.nome] if condominio is not None else []
    local = _local_da_acao(item)
    if local:
        contexto.append(local)

    return {
        "titulo": item.nome,
        "rotulo": item.rotulo,
        "mensagem": item.mensagem,
        "acao": item.acao_sugerida,
        "tom": item.tom,
        "bloco": item.bloco,
        "contexto": " · ".join(contexto),
        "url": reverse(_DESTINO_DA_ACAO, args=[item.origem, item.identificador]),
    }


def _blocos_da_supervisao(usuario):
    """Agrupa as ações da supervisão nos blocos da área, ou ``None`` sem papel.

    A ordem e o bloco de cada item vêm de ``apps.core.supervisao`` — aqui só se
    agrupa o que já veio pronto. Sem o papel de supervisão, devolve ``None``:
    isso distingue "não é para você" de "não há nada", e a área não aparece.
    """
    if not pode_ver_acoes_da_supervisao(usuario):
        return None

    acoes = [
        _linha_da_acao(item)
        for item in obter_acoes_da_supervisao(usuario=usuario)
    ]
    blocos = []
    for bloco in BlocoDaSupervisao:
        itens = [acao for acao in acoes if acao["bloco"] == bloco]
        if itens:
            blocos.append({"rotulo": bloco.label, "itens": itens})
    return blocos


def _item_para_decidir(request, pk):
    """O item só é alcançável por quem decide sobre ele — senão, 404.

    É o mesmo critério que monta a lista de pendências: nem o identificador
    vindo da tela nem o condomínio do item são aceitos como verdade.
    """
    return get_object_or_404(email_acoes.pendencias_para(request.user), pk=pk)


def _rotulo_da_consequencia(leitura) -> str:
    if leitura is None:
        return ""
    for valor, rotulo in Consequencia.choices:
        if valor == leitura.tipo_de_consequencia:
            return rotulo
    return ""


def _fatos_da_leitura(leitura) -> list[dict]:
    if leitura is None:
        return []
    return [
        {
            "rotulo": ROTULO_DO_FATO[fato.campo],
            "valor": fato.texto,
            "do_cadastro": fato.confirmado,
        }
        for fato in leitura.fatos
        if fato.campo in ROTULO_DO_FATO and fato.existe
    ]


def _contexto_da_leitura(leitura) -> str:
    if leitura is None or leitura.proposta.candidato is None:
        return ""
    return leitura.proposta.candidato.rotulo
