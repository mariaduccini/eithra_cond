"""Filtros dos modais curtos.

Um "+ Mais detalhes" que recolhe campos precisa se abrir sozinho quando um
desses campos volta com erro — senão o que o usuário tem de corrigir fica
escondido. O filtro ``tem_erro`` responde a essa pergunta para um grupo de
campos, sem repetir a lista de erros em cada condição do template.
"""
from django import template

register = template.Library()


@register.filter
def tem_erro(formulario, campos):
    """Se algum dos campos informados (separados por vírgula) voltou com erro."""
    nomes = [nome.strip() for nome in str(campos).split(",") if nome.strip()]
    return any(
        formulario[nome].errors for nome in nomes if nome in formulario.fields
    )
