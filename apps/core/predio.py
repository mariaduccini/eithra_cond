"""O prédio visto por dentro: cada nível, o estado dele e o que há ali.

O desenho do prédio é um só, em ``templates/pages/predio/_predio.svg``, e ele
não conhece o banco: espera receber, por nível, um status — urgente, atenção ou
em dia. Quem responde isso é este módulo, com uma leitura agregada do que já
existe: os locais cadastrados, os equipamentos deles, o que está aberto nas
demandas, o que atrasou nas manutenções e o que vem por aí nos planos e nas
rotinas.

Uma leitura só, e não seis telas costuradas: as consultas são as mesmas para
todos os níveis e o agrupamento por nível acontece em memória. Nada aqui grava,
e nada aqui decide permissão — quem decide se a pessoa pode ver o prédio é a
view.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from datetime import timedelta

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import Equipamento, LocalOperacional
from apps.cadastros.niveis import (
    BAIXOS,
    DUPLEX,
    NIVEIS,
    PREDIO,
    andar_do_nome,
    nivel_do_local,
)
from apps.demandas.constants import AreaDemanda, PrioridadeDemanda, StatusAlvo
from apps.demandas.models import AlvoDemanda, Demanda
from apps.manutencoes.constants import StatusManutencao
from apps.manutencoes.models import SITUACOES_ENCERRADAS, Manutencao, PlanoPreventivo
from apps.rotinas.models import RotinaRecorrente

# Os três estados que o desenho conhece.
URGENTE = "urgente"
ATENCAO = "atencao"
OK = "ok"

# A janela em que uma preventiva que se aproxima já merece atenção.
JANELA_DE_ATENCAO_DIAS = 15

# As prioridades que tornam urgente o nível onde a demanda está.
PRIORIDADES_URGENTES = (PrioridadeDemanda.ALTA, PrioridadeDemanda.URGENTE)

# O nome de cada nível como o desenho o escreve.
TITULOS = {
    "cobertura": "Cobertura",
    "duplex": "9º a 16º · dúplex",
    "baixos": "1º a 8º",
    "playground": "Playground",
    "g1": "G1",
    "g2": "G2",
    "g3": "G3",
    "g4": "G4",
    PREDIO: "Prédio inteiro",
}


@dataclass
class LeituraDoPredio:
    """O prédio lido: os níveis por chave, a mesma lista em ordem e o sem local."""

    niveis: dict
    lista: list
    sem_local: int = 0


def niveis_do_predio(condominio, hoje=None) -> LeituraDoPredio:
    """Lê o prédio inteiro de um condomínio em uma passada.

    Devolve, por nível, o status derivado e o que há dentro de cada local: os
    equipamentos, a próxima preventiva, a última manutenção concluída e as
    demandas abertas. A leitura faz seis consultas, independentemente de quantos
    níveis ou locais existam, e nunca uma por linha.
    """
    referencia = hoje or timezone.localdate()
    limite = referencia + timedelta(days=JANELA_DE_ATENCAO_DIAS)

    niveis = {chave: _nivel_novo(chave) for chave in NIVEIS}
    if condominio is None:
        return LeituraDoPredio(niveis=niveis, lista=list(niveis.values()))

    # 1) Os locais ativos são o esqueleto: dizem quais níveis têm o que mostrar.
    locais_por_id = {}
    for local in LocalOperacional.objects.filter(
        condominio=condominio, ativo=True
    ).only("pk", "nome"):
        nivel = nivel_do_local(local.nome)
        registro = _local_novo(local, nivel)
        niveis[nivel]["locais"].append(registro)
        locais_por_id[local.pk] = registro

    # 2) Os equipamentos ativos entram no local deles — e, sem local, no prédio.
    nivel_por_equipamento = {}
    for equipamento in Equipamento.objects.filter(
        condominio=condominio, ativo=True
    ).values("pk", "nome", "modelo", "local_id"):
        registro = locais_por_id.get(equipamento["local_id"])
        if registro is None:
            registro = _registro_avulso(niveis[PREDIO], equipamento["local_id"])
            locais_por_id[equipamento["local_id"]] = registro
        nivel_por_equipamento[equipamento["pk"]] = registro["_nivel"]
        registro["equipamentos"].append(
            {"nome": equipamento["nome"], "modelo": equipamento["modelo"]}
        )

    # 3) As demandas abertas: o que pesa decide o status do nível onde está. A
    # demanda de escritório fica de fora: ela não tem lugar no prédio, e por
    # isso não há nível que a possa mostrar.
    sem_local = 0
    demandas_abertas = []
    demandas_por_id = {}
    demandas = (
        Demanda.objects.filter(condominio=condominio, ativo=True)
        .exclude(area=AreaDemanda.ADMINISTRATIVA)
        .abertas()
        .values("pk", "titulo", "prioridade", "local_id", "equipamento_id", "e_compra")
    )
    for demanda in demandas:
        demandas_abertas.append(demanda["pk"])
        demandas_por_id[demanda["pk"]] = demanda
        registro = locais_por_id.get(demanda["local_id"])
        if registro is not None:
            nivel = registro["_nivel"]
        elif demanda["local_id"] is not None:
            nivel = PREDIO
        else:
            sem_local += 1
            nivel = nivel_por_equipamento.get(demanda["equipamento_id"], PREDIO)
        item = _item_da_demanda(demanda)
        niveis[nivel]["demandas"].append(item)
        if registro is not None:
            registro["demandas"].append(item)
        # A compra fica na lista do nível para o painel mostrá-la, mas não é
        # pendência do prédio: não acende o nível nem o local.
        if not item["compra"]:
            if item["urgente"]:
                niveis[nivel]["_urgente"] = True
                if registro is not None:
                    registro["_urgente"] = True
            else:
                niveis[nivel]["_atencao"] = True
                if registro is not None:
                    registro["_atencao"] = True

    # 3b) Os lugares que ainda faltam numa demanda que alcança vários: cada alvo
    # pendente conta no nível onde ele está — e aparece na lista daquele lugar,
    # para que o andar mostre o que ainda não foi feito ali. Assim o prédio
    # mostra o pendente mesmo quando a demanda já andou em outro lugar.
    alvos_pendentes = 0
    if demandas_abertas:
        alvos = (
            AlvoDemanda.objects.filter(
                demanda_id__in=demandas_abertas, status=StatusAlvo.PENDENTE
            ).values("demanda_id", "local_id", "equipamento_id")
        )
        for alvo in alvos:
            registro = locais_por_id.get(alvo["local_id"])
            if registro is not None:
                nivel = registro["_nivel"]
            elif alvo["local_id"] is not None:
                nivel = PREDIO
            else:
                nivel = nivel_por_equipamento.get(alvo["equipamento_id"], PREDIO)
            alvos_pendentes += 1
            niveis[nivel]["alvos_pendentes"] += 1
            if registro is not None:
                registro["alvos_pendentes"] += 1
                demanda = demandas_por_id.get(alvo["demanda_id"])
                if demanda is not None and all(
                    item["pk"] != demanda["pk"] for item in registro["demandas"]
                ):
                    registro["demandas"].append(_item_da_demanda(demanda))

    # 4) As manutenções: a atrasada pesa como urgência; a concluída, como data.
    abertas = ~Q(status__in=SITUACOES_ENCERRADAS)
    manutencoes = (
        Manutencao.objects.filter(condominio=condominio, ativo=True)
        .filter(Q(status=StatusManutencao.CONCLUIDA) | (Q(proximo_passo_ate__lt=referencia) & abertas))
        .values("local_id", "equipamento_id", "status", "data_conclusao")
    )
    for manutencao in manutencoes:
        registro = locais_por_id.get(manutencao["local_id"])
        nivel = (
            registro["_nivel"]
            if registro is not None
            else nivel_por_equipamento.get(manutencao["equipamento_id"], PREDIO)
        )
        if manutencao["status"] == StatusManutencao.CONCLUIDA:
            conclusao = manutencao["data_conclusao"]
            if conclusao is not None and registro is not None:
                data = timezone.localtime(conclusao).date()
                registro["ultima_conclusao"] = _mais_recente(
                    registro["ultima_conclusao"], data
                )
        else:
            niveis[nivel]["_urgente"] = True
            if registro is not None:
                registro["_urgente"] = True

    # 5) Os planos preventivos: a data mais próxima vira a preventiva do local.
    #    O que já venceu é urgência; o que vence de hoje à janela, atenção.
    planos = (
        PlanoPreventivo.objects.filter(condominio=condominio, ativo=True)
        .exclude(proxima_data_prevista__isnull=True)
        .values("local_id", "equipamento_id", "proxima_data_prevista")
    )
    for plano in planos:
        registro = locais_por_id.get(plano["local_id"])
        nivel = (
            registro["_nivel"]
            if registro is not None
            else nivel_por_equipamento.get(plano["equipamento_id"], PREDIO)
        )
        data = plano["proxima_data_prevista"]
        if registro is not None:
            registro["proxima_preventiva"] = _mais_proxima(
                registro["proxima_preventiva"], data
            )
            if data < referencia:
                registro["preventiva_vencida"] = _mais_proxima(
                    registro["preventiva_vencida"], data
                )
        if data < referencia:
            niveis[nivel]["_urgente"] = True
            if registro is not None:
                registro["_urgente"] = True
        elif data <= limite:
            niveis[nivel]["_atencao"] = True
            if registro is not None:
                registro["_atencao"] = True

    # 6) As rotinas: o mesmo lugar da preventiva, pela próxima execução — e a
    #    mesma regra de prazo: vencida é urgência, próxima é atenção.
    rotinas = (
        RotinaRecorrente.objects.filter(condominio=condominio, ativo=True)
        .exclude(proxima_execucao__isnull=True)
        .values("local_id", "equipamento_id", "proxima_execucao")
    )
    for rotina in rotinas:
        registro = locais_por_id.get(rotina["local_id"])
        nivel = (
            registro["_nivel"]
            if registro is not None
            else nivel_por_equipamento.get(rotina["equipamento_id"], PREDIO)
        )
        data = rotina["proxima_execucao"]
        if registro is not None:
            registro["proxima_preventiva"] = _mais_proxima(
                registro["proxima_preventiva"], data
            )
            if data < referencia:
                registro["ronda_atrasada"] = _mais_proxima(
                    registro["ronda_atrasada"], data
                )
        if data < referencia:
            niveis[nivel]["_urgente"] = True
            if registro is not None:
                registro["_urgente"] = True
        elif data <= limite:
            niveis[nivel]["_atencao"] = True
            if registro is not None:
                registro["_atencao"] = True

    # 7) O acervo técnico do prédio: as pranchas ligadas a cada local. Uma
    #    prancha que cobre vários lugares aparece em cada um deles.
    documentos_por_local = _documentos_por_local(condominio)
    for chave, registro in locais_por_id.items():
        registro["documentos_tecnicos"] = documentos_por_local.get(chave, [])

    for chave in NIVEIS:
        nivel = niveis[chave]
        if nivel.pop("_urgente"):
            nivel["status"] = URGENTE
        elif nivel.pop("_atencao"):
            nivel["status"] = ATENCAO
        else:
            nivel["status"] = OK
        if chave in (BAIXOS, DUPLEX):
            # Os andares abrem um a um, na ordem do prédio — o 1º antes do 2º.
            nivel["por_andar"] = True
            nivel["locais"].sort(
                key=lambda registro: andar_do_nome(registro["nome"]) or 99
            )
        nivel["abrir_demanda_url"] = _url_de_criacao(
            "demandas:listagem", condominio, nivel["locais"]
        )
        nivel["registrar_manutencao_url"] = _url_de_criacao(
            "manutencoes:listagem", condominio, nivel["locais"]
        )

    # O mesmo critério do nível, agora por local: é ele que acende a bolinha de
    # cada andar dentro do nível.
    for registro in locais_por_id.values():
        if registro.pop("_urgente", False):
            registro["status"] = URGENTE
        elif registro.pop("_atencao", False):
            registro["status"] = ATENCAO
        else:
            registro["status"] = OK

    return LeituraDoPredio(
        niveis=niveis, lista=list(niveis.values()), sem_local=sem_local
    )


# Os sinais que o desenho sabe acender quando um lugar está parado, e a que
# equipamento ou lugar cada um responde. O sinal é a chave que o SVG conhece
# (``data-sinal``); o resto é texto do cadastro, e a comparação é por trecho,
# sem acento — o nome como a gestão o escreve basta.
SINAIS_DE_EQUIPAMENTO = (
    ("elevador de servico", "elevador-servico"),
    ("elevador social", "elevador-social"),
)
SINAL_DA_PISCINA = "piscina"


def fora_de_uso(condominio) -> list:
    """O que está parado agora: a piscina e os elevadores com pendência aberta.

    Uma demanda aberta no lugar certo já é o bastante para acender o sinal — a
    piscina para a piscina, o elevador social e o de serviço para os seus. O que
    volta é o sinal e o título da demanda que o acendeu, para que o desenho
    mostre o motivo a quem passa o mouse.

    Nada aqui grava e nada aqui decide permissão: quem decide se a pessoa vê o
    prédio é a view, e o mesmo sinal serve à gestão e à portaria.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []

    achados = {}
    pendentes = (
        Demanda.objects.filter(condominio=condominio, ativo=True)
        .exclude(area=AreaDemanda.ADMINISTRATIVA)
        .abertas()
        .values("titulo", "local__nome", "equipamento__nome")
        .order_by("criado_em")
    )
    for pendencia in pendentes:
        sinal = _sinal_da_pendencia(
            pendencia["local__nome"], pendencia["equipamento__nome"]
        )
        if sinal and sinal not in achados:
            achados[sinal] = {"sinal": sinal, "titulo": pendencia["titulo"]}
    return list(achados.values())


