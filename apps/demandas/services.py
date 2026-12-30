"""Operações do domínio de demandas operacionais.

Criar, editar, mover a situação, concluir, cancelar ou observar sempre grava o
histórico na mesma transação: ou a demanda e sua memória mudam juntas, ou nada
muda. Nenhuma regra de tela mora aqui — a view traduz o que a gestão decidiu, e
o domínio decide e registra.
"""
import unicodedata

from datetime import timedelta
from difflib import SequenceMatcher

from django.db import transaction
from django.utils import timezone

from apps.cadastros.models import Equipamento, LocalOperacional

from .constants import (
    AguardandoTipo,
    AreaDemanda,
    AvaliacaoMorador,
    ImpactoDemanda,
    OrigemDemanda,
    PrioridadeDemanda,
    RiscoDemanda,
    StatusAlvo,
    StatusDemanda,
    TipoAdministrativo,
    TipoEventoDemanda,
    TipoProblema,
)
from .models import (
    SITUACOES_ENCERRADAS,
    TIPOS_ADMINISTRATIVOS_SEMPRE_OCULTOS,
    AcompanhamentoMorador,
    AlvoDemanda,
    Demanda,
    HistoricoDemanda,
    PedidoAgrupado,
    parece_compra,
    parece_fora_de_uso,
)

from . import acionamento

# A descrição do evento cabe no histórico como uma frase curta. Observações
# longas são cortadas aqui, e não na tela.
LIMITE_DA_OBSERVACAO = 255

# O texto que o morador vai ler é um campo do evento, separado do relato interno.
# Curto como uma mensagem: o limite é do campo, e o corte acontece aqui.
LIMITE_DO_TEXTO_AO_MORADOR = 500

# Os campos do acompanhamento operacional, na ordem em que a frase do evento os
# lê. Nenhum deles é situação: o ciclo da demanda continua exatamente onde está.
ROTULOS_DO_ACOMPANHAMENTO = {
    "aguardando_tipo": "Aguardando",
    "aguardando_descricao": "O que se espera",
    "proxima_acao": "Próxima ação",
    "prazo_proxima_acao": "Prazo da próxima ação",
    "previsao": "Previsão",
    "impedimento": "Impedimento",
    "responsavel_acompanhamento": "Quem acompanha",
}
CAMPOS_DO_ACOMPANHAMENTO = tuple(ROTULOS_DO_ACOMPANHAMENTO)

# Marca de "o chamador não falou sobre este campo". É diferente de ``None``, que
# é uma decisão: limpar o equipamento ou tirar o tipo de problema. Sem essa
# distinção, abrir e salvar o formulário antigo apagaria o que ninguém pediu
# para apagar — e o histórico registraria uma mudança que não houve.
_NAO_INFORMADO = object()


class ErroDeDemanda(Exception):
    """Uma decisão do domínio sobre a demanda que a gestão precisa saber."""


def _texto(valor: str | None) -> str:
    """Colapsa espaços e devolve string vazia quando não há conteúdo."""
    return " ".join((valor or "").split())


def _texto_longo(valor: str | None) -> str:
    """Preserva os parágrafos de um texto livre, sem espaços nas pontas."""
    return (valor or "").strip()


def _nome_de(usuario) -> str:
    """O nome pelo qual a pessoa é reconhecida no histórico."""
    if usuario is None:
        return "Sem responsável"
    return (
        getattr(usuario, "full_name", "")
        or getattr(usuario, "short_name", "")
        or getattr(usuario, "email", "")
        or "Sem responsável"
    )


def _data_por_extenso(valor) -> str:
    """A data como a gestão a lê, ou a ausência dela."""
    return valor.strftime("%d/%m/%Y") if valor else "sem prazo"


def _nome_do_local(local) -> str:
    """O local como a gestão o lê no histórico, ou a ausência dele."""
    if local is None or not getattr(local, "pk", None):
        return "sem local"
    return local.nome


def _nome_do_equipamento(equipamento) -> str:
    """O equipamento como a gestão o lê no histórico, ou a ausência dele."""
    if equipamento is None or not getattr(equipamento, "pk", None):
        return "sem equipamento"
    return equipamento.nome


def _nome_da_pessoa(pessoa) -> str:
    """O morador como a gestão o lê no histórico, ou a ausência dele."""
    if pessoa is None or not getattr(pessoa, "pk", None):
        return "não informado"
    return str(pessoa)


def _rotulo(escolhas, valor, vazio: str = "não informado") -> str:
    """Como a gestão lê um valor de escolha do cadastro, ou a ausência dele.

    O valor gravado nunca aparece cru: o histórico fala a mesma língua da tela.
    """
    if not valor:
        return vazio
    try:
        return escolhas(valor).label
    except ValueError:
        return valor


def _registrar(
    demanda,
    usuario,
    tipo_evento,
    descricao: str,
    *,
    anteriores=None,
    novos=None,
    texto_para_morador: str = "",
) -> HistoricoDemanda:
    """Acrescenta um evento ao histórico. Nunca reescreve o que já existe."""
    return HistoricoDemanda.objects.create(
        demanda=demanda,
        usuario=usuario,
        tipo_evento=tipo_evento,
        descricao=descricao[:LIMITE_DA_OBSERVACAO],
        dados_anteriores=anteriores,
        dados_novos=novos,
        texto_para_morador=(texto_para_morador or "")[:LIMITE_DO_TEXTO_AO_MORADOR],
    )


