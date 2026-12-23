"""Operações do domínio da Portaria."""
from datetime import timedelta
from urllib.parse import quote

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import Fornecedor
from apps.demandas.constants import OrigemDemanda
from apps.demandas.models import Demanda

from .constants import (
    TIPOS_DE_ENTREGA,
    EventoAcessoPortaria,
    OrigemPortaria,
    StatusAutorizacaoPortaria,
)
from .models import (
    AcessoPortaria,
    AutorizacaoPortaria,
    HistoricoAcessoPortaria,
    PassagemDeTurno,
)


class ErroDePortaria(Exception):
    """Uma decisão da portaria que a operação precisa saber."""


# Quantas empresas a portaria lembra de uma vez. É sugestão, não catálogo: a
# lista serve para não reescrever o que já passou por aqui, e quem não achar
# digita do mesmo jeito — nada depende dela.
QUANTAS_EMPRESAS = 20


def empresas_conhecidas(condominio, limite: int = QUANTAS_EMPRESAS) -> list[str]:
    """As empresas que já passaram por esta portaria, da mais recente à antiga.

    O campo Empresa é texto livre: não existe cadastro prévio e a portaria não
    bloqueia a passagem de quem não está na base. O que existe é memória — o que
    já foi registrado volta como sugestão, para o próximo prestador da mesma
    empresa não ser digitado de novo.

    Grafias iguais sem diferenciar maiúsculas viram uma só, e a que fica é a
    mais recente: quem escreveu "Bombas Eithra" da última vez vê o que escreveu.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []
    cadastradas = list(
        Fornecedor.objects.do_condominio(condominio)
        .ativos()
        .order_by("nome_razao_social")
        .values_list("nome_fantasia", "nome_razao_social")[:limite]
    )
    registradas = list(
        AcessoPortaria.objects.do_condominio(condominio)
        .exclude(empresa="")
        .order_by("-entrada_em")
        .values_list("empresa", flat=True)[:limite]
    )
    esperadas = list(
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .exclude(empresa="")
        .order_by("-criado_em")
        .values_list("empresa", flat=True)[:limite]
    )
    conhecidas: dict[str, str] = {}
    for fantasia, razao in cadastradas:
        nome = fantasia or razao or ""
        if nome:
            conhecidas.setdefault(nome.casefold(), nome)
    for nome in registradas + esperadas:
        conhecidas.setdefault(nome.casefold(), nome)
    return list(conhecidas.values())[:limite]


def _primeiro_recado(erro: ValidationError) -> str:
    if hasattr(erro, "message_dict"):
        for mensagens in erro.message_dict.values():
            if mensagens:
                return mensagens[0]
    if erro.messages:
        return erro.messages[0]
    return "Não foi possível registrar a operação."


def _validar(instancia):
    try:
        instancia.full_clean()
    except ValidationError as erro:
        raise ErroDePortaria(_primeiro_recado(erro)) from erro


def _aplicar(objeto, dados):
    for campo, valor in dados.items():
        setattr(objeto, campo, valor)
    _validar(objeto)
    objeto.save()
    return objeto


def _dados_de_autorizacao(dados: dict) -> dict:
    """Só o que pertence ao domínio da autorização."""
    permitidos = {
        "tipo_acesso",
        "status",
        "pessoa",
        "autorizador_pessoa",
        "nome",
        "autorizador_nome",
        "meio_autorizacao",
        "telefone",
        "documento",
        "empresa",
        "unidade",
        "local",
        "veiculo",
        "placa",
        "motivo",
        "observacao",
        "natureza_objeto",
        "instrucao_entrega",
        "inicio_previsto",
        "fim_previsto",
        "origem",
        "resultado_registrado_por",
        "resultado_registrado_em",
    }
    return {chave: valor for chave, valor in dados.items() if chave in permitidos}


@transaction.atomic
def registrar_esperado(
    *,
    condominio,
    usuario,
    dados: dict,
    origem: str = OrigemPortaria.PORTARIA_MANUAL,
) -> AutorizacaoPortaria:
    """Registra uma autorização esperada — o que a portaria já sabia antes.

    A origem diz de onde veio o aviso; quem digita na portaria não é o único
    caminho, e uma autorização lida de e-mail continua sendo uma autorização
    registrada pela portaria. O padrão segue sendo o registro manual.
    """
    autorizacao = AutorizacaoPortaria(
        condominio=condominio,
        registrado_por=usuario,
        origem=origem,
    )
    return _aplicar(autorizacao, dados)


@transaction.atomic
def registrar_chegada(*, autorizacao: AutorizacaoPortaria, usuario) -> AcessoPortaria:
    if autorizacao.status != StatusAutorizacaoPortaria.AUTORIZADO:
        raise ErroDePortaria("Esta pessoa não está autorizada para entrada.")
    if autorizacao.esta_expirada:
        raise ErroDePortaria("O horário desta autorização já expirou.")

    return _abrir_presenca(autorizacao=autorizacao, usuario=usuario)


def _abrir_presenca(
    *,
    autorizacao: AutorizacaoPortaria,
    usuario,
    entrada_em=None,
    saida_em=None,
) -> AcessoPortaria:
    """Abre a presença física a partir de uma autorização já decidida.

    Quando a fala contou uma visita que já aconteceu, a presença nasce com
    entrada e saída no dia dito — encerrada, e não em "Aqui agora" (§ decisão 4).
    """
    acesso = AcessoPortaria(
        condominio=autorizacao.condominio,
        autorizacao=autorizacao,
        tipo_acesso=autorizacao.tipo_acesso,
        origem=autorizacao.origem,
        pessoa=autorizacao.pessoa,
        unidade=autorizacao.unidade,
        local=autorizacao.local,
        veiculo=autorizacao.veiculo,
        nome=autorizacao.nome,
        telefone=autorizacao.telefone,
        documento=autorizacao.documento,
        empresa=autorizacao.empresa,
        placa=autorizacao.placa,
        motivo=autorizacao.motivo,
        observacao=autorizacao.observacao,
        natureza_objeto=autorizacao.natureza_objeto,
        instrucao_entrega=autorizacao.instrucao_entrega,
        entrada_registrada_por=usuario,
    )
    if entrada_em is not None:
        acesso.entrada_em = entrada_em
    if saida_em is not None:
        acesso.saida_em = saida_em
        acesso.saida_registrada_por = usuario
    try:
        _validar(acesso)
        acesso.save()
    except IntegrityError as erro:
        raise ErroDePortaria("Esta presença já está aberta na portaria.") from erro
    return acesso


@transaction.atomic
def registrar_chegada_com_resultado(
    *, condominio, usuario, dados: dict
) -> tuple[AutorizacaoPortaria, AcessoPortaria | None]:
    """Registra a chegada e o resultado do contato com quem autoriza.

    A decisão pode terminar em entrada, sem resposta, não autorização ou
    simples pendência. Só "Autorizado" abre presença; os demais resultados
    registram o contexto e param aí.
    """
    agora = timezone.localtime()
    # A visita que a fala contou no passado chega com o dia já resolvido: a
    # presença nasce encerrada nesse dia, em vez de aberta agora (§ decisão 4).
    entrada_em = dados.get("entrada_em")
    saida_em = dados.get("saida_em")
    autorizacao = AutorizacaoPortaria(
        condominio=condominio,
        registrado_por=usuario,
        origem=OrigemPortaria.CHEGADA_NAO_PREVISTA,
        inicio_previsto=agora,
        fim_previsto=agora + timedelta(hours=2),
    )
    dados_da_chegada = {**dados}
    # Quem chega sem autorização prévia é sempre o terceiro que está na
    # portaria agora. Mesmo que algum chamador envie uma pessoa cadastrada por
    # engano, a chegada não prevista não reaproveita esse vínculo humano.
    dados_da_chegada["pessoa"] = None
    _aplicar(
        autorizacao,
        _dados_de_autorizacao(
            {
                **dados_da_chegada,
                "resultado_registrado_por": usuario,
                "resultado_registrado_em": agora,
            }
        ),
    )
    if autorizacao.status != StatusAutorizacaoPortaria.AUTORIZADO:
        return autorizacao, None
    return autorizacao, _abrir_presenca(
        autorizacao=autorizacao,
        usuario=usuario,
        entrada_em=entrada_em,
        saida_em=saida_em,
    )


@transaction.atomic
def verificar_autorizacao(
    *, autorizacao: AutorizacaoPortaria, usuario, dados: dict
) -> tuple[AutorizacaoPortaria, AcessoPortaria | None]:
    """Atualiza o resultado de uma chegada ainda sem conclusão definitiva."""
    autorizacao = AutorizacaoPortaria.objects.select_for_update().get(pk=autorizacao.pk)
    agora = timezone.localtime()
    _aplicar(
        autorizacao,
        _dados_de_autorizacao(
            {
            **dados,
            "resultado_registrado_por": usuario,
            "resultado_registrado_em": agora,
            }
        ),
    )
    if autorizacao.status != StatusAutorizacaoPortaria.AUTORIZADO:
        return autorizacao, None
    if AcessoPortaria.objects.filter(autorizacao=autorizacao).exists():
        raise ErroDePortaria("A entrada desta pessoa já foi registrada.")
    return autorizacao, _abrir_presenca(autorizacao=autorizacao, usuario=usuario)


@transaction.atomic
def cancelar_autorizacao(
    *, autorizacao: AutorizacaoPortaria, usuario=None, motivo: str = ""
) -> AutorizacaoPortaria:
    """Cancela uma autorização de entrada que ainda não gerou passagem.

    Quem cancela costuma ser o próprio morador — pelo e-mail, quando escreve
    que a visita não vem mais. O cancelamento não apaga nada: muda a situação
    para "não autorizado" e guarda quem decidiu e quando, para que a portaria
    saiba que aquela pessoa não deve ser liberada, em vez de deixá-la sumir sem
    explicação. Autorização que já gerou entrada não se cancela.
    """
    autorizacao = AutorizacaoPortaria.objects.select_for_update().get(pk=autorizacao.pk)
    if autorizacao.acessos.exists():
        raise ErroDePortaria("Esta autorização já gerou entrada; não há o que cancelar.")
    autorizacao.status = StatusAutorizacaoPortaria.NAO_AUTORIZADO
    autorizacao.resultado_registrado_por = usuario
    autorizacao.resultado_registrado_em = timezone.localtime()
    if (motivo or "").strip():
        autorizacao.observacao = motivo.strip()
    _validar(autorizacao)
    autorizacao.save()
    return autorizacao


@transaction.atomic
def registrar_chegada_nao_prevista(
    *, condominio, usuario, dados: dict
) -> AutorizacaoPortaria:
    """Terceiro que chegou sem autorização prévia.

    Não abre entrada. A chegada entra como aguardando autorização, para que a
    portaria procure quem responde pela unidade antes de liberar a passagem.

    Quem chegou é sempre o terceiro — um nome solto, sem vínculo com o cadastro
    da comunidade. Quem mora autoriza a entrada, não a recebe; por isso esta
    operação nunca aponta para uma pessoa cadastrada, mesmo que algum dado
    extra tente trazê-la.
    """
    autorizacao, _ = registrar_chegada_com_resultado(
        condominio=condominio,
        usuario=usuario,
        dados={**dados, "status": StatusAutorizacaoPortaria.AGUARDANDO},
    )
    return autorizacao


@transaction.atomic
def registrar_saida(*, acesso: AcessoPortaria, usuario) -> AcessoPortaria:
    if acesso.saida_em is not None:
        raise ErroDePortaria("Esta saída já foi registrada.")

    acesso.saida_em = timezone.localtime()
    acesso.saida_registrada_por = usuario
    _validar(acesso)
    acesso.save(update_fields=["saida_em", "saida_registrada_por", "atualizado_em"])
    return acesso


@transaction.atomic
def registrar_retirada(
    *, acesso: AcessoPortaria, usuario, retirada_por_pessoa=None, retirada_por_nome=""
) -> AcessoPortaria:
    """Fecha a encomenda com quem a levou e quem a entregou.

    A retirada é a saída da encomenda, e é por isso que ela usa ``saida_em``:
    o ciclo do registro é o mesmo — nasce na portaria e encerra quando deixa de
    estar lá. O que a retirada acrescenta é o outro lado: quem veio buscar, que
    pode ser o próprio morador (cidade Pessoa) ou alguém sem cadastro (nome
    escrito). Quem entregou é o usuário do turno, em ``saida_registrada_por``.
    """
    if acesso.saida_em is not None:
        raise ErroDePortaria("Esta encomenda já foi entregue.")

    nome = " ".join((retirada_por_nome or "").split())
    if retirada_por_pessoa is None and not nome:
        raise ErroDePortaria("Informe quem retirou a encomenda.")
    if (
        retirada_por_pessoa is not None
        and getattr(retirada_por_pessoa, "condominio_id", None) != acesso.condominio_id
    ):
        raise ErroDePortaria("Quem retirou não é deste condomínio.")

    acesso.saida_em = timezone.localtime()
    acesso.saida_registrada_por = usuario
    acesso.retirada_por_pessoa = retirada_por_pessoa
    acesso.retirada_por_nome = nome
    _validar(acesso)
    acesso.save(
        update_fields=[
            "saida_em",
            "saida_registrada_por",
            "retirada_por_pessoa",
            "retirada_por_nome",
            "atualizado_em",
        ]
    )
    return acesso


def registrar_aviso_whatsapp(
    *, acesso: AcessoPortaria, usuario, nome: str
) -> HistoricoAcessoPortaria:
    """Anota que a portaria abriu o aviso de encomenda no WhatsApp do morador.

    O sistema não envia nada: quem toca abre a conversa no próprio celular. O
    que fica registrado é o fato de a portaria ter avisado — e quem avisou —,
    para que a pergunta "o morador foi avisado?" tenha resposta depois.
    """
    quem = " ".join((nome or "").split()) or acesso.nome_para_exibir
    return HistoricoAcessoPortaria.objects.create(
        acesso=acesso,
        usuario=usuario,
        evento=EventoAcessoPortaria.AVISO_WHATSAPP,
        descricao=f"Aviso por WhatsApp aberto para {quem} por {usuario}",
    )


def registrar_aviso_de_servico(
    *, acesso: AcessoPortaria, usuario, nome: str, papel: str, evento: str
) -> HistoricoAcessoPortaria:
    """Anota que a portaria abriu o aviso de chegada ou de saída do serviço.

    O sistema não envia nada: quem toca abre a conversa no próprio celular. O
    que fica registrado é o fato de a portaria ter avisado quem pediu o serviço
    — e quem avisou —, para que a pergunta "avisaram o morador?" tenha resposta.
    """
    return HistoricoAcessoPortaria.objects.create(
        acesso=acesso,
        usuario=usuario,
        evento=evento,
        descricao=f"Aviso aberto para {nome} ({papel}) por {usuario}",
    )


# Sem passagem anterior, o resumo do turno olha para trás isto: o suficiente
# para ter o que dizer sem repetir o dia inteiro.
HORAS_SEM_PASSAGEM = 12

# Todo aviso que a portaria abre no WhatsApp entra na conta do turno: o de
# encomenda e os de chegada e saída de um serviço agendado.
AVISOS_DO_WHATSAPP = (
    EventoAcessoPortaria.AVISO_WHATSAPP,
    EventoAcessoPortaria.AVISO_ENTRADA,
    EventoAcessoPortaria.AVISO_SAIDA,
)


def inicio_do_resumo(condominio, agora=None):
    """Desde quando o resumo do turno conta.

    Da última passagem entregue neste condomínio; sem nenhuma, das últimas
    ``HORAS_SEM_PASSAGEM`` horas. É o recorte que faz o turno ser um turno — o
    que veio antes dele já foi contado a quem estava de plantão.
    """
    agora = agora or timezone.localtime()
    ultima = (
        PassagemDeTurno.objects.do_condominio(condominio)
        .order_by("-entregue_em")
        .values_list("entregue_em", flat=True)
        .first()
    )
    return ultima or (agora - timedelta(hours=HORAS_SEM_PASSAGEM))


def _link_da_busca(condominio, termo) -> str:
    """O caminho de volta ao painel, já apontando para a linha do resumo."""
    return (
        f"{reverse('portaria:painel')}?condominio={condominio.pk}"
        f"&q={quote(termo or '')}"
    )


def _item_do_resumo(texto: str, detalhe: str, url: str = "") -> dict:
    return {"texto": texto, "detalhe": detalhe, "url": url}


def ha_quantos_dias(entrada, agora) -> str:
    """Há quantos dias a encomenda está na portaria, como quem entrega o turno diz."""
    dias = (
        timezone.localtime(agora).date() - timezone.localtime(entrada).date()
    ).days
    if dias <= 0:
        return "chegou hoje"
    if dias == 1:
        return "há 1 dia"
    return f"há {dias} dias"


def resumo_do_turno(condominio, inicio, agora=None) -> dict:
    """O retrato do turno para quem vai entregá-lo.

    Lê o que ficou pendente desde ``inicio``: encomendas que chegaram e não
    foram retiradas, gente que entrou e não saiu, esperados de hoje que não
    chegaram, ocorrências que a portaria registrou e os avisos abertos no
    WhatsApp. Bloco vazio não aparece — o resumo só fala do que existe.
    """
    agora = agora or timezone.localtime()
    if condominio is None or not getattr(condominio, "pk", None):
        return {"inicio": "", "inicio_legivel": "", "blocos": []}
    blocos = []

    encomendas = (
        AcessoPortaria.objects.do_condominio(condominio)
        .abertas()
        .filter(tipo_acesso__in=TIPOS_DE_ENTREGA, entrada_em__gte=inicio)
        .order_by("entrada_em")
    )
    itens = [
        _item_do_resumo(
            texto=acesso.empresa or acesso.nome_para_exibir,
            detalhe=(
                f"{acesso.get_tipo_acesso_display()} · "
                f"{acesso.destino_para_exibir} · "
                f"{ha_quantos_dias(acesso.entrada_em, agora)}"
            ),
            url=_link_da_busca(condominio, acesso.nome_para_exibir),
        )
        for acesso in encomendas
    ]
    if itens:
        blocos.append(
            {
                "chave": "encomendas",
                "titulo": "Encomendas não retiradas",
                "icone": "bx-package",
                "itens": itens,
            }
        )

    pessoas = (
        AcessoPortaria.objects.do_condominio(condominio)
        .abertas()
        .exclude(tipo_acesso__in=TIPOS_DE_ENTREGA)
        .filter(entrada_em__gte=inicio)
        .order_by("entrada_em")
    )
    itens = [
        _item_do_resumo(
            texto=acesso.nome_para_exibir,
            detalhe=(
                f"{acesso.get_tipo_acesso_display()} · "
                f"{acesso.destino_para_exibir}"
            ),
            url=_link_da_busca(condominio, acesso.nome_para_exibir),
        )
        for acesso in pessoas
    ]
    if itens:
        blocos.append(
            {
                "chave": "acessos",
                "titulo": "Entraram e não saíram",
                "icone": "bx-log-in-circle",
                "itens": itens,
            }
        )

    esperados = (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .esperadas_agora(agora)
        .filter(inicio_previsto__date=agora.date())
        .order_by("inicio_previsto")
    )
    itens = [
        _item_do_resumo(
            texto=autorizacao.nome_para_exibir,
            detalhe=(
                f"{autorizacao.get_tipo_acesso_display()} · "
                f"{autorizacao.destino_para_exibir}"
            ),
            url=_link_da_busca(condominio, autorizacao.nome_para_exibir),
        )
        for autorizacao in esperados
    ]
    if itens:
        blocos.append(
            {
                "chave": "esperados",
                "titulo": "Esperados de hoje que não chegaram",
                "icone": "bx-time-five",
                "itens": itens,
            }
        )

    ocorrencias = Demanda.objects.filter(
        condominio=condominio,
        origem=OrigemDemanda.PORTARIA,
        criado_em__gte=inicio,
    ).order_by("criado_em")
    itens = [
        _item_do_resumo(
            texto=demanda.titulo,
            detalhe=demanda.get_status_display(),
            url=reverse("demandas:detalhe", args=[demanda.pk]),
        )
        for demanda in ocorrencias
    ]
    if itens:
        blocos.append(
            {
                "chave": "ocorrencias",
                "titulo": "Ocorrências do turno",
                "icone": "bx-error-circle",
                "itens": itens,
            }
        )

    avisos = HistoricoAcessoPortaria.objects.filter(
        acesso__condominio=condominio,
        evento__in=AVISOS_DO_WHATSAPP,
        data_hora__gte=inicio,
    ).count()
    if avisos:
        plural = "aviso" if avisos == 1 else "avisos"
        blocos.append(
            {
                "chave": "avisos",
                "titulo": "Avisos de WhatsApp abertos",
                "icone": "bxl-whatsapp",
                "itens": [
                    _item_do_resumo(
                        texto=f"{avisos} {plural} de WhatsApp no turno",
                        detalhe="Abertos pela portaria para avisar o morador.",
                    )
                ],
            }
        )

    return {
        "inicio": inicio.isoformat(),
        "inicio_legivel": timezone.localtime(inicio).strftime("%d/%m às %H:%M"),
        "blocos": blocos,
    }


@transaction.atomic
def entregar_turno(
    *,
    condominio,
    usuario,
    recado: str = "",
    pendencias_confirmadas: bool = False,
    agora=None,
) -> PassagemDeTurno:
    """Encerra o turno: gera o resumo e o guarda com o recado de quem sai.

    O recorte do resumo é lido antes de a passagem existir — a nova passagem
    não pode ser o próprio marco do que ela resume.
    """
    agora = agora or timezone.localtime()
    inicio = inicio_do_resumo(condominio, agora)
    resumo = resumo_do_turno(condominio, inicio, agora)
    return PassagemDeTurno.objects.create(
        condominio=condominio,
        entregue_por=usuario,
        entregue_em=agora,
        resumo=resumo,
        recado=recado,
        pendencias_confirmadas=pendencias_confirmadas,
    )


def passagem_pendente(condominio) -> PassagemDeTurno | None:
    """A passagem ainda não lida do condomínio, se houver."""
    return (
        PassagemDeTurno.objects.do_condominio(condominio)
        .pendente()
        .order_by("-entregue_em")
        .first()
    )


def receber_turno(*, passagem: PassagemDeTurno, usuario, agora=None) -> PassagemDeTurno:
    """Quem entra confirma a leitura: grava quem e quando, e o card some."""
    if passagem.lida:
        raise ErroDePortaria("Esta passagem já foi recebida.")
    passagem.recebido_por = usuario
    passagem.recebido_em = agora or timezone.localtime()
    passagem.save(update_fields=["recebido_por", "recebido_em"])
    return passagem