def sinais_acesos(condominio) -> set:
    """Só as chaves dos sinais acesos — o que a tela precisa para mostrá-los."""
    return {item["sinal"] for item in fora_de_uso(condominio)}


def _chave_do_alvo(registro_chave, equipamento_id, local_id):
    """A chave que agrupa pelo equipamento ou pelo lugar, antes do registro."""
    if equipamento_id:
        return ("equipamento", equipamento_id)
    if local_id:
        return ("local", local_id)
    return registro_chave


def _rotulo_do_alvo(equipamento, local, titulo):
    """O nome que a portaria lê: o equipamento, senão o lugar, senão o título."""
    if equipamento is not None:
        return equipamento.nome
    if local is not None:
        return local.nome
    return titulo


def fora_de_uso_agora(condominio) -> list:
    """O que não pode ser usado agora, agrupado por equipamento ou lugar.

    Lê só a marca explícita ``fora_de_uso`` das demandas e manutenções abertas —
    nunca a situação "parado". Demanda de compra ou administrativa fica de fora:
    comprar não põe nada fora de uso. Um mesmo equipamento com duas pendências
    abertas aparece uma vez só, com a marca mais antiga, e só sai da lista quando
    nenhuma delas estiver aberta.

    Cada linha traz o rótulo (o equipamento ou o lugar), desde quando e a
    previsão mais próxima informada por qualquer pendência.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []

    linhas = []
    demandas = (
        Demanda.objects.filter(condominio=condominio, ativo=True, fora_de_uso=True)
        .exclude(area=AreaDemanda.ADMINISTRATIVA)
        .abertas()
        .filter(e_compra=False)
        .select_related("equipamento", "local")
    )
    for demanda in demandas:
        linhas.append(
            {
                "chave": _chave_do_alvo(
                    ("demanda", demanda.pk), demanda.equipamento_id, demanda.local_id
                ),
                "titulo": _rotulo_do_alvo(
                    demanda.equipamento, demanda.local, demanda.titulo
                ),
                "desde": demanda.fora_de_uso_desde,
                "previsao": demanda.prazo,
            }
        )

    manutencoes = (
        Manutencao.objects.do_condominio(condominio)
        .filter(ativo=True)
        .exclude(status__in=SITUACOES_ENCERRADAS)
        .filter(fora_de_uso=True)
        .select_related("equipamento", "local")
    )
    for manutencao in manutencoes:
        linhas.append(
            {
                "chave": _chave_do_alvo(
                    ("manutencao", manutencao.pk),
                    manutencao.equipamento_id,
                    manutencao.local_id,
                ),
                "titulo": _rotulo_do_alvo(
                    manutencao.equipamento, manutencao.local, manutencao.titulo
                ),
                "desde": manutencao.fora_de_uso_desde,
                "previsao": manutencao.proximo_passo_ate,
            }
        )

    grupos: dict = {}
    for linha in linhas:
        grupo = grupos.get(linha["chave"])
        if grupo is None:
            grupos[linha["chave"]] = {
                "titulo": linha["titulo"],
                "desde": linha["desde"],
                "previsao": linha["previsao"],
            }
            continue
        if linha["desde"] is not None and (
            grupo["desde"] is None or linha["desde"] < grupo["desde"]
        ):
            grupo["desde"] = linha["desde"]
        if linha["previsao"] is not None and (
            grupo["previsao"] is None or linha["previsao"] < grupo["previsao"]
        ):
            grupo["previsao"] = linha["previsao"]

    hoje = timezone.localdate()
    itens = sorted(
        grupos.values(),
        key=lambda grupo: (grupo["desde"] is None, grupo["desde"] or hoje),
    )
    for item in itens:
        item["previsao_vencida"] = bool(
            item["previsao"] is not None and item["previsao"] < hoje
        )
    return itens


def _sinal_da_pendencia(local_nome, equipamento_nome) -> str:
    equipamento = _sem_acento(equipamento_nome or "").lower()
    for trecho, sinal in SINAIS_DE_EQUIPAMENTO:
        if trecho in equipamento:
            return sinal
    if SINAL_DA_PISCINA in _sem_acento(local_nome or "").lower():
        return SINAL_DA_PISCINA
    return ""


def _sem_acento(valor) -> str:
    decomposto = unicodedata.normalize("NFKD", str(valor or ""))
    return decomposto.encode("ascii", "ignore").decode("ascii")


def _nivel_novo(chave) -> dict:
    """Um nível ainda sem nada dentro: o desenho já pode ser montado com ele."""
    return {
        "chave": chave,
        "titulo": TITULOS.get(chave, chave),
        "status": OK,
        "locais": [],
        "demandas": [],
        "alvos_pendentes": 0,
        "por_andar": False,
        "_urgente": False,
        "_atencao": False,
    }


def _item_da_demanda(demanda) -> dict:
    """Uma demanda aberta como a tela a mostra: título, peso e endereço."""
    return {
        "pk": demanda["pk"],
        "titulo": demanda["titulo"],
        "prioridade": demanda["prioridade"],
        "urgente": demanda["prioridade"] in PRIORIDADES_URGENTES,
        "compra": bool(demanda["e_compra"]),
        "url": reverse("demandas:detalhe", args=[demanda["pk"]]),
    }


def _local_novo(local, nivel) -> dict:
    """Um local do cadastro, pronto para receber equipamentos e ocorrências."""
    return {
        "pk": local.pk,
        "nome": local.nome,
        "andar": andar_do_nome(local.nome),
        "equipamentos": [],
        "demandas": [],
        "alvos_pendentes": 0,
        "proxima_preventiva": None,
        "preventiva_vencida": None,
        "ronda_atrasada": None,
        "ultima_conclusao": None,
        "status": OK,
        "_urgente": False,
        "_atencao": False,
        "_nivel": nivel,
    }


def _registro_avulso(nivel, local_id) -> dict:
    """Reúne o que tem local inativo — ou nenhum — sem perder o registro.

    O que não tem cadastro ativo não pode sumir do prédio: sem isso, um
    equipamento órfão ficaria invisível, e o nível pareceria mais vazio do que é.
    """
    registro = {
        "pk": local_id,
        "nome": "Sem local definido" if local_id is None else "Outros",
        "equipamentos": [],
        "demandas": [],
        "alvos_pendentes": 0,
        "proxima_preventiva": None,
        "preventiva_vencida": None,
        "ronda_atrasada": None,
        "ultima_conclusao": None,
        "status": OK,
        "_urgente": False,
        "_atencao": False,
        "_nivel": nivel["chave"],
    }
    nivel["locais"].append(registro)
    return registro


def _documentos_por_local(condominio) -> dict:
    """As pranchas do acervo por local, prontas para a lista do painel.

    Uma consulta só, como o resto do prédio: o documento pode cobrir vários
    locais, e por isso o mesmo desenho entra na lista de cada um deles.
    """
    from apps.governanca import acervo

    por_local = {}
    documentos = (
        acervo.do_acervo()
        .filter(condominio=condominio)
        .prefetch_related("locais", "arquivos")
    )
    for documento in documentos:
        linha = acervo.linha_do_bloco(documento)
        for local in documento.locais.all():
            por_local.setdefault(local.pk, []).append(linha)
    return por_local


def _url_de_criacao(view, condominio, locais) -> str:
    """O endereço que abre o formulário já no condomínio — e no local, se único.

    Sem local — ou com mais de um no nível —, o formulário abre no condomínio e
    quem preenche escolhe o lugar; com um só, ele já vai escolhido.
    """
    url = f"{reverse(view)}?abrir=criar"
    if condominio is not None:
        url += f"&condominio={condominio.pk}"
    if len(locais) == 1 and locais[0]["pk"] is not None:
        url += f"&local={locais[0]['pk']}"
    return url


def _mais_proxima(atual, data):
    """A data que ainda não passou primeiro; empate fica com a que já estava."""
    if data is None:
        return atual
    if atual is None or data < atual:
        return data
    return atual


def _mais_recente(atual, data):
    """A data mais recente entre a que já se tinha e a nova."""
    if data is None:
        return atual
    if atual is None or data > atual:
        return data
    return atual


def versao_do_predio(condominio, hoje=None) -> str:
    """Um carimbo curto do que o desenho mostra.

    Muda quando qualquer coisa que pesa no desenho muda: uma demanda (ou um
    alvo dela), uma manutenção, um plano preventivo, uma rotina, um
    equipamento ou um local. Entra também o dia de hoje, porque a preventiva
    vence à meia-noite sem ninguém mexer em nada. Não leva nenhum dado: só o
    hash de contagens e da última alteração de cada tabela.
    """
    import hashlib
    from django.db.models import Count, Max

    referencia = hoje or timezone.localdate()
    if condominio is None:
        return ""
    partes = [str(referencia)]
    consultas = [
        Demanda.objects.filter(condominio=condominio),
        AlvoDemanda.objects.filter(demanda__condominio=condominio),
        Manutencao.objects.filter(condominio=condominio),
        PlanoPreventivo.objects.filter(condominio=condominio),
        RotinaRecorrente.objects.filter(condominio=condominio),
        Equipamento.objects.filter(condominio=condominio),
        LocalOperacional.objects.filter(condominio=condominio),
    ]
    for consulta in consultas:
        agregado = consulta.aggregate(n=Count("pk"), ultima=Max("atualizado_em"))
        partes.append(f"{agregado['n']}:{agregado['ultima']}")
    return hashlib.sha1("|".join(partes).encode()).hexdigest()[:16]
