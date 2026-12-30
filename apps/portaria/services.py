"""Operações do domínio da Portaria."""
import re
from datetime import timedelta
from urllib.parse import quote

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from apps.cadastros.models import Fornecedor
from apps.comunicacao.models import Comunicacao
from apps.comunidade import foto_morador
from apps.comunidade.models import (
    Pessoa,
    Unidade,
    Veiculo,
    VinculoPessoaUnidade,
)
from apps.condominios.models import somente_digitos
from apps.core.predio import fora_de_uso_agora
from apps.core.texto import normalizar
from apps.demandas.constants import OrigemDemanda, TipoEventoDemanda
from apps.demandas.models import Demanda, HistoricoDemanda
from apps.governanca.constants import StatusProjeto
from apps.governanca.models import ContratoFornecedor, Projeto
from apps.manutencoes.constants import TipoEventoManutencao
from apps.manutencoes.models import (
    SITUACOES_ENCERRADAS,
    HistoricoManutencao,
    Manutencao,
)

from .constants import (
    HORA_DE_ABERTURA,
    HORA_DE_FECHAMENTO,
    TIPOS_DE_ENTREGA,
    EventoAcessoPortaria,
    OrigemPortaria,
    StatusAutorizacaoPortaria,
    TipoAcessoPortaria,
    ValidadeAvisoPortaria,
)
from .models import (
    AcessoPortaria,
    AutorizacaoPortaria,
    AvisoDaPortaria,
    ConsultaDaPortaria,
    HistoricoAcessoPortaria,
    LiberacaoPermanente,
    PassagemDeTurno,
    PedidoDeEntradaPorEmail,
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


# ---------------------------------------------------------------------------
# Avisar a portaria
# ---------------------------------------------------------------------------


def avisar_portaria(
    *,
    condominio,
    usuario,
    titulo,
    texto="",
    validade,
    demanda=None,
    manutencao=None,
):
    """Registra um aviso à portaria e tenta enviá-lo por e-mail.

    O aviso é da portaria — vive na tela da guarita. Quando a origem é uma
    demanda ou uma manutenção, fica também a lembrança no histórico dela, para
    que "a portaria foi avisada?" tenha resposta sem depender da memória. O
    e-mail é tentativa: sem endereço no condomínio ou sem a conta de envio
    configurada, o aviso continua valendo só na tela.
    """
    titulo = " ".join((titulo or "").split())
    if not titulo:
        raise ErroDePortaria("Escreva o aviso para a portaria.")
    if validade not in ValidadeAvisoPortaria.values:
        validade = ValidadeAvisoPortaria.HOJE

    with transaction.atomic():
        aviso = AvisoDaPortaria.objects.create(
            condominio=condominio,
            titulo=titulo,
            texto=texto or "",
            validade=validade,
            demanda=demanda,
            manutencao=manutencao,
            criado_por=usuario,
        )
        _registrar_aviso_no_historico(aviso, usuario)

    _enviar_aviso_por_email(aviso)
    return aviso


def _registrar_aviso_no_historico(aviso, usuario) -> None:
    agora = timezone.localtime()
    descricao = f"Portaria avisada em {agora:%d/%m %H:%M}"
    if aviso.demanda_id:
        HistoricoDemanda.objects.create(
            demanda_id=aviso.demanda_id,
            usuario=usuario,
            tipo_evento=TipoEventoDemanda.PORTARIA,
            descricao=descricao,
        )
    if aviso.manutencao_id:
        HistoricoManutencao.objects.create(
            manutencao_id=aviso.manutencao_id,
            usuario=usuario,
            tipo_evento=TipoEventoManutencao.PORTARIA,
            descricao=descricao,
        )


def _enviar_aviso_por_email(aviso) -> bool:
    """Manda o aviso para o e-mail do condomínio, quando isso está configurado.

    Só sai e-mail quando há endereço no condomínio e a conta de envio tem
    usuário e senha de app. Sem qualquer um dos dois, não há o que fazer — e
    nada quebra: o aviso segue na tela da portaria.
    """
    destinatario = (getattr(aviso.condominio, "email_administrativo", "") or "").strip()
    if not destinatario:
        return False
    if not (settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD):
        return False
    assunto = f"Portaria · AVISO · {aviso.titulo}"
    corpo = aviso.texto_para_exibir
    try:
        send_mail(
            assunto,
            corpo,
            settings.DEFAULT_FROM_EMAIL,
            [destinatario],
            fail_silently=True,
        )
    except Exception:  # pragma: no cover - o envio nunca derruba o aviso
        return False
    return True


def resolver_avisos_de(*, demanda=None, manutencao=None, quando=None) -> int:
    """Tira do ar os avisos presos a uma demanda ou manutenção concluída."""
    filtro = {}
    if demanda is not None:
        filtro["demanda_id"] = getattr(demanda, "pk", demanda)
    if manutencao is not None:
        filtro["manutencao_id"] = getattr(manutencao, "pk", manutencao)
    if not filtro:
        return 0
    return (
        AvisoDaPortaria.objects.filter(resolvido_em__isnull=True, **filtro)
        .update(resolvido_em=quando or timezone.now())
    )


def avisos_no_ar(condominio, agora=None):
    """Os avisos que a portaria deve ver neste momento, do mais novo ao antigo."""
    return list(
        AvisoDaPortaria.objects.do_condominio(condominio)
        .no_ar(agora)
        .select_related("demanda", "manutencao")
        .order_by("-criado_em")
    )


def registrar_consulta(*, condominio, usuario, termo, resultados) -> ConsultaDaPortaria | None:
    """Anota uma busca feita na tela da portaria — para a síndica ler depois."""
    if condominio is None or not getattr(condominio, "pk", None):
        return None
    return ConsultaDaPortaria.objects.create(
        condominio=condominio,
        usuario=usuario,
        termo=" ".join((termo or "").split())[:180],
        resultados=int(resultados or 0),
    )


# ---------------------------------------------------------------------------
# A tela do celular da portaria
# ---------------------------------------------------------------------------

# Os telefones que a guarita precisa ter à mão mesmo sem cadastro nenhum.
EMERGENCIA = (
    ("SAMU", "192"),
    ("Bombeiros", "193"),
    ("Polícia Militar", "190"),
)

# Os tipos de acesso que são de prestador de serviço — quem chega para trabalhar
# na unidade ou no prédio. São eles que alimentam "Chegam hoje".
TIPOS_DE_PRESTADOR = (
    TipoAcessoPortaria.PRESTADOR,
    TipoAcessoPortaria.TECNICO,
    TipoAcessoPortaria.FORNECEDOR,
)

# Quantos itens cada bloco da busca devolve. A tela da guarita não é lugar de
# rolar uma lista comprida: quem não aparece, a portaria confirma pelo interfone.
LIMITE_DA_BUSCA = 12


def _chave_da_busca(valor) -> str:
    """A forma comparável de um texto: sem acento, sem maiúsculas, sem sobra."""
    return normalizar(valor or "")


def sugestao_de_aviso(*, demanda=None, manutencao=None) -> str:
    """O aviso curto sugerido para a portaria, a partir da demanda ou da manutenção.

    Quem abre "Avisar a portaria" já encontra o texto pronto, em linguagem de
    aviso — o que está parado e para quando há previsão. Editar é livre: a
    sugestão poupa a digitação, não decide o recado.
    """
    if demanda is not None:
        titulo = demanda.titulo
        prazo = demanda.proximo_passo_ate
    elif manutencao is not None:
        titulo = manutencao.titulo
        prazo = manutencao.proximo_passo_ate
    else:
        return ""
    titulo = " ".join((titulo or "").split())
    if not titulo:
        return ""
    if prazo:
        return f"{titulo} parado. Previsão: {prazo:%d/%m}."
    return f"{titulo} parado."


def unidades_para_a_lista(condominio) -> list[dict]:
    """As unidades em ordem, com quem mora, quem é liberado e as placas.

    É o conteúdo da lista confidencial que a gestão imprime e entrega à
    guarita: só o que a portaria precisa para reconhecer quem chega. Nada de
    CPF, telefone, e-mail ou observação — o papel circula pela portaria.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return []
    resultado = []
    for unidade in (
        Unidade.objects.do_condominio(condominio)
        .ativas()
        .order_by("bloco_torre", "identificador")
    ):
        moradores = [
            {
                "nome": str(vinculo.pessoa),
                "vinculo": vinculo.get_tipo_vinculo_display(),
            }
            for vinculo in VinculoPessoaUnidade.objects.do_condominio(condominio)
            .vigentes()
            .filter(unidade=unidade)
            .select_related("pessoa")
            .order_by("pessoa__nome")
        ]
        autorizados = [
            {"nome": liberacao.nome, "relacao": liberacao.get_relacao_display()}
            for liberacao in LiberacaoPermanente.objects.filter(
                unidade=unidade, ativa=True
            ).order_by("nome")
        ]
        veiculos = [
            {"placa": veiculo.placa, "modelo": veiculo.modelo, "cor": veiculo.cor}
            for veiculo in unidade.veiculos_relacionados()
        ]
        resultado.append(
            {
                "rotulo": unidade.rotulo,
                "moradores": moradores,
                "autorizados": autorizados,
                "veiculos": veiculos,
            }
        )
    return resultado


def _telefone_para_a_portaria(pessoa) -> str:
    """O telefone da pessoa só aparece com a marca explícita no cadastro."""
    if not getattr(pessoa, "mostrar_telefone_portaria", False):
        return ""
    return pessoa.telefone or pessoa.whatsapp or ""


def _avisos_para_a_tela(condominio, agora):
    return [
        {
            "titulo": aviso.titulo,
            "texto": aviso.texto_para_exibir,
            "quando": aviso.criado_em,
        }
        for aviso in avisos_no_ar(condominio, agora)
    ]


def _autorizados_de_hoje(condominio, agora):
    """As visitas e entregas autorizadas cuja janela vale hoje.

    Os prestadores ficam em "Chegam hoje"; aqui entram os demais acessos — a
    visita do morador e a entrega — mais qualquer autorização que tenha chegado
    por e-mail, que leva o selo "Por e-mail".
    """
    hoje = agora.date()
    achados = (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .autorizadas()
        .exclude(tipo_acesso__in=TIPOS_DE_PRESTADOR)
        .select_related("pessoa", "unidade", "local", "veiculo")
        .filter(inicio_previsto__date__lte=hoje, fim_previsto__date__gte=hoje)
        .order_by("inicio_previsto")
    )
    return [
        {
            "nome": autorizacao.nome_para_exibir,
            "destino": autorizacao.destino_para_exibir,
            "horario": autorizacao.inicio_previsto,
            "por_email": autorizacao.origem == OrigemPortaria.EMAIL,
        }
        for autorizacao in achados
    ]


def _chegadas_de_hoje(condominio, agora):
    hoje = agora.date()
    achados = (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .autorizadas()
        .filter(inicio_previsto__date=hoje, tipo_acesso__in=TIPOS_DE_PRESTADOR)
        .select_related("pessoa", "unidade", "local", "veiculo")
        .order_by("inicio_previsto")
    )
    return [
        {
            "horario": autorizacao.inicio_previsto,
            "empresa": autorizacao.empresa or autorizacao.nome_para_exibir,
            "servico": autorizacao.motivo
            or autorizacao.get_tipo_acesso_display(),
            "destino": autorizacao.destino_para_exibir,
            "autorizado_por": autorizacao.autorizador_para_exibir,
        }
        for autorizacao in achados
    ]


def _pedidos_por_confirmar(condominio):
    achados = (
        PedidoDeEntradaPorEmail.objects.do_condominio(condominio)
        .para_confirmar()
        .select_related("pessoa", "unidade")
        .order_by("criado_em")
    )
    return [
        {
            "pk": str(pedido.pk),
            "nome": pedido.nome or (str(pedido.pessoa) if pedido.pessoa_id else "")
            or "Pedido por e-mail",
            "unidade": pedido.unidade.rotulo if pedido.unidade_id else "",
            "texto": pedido.texto,
            "quando": pedido.criado_em,
            # Os botões do PT2 vêm prontos: confirmar já autoriza a entrada,
            # recusar encerra o pedido. A tela só os põe à mão da portaria.
            "confirmar_url": reverse("portaria:confirmar_pedido_email", args=[pedido.pk]),
            "recusar_url": reverse("portaria:recusar_pedido_email", args=[pedido.pk]),
        }
        for pedido in achados
    ]


def _parados_de_agora(condominio):
    """O que não pode ser usado agora, só pela marca explícita de fora de uso.

    Nada de compra parada ou pendência administrativa: quem põe algo na lista é
    o campo ``fora_de_uso`` ligado numa demanda ou manutenção aberta. A leitura
    já devolve o equipamento ou o lugar, desde quando e a previsão mais próxima.
    """
    return fora_de_uso_agora(condominio)


def _obras_de_hoje(condominio, agora):
    """O que traz gente de fora ou muda a circulação hoje.

    Só entram três coisas: o prestador com visita marcada para hoje, a obra de
    um projeto em andamento e a manutenção que tem fornecedor para hoje. A
    atividade interna programada — a inspeção feita pela própria equipe — não
    aparece: ela não muda a rotina da guarita.
    """
    hoje = agora.date()
    regras = getattr(condominio, "regras_da_convencao", None)
    horario = ""
    if regras is not None:
        horario = f"{regras.mudanca_inicio:%H:%M}–{regras.mudanca_fim:%H:%M}"

    itens = []

    # 1) O prestador que a portaria espera hoje.
    for autorizacao in (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .autorizadas()
        .filter(tipo_acesso__in=TIPOS_DE_PRESTADOR)
        .filter(inicio_previsto__date__lte=hoje, fim_previsto__date__gte=hoje)
        .select_related("local")
        .order_by("inicio_previsto")
    ):
        itens.append(
            {
                "titulo": autorizacao.nome_para_exibir,
                "local": autorizacao.destino_para_exibir,
                "fornecedor": "",
                "horario": horario,
            }
        )

    # 2) A obra de um projeto que está em andamento.
    for projeto in (
        Projeto.objects.do_condominio(condominio)
        .ativos()
        .filter(status=StatusProjeto.EM_ANDAMENTO)
        .order_by("nome")
    ):
        itens.append(
            {
                "titulo": projeto.nome,
                "local": "",
                "fornecedor": "",
                "horario": horario,
            }
        )

    # 3) A manutenção com fornecedor marcado para hoje.
    for manutencao in (
        Manutencao.objects.do_condominio(condominio)
        .filter(ativo=True)
        .exclude(status__in=SITUACOES_ENCERRADAS)
        .filter(proximo_passo_ate=hoje, fornecedor__isnull=False)
        .select_related("local", "fornecedor")
        .order_by("titulo")
    ):
        itens.append(
            {
                "titulo": manutencao.titulo,
                "local": manutencao.local.nome if manutencao.local_id else "",
                "fornecedor": str(manutencao.fornecedor),
                "horario": horario,
            }
        )

    return itens


def _avisos_aos_moradores(condominio, agora):
    limite = agora - timedelta(days=7)
    achados = (
        Comunicacao.objects.do_condominio(condominio)
        .vigentes(agora)
        .filter(criado_em__gte=limite)
        .order_by("-criado_em")
    )
    return [
        {
            "titulo": comunicacao.titulo,
            "mensagem": comunicacao.mensagem,
            "quando": comunicacao.criado_em,
        }
        for comunicacao in achados
    ]


def _telefones_uteis(condominio, agora):
    contratos = (
        ContratoFornecedor.objects.do_condominio(condominio)
        .ativos()
        .select_related("fornecedor")
        .order_by("fornecedor__nome_razao_social")
    )
    resultados = []
    vistos = set()
    for contrato in contratos:
        fornecedor = contrato.fornecedor
        if fornecedor is None or fornecedor.pk in vistos:
            continue
        telefone = somente_digitos(getattr(fornecedor, "telefone", ""))
        if not telefone:
            continue
        vistos.add(fornecedor.pk)
        resultados.append(
            {
                "nome": fornecedor.nome_fantasia or fornecedor.nome_razao_social,
                "servico": contrato.objeto,
                "telefone": telefone,
            }
        )
    return {
        "fornecedores": resultados,
        "emergencia": [
            {"nome": nome, "telefone": telefone} for nome, telefone in EMERGENCIA
        ],
    }


def resumo_da_portaria(condominio, agora=None) -> dict:
    """Tudo o que a tela da guarita mostra abaixo da busca, na ordem do pedido.

    Uma leitura só, para a tela do celular não montar a informação em pedaços:
    os avisos urgentes, quem está autorizado hoje, quem chega, o que está
    parado, as obras do dia, os avisos aos moradores e os telefones úteis. Cada
    bloco vazio some sozinho na tela.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return {
            "avisos": [],
            "autorizados": [],
            "pedidos_email": [],
            "chegadas": [],
            "fora_de_uso": [],
            "obras": [],
            "avisos_moradores": [],
            "telefones": {"fornecedores": [], "emergencia": []},
        }
    agora = agora or timezone.localtime()
    return {
        "avisos": _avisos_para_a_tela(condominio, agora),
        "autorizados": _autorizados_de_hoje(condominio, agora),
        "pedidos_email": _pedidos_por_confirmar(condominio),
        "chegadas": _chegadas_de_hoje(condominio, agora),
        "fora_de_uso": _parados_de_agora(condominio),
        "obras": _obras_de_hoje(condominio, agora),
        "avisos_moradores": _avisos_aos_moradores(condominio, agora),
        "telefones": _telefones_uteis(condominio, agora),
    }


def _unidade_para_a_portaria(condominio, unidade) -> dict:
    vinculos = (
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(unidade=unidade)
        .select_related("pessoa")
        .order_by("pessoa__nome")
    )
    preferencia = getattr(unidade, "preferencia_portaria", None)
    return {
        "rotulo": unidade.rotulo,
        "moradores": [
            {
                "nome": str(vinculo.pessoa),
                "vinculo": vinculo.get_tipo_vinculo_display(),
                "telefone": _telefone_para_a_portaria(vinculo.pessoa),
            }
            for vinculo in vinculos
        ],
        "autorizados": [
            {"nome": liberacao.nome, "relacao": liberacao.get_relacao_display()}
            for liberacao in LiberacaoPermanente.objects.filter(
                unidade=unidade, ativa=True
            ).order_by("nome")
        ],
        "veiculos": [
            {"modelo": veiculo.modelo, "cor": veiculo.cor, "placa": veiculo.placa}
            for veiculo in unidade.veiculos_relacionados()
        ],
        "observacao": (preferencia.recado_fixo if preferencia else "") or "",
    }


def _pessoa_para_a_portaria(condominio, pessoa) -> dict:
    vinculos = (
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(pessoa=pessoa)
        .select_related("unidade")
        .order_by("unidade__bloco_torre", "unidade__identificador")
    )
    return {
        "nome": str(pessoa),
        # A foto só entra quando o morador autorizou; nunca na cópia offline.
        "foto": foto_morador.endereco_da_portaria(pessoa),
        "telefone": _telefone_para_a_portaria(pessoa),
        "vinculos": [
            {
                "unidade": vinculo.unidade.rotulo,
                "vinculo": vinculo.get_tipo_vinculo_display(),
            }
            for vinculo in vinculos
        ],
    }


def _veiculo_para_a_portaria(veiculo) -> dict:
    return {
        "placa": veiculo.placa,
        "modelo": veiculo.modelo,
        "cor": veiculo.cor,
        "unidades": [unidade.rotulo for unidade in veiculo.unidades_atuais()],
        "condutores": [str(pessoa) for pessoa in veiculo.pessoas_atuais()],
    }


def buscar_na_portaria(condominio, termo) -> dict:
    """A busca da guarita: por unidade, por nome ou por placa, numa resposta só.

    Sem acento e sem maiúsculas, e a placa sem hífen. Devolve apenas o que a
    portaria pode saber — nunca CPF, e-mail, data de nascimento, valores ou
    observação interna. O telefone só aparece quando o cadastro o autoriza.
    """
    vazio = {"termo": (termo or "").strip(), "unidades": [], "pessoas": [], "veiculos": []}
    if condominio is None or not getattr(condominio, "pk", None):
        return vazio
    alvo = _chave_da_busca(termo)
    if len(alvo) < 2:
        return vazio

    alvo_placa = alvo.replace("-", "").replace(" ", "").replace(".", "")
    unidades = []
    for unidade in (
        Unidade.objects.do_condominio(condominio)
        .ativas()
        .order_by("bloco_torre", "identificador")
    ):
        if alvo not in _chave_da_busca(unidade.rotulo) and alvo not in _chave_da_busca(
            unidade.identificador
        ):
            continue
        unidades.append(_unidade_para_a_portaria(condominio, unidade))
        if len(unidades) >= LIMITE_DA_BUSCA:
            break

    pessoas = []
    for pessoa in (
        Pessoa.objects.do_condominio(condominio).ativas().order_by("nome")
    ):
        if alvo not in _chave_da_busca(pessoa.nome) and alvo not in _chave_da_busca(
            pessoa.nome_social
        ):
            continue
        pessoas.append(_pessoa_para_a_portaria(condominio, pessoa))
        if len(pessoas) >= LIMITE_DA_BUSCA:
            break

    veiculos = []
    for veiculo in (
        Veiculo.objects.do_condominio(condominio).ativos().order_by("placa")
    ):
        placa_chave = _chave_da_busca(veiculo.placa).replace("-", "").replace(" ", "")
        if (
            not alvo_placa
            or alvo_placa not in placa_chave
        ) and alvo not in _chave_da_busca(veiculo.modelo) and alvo not in _chave_da_busca(
            veiculo.marca
        ):
            continue
        veiculos.append(_veiculo_para_a_portaria(veiculo))
        if len(veiculos) >= LIMITE_DA_BUSCA:
            break

    return {
        "termo": (termo or "").strip(),
        "unidades": unidades,
        "pessoas": pessoas,
        "veiculos": veiculos,
    }


def buscar_na_copia(copia, termo) -> dict:
    """A busca sobre a cópia offline: acha pela unidade, pelo nome ou pela placa.

    É a mesma leitura de ``buscar_na_portaria``, feita no que a cópia guarda —
    sem CPF, telefone, e-mail, foto ou observação, porque a cópia não tem nada
    disso. Sem internet, o celular da guarita usa este caminho; o JS espelha
    exatamente estas regras, para a resposta offline ser a mesma da online.
    """
    vazio = {
        "termo": (termo or "").strip(),
        "unidades": [],
        "pessoas": [],
        "veiculos": [],
    }
    if not copia:
        return vazio
    alvo = _chave_da_busca(termo)
    if len(alvo) < 2:
        return vazio

    alvo_placa = alvo.replace("-", "").replace(" ", "").replace(".", "")
    unidades = [item for item in copia.get("unidades", []) if alvo in item.get("busca", "")]
    pessoas = [item for item in copia.get("pessoas", []) if alvo in item.get("busca", "")]
    veiculos = []
    for item in copia.get("veiculos", []):
        bate_placa = alvo_placa and alvo_placa in item.get("busca", "")
        bate_modelo = alvo in _chave_da_busca(item.get("modelo", ""))
        if bate_placa or bate_modelo:
            veiculos.append(item)
    return {
        "termo": (termo or "").strip(),
        "unidades": unidades[:LIMITE_DA_BUSCA],
        "pessoas": pessoas[:LIMITE_DA_BUSCA],
        "veiculos": veiculos[:LIMITE_DA_BUSCA],
    }


def copia_offline(condominio, agora=None) -> dict:
    """A cópia mínima que o celular da guarita guarda para trabalhar sem internet.

    Só o que a portaria precisa para reconhecer quem chega: unidade, nome,
    vínculo, autorizados e placas, mais os avisos, as chegadas e as autorizações
    do dia e os telefones úteis. Ficam de fora — por serem dados de quem mora —
    CPF, telefone do morador, e-mail, foto e observações: a cópia vive no
    aparelho que passa pela guarita.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return {}
    agora = agora or timezone.localtime()

    unidades_copia = []
    pessoas_copia = []
    veiculos_copia = []
    for unidade in (
        Unidade.objects.do_condominio(condominio)
        .ativas()
        .order_by("bloco_torre", "identificador")
    ):
        vinculos = (
            VinculoPessoaUnidade.objects.do_condominio(condominio)
            .vigentes()
            .filter(unidade=unidade)
            .select_related("pessoa")
            .order_by("pessoa__nome")
        )
        moradores = []
        for vinculo in vinculos:
            nome = str(vinculo.pessoa)
            moradores.append(nome)
            pessoas_copia.append(
                {
                    "nome": nome,
                    "busca": _chave_da_busca(nome),
                    "unidade": unidade.rotulo,
                    "vinculo": vinculo.get_tipo_vinculo_display(),
                }
            )
        autorizados = [
            {"nome": liberacao.nome, "relacao": liberacao.get_relacao_display()}
            for liberacao in LiberacaoPermanente.objects.filter(
                unidade=unidade, ativa=True
            ).order_by("nome")
        ]
        veiculos = []
        for veiculo in unidade.veiculos_relacionados():
            veiculos.append(
                {"placa": veiculo.placa, "modelo": veiculo.modelo, "cor": veiculo.cor}
            )
            veiculos_copia.append(
                {
                    "placa": veiculo.placa,
                    "busca": _chave_da_busca(veiculo.placa).replace("-", ""),
                    "modelo": veiculo.modelo,
                    "cor": veiculo.cor,
                    "unidade": unidade.rotulo,
                }
            )
        unidades_copia.append(
            {
                "rotulo": unidade.rotulo,
                "busca": _chave_da_busca(unidade.rotulo),
                "moradores": moradores,
                "autorizados": autorizados,
                "veiculos": veiculos,
            }
        )

    resumo = resumo_da_portaria(condominio, agora)
    return {
        "gerado_em": agora.isoformat(),
        "unidades": unidades_copia,
        "pessoas": pessoas_copia,
        "veiculos": veiculos_copia,
        "avisos": [
            {"titulo": aviso["titulo"], "texto": aviso["texto"]}
            for aviso in resumo["avisos"]
        ],
        "autorizados": [
            {
                "nome": item["nome"],
                "destino": item["destino"],
                "horario": item["horario"].isoformat() if item["horario"] else "",
                "por_email": item["por_email"],
            }
            for item in resumo["autorizados"]
        ],
        "chegadas": [
            {
                "horario": item["horario"].isoformat() if item["horario"] else "",
                "empresa": item["empresa"],
                "servico": item["servico"],
                "destino": item["destino"],
                "autorizado_por": item["autorizado_por"],
            }
            for item in resumo["chegadas"]
        ],
        "telefones": resumo["telefones"],
    }