@transaction.atomic
def criar_demanda(
    *,
    condominio,
    criado_por,
    criado_em=None,
    titulo: str,
    descricao: str = "",
    origem: str = OrigemDemanda.MANUAL,
    solicitante=None,
    prioridade: str = PrioridadeDemanda.NORMAL,
    responsavel=None,
    prazo=None,
    local=None,
    local_contexto: str = "",
    equipamento=None,
    tipo_problema=None,
    impacto=None,
    risco=None,
    classificacao_sugerida=None,
    area: str = AreaDemanda.OPERACIONAL,
    tipo_administrativo=None,
    visivel_para_morador=None,
    alvos=None,
    e_compra=None,
    o_que_comprar: str = "",
    quantidade: str = "",
    valor_estimado=None,
    fora_de_uso=None,
) -> Demanda:
    """Registra a demanda e nasce o primeiro evento do histórico.

    O local vem do cadastro do condomínio. ``local_contexto`` é o texto legado
    das demandas antigas: continua aceito, mas não é preenchido por ninguém.

    ``classificacao_sugerida`` guarda o que a leitura do relato propôs, com a
    origem e a confiança de cada campo. Não é o mesmo que a demanda passou a
    valer: a sugestão existe para ser comparada com a confirmação mais adiante,
    e nunca é apresentada como fato.

    ``area`` diz a que lado da operação a demanda pertence. A administrativa
    nasce oculta para o morador — se ``visivel_para_morador`` não vier dito, o
    padrão dela é o oculto, e o da operacional é o visível como sempre foi.

    Quando há ``solicitante``, a origem passa a ser o morador: quem pediu não é
    a gestão, e a procedência é consequência da escolha — não uma segunda
    pergunta.
    """
    if solicitante is not None:
        origem = OrigemDemanda.MORADOR

    if visivel_para_morador is None:
        visivel_para_morador = area != AreaDemanda.ADMINISTRATIVA

    # O relato de emergência não espera decisão: nasce urgente. É a mesma
    # leitura que decide o acionamento, e não muda mais nada da demanda.
    if acionamento.emergencia(f"{titulo} {descricao}"):
        prioridade = PrioridadeDemanda.URGENTE

    # A demanda de compra nasce marcada quando a linguagem do título ou da
    # natureza fala de compra. A marca é uma sugestão de leitura, não um
    # bloqueio: a gestão pode confirmá-la ou desfazê-la na mesma tela.
    if e_compra is None:
        e_compra = parece_compra(titulo, _rotulo(TipoProblema, tipo_problema, vazio=""))

    # A marca "fora de uso" nasce da própria leitura do relato quando ele diz que
    # algo não funciona E há equipamento ou local identificado para apontar. A
    # demanda de compra fica de fora: comprar não põe nada fora de uso. A marca é
    # sugestão, e a gestão confirma ou desfaz na mesma tela.
    if fora_de_uso is None:
        fora_de_uso = bool(
            not e_compra
            and (equipamento or local)
            and parece_fora_de_uso(f"{titulo} {descricao}")
        )
    momento_fora_de_uso = timezone.now() if fora_de_uso else None

    demanda = Demanda.objects.create(
        condominio=condominio,
        titulo=_texto(titulo),
        descricao=_texto_longo(descricao),
        origem=origem,
        area=area,
        solicitante=solicitante,
        prioridade=prioridade,
        responsavel=responsavel,
        prazo=prazo,
        proximo_passo_ate=prazo,
        local=local,
        local_contexto=_texto(local_contexto),
        equipamento=equipamento,
        tipo_problema=tipo_problema or None,
        tipo_administrativo=tipo_administrativo or None,
        impacto=impacto or None,
        risco=risco or None,
        classificacao_sugerida=classificacao_sugerida,
        visivel_para_morador=visivel_para_morador,
        e_compra=bool(e_compra),
        o_que_comprar=_texto(o_que_comprar),
        quantidade=_texto(quantidade),
        valor_estimado=valor_estimado or None,
        fora_de_uso=bool(fora_de_uso),
        fora_de_uso_desde=momento_fora_de_uso,
        criado_por=criado_por,
        criado_em=criado_em or timezone.now(),
    )
    _registrar(demanda, criado_por, TipoEventoDemanda.CRIADA, "Demanda criada")
    if alvos is not None:
        definir_alvos(demanda=demanda, alvos=alvos, usuario=criado_por)
    return demanda


# Por quanto tempo uma demanda aberta ainda pode receber um pedido novo. Passada
# a janela, o problema já não é o mesmo acontecimento e o relato merece registro
# próprio — juntá-lo seria esconder uma queixa atrás de um caso antigo.
DIAS_PARA_JUNTAR_PEDIDOS = 30


def _sem_acento(texto: str) -> str:
    """O texto em minúsculas e sem acento, para que palavras iguais se encontrem."""
    base = unicodedata.normalize("NFKD", _texto(texto).lower())
    return "".join(letra for letra in base if not unicodedata.combining(letra))


def _semelhanca(assunto: str, outro: str) -> float:
    """O quanto dois títulos se parecem, de 0 a 1.

    Serve só para desempatar pares que o local e a categoria já sustentaram: a
    semelhança do texto nunca inventa um casamento que a classificação não
    confirmou. Sem IA: é comparação de palavras, não leitura de sentido.
    """
    primeiro, segundo = _sem_acento(assunto), _sem_acento(outro)
    if not primeiro or not segundo:
        return 0.0
    return SequenceMatcher(None, primeiro, segundo).ratio()


def demandas_parecidas(
    *,
    condominio,
    local=None,
    tipo_problema=None,
    titulo: str = "",
    ignorar=None,
    dias: int = DIAS_PARA_JUNTAR_PEDIDOS,
):
    """As demandas abertas que parecem ser o mesmo problema que este relato.

    O casamento é determinístico e sem IA: mesmo condomínio, mesmo lugar e mesma
    natureza, dentro dos últimos ``dias``. Quando falta o lugar ou a categoria, a
    resposta é vazia — sem os dois não há como afirmar que é o mesmo problema. O
    título só ordena os candidatos por semelhança de palavras, para que o mais
    provável apareça primeiro.
    """
    if local is None or not tipo_problema:
        return []
    desde = timezone.now() - timedelta(days=dias)
    consulta = (
        Demanda.objects.filter(condominio=condominio)
        .abertas()
        .filter(local=local, tipo_problema=tipo_problema, criado_em__gte=desde)
    )
    if ignorar is not None:
        consulta = consulta.exclude(pk=ignorar)
    candidatas = list(consulta)
    candidatas.sort(
        key=lambda item: (-_semelhanca(titulo, item.titulo), -item.criado_em.timestamp())
    )
    return candidatas


@transaction.atomic
def agrupar_pedido(
    *, demanda: Demanda, usuario, relato: str = "", solicitante=None
) -> PedidoAgrupado:
    """Junta o relato de um novo morador a uma demanda que já está aberta.

    A demanda continua sendo uma só: o pedido não cria registro paralelo nem
    move o ciclo. O que ele faz é guardar quem pediu e o que escreveu, e deixar
    no histórico a lembrança de que a demanda passou a ser pedida por mais gente
    — sem copiar o relato interno para a linha do tempo.
    """
    pedido = PedidoAgrupado.objects.create(
        demanda=demanda,
        solicitante=solicitante,
        relato=_texto_longo(relato),
        criado_por=usuario,
    )
    _registrar(
        demanda,
        usuario,
        TipoEventoDemanda.PEDIDO_AGRUPADO,
        f"Pedido de {_nome_da_pessoa(solicitante)} juntado a esta demanda",
    )
    return pedido


