"""Views do núcleo: o painel e a decisão sobre as mensagens lidas.

O painel responde à pergunta que abre o sistema: *o que precisa da minha atenção
agora?* A resposta reúne origens que não se misturam: as manutenções cujo estado
real derivou uma atenção — lidas por ``apps.manutencoes.atencao`` e aqui apenas
agrupadas, nunca recalculadas; as demandas em aberto, lidas pelo próprio domínio
(``DemandaQuerySet.na_ordem_de_atencao``); e as mensagens que a leitura
identificou e não pôde seguir sozinha. Não existe caixa de entrada paralela, nem
menu de e-mail.
"""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from uuid import UUID

from django.contrib import messages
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
from apps.condominios.constants import Papel
from apps.core import audio, caixa_entrada, economia, email_acoes, gmail, rede
from apps.core import pergunte as pergunte_servico
from apps.core.automacoes import resumo_das_automacoes
from apps.core.models import PerguntaFeita
from apps.core.permissoes import (
    condominios_para_ver as condominios_para_ver_automacoes,
    pode_ver_automacoes,
)
from apps.core.pergunte import servico as pergunte_resposta
from apps.core.predio import (
    fora_de_uso,
    niveis_do_predio,
    sinais_acesos,
    versao_do_predio,
)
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
    itens_do_meu_dia,
    perfil_so_operacional,
)
from apps.core.painel import numeros_da_faixa, precisa_de_voce, vem_ai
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
from apps.demandas.permissoes import (
    condominios_para_criar,
    condominios_para_ver,
)
from apps.demandas.services import ErroDeDemanda, retorno_dos_moradores
from apps.governanca.constants import PeriodicidadeCobranca
from apps.governanca.models import ContratoFornecedor
from apps.governanca.permissoes import condominios_para_gerenciar
from apps.manutencoes.services import ErroDeManutencao
from apps.portaria.permissoes import e_somente_porteiro
from apps.rotinas.services import ErroDeRotina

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

    A abertura responde à pergunta que trouxe a pessoa aqui — *o que precisa da
    minha atenção agora?* — com uma lista única: as exceções que pedem decisão,
    as atenções das manutenções, os vencimentos já vencidos, as demandas com
    prazo até hoje e as ocorrências de rotina atrasadas. A junção mora em
    ``apps.core.painel`` — a view só resolve o condomínio em vista e corta o
    topo. Nenhuma regra de atraso, conferência ou conclusão é decidida aqui.

    As demandas seguem a mesma ideia: a Home não decide prioridade nem prazo —
    pede ao domínio a lista em aberto já na ordem de atenção, no escopo que a
    pessoa enxerga, e mostra só o topo. Nada é copiado para outra tabela.

    Quem responde pela supervisão operacional ganha a área "O que precisa de
    você": as ações que a operação do dia pede, reunidas de manutenções, de
    ocorrências de rotina e de demandas com próximo passo combinado. A leitura
    derivada mora em ``apps.core.supervisao`` — a Home só agrupa por bloco e
    apresenta. Quem não tem o papel não recebe a área.
    """
    # O celular da guarita é do porteiro e de mais ninguém: quem só opera a
    # portaria cai direto na tela da portaria, sem passar pela home. A home
    # fala de demanda, compra e finanças — o que não é assunto da guarita.
    if e_somente_porteiro(request.user):
        return redirect("portaria:tela")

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

    # A área da supervisão operacional reúne o que pede a operação do dia. A
    # leitura é derivada em apps.core.supervisao; aqui só se agrupa por bloco.
    # Sem o papel, `None` — a área não existe para quem não a conduz.
    blocos_da_supervisao = _blocos_da_supervisao(request.user)

    # Quem responde pelo condomínio. É o recorte de quem recebe a lista única de
    # "Precisa de você", a faixa de números e o "Vem aí" no topo do painel.
    condominios_geridos = list(condominios_para_gerenciar(request.user).order_by("nome"))

    # O uso da IA paga no mês: leitura de quem responde pelo condomínio — a
    # administradora e a síndica. O contador não guarda conteúdo nenhum, por
    # isso o bloco pode ser mostrado à gestão sem expor nada de ninguém.
    uso_de_ia = (
        economia.resumo_do_mes(condominios_geridos) if condominios_geridos else None
    )

    # O que "precisa de você": a lista única que o painel abre. A junção mora em
    # apps.core.painel — aqui só se resolve o condomínio em vista e se corta o
    # topo. Abre para quem responde pelo condomínio; a lista completa fica na
    # própria Home, num "Ver mais".
    hoje = timezone.localdate()
    linhas_do_precisa = (
        precisa_de_voce(
            request.user, _condominio_da_home(request, condominios_geridos), hoje
        )
        if condominios_geridos
        else []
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
    # pelo condomínio, é o tamanho da lista única de "Precisa de você".
    if blocos_da_supervisao is not None:
        total_de_hoje = sum(len(bloco["itens"]) for bloco in blocos_da_supervisao)
    else:
        total_de_hoje = len(linhas_do_precisa)

    contexto = {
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
        "ve_precisa": bool(condominios_geridos),
        # Tudo o que merece atenção menos o que é apenas futuro.
        "total_de_hoje": total_de_hoje,
        "blocos_da_supervisao": blocos_da_supervisao or [],
        "faixa": (
            numeros_da_faixa(
                request.user, condominio_home, hoje, financeiro=financeiro
            )
            if not experiencia_morador and not so_operacional
            else []
        ),
        "vem_ai": (
            vem_ai(request.user, condominio_home, hoje)
            if not experiencia_morador and not so_operacional
            else []
        ),
        "saudacao": _saudacao_do_dia(),
        "precisa_de_voce": linhas_do_precisa[:LIMITE_DO_PRECISA_NA_HOME],
        "precisa_total": len(linhas_do_precisa),
        "precisa_de_voce_restante": linhas_do_precisa[LIMITE_DO_PRECISA_NA_HOME:],
        "precisa_de_voce_excedente": max(
            0, len(linhas_do_precisa) - LIMITE_DO_PRECISA_NA_HOME
        ),
        "meu_dia_itens": meu_dia_itens,
        "meu_dia_total": meu_dia_total,
        "tem_mais_meu_dia": tem_mais_meu_dia,
        "retorno_moradores": retorno_dos_moradores_do_dia,
        "tem_mais_retorno": tem_mais_retorno,
        "uso_de_ia": uso_de_ia,
    }

    # O painel se atualiza sozinho: o mesmo conteúdo dos blocos, sem o
    # cabeçalho nem o resto da moldura, para a página trocar só o miolo.
    if request.GET.get("parcial") == "1":
        return render(request, "pages/_home_blocos.html", contexto)

    return render(request, "pages/home.html", contexto)


@login_required
def meu_dia(request):
    """A tela "Meu dia" saiu de vez: o painel reúne o que pede atenção.

    A URL continua existindo para não quebrar atalhos antigos — quem chega aqui
    volta para a Home, que é onde o dia agora vive.
    """
    return redirect("core:home")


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


def _saudacao_do_dia() -> str:
    """A saudação do topo, pelo horário do servidor."""
    hora = timezone.localtime().hour
    if hora < 12:
        return "Bom dia"
    if hora < 18:
        return "Boa tarde"
    return "Boa noite"


# Quem opera o prédio sabe que ele existe. O morador não é avisado nem disso.
PAPEIS_QUE_OPERAM = frozenset({Papel.OPERACIONAL})


def _condominio_do_json(request):
    """O condomínio em vista para o JSON, ou o erro certo para quem não responde por ele.

    Sem papel de gestão, quem opera o prédio recebe 403 — sabe que a tela existe
    e não pode vê-la — e o morador recebe 404: a rede não é assunto dele, e o
    sistema não confirma que ela existe.
    """
    condominios = list(condominios_com_papel(request.user, PAPEIS_DA_PERGUNTA))
    condominio = _condominio_da_home(request, condominios)
    if condominio is None:
        if condominios_com_papel(request.user, PAPEIS_QUE_OPERAM).exists():
            raise PermissionDenied("Esta pessoa não pode ver a rede do prédio.")
        raise Http404("A rede do prédio não está disponível.")
    return condominio


def _rede_em_json(request, condominio):
    """A rede viva do prédio em JSON: os nós e as ligações prontos de ``core.rede``."""

    def _inteiro(valor, padrao):
        try:
            return int(valor)
        except (TypeError, ValueError):
            return padrao

    profundidade = min(2, max(1, _inteiro(request.GET.get("prof"), 1)))
    dados = rede.grafo(
        condominio,
        foco=(request.GET.get("foco") or "").strip() or None,
        profundidade=profundidade,
        tipos=request.GET.getlist("tipo") or None,
        nivel=(request.GET.get("nivel") or "").strip() or None,
        so_abertos=request.GET.get("abertos") == "1",
    )
    return JsonResponse(dados)


def _gasto_em_doze_meses(condominio, no_id):
    """O que se gastou com um equipamento ou local nos últimos doze meses."""
    tipo, _, pk = no_id.partition(":")
    if tipo not in ("equipamento", "local") or not pk:
        return Decimal("0")
    from apps.manutencoes.models import Manutencao

    limite = timezone.now() - timedelta(days=365)
    filtro = {"equipamento_id": pk} if tipo == "equipamento" else {"local_id": pk}
    total = (
        Manutencao.objects.filter(
            condominio=condominio, custo_real__isnull=False, **filtro
        )
        .filter(Q(data_conclusao__gte=limite) | Q(data_conclusao__isnull=True, criado_em__gte=limite))
        .aggregate(soma=Sum("custo_real"))["soma"]
    )
    return total or Decimal("0")


def _painel_do_no(condominio, no_id):
    """O painel de um nó: o que ele é, os números e o que se pode perguntar."""
    dados = rede.grafo(condominio, foco=no_id, profundidade=1)
    no = next((item for item in dados["nos"] if item["id"] == no_id), None)
    if no is None:
        raise Http404("Este ponto não está na rede do prédio.")
    vizinhos = [item for item in dados["nos"] if item["id"] != no_id]
    achados = rede.achados(condominio, no_id)
    numeros = {
        "servicos": sum(1 for item in vizinhos if item["tipo"] == "servico"),
        "demandas_abertas": sum(
            1 for item in vizinhos if item["tipo"] == "demanda" and item["aberto"]
        ),
        "documentos": sum(1 for item in vizinhos if item["tipo"] == "documento"),
        "gasto_12m": pergunte_servico._moeda(_gasto_em_doze_meses(condominio, no_id)),
    }
    return JsonResponse(
        {
            "no": no,
            "achados": achados,
            "perguntas": rede.perguntas_sugeridas(no, vizinhos, achados),
            "numeros": numeros,
        }
    )


def _pergunta_em_json(request, condominio):
    """A resposta da pergunta em JSON, com as fontes e o que a tela vai acender."""
    pergunta = (request.GET.get("pergunta") or "").strip()
    resultado = pergunte_servico.escolher(pergunta, condominio)
    pergunte_servico.registrar_escolha(pergunta, resultado, condominio)
    return JsonResponse(resultado)


@login_required
def predio(request):
    """O prédio visto por dentro, com o estado vivo de cada nível.

    A tela lê o mesmo condomínio em vista que o resto do sistema — pela escolha
    do endereço conferida contra a lista autorizada — e barra quem não enxerga os
    cadastros: o mapa é a operação do condomínio, e o morador não entra nele.

    O status de cada nível e o que há dentro dele vêm prontos de
    ``apps.core.predio``: a tela não recalcula nada, só desenha.
    """
    if request.GET.get("formato") == "json":
        visao = request.GET.get("visao") or ""
        if visao == "versao":
            condominios = list(condominios_para_ver(request.user))
            condominio_v = _condominio_da_home(request, condominios)
            if not pode_ver_cadastros(request.user, condominio_v):
                raise PermissionDenied("Esta pessoa não pode ver o prédio.")
            resposta_v = JsonResponse({"versao": versao_do_predio(condominio_v)})
            resposta_v["Cache-Control"] = "no-store"
            return resposta_v
        if visao == "rede":
            condominio_do_json = _condominio_do_json(request)
            if request.GET.get("painel") == "1" and request.GET.get("no"):
                return _painel_do_no(condominio_do_json, request.GET["no"])
            return _rede_em_json(request, condominio_do_json)
        if visao == "pergunta":
            return _pergunta_em_json(request, _condominio_do_json(request))
        if visao == "procurar":
            # A busca por nome não passa por IA: compara o texto com o nome dos
            # pontos do prédio e devolve os candidatos.
            return JsonResponse(
                {
                    "pontos": rede.procurar(
                        _condominio_do_json(request), request.GET.get("busca") or ""
                    )
                }
            )

    condominios = list(condominios_para_ver(request.user))
    condominio = _condominio_da_home(request, condominios)
    if not pode_ver_cadastros(request.user, condominio):
        raise PermissionDenied("Esta pessoa não pode ver o prédio.")

    leitura = niveis_do_predio(condominio)

    from apps.core.predio_desenho import preparar_para_o_desenho

    vencidas_no_predio = preparar_para_o_desenho(leitura, condominio)

    # A pergunta é bem-vinda só para quem responde pelo condomínio — síndica,
    # administradora e supervisão. Para os demais, o parâmetro é ignorado: o
    # campo nem aparece, e nada é respondido.
    pode_perguntar = (
        condominios_com_papel(request.user, PAPEIS_DA_PERGUNTA)
        .filter(pk=condominio.pk)
        .exists()
    )
    pergunta = ""
    resposta = None
    niveis_destacados = []
    if pode_perguntar:
        pergunta = (request.GET.get("pergunta") or "").strip()
        if pergunta:
            resposta = pergunte_servico.escolher(pergunta, condominio)
            pergunte_servico.registrar_escolha(pergunta, resposta, condominio)
            _anotar_no_historico(request, pergunta, resposta.get("funcao") or "")
            niveis_destacados = resposta.get("niveis", [])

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
            "vencidas_no_predio": vencidas_no_predio,
            # O carimbo do que o desenho mostra: a tela pergunta por ele a cada
            # 30 segundos e só se recarrega quando ele muda.
            "versao_do_predio": versao_do_predio(condominio),
            # O que está parado agora — a piscina e os elevadores — acende o
            # sinal no desenho, e o motivo viaja junto para aparecer no hover.
            "sinais_acesos": sinais_acesos(condominio),
            "fora_de_uso": fora_de_uso(condominio),
            # Os locais do cadastro, para o alfinete do desenho abrir o que
            # existe de verdade — nada é inventado pela tela.
            "locais_do_desenho": _locais_do_desenho(condominio),
            "pode_perguntar": pode_perguntar,
            "pode_rede": pode_perguntar,
            "pode_ver_automacoes": pode_ver_automacoes(request.user, condominio),
            "pergunta": pergunta,
            "resposta": resposta,
            "niveis_destacados": niveis_destacados,
            "historico": request.session.get(CHAVE_HISTORICO, [])[:5],
        },
    )


@login_required
def automacoes(request):
    """O estado das tarefas agendadas: o sistema está rodando?

    A tela lê o registro de tarefas e a última execução de cada uma pela mesma
    leitura que o painel usa (``apps.core.automacoes``) e só apresenta — nada é
    recalculado aqui. Quem abre é quem responde pelo condomínio: a síndica e a
    administradora. Operacional, portaria e morador não entram.
    """
    condominios = list(condominios_para_ver_automacoes(request.user))
    condominio = _condominio_da_home(request, condominios)
    if not pode_ver_automacoes(request.user, condominio):
        raise PermissionDenied("Esta pessoa não vê as automações do prédio.")

    return render(
        request,
        "pages/core/automacoes.html",
        {
            "condominios": condominios,
            "condominio_atual": condominio,
            "logo_do_condominio": logo.endereco(condominio),
            "mostrar_seletor": len(condominios) > 1,
            "automacoes": resumo_das_automacoes(),
        },
    )


def _locais_do_desenho(condominio):
    """Os locais do cadastro como o alfinete do desenho precisa deles.

    O desenho traz o texto do local escrito nele; o cadastro tem o nome de
    verdade e a página dele. A tela compara os dois textos e, quando se
    parecem, oferece o link — sem inventar lugar nenhum.
    """
    from apps.cadastros.models import LocalOperacional

    if condominio is None or not getattr(condominio, "pk", None):
        return []
    return [
        {"nome": local.nome, "url": reverse("cadastros:local", args=[local.pk])}
        for local in LocalOperacional.objects.filter(
            condominio=condominio, ativo=True
        ).only("pk", "nome")
    ]


# -- Pergunte ao prédio ---------------------------------------------------------
#
# A pergunta em voz ou texto é entendida pela IA local, que só escolhe **onde
# procurar**; quem busca, soma e data é o código. Quem pergunta é quem responde
# pelo condomínio — síndica, administradora e supervisão. As perguntas ficam
# guardadas (``PerguntaFeita``) para repetir com um toque, e a resposta nunca é
# guardada: ela é recalculada a cada pergunta. O histórico de sessão continua
# servindo à caixa de perguntas do desenho do prédio (``core:predio``).

PAPEIS_DA_PERGUNTA = pergunte_servico.PAPEIS_DA_PERGUNTA
CHAVE_HISTORICO = "pergunte_ao_predio_historico"
LIMITE_HISTORICO = 20
# As últimas perguntas que a tela oferece para repetir com um toque.
LIMITE_DAS_PERGUNTAS = 10

# Os exemplos em chips: perguntas reais, uma para cada tipo de ferramenta.
_EXEMPLOS = (
    "Quando foi a última compra de material de limpeza?",
    "Quanto pagamos à Atlas em 2026?",
    "O que a ata decidiu sobre a fachada?",
    "O que tem no G1?",
    "Quando foi a última manutenção do elevador 2?",
    "Quais contratos vencem nos próximos 60 dias?",
)


@login_required
def pergunte(request):
    """A caixa de perguntas do prédio, respondida com as consultas do sistema.

    A tela resolve o condomínio em vista pela mesma regra do resto — a escolha
    do endereço conferida contra a lista autorizada — e barra quem não responde
    pelo condomínio. A pergunta chega por texto ou por voz; quem entende a
    pergunta e escolhe onde procurar é a IA local, e quem busca, soma e data é o
    código (``apps.core.pergunte.servico``). A resposta vem com as fontes e os
    links de origem, e a pergunta fica guardada para repetir depois.
    """
    condominios = list(condominios_com_papel(request.user, PAPEIS_DA_PERGUNTA))
    condominio = _condominio_da_home(request, condominios)
    if condominio is None:
        raise PermissionDenied("Esta pessoa não pode perguntar ao prédio.")

    pergunta = (request.GET.get("q") or "").strip()
    resultado = None
    if pergunta:
        resultado = pergunte_resposta.responder(pergunta, condominio)
        _registrar_pergunta(condominio, request.user, pergunta, resultado)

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
            "historico": _ultimas_perguntas(condominio, request.user),
            "exemplos": _EXEMPLOS,
        },
    )


def _registrar_pergunta(condominio, usuario, pergunta, resultado) -> None:
    """Anota a pergunta feita — o único registro que esta tela grava.

    Guarda só o texto da pergunta, as ferramentas usadas, os segundos e se caiu
    no plano B. A resposta nunca entra aqui: ela é recalculada a cada pergunta.
    """
    if resultado is None:
        return
    PerguntaFeita.objects.create(
        usuario=usuario,
        condominio=condominio,
        pergunta=pergunta[:500],
        ferramentas=", ".join(resultado.get("ferramentas") or [])[:200],
        segundos=resultado.get("segundos"),
        usou_plano_b=bool(resultado.get("plano_b")),
    )


def _ultimas_perguntas(condominio, usuario):
    """As últimas perguntas da própria pessoa, para repetir com um toque."""
    return list(
        PerguntaFeita.objects.filter(condominio=condominio, usuario=usuario)
        .order_by("-criado_em")
        .values("pergunta", "criado_em")[:LIMITE_DAS_PERGUNTAS]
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


# A caixa de entrada do e-mail tem três recortes, e só três: o que ainda espera
# decisão, o que já foi conferido e o que a leitura não conseguiu terminar.
ABAS_DA_CAIXA = (
    ("pendentes", "Para conferir"),
    ("resolvidos", "Conferidas"),
    ("erros", "Com erro"),
)

_FONTE_DA_ABA = {
    "pendentes": email_acoes.aguardando_para,
    "resolvidos": email_acoes.resolvidos_para,
    "erros": email_acoes.com_erro_para,
}


@login_required
def caixa_de_entrada(request):
    """A fila do que chegou por e-mail e pede a conferência da gestão.

    Não é o Gmail: é a lista do que a leitura classificou, com os anexos que
    chegaram e o destino provável de cada um. Confirmar ou trocar o destino
    acontece na tela de sempre — aqui só se reúne o que precisa de decisão.
    """
    if not email_acoes.pode_ver_caixa_de_entrada(request.user):
        raise PermissionDenied("Esta pessoa não vê a caixa de entrada do e-mail.")

    aba = (request.GET.get("aba") or "pendentes").strip().lower()
    if aba not in _FONTE_DA_ABA:
        aba = "pendentes"

    itens = _FONTE_DA_ABA[aba](request.user).prefetch_related("anexos_recebidos")
    contagens = {
        chave: fonte(request.user).count() for chave, fonte in _FONTE_DA_ABA.items()
    }

    return render(
        request,
        "pages/core/caixa_entrada.html",
        {
            "aba": aba,
            "abas": [
                {"chave": chave, "rotulo": rotulo, "total": contagens[chave]}
                for chave, rotulo in ABAS_DA_CAIXA
            ],
            "linhas": [_linha_da_caixa(item) for item in itens],
            "gmail_ligado": gmail.ativo(),
        },
    )


def _linha_da_caixa(item) -> dict:
    """Uma mensagem da fila, com os anexos e o destino provável de cada um."""
    return {"item": item, "anexos": _anexos_recebidos(item)}


def _anexos_recebidos(item) -> list[dict]:
    """Os anexos guardados da mensagem, com o destino que o tipo sugere."""
    return [
        {
            "nome": anexo.nome_original or anexo.get_tipo_display(),
            "tipo": anexo.get_tipo_display(),
            "destino": caixa_entrada.destino_sugerido(anexo.tipo),
            "so_guardado": anexo.guardado_apenas,
        }
        for anexo in item.anexos_recebidos.all()
    ]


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
            "anexos": _anexos_recebidos(item),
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
