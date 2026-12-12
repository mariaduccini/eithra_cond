"""Constantes da capacidade transversal de comunicação.

Comunicação é o comunicado que a gestão faz ao morador — um aviso de manutenção,
uma interdição, um informativo. Não é conversa, comentário, feed nem mensagem
social: é um card visual, com autoria, modelo, público e arquivo gerado, para ser
compartilhado.

A capacidade é transversal de propósito: ela não pertence a um domínio. Demanda e
manutenção são as origens desta fase; portaria, rotinas e risco ambiental entram
depois, sem que a comunicação precise conhecer cada um deles por dentro.
"""
from django.db import models


class ModeloComunicado(models.TextChoices):
    """O tom e o desenho do card.

    Cinco modelos bastam para a gestão escolher sem pensar muito. Nenhum deles é
    um editor: o modelo decide a cor e o rótulo do card, e o texto continua sendo
    de quem escreve.
    """

    AVISO = "aviso", "Aviso"
    MANUTENCAO = "manutencao", "Manutenção"
    URGENTE = "urgente", "Urgente"
    INFORMATIVO = "informativo", "Informativo"
    ALERTA = "alerta", "Alerta"
    # Aviso programado: um evento com data e hora que afeta o uso do prédio —
    # falta d'água, elevador parado, dedetização, obra. Ele não é um tom a mais
    # no mesmo card: tem campos próprios (quando começa, quando acaba, onde e o
    # que fazer) e um ciclo de vida que a data calcula sozinha.
    AVISO_PROGRAMADO = "aviso_programado", "Aviso programado"


class TipoDeAvisoProgramado(models.TextChoices):
    """O que vai acontecer, na linguagem de quem mora no prédio.

    O tipo é o que a síndica escolhe num toque, e é dele que saem o ícone na
    tela, a sugestão do que fazer e o começo do título. Não é um campo do
    morador: ninguém precisa ler "categoria" para entender o aviso.
    """

    FALTA_DE_AGUA = "falta_de_agua", "Falta de água"
    ELEVADOR = "elevador", "Elevador parado"
    DEDETIZACAO = "dedetizacao", "Dedetização"
    OBRA = "obra", "Obra/barulho"
    ENERGIA = "energia", "Energia"
    OUTRO = "outro", "Outro"


# O ícone de cada tipo na tela. Ícone sem borda, como o resto da casa — o que
# muda de tipo para tipo é só o desenho, nunca a cor de alerta.
ICONES_DE_AVISO = {
    TipoDeAvisoProgramado.FALTA_DE_AGUA: "bx-water",
    TipoDeAvisoProgramado.ELEVADOR: "bx-buildings",
    TipoDeAvisoProgramado.DEDETIZACAO: "bx-spray-can",
    TipoDeAvisoProgramado.OBRA: "bxs-hard-hat",
    TipoDeAvisoProgramado.ENERGIA: "bx-bolt-circle",
    TipoDeAvisoProgramado.OUTRO: "bx-info-circle",
}

# A sugestão pronta do que fazer, por tipo. É ponto de partida, não texto final:
# quem escreve edita à vontade. "Outro" não sugere nada.
SUGESTOES_DE_AVISO = {
    TipoDeAvisoProgramado.FALTA_DE_AGUA: "Guarde água",
    TipoDeAvisoProgramado.ELEVADOR: "Use o elevador de serviço",
    TipoDeAvisoProgramado.DEDETIZACAO: "Libere o apartamento no horário",
    TipoDeAvisoProgramado.OBRA: "Evite barulho no horário",
    TipoDeAvisoProgramado.ENERGIA: "Desligue os equipamentos sensíveis",
    TipoDeAvisoProgramado.OUTRO: "",
}


class OrientacaoDoCard(models.TextChoices):
    """Como o card se apresenta.

    Vertical é o formato natural do celular e do WhatsApp; horizontal serve a
    quadros e telas. Duas leituras bastam, e nenhuma delas deforma o conteúdo.
    """

    VERTICAL = "vertical", "Vertical"
    HORIZONTAL = "horizontal", "Horizontal"


class PublicoComunicado(models.TextChoices):
    """A quem o comunicado se destina.

    É dado estruturado, mesmo sem canal de envio nesta fase: quem escreve diz o
    alcance agora, e o envio futuro lê isso em vez de adivinhar.
    """

    TODOS = "todos", "Todos os moradores"
    BLOCO = "bloco", "Um bloco ou torre"
    UNIDADES = "unidades", "Unidades específicas"
    EQUIPE = "equipe", "Equipe interna"


