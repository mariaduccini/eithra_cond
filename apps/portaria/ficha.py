"""A ficha da unidade como a portaria precisa lê-la.

Não é o cadastro da unidade: é o retrato operacional de quem mora ali, quem
está liberado a entrar, o que se espera para hoje, os códigos de entrega e o
que a unidade combinou sobre encomenda e interfone. A portaria responde o
morador em uma pergunta só.

O que a ficha nunca mostra: o documento inteiro de quem quer que seja (só os
quatro últimos dígitos), a observação interna da pessoa e qualquer dado de
saúde. O que a gestão anota para si não é recado para o balcão.
"""
from django.utils import timezone

from apps.comunidade.models import VinculoPessoaUnidade

from .models import AutorizacaoPortaria, LiberacaoPermanente

DIAS_DA_SEMANA = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")


def _dias_em_texto(dias) -> str:
    """Os dias escolhidos como a gestão os lê. Vazio significa todos os dias."""
    if not dias:
        return ""
    return ", ".join(DIAS_DA_SEMANA[int(dia)] for dia in dias if 0 <= int(dia) <= 6)


def _horario_em_texto(inicio, fim) -> str:
    """A janela de horário da liberação, quando houver."""
    if not inicio or not fim:
        return ""
    return "das %s às %s" % (inicio.strftime("%H:%M"), fim.strftime("%H:%M"))


def _documento_mascarado(final: str) -> str:
    """Só os quatro últimos dígitos, com o resto escondido."""
    return f"•••• {final}" if final else ""


def faixa_da_liberacao(liberacao, cor: str) -> str:
    """A frase que a portaria lê na linha, conforme a cor da liberação."""
    if cor == "verde":
        return liberacao.get_instrucao_chegada_display()
    if cor == "amarelo":
        return "Fora do horário liberado — interfone"
    return (
        "Liberação vencida em %s — interfone e avise a gestão"
        % liberacao.valido_ate.strftime("%d/%m")
    )


def _resumo_da_liberacao(liberacao, agora) -> dict:
    cor = liberacao.vale_agora(agora)
    return {
        "registro": liberacao,
        "nome": liberacao.nome,
        "relacao": liberacao.get_relacao_display(),
        "documento": _documento_mascarado(liberacao.documento_final),
        "telefone": liberacao.telefone,
        "dias": _dias_em_texto(liberacao.dias_semana),
        "horario": _horario_em_texto(liberacao.hora_inicio, liberacao.hora_fim),
        "instrucao": liberacao.get_instrucao_chegada_display(),
        "valido_ate": liberacao.valido_ate,
        "cor": cor,
        "faixa": faixa_da_liberacao(liberacao, cor),
    }


def ficha_da_unidade(condominio, unidade, agora=None) -> dict:
    """Tudo o que a portaria precisa saber sobre a unidade, em um dicionário."""
    agora = timezone.localtime(agora)
    hoje = agora.date()

    vinculos = (
        VinculoPessoaUnidade.objects.filter(unidade=unidade)
        .vigentes(hoje)
        .select_related("pessoa")
        .order_by("pessoa__nome")
    )
    moradores = [
        {"nome": str(vinculo.pessoa), "papel": vinculo.get_tipo_vinculo_display()}
        for vinculo in vinculos
    ]

    liberados = [
        _resumo_da_liberacao(liberacao, agora)
        for liberacao in LiberacaoPermanente.objects.filter(
            unidade=unidade, ativa=True, valido_ate__gte=hoje
        ).order_by("nome")
    ]

    esperados = []
    if unidade is not None and getattr(unidade, "pk", None):
        esperados = [
            {
                "nome": autorizacao.nome_para_exibir,
                "situacao": autorizacao.situacao_para_exibir,
                "destino": autorizacao.destino_para_exibir,
            }
            for autorizacao in (
                AutorizacaoPortaria.objects.do_condominio(condominio)
                .esperadas_agora(agora)
                .filter(unidade=unidade)
                .select_related("pessoa")
                .order_by("inicio_previsto")
            )
        ]

    codigos = [
        {"nome": str(pessoa), "codigo": pessoa.codigo_entrega}
        for pessoa in unidade.pessoas_atuais()
        if pessoa.codigo_entrega
    ]

    veiculos = [
        {"placa": veiculo.placa} for veiculo in unidade.veiculos_relacionados()
    ]

    return {
        "unidade": unidade,
        "moradores": moradores,
        "liberados": liberados,
        "esperados": esperados,
        "codigos": codigos,
        "preferencia": getattr(unidade, "preferencia_portaria", None),
        "veiculos": veiculos,
    }


def liberacao_por_nome(condominio, termo, agora=None):
    """As liberações vigentes cujo nome contém o termo, com a cor de agora."""
    termo = (termo or "").strip()
    if not termo or condominio is None or not getattr(condominio, "pk", None):
        return []
    agora = timezone.localtime(agora)
    hoje = agora.date()
    liberacoes = (
        LiberacaoPermanente.objects.filter(
            condominio=condominio,
            ativa=True,
            valido_ate__gte=hoje,
            nome__icontains=termo,
        )
        .select_related("unidade")
        .order_by("nome")[:5]
    )
    return [_resumo_da_liberacao(liberacao, agora) for liberacao in liberacoes]