@transaction.atomic
def definir_visibilidade_para_morador(*, demanda: Demanda, usuario, visivel: bool) -> Demanda:
    """Liga ou desliga a visibilidade da demanda administrativa para o morador.

    Cobrança e pessoal nunca ficam visíveis: o assunto é de escritório, e nem a
    síndica o revela. Para o resto do administrativo — renovar o seguro, por
    exemplo —, o toque decide. A operacional não passa por aqui: ela já é
    visível como sempre foi.
    """
    if demanda.tipo_administrativo in TIPOS_ADMINISTRATIVOS_SEMPRE_OCULTOS:
        raise ErroDeDemanda(
            "Este assunto nunca aparece para o morador."
        )
    if bool(visivel) != bool(demanda.visivel_para_morador):
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.EDICAO,
            "Visível para o morador" if visivel else "Oculto para o morador",
            anteriores={"visivel_para_morador": bool(demanda.visivel_para_morador)},
            novos={"visivel_para_morador": bool(visivel)},
        )
        demanda.visivel_para_morador = bool(visivel)
        demanda.save(update_fields=["visivel_para_morador", "atualizado_em"])
    return demanda


@transaction.atomic
def editar_demanda(
    *,
    demanda: Demanda,
    usuario,
    titulo: str,
    descricao: str = "",
    prioridade: str,
    responsavel=None,
    solicitante=_NAO_INFORMADO,
    prazo=None,
    proximo_passo=_NAO_INFORMADO,
    local=None,
    local_contexto=None,
    equipamento=_NAO_INFORMADO,
    tipo_problema=_NAO_INFORMADO,
    impacto=_NAO_INFORMADO,
    risco=_NAO_INFORMADO,
    area=_NAO_INFORMADO,
    tipo_administrativo=_NAO_INFORMADO,
    alvos=_NAO_INFORMADO,
    e_compra=_NAO_INFORMADO,
    o_que_comprar=_NAO_INFORMADO,
    quantidade=_NAO_INFORMADO,
    valor_estimado=_NAO_INFORMADO,
) -> Demanda:
    """Atualiza o conteúdo da demanda, guardando cada mudança que importa.

    Só o que realmente mudou vira evento — o histórico registra decisão, não o
    ato de abrir e salvar o formulário. ``local_contexto`` só é tocado quando
    vem explícito: sem isso, o texto legado das demandas antigas fica intacto.

    Equipamento e classificação seguem a mesma regra, com uma marca própria de
    ausência: quem não fala do campo não o apaga, e quem manda vazio está
    decidindo limpá-lo. A classificação que a leitura propôs não é reescrita
    aqui — o que a gestão confirma vira o valor da demanda, e é isso que muda.
    """
    titulo = _texto(titulo)
    descricao = _texto_longo(descricao)

    campos = ["atualizado_em"]

    if titulo and titulo != demanda.titulo:
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.EDICAO,
            "Título atualizado",
            anteriores={"titulo": demanda.titulo},
            novos={"titulo": titulo},
        )
        demanda.titulo = titulo
        campos.append("titulo")

    if descricao != (demanda.descricao or ""):
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.EDICAO,
            "Descrição atualizada",
            anteriores={"descricao": demanda.descricao},
            novos={"descricao": descricao},
        )
        demanda.descricao = descricao
        campos.append("descricao")

    if getattr(local, "pk", None) != demanda.local_id:
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.EDICAO,
            f"Local: {_nome_do_local(demanda.local)} → {_nome_do_local(local)}",
            anteriores={"local": str(demanda.local_id) if demanda.local_id else None},
            novos={"local": str(local.pk) if getattr(local, "pk", None) else None},
        )
        demanda.local = local
        campos.append("local")

    if (
        equipamento is not _NAO_INFORMADO
        and getattr(equipamento, "pk", None) != demanda.equipamento_id
    ):
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.EDICAO,
            f"Equipamento: {_nome_do_equipamento(demanda.equipamento)} → "
            f"{_nome_do_equipamento(equipamento)}",
            anteriores={
                "equipamento": str(demanda.equipamento_id)
                if demanda.equipamento_id
                else None
            },
            novos={
                "equipamento": str(equipamento.pk)
                if getattr(equipamento, "pk", None)
                else None
            },
        )
        demanda.equipamento = equipamento
        campos.append("equipamento")

    if local_contexto is not None:
        local_contexto = _texto(local_contexto)
        if local_contexto != (demanda.local_contexto or ""):
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.EDICAO,
                "Local atualizado",
                anteriores={"local_contexto": demanda.local_contexto},
                novos={"local_contexto": local_contexto},
            )
            demanda.local_contexto = local_contexto
            campos.append("local_contexto")

    if solicitante is not _NAO_INFORMADO:
        novo = solicitante or None
        if getattr(novo, "pk", None) != demanda.solicitante_id:
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.EDICAO,
                "Solicitante: "
                f"{_nome_da_pessoa(demanda.solicitante)} → {_nome_da_pessoa(novo)}",
                anteriores={
                    "solicitante": str(demanda.solicitante_id)
                    if demanda.solicitante_id
                    else None
                },
                novos={
                    "solicitante": str(novo.pk) if getattr(novo, "pk", None) else None
                },
            )
            demanda.solicitante = novo
            campos.append("solicitante")
        # Escolher um morador define a procedência: quem foi apontado como
        # solicitante não registrou pela gestão. A origem acompanha a escolha,
        # sem virar uma segunda pergunta.
        if novo is not None and demanda.origem != OrigemDemanda.MORADOR:
            demanda.origem = OrigemDemanda.MORADOR
            campos.append("origem")

    if tipo_problema is not _NAO_INFORMADO:
        novo = tipo_problema or None
        if novo != demanda.tipo_problema:
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.EDICAO,
                "Tipo de problema: "
                f"{_rotulo(TipoProblema, demanda.tipo_problema)} → "
                f"{_rotulo(TipoProblema, novo)}",
                anteriores={"tipo_problema": demanda.tipo_problema},
                novos={"tipo_problema": novo},
            )
            demanda.tipo_problema = novo
            campos.append("tipo_problema")

    if impacto is not _NAO_INFORMADO:
        novo = impacto or None
        if novo != demanda.impacto:
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.EDICAO,
                f"Impacto: {_rotulo(ImpactoDemanda, demanda.impacto)} → "
                f"{_rotulo(ImpactoDemanda, novo)}",
                anteriores={"impacto": demanda.impacto},
                novos={"impacto": novo},
            )
            demanda.impacto = novo
            campos.append("impacto")

    if risco is not _NAO_INFORMADO:
        novo = risco or None
        if novo != demanda.risco:
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.EDICAO,
                f"Risco: {_rotulo(RiscoDemanda, demanda.risco)} → "
                f"{_rotulo(RiscoDemanda, novo)}",
                anteriores={"risco": demanda.risco},
                novos={"risco": novo},
            )
            demanda.risco = novo
            campos.append("risco")

    if area is not _NAO_INFORMADO:
        novo = area or AreaDemanda.OPERACIONAL
        if novo != demanda.area:
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.EDICAO,
                f"Área: {AreaDemanda(demanda.area).label} → "
                f"{AreaDemanda(novo).label}",
                anteriores={"area": demanda.area},
                novos={"area": novo},
            )
            demanda.area = novo
            campos.append("area")

    if tipo_administrativo is not _NAO_INFORMADO:
        novo = tipo_administrativo or None
        if novo != demanda.tipo_administrativo:
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.EDICAO,
                "Assunto administrativo: "
                f"{_rotulo(TipoAdministrativo, demanda.tipo_administrativo)} → "
                f"{_rotulo(TipoAdministrativo, novo)}",
                anteriores={"tipo_administrativo": demanda.tipo_administrativo},
                novos={"tipo_administrativo": novo},
            )
            demanda.tipo_administrativo = novo
            campos.append("tipo_administrativo")

    if prioridade != demanda.prioridade:
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.PRIORIDADE,
            f"Prioridade: {PrioridadeDemanda(demanda.prioridade).label} → "
            f"{PrioridadeDemanda(prioridade).label}",
            anteriores={"prioridade": demanda.prioridade},
            novos={"prioridade": prioridade},
        )
        demanda.prioridade = prioridade
        campos.append("prioridade")

    if getattr(responsavel, "pk", None) != demanda.responsavel_id:
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.RESPONSAVEL,
            f"Responsável: {_nome_de(demanda.responsavel)} → {_nome_de(responsavel)}",
            anteriores={
                "responsavel": str(demanda.responsavel_id) if demanda.responsavel_id else None
            },
            novos={
                "responsavel": str(responsavel.pk)
                if getattr(responsavel, "pk", None)
                else None
            },
        )
        demanda.responsavel = responsavel
        campos.append("responsavel")

    # A data que a tela pergunta é a do próximo passo. O prazo antigo continua
    # guardado, mas espelha essa data: uma data só, dois nomes, sem divergir.
    if prazo != demanda.proximo_passo_ate:
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.PRAZO,
            f"Prazo: {_data_por_extenso(demanda.prazo)} → {_data_por_extenso(prazo)}",
            anteriores={"prazo": demanda.prazo.isoformat() if demanda.prazo else None},
            novos={"prazo": prazo.isoformat() if prazo else None},
        )
        demanda.prazo = prazo
        demanda.proximo_passo_ate = prazo
        campos.extend(["prazo", "proximo_passo_ate"])

    if proximo_passo is not _NAO_INFORMADO:
        novo_passo = _texto(proximo_passo)
        if novo_passo != demanda.proximo_passo:
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.ACOMPANHAMENTO,
                f"Esperando: {demanda.proximo_passo or 'nada definido'} → "
                f"{novo_passo or 'nada definido'}",
                anteriores={"proximo_passo": demanda.proximo_passo or None},
                novos={"proximo_passo": novo_passo or None},
            )
            demanda.proximo_passo = novo_passo
            campos.append("proximo_passo")

    if e_compra is not _NAO_INFORMADO:
        novo = bool(e_compra)
        if novo != demanda.e_compra:
            _registrar(
                demanda,
                usuario,
                TipoEventoDemanda.EDICAO,
                "É compra: " + ("sim" if novo else "não"),
                anteriores={"e_compra": demanda.e_compra},
                novos={"e_compra": novo},
            )
            demanda.e_compra = novo
            campos.append("e_compra")

    if o_que_comprar is not _NAO_INFORMADO:
        novo = _texto(o_que_comprar)
        if novo != (demanda.o_que_comprar or ""):
            demanda.o_que_comprar = novo
            campos.append("o_que_comprar")

    if quantidade is not _NAO_INFORMADO:
        novo = _texto(quantidade)
        if novo != (demanda.quantidade or ""):
            demanda.quantidade = novo
            campos.append("quantidade")

    if valor_estimado is not _NAO_INFORMADO:
        novo = valor_estimado or None
        if novo != demanda.valor_estimado:
            demanda.valor_estimado = novo
            campos.append("valor_estimado")

    demanda.save(update_fields=campos)
    if alvos is not _NAO_INFORMADO:
        definir_alvos(demanda=demanda, alvos=alvos, usuario=usuario)
    return demanda


