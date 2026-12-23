"""Quem acessa e opera a Portaria."""
from django.db.models import QuerySet

from apps.condominios.acesso import condominios_com_papel
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio

PAPEIS_QUE_OPERAM = frozenset(
    {Papel.ADMINISTRADORA, Papel.SINDICA, Papel.SUPERVISORA, Papel.PORTEIRO}
)
PAPEIS_QUE_VEEM = PAPEIS_QUE_OPERAM

# Ver o histórico das passagens de turno é de quem responde pela operação, não
# de quem a executa: a síndica e a supervisão leem; o porteiro entrega e recebe.
PAPEIS_QUE_VEEM_PASSAGENS = frozenset(
    {Papel.ADMINISTRADORA, Papel.SINDICA, Papel.SUPERVISORA}
)

# O rastro completo dos pedidos de entrada por e-mail — quem escreveu, o veredito
# de autenticação, o texto lido e quem confirmou — é leitura da síndica, e só
# dela. A portaria vê o que precisa para operar; o histórico fica com quem
# responde pelo condomínio.
PAPEIS_QUE_VEEM_PEDIDOS_EMAIL = frozenset({Papel.SINDICA})


def _com_papel(usuario, papeis: frozenset[str]) -> QuerySet[Condominio]:
    """Condomínios em que a pessoa atua com algum destes papéis.

    A regra — vínculo ativo com um dos papéis, ou o escopo global do
    administrador do sistema — vem de ``apps.condominios.acesso``, em um lugar
    só. Aqui se dizem apenas quais papéis importam para a Portaria.
    """
    return condominios_com_papel(usuario, papeis)


def condominios_para_ver(usuario) -> QuerySet[Condominio]:
    return _com_papel(usuario, PAPEIS_QUE_VEEM)


def condominios_para_operar(usuario) -> QuerySet[Condominio]:
    return _com_papel(usuario, PAPEIS_QUE_OPERAM)


def pode_ver_portaria(usuario, condominio) -> bool:
    if condominio is None or not getattr(condominio, "pk", None):
        return False
    return condominios_para_ver(usuario).filter(pk=condominio.pk).exists()


def pode_operar_portaria(usuario, condominio) -> bool:
    if condominio is None or not getattr(condominio, "pk", None):
        return False
    return condominios_para_operar(usuario).filter(pk=condominio.pk).exists()


def pode_ver_portaria_em_algum(usuario) -> bool:
    return condominios_para_ver(usuario).exists()


def pode_ver_passagens(usuario, condominio) -> bool:
    """Diz se a pessoa pode consultar o histórico das passagens de turno.

    O histórico é leitura de quem responde pela portaria — síndica e supervisão
    —, e não de quem apenas opera o turno. Sem certeza, a resposta é negar.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return False
    return _com_papel(usuario, PAPEIS_QUE_VEEM_PASSAGENS).filter(
        pk=condominio.pk
    ).exists()


def pode_ver_pedidos_por_email(usuario, condominio) -> bool:
    """Diz se a pessoa pode ver o histórico completo dos pedidos por e-mail.

    É o rastro com o veredito de autenticação e quem confirmou — leitura da
    síndica. A portaria opera os pedidos, mas não abre este histórico.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return False
    return _com_papel(usuario, PAPEIS_QUE_VEEM_PEDIDOS_EMAIL).filter(
        pk=condominio.pk
    ).exists()

