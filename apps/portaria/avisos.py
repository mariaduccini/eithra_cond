"""Aviso de chegada e de saída de um serviço agendado, pelo WhatsApp.

A portaria não avisa o condomínio inteiro: avisa quem pediu o serviço. Quem
recebe é decidido por uma ordem fixa — quem autorizou a entrada, senão um
morador da unidade, senão a síndica —, e a mensagem já vai escrita para o
WhatsApp. O Eithra não envia nada: quem toca em Enviar é quem está no balcão.

As mensagens são funções puras, sem banco e sem tela: o que a portaria diz ao
morador se lê aqui, e não se descobre testando a view inteira.
"""
from urllib.parse import quote

from django.utils import timezone

from apps.condominios.constants import Papel
from apps.condominios.models import AcessoUsuarioCondominio

from .constants import TipoAcessoPortaria

# Os tipos que são um serviço agendado: um prestador, técnico ou fornecedor que
# a portaria já esperava. Visitante e entrega têm o fluxo deles.
TIPOS_DE_SERVICO = frozenset(
    {
        TipoAcessoPortaria.PRESTADOR,
        TipoAcessoPortaria.TECNICO,
        TipoAcessoPortaria.FORNECEDOR,
    }
)

# Como o papel do destinatário aparece na tela ao agendar o serviço.
ROTULO_DO_PAPEL = {
    "autorizador": "autorizador",
    "morador": "morador",
    "sindica": "síndica",
}


def primeiro_nome(nome: str) -> str:
    """Como a portaria chama a pessoa: só o primeiro nome."""
    partes = [parte for parte in (nome or "").split() if parte]
    return partes[0] if partes else ""


def _pode_receber(pessoa) -> bool:
    """A pessoa tem número E autorizou ser avisada."""
    return bool(
        pessoa is not None
        and getattr(pessoa, "pk", None)
        and pessoa.ativa
        and pessoa.aceita_avisos_whatsapp
        and pessoa.whatsapp
    )


def _como_destinatario(nome, whatsapp, papel) -> dict:
    return {
        "nome": nome,
        "primeiro_nome": primeiro_nome(nome),
        "whatsapp": whatsapp,
        "papel": papel,
    }


def _moradores_a_avisar(unidade):
    """Quem, nesta unidade, autorizou ser avisado por WhatsApp.

    Mesma regra da encomenda: só entra quem tem número E autorização.
    """
    if unidade is None or not getattr(unidade, "pk", None):
        return []
    return [
        pessoa
        for pessoa in unidade.pessoas_atuais()
        if pessoa.ativa and pessoa.aceita_avisos_whatsapp and pessoa.whatsapp
    ]


def _sindica(condominio):
    """Quem responde como síndico(a) deste condomínio, se houver."""
    if condominio is None or not getattr(condominio, "pk", None):
        return None
    vinculo = (
        AcessoUsuarioCondominio.objects.filter(
            condominio=condominio, papel=Papel.SINDICA, ativo=True
        )
        .select_related("usuario")
        .order_by("criado_em")
        .first()
    )
    return vinculo.usuario if vinculo else None


def destinatario_servico(*, condominio, unidade=None, local=None, autorizador_pessoa=None):
    """Quem recebe o aviso de chegada e saída deste serviço, ou None.

    A ordem é fixa: quem autorizou a entrada, senão quem mora na unidade, senão
    a síndica — que responde pelo condomínio quando o destino é uma área comum
    ou não há ninguém acima. Sem ninguém com WhatsApp autorizado, não há aviso.
    """
    if _pode_receber(autorizador_pessoa):
        return _como_destinatario(
            str(autorizador_pessoa), autorizador_pessoa.whatsapp, "autorizador"
        )
    for morador in _moradores_a_avisar(unidade):
        return _como_destinatario(str(morador), morador.whatsapp, "morador")
    return _destinatario_sindica(condominio)


def _destinatario_sindica(condominio):
    """A síndica, pelo número que o cadastro do condomínio guarda."""
    whatsapp = (getattr(condominio, "whatsapp_sindica", "") or "").strip()
    if not whatsapp:
        return None
    usuario = _sindica(condominio)
    nome = str(usuario) if usuario is not None else ""
    return _como_destinatario(nome or "Síndico(a)", whatsapp, "sindica")