# O ciclo do andamento de um lugar: um toque avança para o próximo, e o último
# volta ao começo. São três estados honestos, e o toque percorre os três.
CICLO_DO_ALVO = (StatusAlvo.PENDENTE, StatusAlvo.FEITO, StatusAlvo.NAO_PRECISOU)


def proximo_status_alvo(atual: str) -> str:
    """O estado seguinte do lugar, quando o ícone é tocado."""
    if atual not in CICLO_DO_ALVO:
        return StatusAlvo.PENDENTE
    return CICLO_DO_ALVO[(CICLO_DO_ALVO.index(atual) + 1) % len(CICLO_DO_ALVO)]


def _chave_do_alvo(local, equipamento):
    """A identidade de um lugar, para comparar a lista que chegou com a que há."""
    if local is not None:
        return ("local", local.pk)
    return ("equipamento", equipamento.pk)


def _sincronizar_lugar_da_demanda(demanda: Demanda) -> None:
    """Mantém o local (ou o equipamento) da demanda no primeiro alvo.

    Os campos antigos não são abandonados: eles continuam sendo o primeiro
    lugar da lista, para que tudo o que já lê a demanda — a listagem, o mapa do
    prédio, a Governança — siga funcionando sem saber que os alvos existem.
    """
    alvos = list(demanda.alvos.order_by("posicao", "criado_em"))
    if not alvos:
        return

    primeiro = alvos[0]
    campos = []
    if primeiro.local_id:
        if demanda.local_id != primeiro.local_id:
            demanda.local = primeiro.local
            campos.append("local")
        if demanda.equipamento_id is not None:
            demanda.equipamento = None
            campos.append("equipamento")
    else:
        if demanda.equipamento_id != primeiro.equipamento_id:
            demanda.equipamento = primeiro.equipamento
            campos.append("equipamento")
        # O equipamento sabe onde fica: o local vem dele, como no registro.
        local_do_equipamento = primeiro.equipamento.local
        novo_local_id = local_do_equipamento.pk if local_do_equipamento else None
        if demanda.local_id != novo_local_id:
            demanda.local = local_do_equipamento
            campos.append("local")

    if campos:
        campos.append("atualizado_em")
        demanda.save(update_fields=campos)