class OrigemComunicado(models.TextChoices):
    """De onde o comunicado partiu.

    A origem é referência, não cópia: a comunicação aponta para a demanda ou a
    manutenção que a motivou, e quem responde pelos dados continua sendo o
    domínio de origem. ``AVULSO`` é o comunicado que nasce sem origem.
    """

    DEMANDA = "demanda", "Demanda"
    MANUTENCAO = "manutencao", "Manutenção"
    PORTARIA = "portaria", "Portaria"
    ROTINA = "rotina", "Rotina"
    AMBIENTAL = "ambiental", "Risco ambiental"
    AVULSO = "avulso", "Sem origem"


# Origens que, nesta fase, já podem ser apontadas por uma comunicação. As demais
# existem no vocabulário para o futuro e não têm chave estrangeira ainda — usá-las
# seria prometer um vínculo que o sistema não guarda.
ORIGENS_COM_REFERENCIA = frozenset(
    {OrigemComunicado.DEMANDA, OrigemComunicado.MANUTENCAO}
)


class StatusComunicacao(models.TextChoices):
    """Onde está a comunicação.

    Rascunho é a comunicação escrita e ainda sem card; pronta é a que já tem a
    imagem gerada e guardada. Não existe "enviada" nesta fase — o envio por canal
    externo é etapa posterior.
    """

    RASCUNHO = "rascunho", "Rascunho"
    PRONTA = "pronta", "Pronta"


class TipoEventoComunicacao(models.TextChoices):
    """O que aconteceu com a comunicação, na memória dela.

    São fatos da própria comunicação — criada, revisada, imagem gerada —, e não
    do domínio que a originou. Por isso vivem aqui, em histórico próprio.
    """

    CRIADA = "criada", "Comunicado criado"
    EDITADA = "editada", "Comunicado revisado"
    IMAGEM_GERADA = "imagem_gerada", "Imagem gerada"
    COMPARTILHADA = "compartilhada", "Compartilhado"


# O que o arquivo gerado é, no banco e na borda. O card sai sempre em PNG.
MIMES_DE_COMUNICADO = ("image/png",)

# Limites de texto do card. Existem para a arte continuar legível: texto que não
# cabe vira arte ilegível, e arte ilegível não comunica nada.
LIMITE_DO_TITULO = 120
LIMITE_DA_MENSAGEM = 600
LIMITE_DO_LOCAL = 150
LIMITE_DO_PUBLICO = 200
LIMITE_DAS_AREAS = 200
LIMITE_DO_QUE_FAZER = 200


# Como um serviço vira um aviso: a pista está no que a manutenção descreve. É
# uma leitura de conveniência — quem escreve confirma ou troca o tipo na tela.
PALAVRAS_POR_TIPO = {
    TipoDeAvisoProgramado.FALTA_DE_AGUA: ("água", "agua", "bomba", "hidrô", "hidro", "reservat"),
    TipoDeAvisoProgramado.ELEVADOR: ("elevador",),
    TipoDeAvisoProgramado.DEDETIZACAO: ("dedetiz", "praga", "desinset", "cupim"),
    TipoDeAvisoProgramado.OBRA: ("obra", "reforma", "barulho"),
    TipoDeAvisoProgramado.ENERGIA: ("energ", "gerador", "elétric", "eletric", "luz"),
}

# A abreviação de cada dia da semana, de segunda a domingo — a leitura curta que
# cabe no título do aviso e na linha de data do card.
DIAS_DA_SEMANA_CURTOS = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")


def tipo_do_aviso_pela_descricao(texto: str) -> str:
    """O tipo de aviso mais provável a partir do que a manutenção descreve."""
    alvo = (texto or "").lower()
    for tipo, palavras in PALAVRAS_POR_TIPO.items():
        if any(palavra in alvo for palavra in palavras):
            return tipo
    return TipoDeAvisoProgramado.OUTRO


def hora_curta(momento) -> str:
    """A hora como o morador lê: "8h" e "8h30", sem zero à toa."""
    if momento is None:
        return ""
    if momento.minute:
        return f"{momento.hour}h{momento.minute:02d}"
    return f"{momento.hour}h"


def descrever_periodo(inicio, fim) -> str:
    """O quando do evento na leitura curta: "qui, 05/12, 8h às 12h"."""
    if inicio is None:
        return ""
    texto = (
        f"{DIAS_DA_SEMANA_CURTOS[inicio.weekday()]}, "
        f"{inicio:%d/%m}, {hora_curta(inicio)}"
    )
    if fim is not None:
        texto += f" às {hora_curta(fim)}"
    return texto


