"""Filtro ``casa_do_servico`` para templates.

O mesmo cálculo da view, sem duplicar a regra: o template pergunta onde o
serviço mora e usa a URL e o rótulo devolvidos. Vale para as listas de rotina,
que mostram o serviço gerado e o link do caminho de volta.
"""
from django import template

from apps.manutencoes.casa import casa_do_servico as _casa_do_servico

register = template.Library()


@register.filter
def casa_do_servico(manutencao):
    """A casa do serviço: {"url", "rotulo", "tipo"}."""
    if manutencao is None:
        return None
    return _casa_do_servico(manutencao)