@transaction.atomic
def definir_alvos(*, demanda: Demanda, alvos, usuario=None) -> list:
    """Grava os lugares que a demanda alcança, sem perder o andamento deles.

    A lista recebida é a verdade: o lugar que saiu deixa de ser alvo, o que
    entrou passa a ser, e o que já estava mantém o próprio estado — trocar a
    ordem dos lugares não apaga o que já se fez. Cada item é um local ou um
    equipamento do cadastro, e o primeiro da lista vira o local (ou o
    equipamento) da demanda.
    """
    desejados = []
    vistos = set()
    for item in alvos or ():
        local = item if isinstance(item, LocalOperacional) else None
        equipamento = item if isinstance(item, Equipamento) else None
        if local is None and equipamento is None:
            continue
        chave = _chave_do_alvo(local, equipamento)
        if chave in vistos:
            continue
        vistos.add(chave)
        desejados.append((local, equipamento))

    atuais = {}
    for alvo in demanda.alvos.all():
        atuais[_chave_do_alvo(alvo.local, alvo.equipamento)] = alvo

    for chave, alvo in atuais.items():
        if chave not in vistos:
            alvo.delete()

    for posicao, (local, equipamento) in enumerate(desejados):
        chave = _chave_do_alvo(local, equipamento)
        alvo = atuais.get(chave)
        if alvo is None:
            AlvoDemanda.objects.create(
                demanda=demanda,
                local=local,
                equipamento=equipamento,
                posicao=posicao,
            )
        elif alvo.posicao != posicao:
            alvo.posicao = posicao
            alvo.save(update_fields=["posicao", "atualizado_em"])

    _sincronizar_lugar_da_demanda(demanda)
    return list(demanda.alvos.order_by("posicao", "criado_em"))


@transaction.atomic
def alterar_status_alvo(*, alvo: AlvoDemanda, usuario, novo_status: str | None = None):
    """Move o andamento de um lugar, e registra o movimento no histórico.

    Sem ``novo_status``, o toque avança para o próximo estado do ciclo — é o
    que o ícone da lista de lugares faz. O evento vai para o histórico da
    demanda: o andamento de um lugar é decisão sobre a demanda, e é ali que
    quem responde por ela vai reler. Devolve o evento, ou ``None`` se nada
    mudou.
    """
    destino = novo_status or proximo_status_alvo(alvo.status)
    if destino not in StatusAlvo.values:
        raise ErroDeDemanda("Situação de lugar inválida.")
    if destino == alvo.status:
        return None

    anterior = alvo.status
    alvo.status = destino
    alvo.save(update_fields=["status", "atualizado_em"])
    return _registrar(
        alvo.demanda,
        usuario,
        TipoEventoDemanda.ACOMPANHAMENTO,
        f"Lugar {alvo.rotulo}: {StatusAlvo(anterior).label} → "
        f"{StatusAlvo(destino).label}",
        anteriores={"alvo": str(alvo.pk), "status": anterior},
        novos={"alvo": str(alvo.pk), "status": destino},
    )


@transaction.atomic
def alterar_status(
    *,
    demanda: Demanda,
    usuario,
    novo_status: str,
    momento_conclusao=None,
    texto_para_morador: str = "",
) -> HistoricoDemanda | None:
    """Move a demanda para outra situação, ajustando as datas que a acompanham.

    Concluir registra quando; cancelar registra quando; voltar a andar limpa as
    duas. A situação e as datas nunca se contradizem — e o evento que descreve a
    mudança é do tipo certo: conclusão, cancelamento ou simples movimento.

    Devolve o evento que a mudança produziu — é ele que uma evidência anexada na
    mesma atualização acompanha —, ou ``None`` quando nada mudou.
    """
    if novo_status not in StatusDemanda.values:
        raise ErroDeDemanda("Situação inválida.")

    anterior = demanda.status
    if novo_status == anterior:
        return None

    campos = ["status", "atualizado_em"]

    if novo_status == StatusDemanda.CONCLUIDA:
        demanda.concluido_em = momento_conclusao or timezone.now()
        demanda.cancelado_em = None
        campos += ["concluido_em", "cancelado_em"]
        tipo_evento = TipoEventoDemanda.CONCLUIDA
        descricao = "Demanda concluída"
    elif novo_status == StatusDemanda.CANCELADA:
        demanda.cancelado_em = timezone.now()
        demanda.concluido_em = None
        campos += ["concluido_em", "cancelado_em"]
        tipo_evento = TipoEventoDemanda.CANCELADA
        descricao = "Demanda cancelada"
    else:
        demanda.concluido_em = None
        demanda.cancelado_em = None
        campos += ["concluido_em", "cancelado_em"]
        tipo_evento = TipoEventoDemanda.STATUS
        descricao = (
            f"Situação: {StatusDemanda(anterior).label} → "
            f"{StatusDemanda(novo_status).label}"
        )

    evento = _registrar(
        demanda,
        usuario,
        tipo_evento,
        descricao,
        anteriores={"status": anterior},
        novos={"status": novo_status},
        texto_para_morador=texto_para_morador,
    )
    demanda.status = novo_status
    demanda.save(update_fields=campos)
    # Encerrada a demanda, o que ela apontava como fora de uso volta a funcionar
    # sozinho: o desfecho é a resposta que a portaria esperava. Se outra demanda
    # aberta aponta o mesmo equipamento, ele continua na lista — a marca é de
    # cada registro, e a lista nasce do conjunto.
    if novo_status in SITUACOES_ENCERRADAS and demanda.fora_de_uso:
        demanda.fora_de_uso = False
        demanda.fora_de_uso_desde = None
        _registrar(
            demanda,
            usuario,
            TipoEventoDemanda.FORA_DE_USO,
            "Voltou a funcionar",
            anteriores={"fora_de_uso": True},
            novos={"fora_de_uso": False},
        )
        demanda.save(
            update_fields=["fora_de_uso", "fora_de_uso_desde", "atualizado_em"]
        )
    # Encerrada a demanda, o aviso "Até resolver" que ela pôs na portaria sai do
    # ar: resolvido o motivo, o recado não tem mais o que dizer.
    if novo_status in (StatusDemanda.CONCLUIDA, StatusDemanda.CANCELADA):
        from apps.portaria.services import resolver_avisos_de

        resolver_avisos_de(demanda=demanda)
    return evento


