"""A lista única de "Precisa de você" — junção, nunca regra nova.

O painel abre com uma pergunta só: *o que já venceu ou vence hoje?* A resposta
reúne, sem recalcular nada, o que cada módulo já sabe responder — as exceções
que pedem decisão (``apps.demandas.excecoes``), as atenções das manutenções
(``apps.manutencoes.atencao``), os vencimentos já vencidos
(``apps.governanca.vencimentos``), as demandas com prazo até hoje e as
ocorrências de rotina atrasadas. Nada aqui é gravado e nada aqui decide atraso,
conferência ou conclusão: a leitura de cada origem continua morando no seu
domínio. Esta camada só junta.

Duas leituras valem a pena registrar. A primeira: o mesmo item pode chegar por
mais de uma origem — uma demanda vencida e aguardando terceiro é decisão e é
cobrança —, e a tela mostra uma linha só, com a ação de maior prioridade. A
segunda: as ocorrências pendentes da mesma rotina viram uma linha só, porque
ler "a limpeza do salão atrasou em quatro dias" quatro vezes não ajuda ninguém.

O texto de cada linha vem do domínio quando existe (``item.mensagem``); o que a
tela acrescenta é a ação e a ordem.
"""
from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import parse_qs, urlencode, urlparse

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.condominios.constants import Papel
from apps.demandas.constants import AguardandoTipo
from apps.demandas.excecoes import obter_excecoes_de_demandas
from apps.demandas.models import Demanda
from apps.estoque.models import ItemEstoque
from apps.governanca.vencimentos import vencimentos_proximos
from apps.manutencoes.atencao import TipoAtencao, obter_atencoes_de_manutencoes
from apps.portaria.models import LiberacaoPermanente
from apps.rotinas.constants import CategoriaRotina, SITUACOES_PENDENTES, StatusExecucao
from apps.rotinas.models import ExecucaoRotina

# A ação de cada linha, e a prioridade entre elas quando o mesmo item chega por
# mais de uma origem. Decidir pesa mais que cobrar; cobrar, mais que concluir;
# concluir, mais que renovar; e "fazer" é o resto.
PRIORIDADE_DA_ACAO = {
    "Decidir": 0,
    "Cobrar": 1,
    "Definir": 2,
    "Concluir": 3,
    "Renovar": 4,
    "Conferir": 5,
    "Fazer": 6,
}

# A cor da etiqueta de cada ação. É desenho, não regra: acompanha a leitura da
# lista e nunca decide nada. Vem sempre junto do texto da ação, nunca só a cor.
TOM_DA_ACAO = {
    "Decidir": "danger",
    "Cobrar": "warning",
    "Definir": "warning",
    "Concluir": "info",
    "Renovar": "primary",
    "Conferir": "danger",
    "Fazer": "secondary",
}

# Estar aguardando um terceiro é o que transforma um atraso em cobrança: há
# alguém de fora a quem se pode cobrar. A aprovação e o morador não entram aqui
# — quem espera a própria decisão não cobra de si.
AGUARDANDO_TERCEIRO = frozenset({AguardandoTipo.FORNECEDOR, AguardandoTipo.TERCEIRO})

# Quem responde pela compra do condomínio: a síndica, a administradora e a
# supervisão. O morador não vê a linha — a compra é decisão de quem responde
# pelo prédio.
PAPEIS_DA_COMPRA = frozenset({Papel.SINDICA, Papel.ADMINISTRADORA, Papel.SUPERVISORA})

# O começo da frase que a portaria escreve ao acionar o fornecedor. É a marca
# que faz a demanda subir para a gestão: quem responde pelo prédio precisa saber
# que a portaria já chamou alguém e que o caso espera uma decisão dele.
ACIONAMENTO_DA_PORTARIA = "Portaria acionou"