def destinatario_da_autorizacao(autorizacao):
    """O destinatário do aviso a partir de uma autorização já registrada."""
    if autorizacao is None:
        return None
    return destinatario_servico(
        condominio=autorizacao.condominio,
        unidade=autorizacao.unidade if autorizacao.unidade_id else None,
        local=autorizacao.local if autorizacao.local_id else None,
        autorizador_pessoa=(
            autorizacao.autorizador_pessoa
            if autorizacao.autorizador_pessoa_id
            else None
        ),
    )


def descricao_do_destinatario(destinatario) -> str:
    """O que a tela diz, ao agendar, sobre quem será avisado."""
    if destinatario is None:
        return "Ninguém com WhatsApp autorizado — a portaria só registra."
    papel = ROTULO_DO_PAPEL.get(destinatario["papel"], destinatario["papel"])
    return (
        f"Na chegada e na saída, avisaremos: {destinatario['primeiro_nome']} "
        f"({papel})"
    )


def _duracao(entrada, saida) -> str:
    """Quanto o serviço ficou, dito como se fala: "1 h 05 min" ou "40 min"."""
    minutos = int((saida - entrada).total_seconds() // 60)
    if minutos < 0:
        minutos = 0
    horas, resto = divmod(minutos, 60)
    if horas and resto:
        return f"{horas} h {resto:02d} min"
    if horas:
        return f"{horas} h"
    return f"{resto} min"


def mensagem_de_entrada(
    *, primeiro_nome, nome, empresa, hora, motivo, destino, condominio
) -> str:
    """O recado que avisa a chegada do serviço, pronto para o WhatsApp."""
    texto = f"🔧 Olá, {primeiro_nome}! {nome}"
    if empresa:
        texto += f", {empresa}"
    texto += f" chegou às {hora}"
    if motivo:
        texto += f", para {motivo}"
    return f"{texto}, destino: {destino}. Portaria {condominio}."


def mensagem_de_saida(
    *, primeiro_nome, nome, empresa, hora, duracao, condominio
) -> str:
    """O recado que avisa a saída do serviço, com quanto tempo ele ficou."""
    texto = f"✅ Olá, {primeiro_nome}! {nome}"
    if empresa:
        texto += f", {empresa}"
    return f"{texto} saiu às {hora} (ficou {duracao}). Portaria {condominio}."


def link_do_aviso(whatsapp, mensagem) -> str:
    """O endereço wa.me que abre a conversa com a mensagem já escrita."""
    return f"https://wa.me/55{whatsapp}?text={quote(mensagem, safe='')}"


def mensagem_de_entrada_do_acesso(acesso, destinatario) -> str:
    """A mensagem de entrada montada a partir do acesso registrado."""
    return mensagem_de_entrada(
        primeiro_nome=destinatario["primeiro_nome"],
        nome=acesso.nome_para_exibir,
        empresa=acesso.empresa,
        hora=timezone.localtime(acesso.entrada_em).strftime("%H:%M"),
        motivo=acesso.motivo,
        destino=acesso.destino_para_exibir,
        condominio=acesso.condominio.nome,
    )


def mensagem_de_saida_do_acesso(acesso, destinatario) -> str:
    """A mensagem de saída montada a partir do acesso encerrado."""
    return mensagem_de_saida(
        primeiro_nome=destinatario["primeiro_nome"],
        nome=acesso.nome_para_exibir,
        empresa=acesso.empresa,
        hora=timezone.localtime(acesso.saida_em).strftime("%H:%M"),
        duracao=_duracao(acesso.entrada_em, acesso.saida_em),
        condominio=acesso.condominio.nome,
    )


def link_de_entrada(acesso, destinatario) -> str:
    return link_do_aviso(
        destinatario["whatsapp"], mensagem_de_entrada_do_acesso(acesso, destinatario)
    )


def link_de_saida(acesso, destinatario) -> str:
    return link_do_aviso(
        destinatario["whatsapp"], mensagem_de_saida_do_acesso(acesso, destinatario)
    )