@transaction.atomic
def definir_fora_de_uso(
    *, demanda: Demanda, usuario, fora: bool, momento=None
) -> Demanda:
    """Liga ou desliga a marca "fora de uso" e registra o evento.

    Ligar aponta o equipamento ou o lugar que não pode ser usado; desligar diz
    que voltou a funcionar. O histórico guarda os dois sentidos, com quem e
    quando. Nada muda na situação da demanda.
    """
    fora = bool(fora)
    if demanda.fora_de_uso == fora:
        return demanda

    momento = momento or timezone.now()
    if fora:
        demanda.fora_de_uso = True
        demanda.fora_de_uso_desde = momento
        descricao = "Marcado como fora de uso"
    else:
        demanda.fora_de_uso = False
        demanda.fora_de_uso_desde = None
        descricao = "Voltou a funcionar"

    _registrar(
        demanda,
        usuario,
        TipoEventoDemanda.FORA_DE_USO,
        descricao,
        anteriores={"fora_de_uso": not fora},
        novos={"fora_de_uso": fora},
    )
    demanda.save(
        update_fields=["fora_de_uso", "fora_de_uso_desde", "atualizado_em"]
    )
    return demanda


@transaction.atomic
def sugerir_para_plano(demanda, *, usuario, assunto: str = "") -> HistoricoDemanda:
    """Entrega a demanda ao plano do condomínio e a tira da lista ativa.

    A marca é o que a assembleia lê — pelo assunto curto, nunca pelo texto da
    demanda. Nada é apagado: o evento do histórico guarda quem sugeriu e quando,
    e a data da sugestão fica no próprio registro, para a aba "No plano".
    """
    assunto = (assunto or "").strip()[:80] or (demanda.assunto_curto_do_plano or "")[:80]
    if not assunto:
        raise ErroDeDemanda(
            "Escreva o assunto curto que vai ao plano — sem dado de quem pediu."
        )
    momento = timezone.now()
    demanda.sugestao_para_plano = True
    demanda.assunto_do_plano = assunto
    demanda.sugerida_em = momento
    demanda.save(
        update_fields=[
            "sugestao_para_plano",
            "assunto_do_plano",
            "sugerida_em",
            "atualizado_em",
        ]
    )
    return _registrar(
        demanda,
        usuario,
        TipoEventoDemanda.PLANO,
        f"Sugerida para o plano do condomínio em "
        f"{timezone.localtime(momento).strftime('%d/%m')} por {_nome_de(usuario)}",
    )


@transaction.atomic
def voltar_do_plano(
    demanda, *, usuario=None, descricao: str = ""
) -> HistoricoDemanda | None:
    """Devolve a demanda à lista ativa, desfazendo a sugestão ao plano.

    É o caminho de "Voltar para ativas" e o que o projeto dispara quando entra
    em andamento: a demanda volta a ser conduzida pela operação, e o histórico
    registra o motivo. Uma demanda que não estava no plano não muda.
    """
    if not demanda.sugestao_para_plano:
        return None
    demanda.sugestao_para_plano = False
    demanda.sugerida_em = None
    demanda.save(update_fields=["sugestao_para_plano", "sugerida_em", "atualizado_em"])
    return _registrar(
        demanda,
        usuario,
        TipoEventoDemanda.PLANO,
        descricao
        or f"Voltou para as ativas em {timezone.localtime(timezone.now()).strftime('%d/%m')}",
    )


@transaction.atomic
def registrar_observacao(
    *, demanda: Demanda, usuario, texto: str, conclusao: bool = False
):
    """Registra o que se sabe sobre a demanda, sem mexer em nenhum campo dela.

    ``conclusao`` guarda, no próprio evento, que o relato foi lido como "feito".
    Não muda a situação: serve para a supervisão enxergar, depois, que a
    operação deu a novidade por encerrada e que a demanda está pronta para ela
    concluir. Quem move a situação continua sendo a ação de situação.
    """
    texto = _texto(texto)
    if not texto:
        raise ErroDeDemanda("Escreva a observação antes de registrar.")

    return _registrar(
        demanda,
        usuario,
        TipoEventoDemanda.OBSERVACAO,
        texto,
        novos={"conclusao": True} if conclusao else None,
    )


@transaction.atomic
def registrar_protocolo(*, demanda: Demanda, usuario, protocolo: str):
    """Guarda o número que o fornecedor deu ao chamado e o registra no histórico.

    O protocolo não é a observação: ele é um dado da demanda que passa a existir
    depois do acionamento. Gravá-lo e contá-lo são o mesmo ato — a memória da
    demanda não pode discordar do campo que a tela mostra.
    """
    protocolo = _texto(protocolo)
    if not protocolo:
        return None

    demanda.protocolo_fornecedor = protocolo[:60]
    demanda.save(update_fields=["protocolo_fornecedor", "atualizado_em"])
    return _registrar(
        demanda,
        usuario,
        TipoEventoDemanda.OBSERVACAO,
        f"Protocolo do fornecedor: {protocolo}",
    )


@transaction.atomic
def registrar_evidencia_anexada(*, demanda: Demanda, usuario):
    """Registra na memória da demanda que uma prova passou a sustentá-la.

    Existe para o caso em que a gestão anexa uma foto ou um vídeo sem escrever
    relato e sem mexer na situação: o arquivo precisa de um lugar na linha do
    tempo, e esse lugar é um evento — nunca uma imagem solta, sem quando nem
    por quem. A frase do evento é o próprio nome do tipo; repeti-la aqui seria
    guardar duas versões da mesma explicação.
    """
    return _registrar(demanda, usuario, TipoEventoDemanda.EVIDENCIA, "")


