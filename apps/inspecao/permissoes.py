"""Quem vê e quem opera o Inspetor do prédio.

A conferência do prédio é leitura de gestão: quem responde pelo condomínio —
administradora e síndica — roda a inspeção, marca o que não se aplica e abre a
demanda a partir de um achado. A supervisão acompanha e lê, mas não decide: a
tela abre para ela em leitura pura, e agir é recusado com 403.

Morador e porteiro não têm o que fazer aqui: não enxergam a tela, e a tentativa
de abrir é recusada. A resposta vem sempre do vínculo ativo da pessoa com o
condomínio, nunca do menu ou de um identificador trazido pelo navegador.
"""
from django.db.models import QuerySet

from apps.condominios.acesso import condominios_com_papel
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio

# Quem responde pelo condomínio decide: roda a inspeção, marca "não se aplica"
# e abre a demanda do achado.
PAPEIS_QUE_GERENCIAM = frozenset({Papel.ADMINISTRADORA, Papel.SINDICA})

# A supervisão acompanha em leitura — vê a lista e o resumo, não age.
PAPEIS_QUE_VEEM = PAPEIS_QUE_GERENCIAM | {Papel.SUPERVISORA}


def _com_papel(usuario, papeis: frozenset[str]) -> QuerySet[Condominio]:
    """Condomínios em que a pessoa atua com algum destes papéis.

    A regra — vínculo ativo, ou o escopo global do administrador do sistema —
    vem de ``apps.condominios.acesso``, em um lugar só.
    """
    return condominios_com_papel(usuario, papeis)


def condominios_para_ver(usuario) -> QuerySet[Condominio]:
    """Condomínios cuja inspeção a pessoa consulta."""
    return _com_papel(usuario, PAPEIS_QUE_VEEM)


def condominios_para_gerenciar(usuario) -> QuerySet[Condominio]:
    """Condomínios em que a pessoa roda a inspeção e decide sobre os achados."""
    return _com_papel(usuario, PAPEIS_QUE_GERENCIAM)


def pode_ver_inspecao(usuario, condominio) -> bool:
    """Diz se a pessoa pode consultar a inspeção deste condomínio.

    Recebe o condomínio resolvido. Sem certeza, a resposta é negar.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return False

    return condominios_para_ver(usuario).filter(pk=condominio.pk).exists()


def pode_ver_inspecao_em_algum(usuario) -> bool:
    """Diz se a pessoa enxerga o Inspetor em algum condomínio agora.

    É a mesma pergunta que o menu faz, com a mesma regra.
    """
    return condominios_para_ver(usuario).exists()


def pode_gerenciar_inspecao(usuario, condominio) -> bool:
    """Diz se a pessoa pode rodar a inspeção e decidir sobre os achados aqui.

    É a responsabilidade de quem responde pelo condomínio. Sem certeza, a
    resposta é negar.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return False

    return condominios_para_gerenciar(usuario).filter(pk=condominio.pk).exists()


def pode_gerenciar_inspecao_em_algum(usuario) -> bool:
    """Diz se a pessoa responde pela inspeção em algum condomínio agora."""
    return condominios_para_gerenciar(usuario).exists()
