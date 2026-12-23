"""Quem pode criar, revisar e gerar um comunicado.

A resposta vem sempre do vínculo ativo da pessoa com o condomínio, e nunca do
menu, do formulário ou de um identificador trazido pelo navegador. O menu pode
esconder o que não serve — esconder não é autorizar.

Comunicar com os moradores é um ato de quem responde pelo condomínio. Criar,
revisar e gerar o card pedem o mesmo vínculo de gestão das demandas — ou o de
supervisão, que acompanha e ajuda a escrever. A pergunta "esta pessoa acessa
este condomínio?" continua em ``apps.condominios.acesso``, para não haver duas
respostas para a mesma pergunta.
"""
from django.db.models import QuerySet

from apps.condominios.acesso import condominios_com_papel
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio

# Administradora e síndica respondem pelo condomínio.
PAPEIS_QUE_GERENCIAM = frozenset({Papel.ADMINISTRADORA, Papel.SINDICA})

# Quem cria, revisa e gera o card: quem responde pelo condomínio e a supervisão,
# que acompanha e ajuda a escrever.
PAPEIS_QUE_CRIAM = PAPEIS_QUE_GERENCIAM | {Papel.SUPERVISORA}

# A comunicação é de quem responde pelo condomínio ou supervisiona. A operação
# não entra nesta fase: o módulo inteiro sai do perfil dela.
PAPEIS_QUE_OPERAM = frozenset()

# Quem enxerga o módulo. Portaria e morador não entram nesta fase.
PAPEIS_QUE_VEEM = PAPEIS_QUE_CRIAM | PAPEIS_QUE_OPERAM


def _com_papel(usuario, papeis: frozenset[str]) -> QuerySet[Condominio]:
    """Condomínios em que a pessoa atua com algum destes papéis.

    A regra — vínculo ativo com um dos papéis, ou o escopo global do
    administrador do sistema — vem de ``apps.condominios.acesso``, em um lugar
    só. Aqui se dizem apenas quais papéis importam para a comunicação.
    """
    return condominios_com_papel(usuario, papeis)


def condominios_para_ver(usuario) -> QuerySet[Condominio]:
    """Condomínios cujos comunicados a pessoa pode consultar agora."""
    return _com_papel(usuario, PAPEIS_QUE_VEEM)


def condominios_para_criar(usuario) -> QuerySet[Condominio]:
    """Condomínios em que a pessoa pode escrever comunicado agora."""
    return _com_papel(usuario, PAPEIS_QUE_CRIAM)


def pode_ver_comunicacao_em_algum(usuario) -> bool:
    """Diz se a pessoa enxerga o módulo em algum condomínio agora.

    É a mesma pergunta que o menu faz, com a mesma regra — quem pergunta é a
    navegação, mas a resposta continua sendo do domínio.
    """
    return condominios_para_ver(usuario).exists()


def pode_criar_comunicacao(usuario, condominio) -> bool:
    """Diz se a pessoa pode escrever comunicado neste condomínio agora."""
    if condominio is None or not getattr(condominio, "pk", None):
        return False

    return condominios_para_criar(usuario).filter(pk=condominio.pk).exists()


def pode_ver_comunicacao(usuario, comunicacao) -> bool:
    """Diz se a pessoa pode consultar este comunicado agora.

    A pergunta é feita ao condomínio do comunicado, resolvido no backend. Sem
    certeza, a resposta é negar.
    """
    if comunicacao is None or not getattr(comunicacao, "pk", None):
        return False

    condominio = getattr(comunicacao, "condominio", None)
    if condominio is None or not getattr(condominio, "pk", None):
        return False

    return condominios_para_ver(usuario).filter(pk=condominio.pk).exists()


def _pode_responder(usuario, condominio) -> bool:
    """Diz se a pessoa responde pelo condomínio — revisar e gerar caem aqui."""
    if condominio is None or not getattr(condominio, "pk", None):
        return False

    return _com_papel(usuario, PAPEIS_QUE_CRIAM).filter(pk=condominio.pk).exists()


def pode_editar_comunicacao(usuario, comunicacao) -> bool:
    """Diz se a pessoa pode revisar o texto e gerar o card deste comunicado.

    Gerar o card é publicar o que foi escrito aos moradores. Fazem os dois —
    revisar e gerar — quem responde pelo condomínio e a supervisão que acompanha;
    a operação não. Sem certeza, a resposta é negar.
    """
    if comunicacao is None or not getattr(comunicacao, "pk", None):
        return False

    return _pode_responder(usuario, comunicacao.condominio)