def montar_titulo_do_aviso(tipo, inicio, fim) -> str:
    """O título que a síndica vê pronto: o que acontece e quando, editável."""
    try:
        rotulo = TipoDeAvisoProgramado(tipo).label if tipo else "Aviso programado"
    except (ValueError, TypeError):
        rotulo = "Aviso programado"
    periodo = descrever_periodo(inicio, fim)
    return f"{rotulo} · {periodo}" if periodo else rotulo


# -- O comunicado no modelo do prédio ------------------------------------------
#
# O "modelo do prédio" é o comunicado que a síndica já usa fora do sistema: a
# página A4 de fundo marrom-escuro, pílula âmbar e blocos. Ele convive com o
# card antigo ("simples"): os comunicados antigos continuam saindo pelo desenho
# de sempre, e os novos nascem no modelo do prédio.


class LayoutComunicado(models.TextChoices):
    """Qual oficina desenha o comunicado.

    ``PREDIO`` é o desenho novo, montado pelo texto; ``SIMPLES`` é o card de
    sempre, mantido para os comunicados que já existiam.
    """

    PREDIO = "predio", "Modelo do prédio"
    SIMPLES = "simples", "Simples"


class TomDoSelo(models.TextChoices):
    """A cor do selo do assunto, e o que ele diz sem precisar ler."""

    PADRAO = "padrao", "Âmbar"
    RESOLVIDO = "resolvido", "Resolvido (verde)"
    URGENTE = "urgente", "Urgente (vermelho)"


class EstiloDeFechamento(models.TextChoices):
    """Como o fechamento aparece: pílula âmbar ou frase em destaque."""

    PILULA = "pilula", "Pílula âmbar"
    FRASE = "frase", "Frase em destaque"


# O catálogo fixo de ícones: o nome em português que a gestão escolhe e o glifo
# da fonte boxicons que o desenha. É lista fechada de propósito — um ícone fora
# dela vira o ícone padrão, e nunca um desenho quebrado.
CATALOGO_ICONES = {
    "megafone": "\uee1c",
    "aviso": "\uee5a",
    "predio": "\uecf6",
    "elevador": "\uecf4",
    "academia": "\uecc0",
    "agua": "\uec94",
    "gota": "\ued98",
    "garrafa": "\uef02",
    "vento": "\ued4a",
    "salitre": "\ued4d",
    "alerta": "\ueda4",
    "check": "\ued31",
    "info": "\uedf4",
    "ferramenta": "\uef05",
    "chave": "\uedfa",
    "limpeza": "\uecf0",
    "balde": "\ued72",
    "calendario": "\ued00",
    "relogio": "\ueec7",
    "moedas": "\ued53",
    "escudo": "\ueea2",
    "piscina": "\ueeb2",
    "portao": "\ueed1",
    "carro": "\ued13",
    "garagem": "\ued1f",
    "lixo": "\ueed4",
    "energia": "\uecd1",
    "fogo": "\uedc6",
    "seguranca": "\uedc2",
    "camera": "\ued29",
    "pessoas": "\uedd6",
    "porta": "\ued8f",
    "obra": "\uef2a",
    "inseto": "\uecf2",
    "dedetizacao": "\ueeb4",
    "encomenda": "\uee5d",
    "festa": "\uec92",
    "barulho": "\ueef7",
    "ajardinamento": "\uec98",
    "arvore": "\ueed6",
    "temperatura": "\ueec6",
    "lampada": "\uecf7",
    "tomada": "\uee78",
    "presente": "\uedd2",
    "balao": "\ueb60",
}

# O ícone que substitui qualquer nome fora do catálogo.
ICONE_PADRAO = "megafone"

# Limites dos blocos do modelo do prédio. Existem para o texto caber no desenho:
# o que passa do limite é recusado no formulário, com o nome do bloco.
LIMITE_DO_SELO = 40
LIMITE_DO_BLOCO_DE_APOIO = 240
LIMITE_DO_TITULO_DA_LISTA = 60
LIMITE_DO_ITEM_DA_LISTA = 45
LIMITE_DA_NOTA = 200
LIMITE_DO_FECHAMENTO = 120
LIMITE_DA_MENSAGEM_DO_PREDIO = 260
MAXIMO_DE_ITENS_NA_LISTA = 3


def icone_valido(nome: str | None) -> bool:
    """Diz se o nome é um dos ícones do catálogo."""
    return (nome or "") in CATALOGO_ICONES


def icone_do_catalogo(nome: str | None) -> str:
    """O nome do ícone, trocado pelo padrão quando não está no catálogo."""
    return nome if icone_valido(nome) else ICONE_PADRAO


def glifo_do_icone(nome: str | None) -> str:
    """O glifo da fonte para um nome de ícone, com o padrão como rede."""
    return CATALOGO_ICONES[icone_do_catalogo(nome)]
