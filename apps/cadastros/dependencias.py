"""O que para quando algo do prédio para — e o que pode estar por trás de uma falta.

Lê as ligações de ``Dependencia``. Anda para baixo (afetados) ou para cima
(causas prováveis). Nada aqui grava. A unidade aparece só como faixa de andar e
como contagem: nunca o número de um apartamento sozinho, nunca um nome.
"""
from __future__ import annotations

import re
from collections import deque

from apps.comunidade.models import Unidade

from .models import (
    Dependencia,
    SituacaoDaDependencia,
    TipoDeDependencia,
    faixa_de_andares,
)

_FALTA = {
    TipoDeDependencia.AGUA: "Sem água",
    TipoDeDependencia.ENERGIA: "Sem energia",
    TipoDeDependencia.GAS: "Sem gás",
    TipoDeDependencia.COMANDO: "Sem funcionar",
}
_LIMITE_DE_PASSOS = 12  # um prédio não tem corrente mais longa que isso


def _no_da_origem(dep):
    if dep.origem_equipamento_id:
        return ("e", dep.origem_equipamento_id)
    return ("l", dep.origem_local_id)


def _no_do_destino(dep):
    if dep.destino_equipamento_id:
        return ("e", dep.destino_equipamento_id)
    if dep.destino_local_id:
        return ("l", dep.destino_local_id)
    return None  # faixa de andares: é folha


def _no_inicial(equipamento=None, local=None):
    if equipamento is not None:
        return ("e", equipamento.pk)
    if local is not None:
        return ("l", local.pk)
    return None


def _ligacoes(condominio):
    return list(
        Dependencia.objects.do_condominio(condominio).select_related(
            "origem_equipamento", "origem_local", "destino_equipamento", "destino_local"
        )
    )


def _tem_reserva(dep, todas, parado) -> Dependencia | None:
    """Outra origem do mesmo grupo, levando ao mesmo destino, que não está parada."""
    if not dep.grupo_reserva:
        return None
    for outra in todas:
        if (
            outra.pk != dep.pk
            and outra.grupo_reserva == dep.grupo_reserva
            and outra.situacao != SituacaoDaDependencia.DIVERGE
            and _no_do_destino(outra) == _no_do_destino(dep)
            and (outra.andar_de, outra.andar_ate) == (dep.andar_de, dep.andar_ate)
            and _no_da_origem(outra) != parado
        ):
            return outra
    return None


def juntar_faixas(faixas) -> list[tuple[int, int]]:
    """Junta faixas que se tocam: (3,10)+(11,16) = (3,16)."""
    ordenadas = sorted((de, ate or de) for de, ate in faixas if de)
    juntas: list[list[int]] = []
    for de, ate in ordenadas:
        if juntas and de <= juntas[-1][1] + 1:
            juntas[-1][1] = max(juntas[-1][1], ate)
        else:
            juntas.append([de, ate])
    return [(de, ate) for de, ate in juntas]


def _andar_da_unidade(texto) -> int | None:
    achado = re.search(r"\d+", texto or "")
    return int(achado.group()) if achado else None


def contar_unidades(condominio, faixas) -> int:
    """Quantas unidades ativas há nas faixas. Só a contagem sai daqui."""
    if not faixas:
        return 0
    total = 0
    for unidade in Unidade.objects.filter(condominio=condominio, ativa=True).only("andar"):
        andar = _andar_da_unidade(unidade.andar)
        if andar is not None and any(de <= andar <= ate for de, ate in faixas):
            total += 1
    return total


def afetados(condominio, *, equipamento=None, local=None) -> dict:
    """Tudo o que para, direta ou indiretamente, se esta origem parar."""
    inicio = _no_inicial(equipamento, local)
    vazio = {"equipamentos": [], "locais": [], "faixas": [], "unidades": 0,
             "tipos": [], "reservas": [], "a_confirmar": False, "divergencias": [], "tem": False}
    if inicio is None:
        return vazio

    todas = _ligacoes(condominio)
    saindo: dict = {}
    for dep in todas:
        saindo.setdefault(_no_da_origem(dep), []).append(dep)

    equipamentos, locais, faixas, tipos, reservas, divergencias = {}, {}, [], [], [], []
    a_confirmar = False
    vistos = {inicio}
    fila = deque([(inicio, 0)])
    while fila:
        no, passo = fila.popleft()
        if passo >= _LIMITE_DE_PASSOS:
            continue
        for dep in saindo.get(no, []):
            if dep.situacao == SituacaoDaDependencia.DIVERGE:
                divergencias.append(dep)
                continue
            if no == inicio:
                reserva = _tem_reserva(dep, todas, inicio)
                if reserva is not None:
                    reservas.append(reserva.nome_da_origem)
                    continue
            if dep.situacao == SituacaoDaDependencia.PROJETO:
                a_confirmar = True
            if dep.tipo not in tipos:
                tipos.append(dep.tipo)
            if dep.andar_de:
                faixas.append((dep.andar_de, dep.andar_ate or dep.andar_de))
            destino = _no_do_destino(dep)
            if destino is None:
                continue
            if dep.destino_equipamento_id:
                equipamentos[dep.destino_equipamento_id] = dep.destino_equipamento
            else:
                locais[dep.destino_local_id] = dep.destino_local
            if destino not in vistos:
                vistos.add(destino)
                fila.append((destino, passo + 1))

    faixas = juntar_faixas(faixas)
    return {
        "equipamentos": list(equipamentos.values()),
        "locais": list(locais.values()),
        "faixas": faixas,
        "unidades": contar_unidades(condominio, faixas),
        "tipos": tipos,
        "reservas": sorted(set(reservas)),
        "a_confirmar": a_confirmar,
        "divergencias": divergencias,
        "tem": bool(equipamentos or locais or faixas or reservas or divergencias),
    }