@transaction.atomic
def atualizar_acompanhamento(
    *, demanda: Demanda, usuario, **mudancas
) -> HistoricoDemanda | None:
    """Atualiza o acompanhamento operacional, sem tocar na situação.

    O acompanhamento responde outra pergunta que a situação: o que a demanda
    espera agora, qual é o próximo passo, para quando foi prometida, o que está
    travando e quem a segue de perto. Por isso nada aqui muda o ciclo — esperar
    o fornecedor não move a demanda, previsão vencida não conclui, impedimento
    resolvido não encerra.

    Só os campos que o chamador nomeia são considerados: quem não fala de um
    campo não o apaga, e quem manda vazio está decidindo limpá-lo. Só o que
    realmente mudou vira evento, e o evento guarda o antes e o depois.

    Devolve o evento produzido, ou ``None`` quando nada mudou.
    """
    anteriores, novos, frases = {}, {}, []
    campos_tocados = []

    for campo in CAMPOS_DO_ACOMPANHAMENTO:
        if campo not in mudancas:
            continue
        novo = _normalizar_do_acompanhamento(campo, mudancas[campo])
        atual = getattr(demanda, campo)
        if novo == atual:
            continue
        frases.append(
            f"{ROTULOS_DO_ACOMPANHAMENTO[campo]}: "
            f"{_valor_do_acompanhamento(campo, atual)} → "
            f"{_valor_do_acompanhamento(campo, novo)}"
        )
        anteriores[campo] = _guardado_do_acompanhamento(campo, atual)
        novos[campo] = _guardado_do_acompanhamento(campo, novo)
        setattr(demanda, campo, novo)
        campos_tocados.append(campo)

    # O próximo passo é lido em par: o nome da espera e a data andam juntos, e a
    # data espelha o prazo antigo, que segue guardado como estava. Só o que mudou
    # vira evento; reafirmar uma data já vencida também é uma decisão.
    if "proximo_passo" in mudancas or "proximo_passo_ate" in mudancas:
        passo_novo = _texto(mudancas.get("proximo_passo", demanda.proximo_passo))
        ate_novo = mudancas.get("proximo_passo_ate", demanda.proximo_passo_ate) or None
        if passo_novo != demanda.proximo_passo or ate_novo != demanda.proximo_passo_ate:
            frases.append(
                _frase_do_passo(
                    demanda.proximo_passo,
                    demanda.proximo_passo_ate,
                    passo_novo,
                    ate_novo,
                )
            )
            anteriores["proximo_passo"] = demanda.proximo_passo or None
            anteriores["proximo_passo_ate"] = _iso(demanda.proximo_passo_ate)
            novos["proximo_passo"] = passo_novo or None
            novos["proximo_passo_ate"] = _iso(ate_novo)
            demanda.proximo_passo = passo_novo
            demanda.proximo_passo_ate = ate_novo
            demanda.prazo = ate_novo
            campos_tocados.extend(["proximo_passo", "proximo_passo_ate", "prazo"])
        elif ate_novo is not None and ate_novo < timezone.localdate():
            frases.append("Data vencida mantida")

    if not frases:
        return None

    demanda.save(update_fields=[*campos_tocados, "atualizado_em"])
    return _registrar(
        demanda,
        usuario,
        TipoEventoDemanda.ACOMPANHAMENTO,
        "; ".join(frases),
        anteriores=anteriores,
        novos=novos,
    )


def _iso(valor) -> str | None:
    """A data como ela vai para o histórico, ou a ausência dela."""
    return valor.isoformat() if valor else None


def _frase_do_passo(passo_antes, ate_antes, passo_depois, ate_depois) -> str:
    """A frase do próximo passo, lida em par: passo e data juntos.

    Ex.: "Agora esperando orçamento até 06/01 (antes: retirada até 29/12)".
    """
    depois = _passo_por_extenso(passo_depois, ate_depois)
    if passo_antes or ate_antes:
        antes = _passo_por_extenso(passo_antes, ate_antes, com_verbo=False)
        return f"Agora {depois} (antes: {antes})"
    return f"Agora {depois}"


def _passo_por_extenso(passo, ate, *, com_verbo: bool = True) -> str:
    """O próximo passo em uma expressão curta: "esperando peça até 06/01"."""
    data = ate.strftime("%d/%m") if ate else "sem data"
    if passo:
        prefixo = "esperando " if com_verbo else ""
        return f"{prefixo}{passo.lower()} até {data}"
    return f"até {data}"


def _normalizar_do_acompanhamento(campo: str, valor):
    """O valor como ele deve ser guardado — vazio é ausência, nunca sujeira."""
    if campo in ("previsao", "prazo_proxima_acao"):
        return valor or None
    if campo == "responsavel_acompanhamento":
        return valor or None
    if campo == "aguardando_tipo":
        if valor not in AguardandoTipo.values:
            raise ErroDeDemanda("Tipo de espera inválido.")
        return valor
    return _texto(valor)


def _guardado_do_acompanhamento(campo: str, valor):
    """O que vai para o histórico: valor simples, sem objeto nem identificador."""
    if campo in ("previsao", "prazo_proxima_acao"):
        return valor.isoformat() if valor else None
    if campo == "responsavel_acompanhamento":
        return str(valor.pk) if getattr(valor, "pk", None) else None
    return valor if valor else None


def _valor_do_acompanhamento(campo: str, valor) -> str:
    """Um valor do acompanhamento como a gestão lê na frase do evento."""
    if campo == "aguardando_tipo":
        return _rotulo(AguardandoTipo, valor, vazio="ninguém")
    if campo == "previsao":
        return valor.strftime("%d/%m/%Y") if valor else "sem previsão"
    if campo == "prazo_proxima_acao":
        return valor.strftime("%d/%m/%Y") if valor else "sem data"
    if campo == "responsavel_acompanhamento":
        return _nome_de(valor) if valor is not None else "ninguém"
    return valor or "não informado"


def contexto_de_governanca(*, demanda: Demanda, usuario) -> dict:
    """O que a Governança já sabe sobre o local e o equipamento desta demanda.

    Contrato e garantia não são copiados para a demanda: quem responde por eles
    é a Governança, e a pergunta é feita na hora pelos vínculos que já existem —
    contrato que cobre o equipamento, contrato que cobre o local, garantia que
    cobre o equipamento. A leitura é a mesma que a tela do ativo e a do local
    usam: há uma só resposta para esta pergunta, e ela mora na Governança.

    Sem permissão de consultar contratos e garantias ali, a resposta é vazia:
    saber que existe um contrato não é informação de quem não responde por ele.

    Sobre o contrato aplicável, esta leitura acrescenta o prazo contratual: o
    SLA estruturado do contrato projetado a partir do marco da demanda. É a
    única ponte entre contrato e prazo — sem SLA no contrato, não há data, e
    nada é deduzido do texto do documento.
    """
    from apps.governanca.consultas import vigencia_dos_vinculos

    contexto = vigencia_dos_vinculos(
        usuario=usuario,
        condominio=getattr(demanda, "condominio", None),
        equipamento_id=demanda.equipamento_id,
        local_id=demanda.local_id,
    )

    base = (
        timezone.localdate(demanda.criado_em)
        if demanda.criado_em
        else timezone.localdate()
    )
    prazo_do_contrato = None
    for contrato in contexto.get("contratos", []):
        contrato["prazo_contratual"] = prazo_contratual_do_sla(
            contrato.get("sla_dias"), base
        )
        if prazo_do_contrato is None and contrato["prazo_contratual"] is not None:
            prazo_do_contrato = contrato["prazo_contratual"]

    contexto["prazo_do_contrato"] = prazo_do_contrato
    contexto["prazo_vem_do_contrato"] = bool(
        demanda.prazo and prazo_do_contrato and demanda.prazo == prazo_do_contrato
    )
    return contexto


