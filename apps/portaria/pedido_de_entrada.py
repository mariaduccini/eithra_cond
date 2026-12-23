"""O pedido de entrada que o morador manda por e-mail.

A portaria recebe, no mesmo endereço que o condomínio usa para tudo, o recado
do morador: "autorizo a visita do João amanhã à tarde". Este módulo é quem lê
esse recado — por regras, sem chamar nenhum serviço externo — e decide onde ele
para:

* o que tem remetente cadastrado **e** marcado, autenticação conferida, nome e
  data lidos vira uma autorização de entrada da portaria, para a data pedida;
* o que ficou faltando uma dessas coisas **não** autoriza nada: vira um pedido
  "para confirmar", que o porteiro confere com o morador pelo interfone antes de
  liberar.

A leitura é conservadora de propósito. Ela só afirma o que o texto sustenta e,
quando não tem certeza, prefere pedir confirmação a liberar uma entrada que
ninguém pediu. O que não é pedido de entrada — propaganda, aviso, nota — não
passa por aqui e segue o caminho de sempre da carga histórica.

A autenticidade vem do cabeçalho ``Authentication-Results`` que o Gmail anexa à
mensagem: sem ``dkim=pass`` e um ``spf`` ou ``dmarc`` também aprovado, quem
escreveu pode não ser o dono do e-mail, e o pedido nunca autoriza sozinho.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from apps.comunidade.models import Pessoa
from apps.core.texto import normalizar, normalizar_endereco_email

from .constants import (
    HORA_DE_ABERTURA,
    HORA_DE_FECHAMENTO,
    OrigemPortaria,
    PeriodoPedidoEntrada,
    StatusAutorizacaoPortaria,
    StatusPedidoEntrada,
    TipoAcessoPortaria,
    TipoPedidoEntrada,
)
from .models import AutorizacaoPortaria, PedidoDeEntradaPorEmail
from .services import cancelar_autorizacao, registrar_esperado

# Vocabulário da leitura. Os radicais são procurados como pedaço de palavra
# normalizada, para casar "autorizo", "autorização" e "autorizou" de uma vez.
RADICAIS_DE_ENTRADA = (
    "autoriz",
    "visita",
    "visitante",
    "entrada",
    "entrar",
    "prestador",
    "tecnico",
    "entrega",
    "encomenda",
    "mudanca",
    "liberar",
    "libera",
    "convidado",
    "agendad",
    "marcad",
    "receber",
)
RADICAIS_DE_CANCELAMENTO = (
    "cancel",
    "desmarc",
    "desconsider",
    "nao vem",
    "nao vai",
    "nao precisa",
    "sem efeito",
    "deixa pra la",
)

# Por que um pedido não pôde autorizar sozinho. O mesmo texto vai para a tela do
# porteiro, para ele saber o que conferir com o morador.
MOTIVO_REMETENTE = "Remetente não cadastrado"
MOTIVO_SEM_MARCA = "E-mail sem autorização declarada pelo morador"
MOTIVO_NAO_AUTENTICADO = "E-mail não autenticado — pode ser falso"
MOTIVO_SEM_NOME = "Não foi possível ler quem vai entrar"
MOTIVO_SEM_UNIDADE = "Este morador não está ligado a nenhuma unidade"
MOTIVO_OUTRA_UNIDADE = "O pedido cita outra unidade"

# As faixas de horário de cada período. O período é rótulo humano; quem define a
# janela é a data pedida, e a faixa só a estreita quando o morador disse quando.
FAIXAS_DE_PERIODO = {
    PeriodoPedidoEntrada.MANHA: (HORA_DE_ABERTURA, 12),
    PeriodoPedidoEntrada.TARDE: (12, 18),
    PeriodoPedidoEntrada.NOITE: (18, 23),
    PeriodoPedidoEntrada.DIA_INTEIRO: (HORA_DE_ABERTURA, HORA_DE_FECHAMENTO),
}

DIAS_DA_SEMANA = {
    "segunda": 0,
    "terca": 1,
    "quarta": 2,
    "quinta": 3,
    "sexta": 4,
    "sabado": 5,
    "domingo": 6,
}

# Palavras que começam com maiúscula mas não são nome de gente: sem esta lista,
# "Autorizo" e "Visita" virariam visitantes.
PALAVRAS_QUE_NAO_SAO_NOME = frozenset(
    {
        "autorizo",
        "autoriza",
        "autorizacao",
        "visita",
        "visitas",
        "visitante",
        "entrada",
        "entrar",
        "libero",
        "libera",
        "liberar",
        "prestador",
        "tecnico",
        "entrega",
        "encomenda",
        "mudanca",
        "convidado",
        "agendado",
        "agendada",
        "para",
        "por",
        "favor",
        "obrigado",
        "obrigada",
        "bom",
        "boa",
        "dia",
        "dias",
        "amanha",
        "hoje",
        "depois",
        "manha",
        "tarde",
        "noite",
        "segunda",
        "terca",
        "quarta",
        "quinta",
        "sexta",
        "sabado",
        "domingo",
        "apto",
        "apt",
        "apartamento",
        "bloco",
        "torre",
        "casa",
        "unidade",
        "andar",
        "sala",
        "loja",
        "meu",
        "minha",
        "meus",
        "minhas",
        "nosso",
        "nossa",
        "de",
        "da",
        "do",
        "das",
        "dos",
        "com",
        "sem",
        "no",
        "na",
        "nos",
        "nas",
        "que",
        "vai",
        "vem",
        "vir",
        "chegar",
        "chega",
        "receber",
        "entre",
        "horas",
        "hora",
        "sr",
        "sra",
        "dona",
        "seu",
        "esta",
        "este",
        "esse",
        "essa",
        "portaria",
        "portao",
        "avisa",
        "avisar",
        "confirmo",
        "confirma",
        "segue",
        "sobre",
    }
)

# Nome com duas ou mais palavras capitalizadas, admitindo "de/da/do" no meio —
# "João Silva", "Maria da Conceição". Uma palavra capitalizada só não basta: o
# começo de qualquer frase começaria com maiúscula.
PADRAO_DE_NOME = re.compile(
    r"\b([A-ZÁÉÍÓÚÂÊÔÃÕÀÇ][a-záéíóúâêôãõàç]+"
    r"(?:\s+(?:d[aeo]s?\s+)?[A-ZÁÉÍÓÚÂÊÔÃÕÀÇ][a-záéíóúâêôãõàç]+)+)"
)
# Nome de uma palavra só, quando vem depois de uma preposição de gente —
# "para o Pedro", "com a Ana".
PADRAO_DE_NOME_CURTO = re.compile(
    r"\b(?:para|com|do|da)\s+[oa]?\s*([A-ZÁÉÍÓÚÂÊÔÃÕÀÇ][a-záéíóúâêôãõàç]+)"
)
PADRAO_DE_UNIDADE = re.compile(
    r"\b(?:apto|apt|apartamento|unidade|bloco|torre|casa|sala|loja)\s*[:\-]?\s*"
    r"([0-9][a-z0-9\-]{0,9})\b",
    re.IGNORECASE,
)
# Placa no padrão antigo (ABC1234) e no Mercosul (ABC1D23).
PADRAO_DE_PLACA = re.compile(r"\b([A-Z]{3}[- ]?[0-9][A-Z0-9][0-9]{2})\b")
PADRAO_DE_DATA = re.compile(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b")
PADRAO_DE_HORA = re.compile(r"\b(\d{1,2})\s*(?:h|horas|:)\b")
PADRAO_DE_VEREDITO = re.compile(r"\b(dkim|spf|dmarc)\s*=\s*([a-z]+)")


@dataclass(frozen=True)
class LeituraDoPedido:
    """O que as regras conseguiram ler do recado do morador."""

    nome: str = ""
    data: date | None = None
    periodo: str = ""
    tipo_acesso: str = TipoAcessoPortaria.VISITANTE
    placa: str = ""
    cancelamento: bool = False


# ---------------------------------------------------------------------------
# Leitura por regras
# ---------------------------------------------------------------------------


def ler_pedido(texto: str, *, hoje: date | None = None) -> LeituraDoPedido:
    """Lê o pedido do texto — nome, data, período, tipo, placa e cancelamento.

    Nada é inventado: o que o texto não disser fica vazio, e a data cai para
    hoje quando o morador não a citou.
    """
    hoje = hoje or timezone.localdate()
    lido = normalizar(texto)
    return LeituraDoPedido(
        nome=_nome(texto),
        data=_data_pedida(lido, hoje) or hoje,
        periodo=_periodo(lido),
        tipo_acesso=_tipo(lido),
        placa=_placa(texto),
        cancelamento=_e_cancelamento(lido),
    )


def _nome(texto: str) -> str:
    """O nome do visitante, do jeito que o texto o escreveu."""
    for encontrado in PADRAO_DE_NOME.finditer(texto or ""):
        candidato = " ".join(encontrado.group(1).split())
        primeira = normalizar(candidato).split()[0]
        if primeira not in PALAVRAS_QUE_NAO_SAO_NOME:
            return candidato[:180]
    curto = PADRAO_DE_NOME_CURTO.search(texto or "")
    if curto:
        candidato = curto.group(1)
        if normalizar(candidato) not in PALAVRAS_QUE_NAO_SAO_NOME:
            return candidato[:180]
    return ""


def _data_pedida(lido: str, hoje: date) -> date | None:
    """A data do pedido, pelas palavras que o morador costuma usar."""
    if "depois de amanha" in lido:
        return hoje + timedelta(days=2)
    if re.search(r"\bamanha\b", lido):
        return hoje + timedelta(days=1)
    if re.search(r"\bhoje\b", lido):
        return hoje

    encontrada = PADRAO_DE_DATA.search(lido)
    if encontrada:
        dia, mes = int(encontrada.group(1)), int(encontrada.group(2))
        ano = int(encontrada.group(3)) if encontrada.group(3) else hoje.year
        if ano < 100:
            ano += 2000
        try:
            data = date(ano, mes, dia)
        except ValueError:
            return None
        if encontrada.group(3) is None and data < hoje:
            try:
                data = data.replace(year=ano + 1)
            except ValueError:
                return data
        return data

    for nome, indice in DIAS_DA_SEMANA.items():
        if re.search(rf"\b{nome}\b", lido):
            return hoje + timedelta(days=(indice - hoje.weekday()) % 7)
    return None


def _periodo(lido: str) -> str:
    """O período do dia, quando o morador disse qual."""
    if re.search(r"\bdia inteiro\b|\bo dia todo\b|qualquer horario", lido):
        return PeriodoPedidoEntrada.DIA_INTEIRO
    hora = PADRAO_DE_HORA.search(lido)
    if hora:
        valor = int(hora.group(1))
        if valor < 12:
            return PeriodoPedidoEntrada.MANHA
        if valor < 18:
            return PeriodoPedidoEntrada.TARDE
        return PeriodoPedidoEntrada.NOITE
    if re.search(r"\bmanha\b", lido):
        return PeriodoPedidoEntrada.MANHA
    if re.search(r"\btarde\b", lido):
        return PeriodoPedidoEntrada.TARDE
    if re.search(r"\bnoite\b", lido):
        return PeriodoPedidoEntrada.NOITE
    return ""


def _tipo(lido: str) -> str:
    """O tipo de acesso, pelo vocabulário que o morador usou."""
    if _menciona(lido, ("prestador", "tecnico", "servico", "manutencao", "diarista", "eletricista", "encanador", "pintor")):
        return TipoAcessoPortaria.PRESTADOR
    if _menciona(lido, ("entrega", "encomenda", "correios", "delivery", "ifood", "mercado livre", "amazon", "shopee")):
        return TipoAcessoPortaria.DELIVERY
    if _menciona(lido, ("mudanca", "carreto", "frete")):
        return TipoAcessoPortaria.PRESTADOR
    return TipoAcessoPortaria.VISITANTE


def _placa(texto: str) -> str:
    """A placa citada no texto, quando houver."""
    encontrada = PADRAO_DE_PLACA.search((texto or "").upper())
    if not encontrada:
        return ""
    return re.sub(r"[\s\-]", "", encontrada.group(1))[:10]


def _e_cancelamento(lido: str) -> bool:
    return _menciona(lido, RADICAIS_DE_CANCELAMENTO)


def _menciona(lido: str, radicais) -> bool:
    return any(radical in lido for radical in radicais)


def _parece_pedido(texto: str, *, marcado: bool) -> bool:
    """Se a mensagem é um pedido de entrada — antes de julgar quem a mandou.

    Exige vocabulário de acesso (ou um remetente já marcado, que escreve pedidos
    sem o vocabulário de sempre) **e** um dado que a portaria use: quem entra,
    quando, ou para onde. Sem isso, "houve entrada de água" continuaria sendo uma
    ocorrência, não um pedido.
    """
    lido = normalizar(texto)
    if not lido:
        return False
    tem_entrada = _menciona(lido, RADICAIS_DE_ENTRADA)
    tem_cancelamento = _e_cancelamento(lido)
    if tem_cancelamento and (tem_entrada or marcado):
        return True
    if not (tem_entrada or marcado):
        return False
    # O remetente marcado escreve pedidos curtos, sem o vocabulário de sempre
    # ("o João vem amanhã"). Para ele vale um dado de agenda — data lida ou
    # unidade citada; um nome solto não basta, senão "segue a ata da reunião"
    # entraria como pedido.
    if tem_entrada and _nome(texto):
        return True
    return bool(
        _data_pedida(lido, timezone.localdate())
        or PADRAO_DE_UNIDADE.search(texto or "")
    )


def _veredito(authentication_results: str) -> tuple[str, str, str]:
    """Os resultados de dkim, spf e dmarc, como o Gmail anexou à mensagem."""
    valores = {"dkim": "", "spf": "", "dmarc": ""}
    for nome, valor in PADRAO_DE_VEREDITO.findall((authentication_results or "").lower()):
        if not valores.get(nome):
            valores[nome] = valor
    return valores["dkim"], valores["spf"], valores["dmarc"]


def _texto_da_mensagem(mensagem) -> str:
    """O que a leitura enxerga: assunto e corpo, um depois do outro."""
    partes = [
        getattr(mensagem, "assunto", "") or "",
        getattr(mensagem, "texto", "") or "",
    ]
    return "\n".join(parte for parte in partes if parte.strip()).strip()


# ---------------------------------------------------------------------------
# Processamento
# ---------------------------------------------------------------------------


@transaction.atomic
def processar_mensagem(*, condominio, mensagem) -> bool:
    """Se a mensagem é um pedido de entrada, registra e devolve ``True``.

    Devolve ``False`` quando não é pedido de entrada — e aí a mensagem segue o
    caminho de sempre da carga histórica. Uma mensagem nunca é tratada nos dois
    lugares: quando este módulo a assume, ela não vira item da fila de e-mail.
    """
    texto = _texto_da_mensagem(mensagem)
    if not texto:
        return False

    remetente = normalizar_endereco_email(getattr(mensagem, "remetente", ""))
    pessoa = _morador_do_remetente(remetente, condominio)
    marcado = bool(pessoa and pessoa.email_autoriza_entrada)

    if not _parece_pedido(texto, marcado=marcado):
        return False

    # Reingestão não duplica: se esta mensagem já virou pedido, nada é refeito.
    message_id = (getattr(mensagem, "message_id", "") or "").strip()
    if message_id and PedidoDeEntradaPorEmail.objects.filter(
        condominio=condominio, message_id=message_id
    ).exists():
        return True

    leitura = ler_pedido(texto)
    dkim, spf, dmarc = _veredito(getattr(mensagem, "authentication_results", ""))
    autenticado = dkim == "pass" and (spf == "pass" or dmarc == "pass")
    unidades = list(pessoa.unidades_atuais()) if pessoa else []
    citada = _unidade_citada(texto, condominio)

    pedido = PedidoDeEntradaPorEmail(
        condominio=condominio,
        message_id=message_id,
        thread_id=(getattr(mensagem, "thread_id", "") or ""),
        remetente=remetente,
        pessoa=pessoa,
        unidade=(unidades[0] if unidades else citada),
        assunto=(getattr(mensagem, "assunto", "") or ""),
        texto=texto,
        autenticado=autenticado,
        dkim=dkim,
        spf=spf,
        dmarc=dmarc,
        nome=leitura.nome,
        data_pedida=leitura.data,
        periodo=leitura.periodo,
        tipo_acesso=leitura.tipo_acesso,
        placa=leitura.placa,
        tipo=(
            TipoPedidoEntrada.CANCELAMENTO
            if leitura.cancelamento
            else TipoPedidoEntrada.ENTRADA
        ),
    )

    if leitura.cancelamento:
        _tratar_cancelamento(
            pedido=pedido,
            condominio=condominio,
            pessoa=pessoa,
            marcado=marcado,
            autenticado=autenticado,
            unidades=unidades,
            leitura=leitura,
        )
    else:
        _tratar_entrada(
            pedido=pedido,
            condominio=condominio,
            pessoa=pessoa,
            marcado=marcado,
            autenticado=autenticado,
            unidades=unidades,
            citada=citada,
            leitura=leitura,
            texto=texto,
        )

    pedido.save()
    return True


def _tratar_entrada(
    *,
    pedido,
    condominio,
    pessoa,
    marcado,
    autenticado,
    unidades,
    citada,
    leitura,
    texto,
) -> None:
    """Autoriza o que dá para autorizar; o resto vira "para confirmar"."""
    motivos = _motivos_para_confirmar(
        pessoa=pessoa,
        marcado=marcado,
        autenticado=autenticado,
        unidades=unidades,
        citada=citada,
        nome=leitura.nome,
    )
    if motivos:
        pedido.status = StatusPedidoEntrada.AGUARDANDO
        pedido.motivo = "; ".join(motivos)[:255]
        return

    pedido.autorizacao = _autorizar(
        condominio=condominio,
        pessoa=pessoa,
        unidade=unidades[0],
        leitura=leitura,
        texto=texto,
    )
    pedido.status = StatusPedidoEntrada.AUTORIZADO


def _motivos_para_confirmar(
    *, pessoa, marcado, autenticado, unidades, citada, nome
) -> list[str]:
    """O que impede o pedido de autorizar sozinho — na ordem em que se lê."""
    motivos: list[str] = []
    if pessoa is None:
        motivos.append(MOTIVO_REMETENTE)
    elif not marcado:
        motivos.append(MOTIVO_SEM_MARCA)
    if not autenticado:
        motivos.append(MOTIVO_NAO_AUTENTICADO)
    if not nome:
        motivos.append(MOTIVO_SEM_NOME)
    if pessoa is not None and not unidades:
        motivos.append(MOTIVO_SEM_UNIDADE)
    if citada is not None and {unidade.pk for unidade in unidades} != {citada.pk}:
        motivos.append(MOTIVO_OUTRA_UNIDADE)
    return list(dict.fromkeys(motivos))


def _tratar_cancelamento(
    *, pedido, condominio, pessoa, marcado, autenticado, unidades, leitura
) -> None:
    """Cancela a autorização correspondente, quando o pedido é legítimo."""
    if not (autenticado and marcado):
        pedido.status = StatusPedidoEntrada.AGUARDANDO
        motivos = []
        if pessoa is None:
            motivos.append(MOTIVO_REMETENTE)
        elif not marcado:
            motivos.append(MOTIVO_SEM_MARCA)
        if not autenticado:
            motivos.append(MOTIVO_NAO_AUTENTICADO)
        pedido.motivo = "; ".join(motivos)[:255]
        return

    alvo = (
        AutorizacaoPortaria.objects.do_condominio(condominio)
        .filter(
            origem=OrigemPortaria.EMAIL,
            status=StatusAutorizacaoPortaria.AUTORIZADO,
            inicio_previsto__date=leitura.data,
            unidade__in=unidades,
        )
        .exclude(acessos__id__isnull=False)
        .order_by("-criado_em")
        .first()
    )
    if alvo is None:
        pedido.status = StatusPedidoEntrada.CANCELADO
        pedido.motivo = "Não havia autorização por e-mail para cancelar."
        return
    cancelar_autorizacao(
        autorizacao=alvo,
        usuario=getattr(pessoa, "usuario", None),
        motivo="Cancelado pelo morador por e-mail.",
    )
    pedido.autorizacao = alvo
    pedido.status = StatusPedidoEntrada.CANCELADO


def _autorizar(
    *, condominio, pessoa, unidade, leitura, texto, usuario=None
) -> AutorizacaoPortaria:
    """Cria a autorização de entrada da unidade, para a data (e faixa) pedidas.

    ``usuario`` é quem está registrando — o porteiro, quando confirmou o pedido
    com o morador. No caminho automático ele fica vazio e a autorização aponta
    para a conta do morador, quando houver.
    """
    momento = timezone.localtime()
    hora = momento.strftime("%H:%M")
    nome_morador = str(pessoa) if pessoa is not None else ""
    inicio, fim = _janela(leitura.data, leitura.periodo)
    dados = {
        "nome": leitura.nome[:180],
        "unidade": unidade,
        "tipo_acesso": leitura.tipo_acesso,
        "autorizador_pessoa": pessoa,
        "autorizador_nome": nome_morador[:180],
        "inicio_previsto": inicio,
        "fim_previsto": fim,
        "observacao": (
            f"Autorizado por e-mail do morador {nome_morador} às {hora}.\n"
            f"Texto do pedido: {texto}"
        ),
    }
    if leitura.placa:
        dados["placa"] = leitura.placa
    if usuario is None:
        usuario = getattr(pessoa, "usuario", None)
    return registrar_esperado(
        condominio=condominio,
        usuario=usuario,
        dados=dados,
        origem=OrigemPortaria.EMAIL,
    )


@transaction.atomic
def confirmar_pedido(*, pedido, usuario) -> PedidoDeEntradaPorEmail:
    """O porteiro conferiu com o morador e confirmou: agora vira autorização.

    É o outro lado do pedido que não autorizou sozinho: quem responde pela
    guarita falou com o morador e assume a decisão. Fica registrado quem
    confirmou e quando, para que a autorização não apareça sem responsável.
    """
    if pedido.status != StatusPedidoEntrada.AGUARDANDO:
        return pedido
    if pedido.unidade_id is None and pedido.pessoa_id:
        unidades = list(pedido.pessoa.unidades_atuais())
        if unidades:
            pedido.unidade = unidades[0]
    leitura = LeituraDoPedido(
        nome=pedido.nome,
        data=pedido.data_pedida or timezone.localdate(),
        periodo=pedido.periodo,
        tipo_acesso=pedido.tipo_acesso,
        placa=pedido.placa,
    )
    pedido.autorizacao = _autorizar(
        condominio=pedido.condominio,
        pessoa=pedido.pessoa,
        unidade=pedido.unidade,
        leitura=leitura,
        texto=pedido.texto,
        usuario=usuario,
    )
    pedido.status = StatusPedidoEntrada.AUTORIZADO
    pedido.confirmado_por = usuario
    pedido.confirmado_em = timezone.localtime()
    pedido.save()
    return pedido


@transaction.atomic
def recusar_pedido(*, pedido, usuario) -> PedidoDeEntradaPorEmail:
    """O porteiro falou com o morador e o pedido não se confirma.

    Nada é autorizado: o pedido só sai da fila "para confirmar" como recusado,
    com quem decidiu e quando — assim ele não reaparece amanhã pedindo decisão
    que já foi tomada.
    """
    if pedido.status != StatusPedidoEntrada.AGUARDANDO:
        return pedido
    pedido.status = StatusPedidoEntrada.RECUSADO
    pedido.confirmado_por = usuario
    pedido.confirmado_em = timezone.localtime()
    pedido.save()
    return pedido


def _janela(dia: date, periodo: str) -> tuple[datetime, datetime]:
    """A janela de validade da autorização, no fuso local."""
    inicio_h, fim_h = FAIXAS_DE_PERIODO.get(
        periodo, (HORA_DE_ABERTURA, HORA_DE_FECHAMENTO)
    )
    inicio = timezone.make_aware(datetime.combine(dia, time(hour=inicio_h)))
    fim = timezone.make_aware(datetime.combine(dia, time(hour=fim_h)))
    return inicio, fim


def _morador_do_remetente(remetente: str, condominio):
    """A pessoa do condomínio cujo e-mail é o remetente, quando houver."""
    if not remetente:
        return None
    return (
        Pessoa.objects.do_condominio(condominio)
        .filter(email__iexact=remetente, ativa=True)
        .first()
    )


def _unidade_citada(texto: str, condominio):
    """A unidade do cadastro que o texto cita, quando o cadastro confirma uma só."""
    encontrada = PADRAO_DE_UNIDADE.search(texto or "")
    if not encontrada:
        return None
    from .interpretacao import unidade_citada

    return unidade_citada(encontrada.group(0), condominio)


__all__ = [
    "LeituraDoPedido",
    "confirmar_pedido",
    "ler_pedido",
    "processar_mensagem",
    "recusar_pedido",
]