def depende_de(condominio, *, equipamento=None, local=None) -> list[Dependencia]:
    """As ligações que chegam direto neste equipamento ou lugar."""
    if equipamento is not None:
        filtro = {"destino_equipamento": equipamento}
    elif local is not None:
        filtro = {"destino_local": local}
    else:
        return []
    return list(
        Dependencia.objects.do_condominio(condominio).filter(**filtro)
        .select_related("origem_equipamento", "origem_local")
    )


def causas_provaveis(condominio, *, equipamento=None, local=None, andar=None) -> list[dict]:
    """O que, acima deste ponto, pode explicar a falta — do mais perto ao mais longe."""
    todas = [d for d in _ligacoes(condominio) if d.situacao != SituacaoDaDependencia.DIVERGE]
    chegando: dict = {}
    for dep in todas:
        destino = _no_do_destino(dep)
        if destino is not None:
            chegando.setdefault(destino, []).append(dep)

    if andar:
        primeiros = [d for d in todas if d.andar_de and d.andar_de <= andar <= (d.andar_ate or d.andar_de)]
    else:
        inicio = _no_inicial(equipamento, local)
        primeiros = chegando.get(inicio, []) if inicio else []

    causas, vistos = [], set()
    fila = deque((dep, 1) for dep in primeiros)
    while fila:
        dep, distancia = fila.popleft()
        origem = _no_da_origem(dep)
        if origem in vistos or distancia > _LIMITE_DE_PASSOS:
            continue
        vistos.add(origem)
        causas.append({
            "nome": dep.nome_da_origem,
            "equipamento": dep.origem_equipamento,
            "local": dep.origem_local,
            "tipo": dep.get_tipo_display(),
            "distancia": distancia,
            "tem_reserva": bool(dep.grupo_reserva and _tem_reserva(dep, todas, origem)),
            "a_confirmar": dep.situacao == SituacaoDaDependencia.PROJETO,
        })
        for acima in chegando.get(origem, []):
            fila.append((acima, distancia + 1))
    return causas


def frase(condominio, resultado: dict) -> str:
    """A frase para o aviso: 'Sem água do 3º ao 10º andar e no playground'.

    Só faixa de andares e áreas comuns. Nunca o número de um apartamento.
    """
    if not resultado.get("tem"):
        return ""
    falta = " e ".join(_FALTA.get(t, "Sem funcionar").lower() for t in resultado["tipos"]) or "afetado"
    falta = falta[0].upper() + falta[1:]
    onde = [faixa_de_andares(de, ate) for de, ate in resultado["faixas"]]
    onde += [str(l) for l in resultado["locais"]]
    onde += [str(e) for e in resultado["equipamentos"]]
    if not onde:
        return ""
    if len(onde) == 1:
        lista = onde[0]
    else:
        lista = ", ".join(onde[:-1]) + " e " + onde[-1]
    return f"{falta}: {lista}."


def faixa_do_andar(condominio, andar) -> tuple[int, int] | None:
    """A faixa de ligação (zona de pressão, centro de medição) que contém o andar."""
    if not andar:
        return None
    for dep in Dependencia.objects.do_condominio(condominio).valendo().filter(andar_de__isnull=False):
        ate = dep.andar_ate or dep.andar_de
        if dep.andar_de <= andar <= ate:
            return (dep.andar_de, ate)
    return None


def para_a_demanda(demanda) -> dict:
    """O contexto da demanda: onde olhar primeiro e se os vizinhos sentem o mesmo."""
    from apps.demandas.models import Demanda  # evita import circular

    from .niveis import andar_do_nome

    andar = andar_do_nome(demanda.local.nome) if demanda.local_id else None
    if demanda.equipamento_id:
        causas = causas_provaveis(demanda.condominio, equipamento=demanda.equipamento)
    elif andar:
        causas = causas_provaveis(demanda.condominio, andar=andar)
    elif demanda.local_id:
        causas = causas_provaveis(demanda.condominio, local=demanda.local)
    else:
        causas = []

    vizinhos = 0
    faixa = faixa_do_andar(demanda.condominio, andar)
    if faixa:
        outras = (
            Demanda.objects.filter(condominio=demanda.condominio, local__isnull=False)
            .abertas()
            .exclude(pk=demanda.pk)
            .select_related("local")
        )
        for outra in outras:
            andar_da_outra = andar_do_nome(outra.local.nome)
            if andar_da_outra and faixa[0] <= andar_da_outra <= faixa[1]:
                vizinhos += 1
    return {"causas": causas, "andar_da_demanda": andar, "vizinhos_com_a_mesma_falta": vizinhos}


def para_a_ficha(condominio, *, equipamento=None, local=None) -> dict:
    """O contexto do bloco 'Se parar, o que sente' da ficha do equipamento/local."""
    resultado = afetados(condominio, equipamento=equipamento, local=local)
    return {
        "afetados": resultado,
        "frase": frase(condominio, resultado),
        "depende_de": depende_de(condominio, equipamento=equipamento, local=local),
    }


def frase_para_aviso(referencia) -> str:
    """A frase de impacto de uma manutenção ou demanda, para o comunicado."""
    if referencia is None:
        return ""
    condominio = referencia.condominio
    if getattr(referencia, "equipamento_id", None):
        return frase(condominio, afetados(condominio, equipamento=referencia.equipamento))
    if getattr(referencia, "local_id", None):
        return frase(condominio, afetados(condominio, local=referencia.local))
    return ""
