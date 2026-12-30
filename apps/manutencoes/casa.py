"""Onde cada serviço mora.

Serviço não tem tela própria de entrada: ele nasce dentro de algo — de uma
demanda, de uma atividade programada, de um plano preventivo — e é lá que a
pessoa o lê. Só o serviço avulso, sem nenhum desses vínculos, abre na própria
ficha, porque não há outra casa para ele.

``casa_do_servico`` responde essa pergunta com o endereço, o rótulo do caminho
de volta e o tipo. Preserva a procedência: a demanda, a execução e o plano são
donos do serviço, e a ficha continua sendo uma subpágina deles.
"""
from django.urls import reverse


def casa_do_servico(manutencao) -> dict:
    """Onde este serviço mora: {"url", "rotulo", "tipo"}.

    tipo: "demanda" | "atividade" | "plano" | "avulso".
    """
    demanda = manutencao.demanda_origem
    if demanda is not None:
        return {
            "tipo": "demanda",
            "url": reverse("demandas:detalhe", args=[demanda.pk]),
            "rotulo": f"Demanda: {demanda.titulo}",
        }

    # A execução de rotina mais recente que gerou este serviço: é a atividade
    # programada que responde por ele, e é lá que ele é lido.
    execucao = (
        manutencao.execucoes_de_rotina.select_related("rotina")
        .order_by("-data_prevista")
        .first()
    )
    if execucao is not None:
        return {
            "tipo": "atividade",
            "url": reverse("rotinas:execucao", args=[execucao.pk]),
            "rotulo": f"Atividade: {execucao.rotina.titulo}",
        }

    plano = manutencao.plano_preventivo
    if plano is not None:
        return {
            "tipo": "plano",
            "url": reverse("manutencoes:planos"),
            "rotulo": f"Plano: {plano.titulo}",
        }

    return {
        "tipo": "avulso",
        "url": reverse("manutencoes:detalhe", args=[manutencao.pk]),
        "rotulo": "Serviço avulso",
    }