def prazo_contratual_do_sla(sla_dias, base):
    """A data formal que o SLA do contrato projeta a partir do marco do chamado.

    O prazo contratual nasce do SLA estruturado e de nada mais: sem número no
    contrato, não há data. É a base formal de onde o prazo de uma demanda pode
    vir — nunca uma data inventada pela prioridade.
    """
    if not sla_dias:
        return None
    return base + timedelta(days=sla_dias)


@transaction.atomic
def registrar_comunicado(demanda, usuario, descricao: str) -> HistoricoDemanda:
    """Anota, na memória da demanda, que um comunicado foi gerado a partir dela.

    Este é o único evento que a demanda recebe de fora da própria operação. O
    fato pertence à comunicação, e por isso não se copia para cá o histórico
    dela: registra-se a lembrança de que existiu um comunicado, e nada mais. A
    autoridade sobre o texto oficial continua sendo a comunicação.
    """
    texto = _texto(descricao) or "Comunicado gerado para os moradores"
    return _registrar(demanda, usuario, TipoEventoDemanda.COMUNICADO, texto)


@transaction.atomic
def registrar_manutencao(demanda, usuario, descricao: str) -> HistoricoDemanda:
    """Anota, na memória da demanda, o desfecho da manutenção que nasceu dela.

    Como o comunicado, é um evento que a demanda recebe de fora da própria
    operação: o fato pertence à manutenção, e por isso não se copia para cá o
    histórico dela — registra-se a lembrança de que houve um desfecho, e nada
    mais. A autoridade sobre o serviço continua sendo o domínio de manutenções.
    """
    texto = _texto(descricao) or "A manutenção vinculada teve um desfecho"
    return _registrar(demanda, usuario, TipoEventoDemanda.MANUTENCAO, texto)


@transaction.atomic
def registrar_compra(demanda, usuario, descricao: str) -> HistoricoDemanda:
    """Anota, na memória da demanda, que uma compra foi registrada para ela.

    Como o comunicado e a manutenção, é um evento que a demanda recebe de fora
    da própria operação: o fato pertence ao estoque, e por isso não se copia o
    histórico da compra para cá — registra-se a lembrança de que ela existiu.
    A autoridade sobre a compra continua sendo o domínio de estoque.
    """
    texto = _texto(descricao) or "Compra registrada"
    return _registrar(demanda, usuario, TipoEventoDemanda.COMPRA, texto)


# Quantos dias a resposta do morador continua à vista de quem responde pelo
# condomínio. Passado esse tempo, ela já foi lida — ou não era mais notícia.
DIAS_DO_RETORNO_DO_MORADOR = 30

# O comentário do morador tem teto: é uma resposta curta, não um relato. O que
# passar disso é cortado na gravação, e não confiado ao que o navegador mandou.
LIMITE_DO_COMENTARIO_DO_MORADOR = 500


@transaction.atomic
def registrar_avaliacao_do_morador(
    *, acompanhamento: AcompanhamentoMorador, avaliacao: str, comentario: str = ""
) -> HistoricoDemanda:
    """Guarda a resposta do morador e a anota na memória da demanda.

    A avaliação é do morador, e não da operação: por isso o evento não é
    atribuído a nenhuma conta interna — a autoria está na frase, que diz quem
    respondeu. Responder não reabre a demanda nem move a situação: o que o
    morador disse fica registrado ao lado do que a operação concluiu, e as duas
    coisas não se confundem.

    Só a primeira resposta vale: o vínculo já respondido devolve ``None``, e
    nada novo é escrito.
    """
    if avaliacao not in AvaliacaoMorador.values:
        raise ErroDeDemanda("Avaliação inválida.")
    if acompanhamento.respondido:
        return None

    comentario = _texto_longo(comentario)[:LIMITE_DO_COMENTARIO_DO_MORADOR]
    acompanhamento.avaliacao = avaliacao
    acompanhamento.comentario = comentario
    acompanhamento.avaliado_em = timezone.now()
    acompanhamento.save(update_fields=["avaliacao", "comentario", "avaliado_em"])

    rotulo = AvaliacaoMorador(avaliacao).label
    texto = f"Morador avaliou: {rotulo}"
    if comentario:
        texto += f" — {comentario}"
    return _registrar(
        acompanhamento.demanda,
        None,
        TipoEventoDemanda.AVALIACAO,
        texto,
        novos={"avaliacao": avaliacao, "morador": str(acompanhamento.pessoa)},
    )


def retorno_dos_moradores(condominio, *, dias=DIAS_DO_RETORNO_DO_MORADOR) -> dict:
    """O que os moradores responderam, para quem responde pelo condomínio.

    Duas leituras da mesma fonte: as respostas "Não resolvido" recentes — o que
    ainda pode pedir uma ação — e o quanto do mês foi dado como resolvido. A
    régua é o que o morador disse, e não o que a operação concluiu: é por isso
    que a resposta fica guardada à parte da situação da demanda.
    """
    vazio = {"nao_resolvidos": [], "percentual_resolvido": None, "total_no_mes": 0}
    if condominio is None or not getattr(condominio, "pk", None):
        return vazio

    agora = timezone.now()
    recentes = (
        AcompanhamentoMorador.objects.filter(
            demanda__condominio_id=condominio.pk,
            avaliacao=AvaliacaoMorador.NAO_RESOLVIDO,
            avaliado_em__gte=agora - timedelta(days=dias),
        )
        .select_related("demanda", "pessoa")
        .order_by("-avaliado_em")
    )
    nao_resolvidos = [
        {
            "demanda_id": item.demanda_id,
            "titulo": item.demanda.titulo,
            "morador": str(item.pessoa),
            "comentario": item.comentario,
            "quando": item.avaliado_em,
        }
        for item in recentes
    ]

    inicio_do_mes = agora.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    do_mes = AcompanhamentoMorador.objects.filter(
        demanda__condominio_id=condominio.pk,
        avaliado_em__gte=inicio_do_mes,
    )
    total = do_mes.count()
    resolvidos = do_mes.filter(avaliacao=AvaliacaoMorador.RESOLVIDO).count()
    return {
        "nao_resolvidos": nao_resolvidos,
        "percentual_resolvido": round(resolvidos * 100 / total) if total else None,
        "total_no_mes": total,
    }
