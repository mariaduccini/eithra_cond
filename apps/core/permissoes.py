"""Quem pode ver as automações do prédio.

A tela "Prédio › Automações" mostra se as tarefas de fundo estão rodando. É
assunto de quem responde pelo condomínio — a síndica e a administradora —, e não
da operação do dia: por isso o morador, a portaria e o operacional não entram. A
resposta vem sempre do vínculo ativo com o condomínio, nunca do menu ou de um
identificador trazido pelo navegador. Sem certeza, a resposta é negar.
"""
from apps.condominios.acesso import condominios_com_papel
from apps.condominios.constants import PAPEIS_DE_GESTAO
from apps.condominios.models import Condominio


def condominios_para_ver(usuario):
    """Condomínios cujas automações a pessoa pode consultar agora."""
    return condominios_com_papel(usuario, PAPEIS_DE_GESTAO)


def pode_ver_automacoes(usuario, condominio: Condominio | None) -> bool:
    """Diz se a pessoa pode ver as automações deste condomínio agora.

    Síndica e administradora respondem pelo condomínio; quem não tem esse papel
    ativo — operacional, portaria, morador — não entra. Recebe o condomínio
    resolvido; sem ele, a resposta é negar.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return False
    return condominios_para_ver(usuario).filter(pk=condominio.pk).exists()
