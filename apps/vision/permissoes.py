"""Quem enxerga e quem mexe no Eithra Vision.

Nesta fase a tela é de leitura e de decisões pequenas: dizer em que local cada
câmera está, marcá-la como crítica e decidir sobre o que a análise viu (confirmar
uma sugestão ou descartá-la). Quem responde pelo condomínio e quem supervisiona
enxergam; o morador e a portaria não. A regra mora aqui — nunca no template — e
responde pelo vínculo ativo, como o resto do Eithra.

A visão é infraestrutura do condomínio, e não conteúdo de morador: por isso o
morador recebe 403 na tela, e não uma versão recortada dela.
"""
from django.db.models import QuerySet

from apps.condominios.acesso import condominios_com_papel
from apps.condominios.constants import Papel
from apps.condominios.models import Condominio

# Quem responde pela operação enxerga as câmeras. É um recorte mais estreito que
# o das manutenções: a administradora e a operação do dia a dia não entram nesta
# fase.
PAPEIS_QUE_VEEM = frozenset({Papel.SINDICA, Papel.SUPERVISORA})


def condominios_para_ver(usuario) -> QuerySet[Condominio]:
    """Condomínios cujas câmeras a pessoa pode consultar agora."""
    return condominios_com_papel(usuario, PAPEIS_QUE_VEEM)


def pode_ver_vision_em_algum(usuario) -> bool:
    """Diz se a pessoa enxerga o Vision em algum condomínio agora.

    É a mesma pergunta que o menu faz, com a mesma regra — a resposta continua
    sendo do domínio, e não da navegação.
    """
    return condominios_para_ver(usuario).exists()


def pode_ver_gravador(usuario, gravador) -> bool:
    """Diz se a pessoa pode consultar as câmeras deste gravador agora."""
    condominio = getattr(gravador, "condominio", None)
    if condominio is None or not getattr(condominio, "pk", None):
        return False
    return condominios_para_ver(usuario).filter(pk=condominio.pk).exists()


def pode_ver_camera(usuario, camera) -> bool:
    """Diz se a pessoa pode consultar esta câmera agora.

    A câmera herda o escopo do gravador: quem enxerga o gravador enxerga as
    câmeras dele. Sem certeza, a resposta é negar.
    """
    gravador = getattr(camera, "gravador", None)
    if gravador is None or not getattr(gravador, "pk", None):
        return False
    return pode_ver_gravador(usuario, gravador)


def pode_alterar_camera(usuario, camera) -> bool:
    """Diz se a pessoa pode mudar o local e a criticidade desta câmera.

    São duas decisões que a tela oferece, e valem para quem enxerga: quem
    responde pelo condomínio e quem supervisiona. Não é privilégio novo — é o
    mesmo alcance da leitura, aplicado aos dois campos que a operação ajusta.
    """
    return pode_ver_camera(usuario, camera)


def pode_decidir_evento(usuario, evento) -> bool:
    """Diz se a pessoa pode confirmar ou descartar este evento agora.

    O evento pertence ao condomínio, e não à câmera: mesmo que a câmera saia do
    cadastro, a decisão continua sendo de quem enxerga o condomínio. É o mesmo
    alcance da leitura — quem vê as câmeras decide sobre o que elas viram.
    """
    condominio = getattr(evento, "condominio", None)
    if condominio is None or not getattr(condominio, "pk", None):
        return False
    return condominios_para_ver(usuario).filter(pk=condominio.pk).exists()
