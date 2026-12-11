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

from datetime import date
from urllib.parse import parse_qs, urlparse

from django.db.models import Q
from django.urls import reverse

from apps.demandas.constants import AguardandoTipo
from apps.demandas.excecoes import obter_excecoes_de_demandas
from apps.demandas.models import Demanda
from apps.estoque.models import ItemEstoque
from apps.governanca.vencimentos import vencimentos_proximos
from apps.manutencoes.atencao import TipoAtencao, obter_atencoes_de_manutencoes
from apps.rotinas.constants import SITUACOES_PENDENTES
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
    "Fazer": 5,
}

# A cor da etiqueta de cada ação. É desenho, não regra: acompanha a leitura da
# lista e nunca decide nada. Vem sempre junto do texto da ação, nunca só a cor.
TOM_DA_ACAO = {
    "Decidir": "danger",
    "Cobrar": "warning",
    "Definir": "warning",
    "Concluir": "info",
    "Renovar": "primary",
    "Fazer": "secondary",
}

# Estar aguardando um terceiro é o que transforma um atraso em cobrança: há
# alguém de fora a quem se pode cobrar. A aprovação e o morador não entram aqui
# — quem espera a própria decisão não cobra de si.
AGUARDANDO_TERCEIRO = frozenset({AguardandoTipo.FORNECEDOR, AguardandoTipo.TERCEIRO})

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
        *_das_excecoes(usuario, condominio, hoje),
        *_das_demandas_do_dia(condominio, hoje),
        *_das_manutencoes(usuario, condominio, hoje),
        *_das_rotinas(condominio, hoje),
        *_dos_itens_sem_minimo(condominio),
    ]
    return _unificar(linhas)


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
        .abertas()
        .filter(Q(prazo__lte=hoje) | Q(prazo_proxima_acao__lte=hoje))
        .select_related("local")
    )
    linhas = []
    for demanda in demandas:
        datas = [
            data
            for data in (demanda.prazo, demanda.prazo_proxima_acao)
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
    """As ocorrências de rotina atrasadas — agrupadas pela rotina de origem."""
    execucoes = (
        ExecucaoRotina.objects.filter(
            status__in=SITUACOES_PENDENTES,
            condominio=condominio,
            data_prevista__lt=hoje,
        )
        .select_related("rotina", "rotina__local")
        .order_by("data_prevista")
    )

    grupos: dict = {}
    for execucao in execucoes:
        grupos.setdefault(execucao.rotina_id, []).append(execucao)

    linhas = []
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