def precisa_de_voce(usuario, condominio, hoje):
    """A lista única de "Precisa de você" de um condomínio, já junta e ordenada.

    Devolve uma lista de linhas ``{tipo, pk, titulo, local, quando, atrasado,
    acao, tom, url}`` — deduplicadas por ``(tipo, pk)`` com a ação de maior
    prioridade e as ocorrências da mesma rotina agrupadas em uma linha. Sem
    condomínio resolvido, a resposta é vazia.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []

    linhas = [
        # O acionamento da portaria vem primeiro: é o fato mais recente da
        # demanda, e vence o empate com a exceção pela mesma ação "Decidir".
        *_dos_acionamentos_da_portaria(condominio, hoje),
        *_dos_vencimentos_vencidos(condominio, hoje),
        *_das_liberacoes_vencendo(condominio, hoje),
        *_das_excecoes(usuario, condominio, hoje),
        *_das_demandas_do_dia(condominio, hoje),
        *_das_manutencoes(usuario, condominio, hoje),
        *_das_rotinas(condominio, hoje),
        *_dos_itens_sem_minimo(condominio),
        *_das_propostas_esperando(condominio),
        *_das_automacoes(usuario, condominio),
    ]
    return _unificar(linhas)


def numeros_da_faixa(usuario, condominio, hoje, *, financeiro=None):
    """Os números do topo do painel — cada um só entra se a pessoa pode vê-lo.

    Quatro leituras curtas da mesma abertura: o saldo do período, as demandas
    atrasadas, os achados urgentes do inspetor e os documentos vencidos. Nada
    aqui recalcula regra: o saldo vem pronto do resumo financeiro da Home, a
    contagem de demandas segue a mesma leitura do chip "atrasadas" da listagem,
    os urgentes vêm do próprio app de inspeção e os vencidos, da governança. O
    número só aparece quando a pessoa enxerga o destino que ele abre.
    """
    from apps.balancos.permissoes import pode_importar_balanco
    from apps.condominios.acesso import condominios_com_papel
    from apps.demandas.permissoes import condominios_para_ver as demandas_visiveis
    from apps.governanca.permissoes import pode_ver_governanca
    from apps.inspecao.servicos import resumo_para_home

    numeros = []
    if condominio is None or not getattr(condominio, "pk", None):
        return numeros

    if (
        financeiro
        and financeiro.get("disponivel")
        and pode_importar_balanco(usuario, condominio)
    ):
        numeros.append(
            {
                "rotulo": "Caixa",
                "valor": financeiro.get("saldo_periodo") or "",
                "icone": "bx-wallet-alt",
                "url": reverse("balancos:importacoes"),
            }
        )

    if demandas_visiveis(usuario).filter(pk=condominio.pk).exists():
        atrasadas = (
            Demanda.objects.filter(condominio=condominio, ativo=True)
            .fora_do_plano()
            .abertas()
            .filter(Q(proximo_passo_ate__lt=hoje) | Q(previsao__lt=hoje))
            .count()
        )
        numeros.append(
            {
                "rotulo": "Demandas atrasadas",
                "valor": atrasadas,
                "icone": "bx-error-circle",
                "url": reverse("demandas:listagem") + "?chip=atrasadas",
            }
        )

        # O que não pode ser usado agora: a mesma leitura da portaria, pela marca
        # explícita "fora de uso" — e não pela situação "parado". Cada equipamento
        # ou lugar conta uma vez, mesmo com mais de uma pendência aberta.
        from apps.core.predio import fora_de_uso_agora

        fora_de_uso = fora_de_uso_agora(condominio)
        numeros.append(
            {
                "rotulo": "Fora de uso",
                "valor": len(fora_de_uso),
                "icone": "bx-block",
                "url": reverse("portaria:tela"),
            }
        )

    if condominios_com_papel(usuario, PAPEIS_DA_COMPRA).filter(pk=condominio.pk).exists():
        para_comprar = (
            Demanda.objects.filter(condominio=condominio, ativo=True)
            .fora_do_plano()
            .para_comprar()
            .count()
        )
        numeros.append(
            {
                "rotulo": "Para comprar",
                "valor": para_comprar,
                "icone": "bx-cart",
                "url": reverse("demandas:listagem") + "?chip=para_comprar",
            }
        )

    urgente_do_inspetor = resumo_para_home(condominio)
    numeros.append(
        {
            "rotulo": "Urgentes do inspetor",
            "valor": urgente_do_inspetor.get("total_urgentes", 0),
            "icone": "bx-shield-quarter",
            "url": reverse("inspecao:painel"),
        }
    )

    if pode_ver_governanca(usuario, condominio):
        vencidos = sum(
            1
            for vencimento in vencimentos_proximos(condominio, hoje)
            if vencimento["dias"] < 0
        )
        numeros.append(
            {
                "rotulo": "Documentos vencidos",
                "valor": vencidos,
                "icone": "bx-calendar-x",
                "url": reverse("governanca:vencimentos"),
            }
        )

    return numeros


def vem_ai(usuario, condominio, hoje, limite=6):
    """Os próximos 30 dias do condomínio, em uma lista só, na ordem do tempo.

    Reúne o que ainda não venceu: os vencimentos na faixa de até 30 dias, as
    atividades programadas dos planos preventivos e das rotinas recorrentes e
    os avisos programados já prontos. Cada domínio continua dono da sua data —
    aqui só se junta e se corta o topo.
    """
    from apps.comunicacao.constants import ModeloComunicado
    from apps.comunicacao.models import Comunicacao
    from apps.manutencoes.models import PlanoPreventivo
    from apps.rotinas.models import RotinaRecorrente

    if condominio is None or not getattr(condominio, "pk", None):
        return []

    limite_do_periodo = hoje + timedelta(days=30)
    linhas = []

    for vencimento in vencimentos_proximos(condominio, hoje):
        if 0 <= vencimento["dias"] <= 30:
            linhas.append(
                {
                    "data": hoje + timedelta(days=vencimento["dias"]),
                    "titulo": vencimento["titulo"],
                    "contexto": vencimento["origem"],
                    "url": vencimento["destino"],
                    "icone": "bx-calendar",
                }
            )

    for plano in (
        PlanoPreventivo.objects.do_condominio(condominio)
        .ativos()
        .filter(
            proxima_data_prevista__gt=hoje,
            proxima_data_prevista__lte=limite_do_periodo,
        )
    ):
        linhas.append(
            {
                "data": plano.proxima_data_prevista,
                "titulo": plano.titulo,
                "contexto": "Manutenção preventiva",
                "url": reverse("manutencoes:planos"),
                "icone": "bx-calendar-check",
            }
        )

    for rotina in (
        RotinaRecorrente.objects.do_condominio(condominio)
        .ativas()
        .filter(
            proxima_execucao__gt=hoje,
            proxima_execucao__lte=limite_do_periodo,
        )
    ):
        linhas.append(
            {
                "data": rotina.proxima_execucao,
                "titulo": rotina.titulo,
                "contexto": "Rotina programada",
                "url": reverse("rotinas:listagem"),
                "icone": "bx-repeat",
            }
        )

    for aviso in (
        Comunicacao.objects.do_condominio(condominio)
        .ativas()
        .prontas()
        .filter(
            modelo=ModeloComunicado.AVISO_PROGRAMADO,
            evento_inicio__date__gte=hoje,
            evento_inicio__date__lte=limite_do_periodo,
        )
    ):
        linhas.append(
            {
                "data": timezone.localtime(aviso.evento_inicio).date(),
                "titulo": aviso.titulo,
                "contexto": "Aviso programado",
                "url": reverse("comunicacao:detalhe", args=[aviso.pk]),
                "icone": "bx-broadcast",
            }
        )

    linhas.sort(key=lambda linha: linha["data"])
    return linhas[:limite]


def _linha(*, tipo, pk, titulo, local, quando, atrasado, acao, url, dias):
    """Uma linha da lista, com os dias guardados só para a ordenação."""
    return {
        "tipo": tipo,
        "pk": pk,
        "titulo": titulo,
        "local": local or "",
        "quando": quando,
        "atrasado": atrasado,
        "acao": acao,
        "tom": TOM_DA_ACAO[acao],
        "url": url,
        # Interno: a posição no tempo (negativo = já passou) para ordenar.
        "_dias": dias,
    }


def _dos_vencimentos_vencidos(condominio, hoje):
    """Contrato, garantia ou documento que já venceu — a renovação pendente."""
    linhas = []
    for vencimento in vencimentos_proximos(condominio, hoje):
        dias = vencimento["dias"]
        if dias >= 0:
            continue
        linhas.append(
            _linha(
                tipo=vencimento["tipo"],
                pk=_pk_do_destino(vencimento["destino"]),
                titulo=vencimento["titulo"],
                local=vencimento["origem"],
                quando=vencimento["quando"],
                atrasado=True,
                acao="Renovar",
                url=vencimento["destino"],
                dias=dias,
            )
        )
    return linhas


def _das_liberacoes_vencendo(condominio, hoje):
    """As liberações permanentes da portaria que vencem nos próximos quinze dias.

    Renovar é decisão da gestão, a pedido do morador: a portaria não renova
    sozinha. As liberações da mesma janela viram uma linha só, com a contagem —
    o endereço leva à unidade quando é uma só, e à lista filtrada quando são
    várias.
    """
    limite = hoje + timedelta(days=15)
    liberacoes = LiberacaoPermanente.objects.filter(
        condominio=condominio,
        ativa=True,
        valido_ate__gte=hoje,
        valido_ate__lte=limite,
    )
    quantidade = liberacoes.count()
    if not quantidade:
        return []
    unidades = list(liberacoes.values_list("unidade_id", flat=True).distinct())
    if len(unidades) == 1:
        url = "%s?%s" % (
            reverse("comunidade:unidade", args=[unidades[0]]),
            urlencode({"condominio": condominio.pk}),
        )
    else:
        url = "%s?%s" % (
            reverse("comunidade:unidades"),
            urlencode({"condominio": condominio.pk, "vencendo": "1"}),
        )
    titulo = (
        "1 liberação da portaria vence em breve"
        if quantidade == 1
        else "%d liberações da portaria vencem em breve" % quantidade
    )
    return [
        _linha(
            tipo="Liberação",
            pk=condominio.pk,
            titulo=titulo,
            local="Portaria",
            quando="em até 15 dias",
            atrasado=False,
            acao="Renovar",
            url=url,
            dias=15,
        )
    ]


def _das_excecoes(usuario, condominio, hoje):
    """As demandas em aberto que pedem uma decisão de quem responde pelo prédio."""
    linhas = []
    for excecao in obter_excecoes_de_demandas(
        condominios=[condominio], usuario=usuario, hoje=hoje
    ):
        demanda = excecao.demanda
        atraso = excecao.dias_de_atraso
        linhas.append(
            _linha(
                tipo="Demanda",
                pk=demanda.pk,
                titulo=demanda.titulo,
                local=demanda.local_para_exibir,
                quando=excecao.titulo,
                atrasado=atraso > 0,
                acao="Decidir",
                url=reverse("demandas:detalhe", args=[demanda.pk]),
                dias=-atraso if atraso else 0,
            )
        )
    return linhas


def _das_demandas_do_dia(condominio, hoje):
    """As demandas com prazo — ou prazo da próxima ação — até hoje.

    Fora do prazo e esperando um terceiro, a ação é cobrar; o resto é fazer.
    """
    demandas = (
        Demanda.objects.filter(condominio=condominio, ativo=True)
        .fora_do_plano()
        .abertas()
        .filter(Q(proximo_passo_ate__lte=hoje) | Q(prazo_proxima_acao__lte=hoje))
        .select_related("local")
    )
    linhas = []
    for demanda in demandas:
        datas = [
            data
            for data in (demanda.proximo_passo_ate, demanda.prazo_proxima_acao)
            if data is not None and data <= hoje
        ]
        dias = (min(datas) - hoje).days if datas else 0
        fora_do_prazo = dias < 0
        cobrar = fora_do_prazo and demanda.aguardando_tipo in AGUARDANDO_TERCEIRO
        linhas.append(
            _linha(
                tipo="Demanda",
                pk=demanda.pk,
                titulo=demanda.titulo,
                local=demanda.local_para_exibir,
                quando=_quando_do_prazo(dias),
                atrasado=fora_do_prazo,
                acao="Cobrar" if cobrar else "Fazer",
                url=reverse("demandas:detalhe", args=[demanda.pk]),
                dias=dias,
            )
        )
    return linhas


def _dos_acionamentos_da_portaria(condominio, hoje):
    """As demandas que a portaria acionou e ainda esperam uma decisão da gestão.

    O acionamento da portaria é a última coisa que se sabe da demanda: é o
    momento em que a gestão precisa assumir o caso. A linha vive enquanto o
    evento da portaria for o mais recente — qualquer novidade depois dele é a
    própria gestão andando, e a cobrança desaparece sozinha.
    """
    demandas = (
        Demanda.objects.filter(condominio=condominio, ativo=True)
        .fora_do_plano()
        .abertas()
        .select_related("local")
        .prefetch_related("historico")
    )
    linhas = []
    for demanda in demandas:
        ultimo = next(iter(demanda.historico.all()), None)
        if ultimo is None or not ultimo.descricao.startswith(ACIONAMENTO_DA_PORTARIA):
            continue
        linhas.append(
            _linha(
                tipo="Demanda",
                pk=demanda.pk,
                titulo=f"{ultimo.descricao} — {demanda.titulo}",
                local=demanda.local_para_exibir,
                quando="hoje",
                atrasado=False,
                acao="Decidir",
                url=reverse("demandas:detalhe", args=[demanda.pk]),
                dias=0,
            )
        )
    return linhas


def _das_manutencoes(usuario, condominio, hoje):
    """As atenções das manutenções — o que a operação precisa fazer agora.

    Quando o serviço nasceu de uma demanda, a linha leva à demanda: é lá que o
    pedido inteiro vive, com o serviço e o histórico dele dentro.
    """
    linhas = []
    for atencao in obter_atencoes_de_manutencoes(
        condominios=[condominio], usuario=usuario, hoje=hoje
    ):
        if atencao.tipo == TipoAtencao.PROXIMA:
            continue
        manutencao = atencao.manutencao
        destino = (
            reverse("demandas:detalhe", args=[manutencao.demanda_origem_id])
            if manutencao.demanda_origem_id
            else reverse("manutencoes:detalhe", args=[manutencao.pk])
        )
        linhas.append(
            _linha(
                tipo="Manutenção",
                pk=manutencao.pk,
                titulo=manutencao.titulo,
                local=manutencao.local.nome if manutencao.local_id else "",
                quando=atencao.mensagem,
                atrasado=atencao.tipo == TipoAtencao.ATRASADA,
                acao=(
                    "Concluir"
                    if atencao.tipo == TipoAtencao.AGUARDANDO_CONCLUSAO
                    else "Fazer"
                ),
                url=destino,
                dias=(
                    atencao.dias_de_diferenca
                    if atencao.dias_de_diferenca is not None
                    else 0
                ),
            )
        )
    return linhas


def _das_rotinas(condominio, hoje):
    """As ocorrências de rotina atrasadas — agrupadas pela rotina de origem.

    A limpeza não aparece folha a folha: são muitas e a leitura certa é a
    contagem. As folhas de dias anteriores ficam em uma linha só ("sem
    lançar") e o dia de hoje vira a linha-resumo das folhas lançadas.
    """
    execucoes = list(
        ExecucaoRotina.objects.filter(
            status__in=SITUACOES_PENDENTES,
            condominio=condominio,
            data_prevista__lt=hoje,
        )
        .select_related("rotina", "rotina__local")
        .order_by("data_prevista")
    )

    linhas = [
        *_limpeza_de_hoje(condominio, hoje),
        *_limpeza_sem_lancar(hoje, execucoes),
    ]

    grupos: dict = {}
    for execucao in execucoes:
        if execucao.rotina.categoria == CategoriaRotina.LIMPEZA:
            continue
        grupos.setdefault(execucao.rotina_id, []).append(execucao)

    for do_grupo in grupos.values():
        mais_antiga = do_grupo[0]
        rotina = mais_antiga.rotina
        dias = (mais_antiga.data_prevista - hoje).days
        quantidade = len(do_grupo)
        rotulo = "pendente" if quantidade == 1 else "pendentes"
        linhas.append(
            _linha(
                tipo="Rotina",
                pk=rotina.pk,
                titulo=rotina.titulo,
                local=rotina.local.nome if rotina.local_id else "",
                quando=(
                    f"{quantidade} {rotulo} · a mais antiga há {abs(dias)} dias"
                ),
                atrasado=True,
                acao="Fazer",
                url=reverse("rotinas:execucao", args=[mais_antiga.pk]),
                dias=dias,
            )
        )
    return linhas


def _limpeza_de_hoje(condominio, hoje):
    """Uma linha só para a limpeza de hoje: quantas folhas já foram lançadas."""
    status = list(
        ExecucaoRotina.objects.filter(
            condominio=condominio,
            data_prevista=hoje,
            rotina__categoria=CategoriaRotina.LIMPEZA,
        ).values_list("status", flat=True)
    )
    if not status:
        return []
    lancadas = status.count(StatusExecucao.CONCLUIDA)
    return [
        _linha(
            tipo="Limpeza",
            pk=condominio.pk,
            titulo=f"Limpeza de hoje: {lancadas} de {len(status)} folhas lançadas",
            local="",
            quando="",
            atrasado=False,
            acao="Fazer",
            url=reverse("rotinas:limpeza_dia"),
            dias=0,
        )
    ]


def _limpeza_sem_lancar(hoje, execucoes):
    """As folhas de limpeza de dias anteriores ainda pendentes, em uma linha."""
    pendentes = [
        execucao
        for execucao in execucoes
        if execucao.rotina.categoria == CategoriaRotina.LIMPEZA
    ]
    if not pendentes:
        return []
    dias = (pendentes[0].data_prevista - hoje).days
    return [
        _linha(
            tipo="Limpeza sem lançar",
            pk=None,
            titulo=f"Folhas de limpeza sem lançar: {len(pendentes)}",
            local="",
            quando="de dias anteriores",
            atrasado=True,
            acao="Fazer",
            url=reverse("rotinas:limpeza_dia"),
            dias=dias,
        )
    ]


def _dos_itens_sem_minimo(condominio):
    """Os itens ativos que ainda não têm mínimo definido, em uma linha só.

    É a pendência que a lista do estoque marca com a etiqueta amarela: o item
    nasce sem mínimo, criado pela compra, e a gestão precisa definir. A linha
    aparece apenas quando há pelo menos um — nada de linha zerada no painel.
    """
    quantidade = (
        ItemEstoque.objects.do_condominio(condominio).ativos().sem_minimo().count()
    )
    if not quantidade:
        return []
    rotulo = "item" if quantidade == 1 else "itens"
    return [
        _linha(
            tipo="Estoque",
            pk=condominio.pk,
            titulo=f"{quantidade} {rotulo} sem estoque mínimo",
            local="Estoque",
            quando="definir mínimo para acompanhar o saldo",
            atrasado=False,
            acao="Definir",
            url=reverse("estoque:itens") + "?situacao=sem_minimo",
            dias=0,
        )
    ]


def _das_propostas_esperando(condominio):
    """As propostas que chegaram por "Recebi uma proposta" e ainda não têm destino.

    Uma linha só, e só quando há pelo menos uma: o painel não mostra linha zerada.
    """
    from apps.governanca.propostas_recebidas import sem_destino

    quantidade = sem_destino(condominio).count()
    if not quantidade:
        return []
    rotulo = "proposta esperando" if quantidade == 1 else "propostas esperando"
    return [
        _linha(
            tipo="Proposta",
            pk=condominio.pk,
            titulo=f"{quantidade} {rotulo} destino",
            local="Propostas",
            quando="dizer para onde cada uma vai",
            atrasado=False,
            acao="Definir",
            url=reverse("governanca:propostas_recebidas") + f"?condominio={condominio.pk}",
            dias=0,
        )
    ]


def _das_automacoes(usuario, condominio):
    """As tarefas agendadas que pararam ou falharam — a linha "o sistema rodou?".

    A leitura já vem pronta de ``automacoes_com_problema``: aqui só se decide se
    a pessoa enxerga esse assunto. Só quem responde pelo condomínio — síndica e
    administradora — recebe a linha; para os demais a lista fica vazia. Quando
    está tudo em dia, nada aparece.
    """
    from apps.core.automacoes import automacoes_com_problema
    from apps.core.permissoes import pode_ver_automacoes

    if not pode_ver_automacoes(usuario, condominio):
        return []

    linhas = []
    for problema in automacoes_com_problema():
        linhas.append(
            _linha(
                tipo="Automação",
                pk=problema["tarefa"],
                titulo=problema["mensagem"],
                local="Automações",
                quando="",
                atrasado=True,
                acao="Conferir",
                url=reverse("core:automacoes"),
                dias=0,
            )
        )
    return linhas


def _pk_do_destino(destino):
    """O identificador do registro, lido do endereço que a governança montou.

    A leitura de vencimentos devolve o destino já pronto, sem o pk separado; o
    pk vive no parâmetro ``item`` desse endereço. Sem ele, o próprio endereço
    serve de identidade — a linha continua única.
    """
    parametros = parse_qs(urlparse(destino).query)
    itens = parametros.get("item") or []
    return itens[0] if itens else destino


def _quando_do_prazo(dias):
    """"prazo hoje" quando é hoje; "venceu há X dias" quando já passou."""
    if dias == 0:
        return "prazo hoje"
    if dias == -1:
        return "venceu ontem"
    return f"venceu há {abs(dias)} dias"


def _unificar(linhas):
    """Deduplica por ``(tipo, pk)``, ordena e devolve as linhas sem o interno."""
    melhores: dict = {}
    for linha in linhas:
        chave = (linha["tipo"], linha["pk"])
        atual = melhores.get(chave)
        if atual is None or (
            PRIORIDADE_DA_ACAO[linha["acao"]] < PRIORIDADE_DA_ACAO[atual["acao"]]
        ):
            melhores[chave] = linha

    resultado = list(melhores.values())
    resultado.sort(key=_chave_de_ordenacao)
    for linha in resultado:
        linha.pop("_dias", None)
    return resultado


def _chave_de_ordenacao(linha):
    """Decidir primeiro; depois os atrasados do mais antigo; depois o resto.

    Dentro dos atrasados, o mais antigo abre a lista. No grupo do resto, o que
    vence hoje vem antes do que não tem data.
    """
    if linha["acao"] == "Decidir":
        grupo = 0
    elif linha["atrasado"]:
        grupo = 1
    else:
        grupo = 2
    return (grupo, linha["_dias"], linha["titulo"].casefold())
