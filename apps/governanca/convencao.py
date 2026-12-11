"""A convenção e o regimento aplicados: quem aprova, como se convoca e o que pesa.

A convenção e o regimento não são texto decorativo num PDF: são regras que o
sistema aplica e sempre cita. Este módulo é o único lugar onde elas viram
decisão — a alçada de uma despesa, o checklist de uma convocação, quem pode
votar, quantas procurações alguém acumula e quanto pesa uma infração.

Três decisões governam o arquivo:

- **O que é número mora no cadastro, não no código.** O limite do conselho, a
  antecedência da convocação e o quórum vêm de ``RegrasDaConvencao`` — um por
  condomínio —, porque a convenção muda de prédio para prédio e por emenda.
- **Nada é bloqueado.** O sistema avisa e registra. Uma despesa acima da alçada
  ganha chip e entra na assembleia; nunca é recusada. O motor determinístico
  protege o sistema, mas não limita o raciocínio de quem decide.
- **Toda leitura diz o artigo.** Cada regra aplicada carrega a sua origem (Art.
  6, Regimento item 10), para a tela e a ata nunca citarem uma regra órfã.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from apps.condominios.constants import PAPEIS_DE_GESTAO

from .constants import (
    COTAS_DA_MULTA,
    COTAS_OBRA_SEM_AUTORIZACAO,
    GRAVIDADE_SUGERIDA,
    AlcadaDaDespesa,
    GravidadeDaOcorrencia,
    ItemDoRegimento,
    MedidaDaOcorrencia,
)

ZERO = Decimal("0")
CENTAVO = Decimal("0.01")

# Quantos meses a reincidência olha para trás ao sugerir a medida.
MESES_DE_REINCIDENCIA = 12
DIAS_DE_REINCIDENCIA = 365

# A segunda convocação acontece meia hora depois da primeira, com qualquer
# número de presentes — Art. 5 §4º.
MINUTOS_DA_SEGUNDA_CONVOCACAO = 30


# -- Alçada de aprovação --------------------------------------------------------


def limite_do_conselho(condominio) -> Decimal:
    """O limite do conselho em reais, lido da convenção do condomínio.

    É o percentual sobre a arrecadação ordinária mensal. Sem convenção
    cadastrada, o limite é zero — e todo gasto sobe para a assembleia, que é o
    lado seguro de errar.
    """
    regras = getattr(condominio, "regras_da_convencao", None)
    if regras is None:
        return ZERO
    return regras.limite_em_reais


def alcada(condominio, valor, *, necessario: bool = False) -> str:
    """Diz quem aprova o gasto, do valor mais baixo ao mais alto.

    Até o limite da convenção, quem responde é a síndica quando o gasto é
    necessário, e o conselho quando é extraordinário. Acima do limite, só a
    assembleia aprova. Devolve o valor de ``AlcadaDaDespesa``.
    """
    numero = ZERO if valor is None else Decimal(str(valor))
    if numero > limite_do_conselho(condominio):
        return AlcadaDaDespesa.ASSEMBLEIA
    if necessario:
        return AlcadaDaDespesa.SINDICA
    return AlcadaDaDespesa.CONSELHO


@dataclass(frozen=True)
class Aprovacao:
    """Como um gasto se aprova, pronto para a tela mostrar o chip."""

    alcada: str
    chip: str
    artigo: str
    precisa_ratificar: bool = False
    registra_conselho: bool = False


def aprovacao_de_despesa(
    condominio, valor, *, urgente: bool = False, extraordinaria: bool = False
) -> Aprovacao:
    """Lê a alçada de um gasto e devolve o chip correspondente.

    Acima do limite, a assembleia precisa aprovar; se o gasto é necessário e
    urgente, a síndica pode tocar e o item entra sozinho em "Para ratificar".
    Abaixo do limite, o gasto extraordinário pede o registro da aprovação do
    conselho. Gasto necessário abaixo do limite não gera chip: é do dia a dia.
    """
    quem_aprova = alcada(condominio, valor, necessario=urgente)
    if quem_aprova == AlcadaDaDespesa.ASSEMBLEIA:
        if urgente:
            return Aprovacao(
                AlcadaDaDespesa.ASSEMBLEIA,
                "Urgente: dar ciência e ratificar em assembleia",
                "Art. 6 §2º",
                precisa_ratificar=True,
            )
        return Aprovacao(
            AlcadaDaDespesa.ASSEMBLEIA,
            "Precisa de assembleia (Art. 6 §2º)",
            "Art. 6 §2º",
        )
    if extraordinaria:
        return Aprovacao(
            AlcadaDaDespesa.CONSELHO,
            "Aprovação do conselho",
            "Art. 6 §1º",
            registra_conselho=True,
        )
    return Aprovacao(AlcadaDaDespesa.SINDICA, "", "")


# O que faz um gasto ser necessário: conserto, segurança, coisa que parou. É
# leitura de texto, não decisão: o que casa aqui vira lembrete na tela.
PALAVRAS_DE_NECESSARIO = (
    "corretiv",
    "seguran",
    "incendio",
    "avcb",
    "vazament",
    "elevador",
    "eletric",
    "hidraul",
    "estrutur",
    "infiltra",
    "bomba",
    "gerador",
    "urgente",
    "quebr",
    "parou",
    "risco",
)


def despesa_necessaria(demanda) -> bool:
    """Lê se o gasto da demanda é necessário (conserto, segurança) ou melhoria."""
    texto = _sem_acento(
        f"{demanda.titulo} {demanda.descricao} {demanda.tipo_problema or ''}"
    ).lower()
    return any(palavra in texto for palavra in PALAVRAS_DE_NECESSARIO)


@dataclass(frozen=True)
class LembreteDeAlcada:
    """O que a convenção lembra sobre um gasto — nunca o que ela proíbe."""

    nivel: str  # "sindica" | "conselho" | "assembleia"
    texto: str
    tom: str  # "secondary" | "warning"
    limite: Decimal


def lembrete_de_alcada(condominio, valor, *, necessario: bool) -> LembreteDeAlcada:
    """Diz, em uma frase, quem a convenção pede que aprove o gasto.

    É lembrete, não bloqueio: o sistema mostra o artigo e deixa decidir.
    """
    limite = limite_do_conselho(condominio)
    quem = alcada(condominio, valor, necessario=necessario)
    limite_txt = (
        f"R$ {limite:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    )
    if quem == AlcadaDaDespesa.ASSEMBLEIA:
        return LembreteDeAlcada(
            "assembleia",
            f"Acima de {limite_txt} a convenção pede assembleia (Art. 6 §2º). "
            "Se for necessário e urgente, pode contratar e ratificar depois.",
            "warning",
            limite,
        )
    if quem == AlcadaDaDespesa.CONSELHO:
        return LembreteDeAlcada(
            "conselho",
            f"Pela convenção, o conselho aprova gastos de melhoria até {limite_txt} (Art. 6 §1º).",
            "warning",
            limite,
        )
    return LembreteDeAlcada(
        "sindica", "Dentro da sua alçada (Art. 6).", "secondary", limite
    )


def aprovacao_do_projeto(projeto) -> Aprovacao:
    """A aprovação que um projeto pede, a partir do valor que ele carrega.

    O valor é o que ainda falta pagar. Um projeto crítico é urgente: se passar
    do limite, entra para ratificação em vez de travar a obra.
    """
    from .constants import ClasseProjeto

    valor = max(ZERO, projeto.previsto_total - projeto.contratado_total)
    urgente = projeto.classe in (ClasseProjeto.CRITICA, ClasseProjeto.NECESSARIA)
    return aprovacao_de_despesa(projeto.condominio, valor, urgente=urgente)


def projetos_para_ratificar(condominio) -> list[dict]:
    """Os projetos urgentes acima do limite, que a assembleia precisa ratificar.

    Nem toda obra acima do limite trava: a que é crítica ou necessária a
    síndica toca, dá ciência e leva para ratificação. É esta lista que alimenta
    a seção "Para ratificar" sem que ninguém precise marcá-la à mão.
    """
    from .constants import ClasseProjeto

    from .models import Projeto

    itens = []
    for projeto in (
        Projeto.objects.do_condominio(condominio).ativos().filter(
            classe__in=(ClasseProjeto.CRITICA, ClasseProjeto.NECESSARIA)
        )
    ):
        aprov = aprovacao_do_projeto(projeto)
        if aprov.precisa_ratificar:
            itens.append(
                {
                    "projeto": projeto,
                    "valor": max(ZERO, projeto.previsto_total - projeto.contratado_total),
                    "chip": aprov.chip,
                    "artigo": aprov.artigo,
                }
            )
    return itens


# -- Convocação e quórum --------------------------------------------------------


# Os passos da convocação, na ordem. Todos têm a mesma data mínima: a
# antecedência conta da reunião para trás.
PASSOS_DA_CONVOCACAO = (
    ("edital", "Edital enviado"),
    ("quadro", "Aviso no quadro"),
    ("pauta", "Pauta definida"),
)


@dataclass(frozen=True)
class PassoDaConvocacao:
    """Um passo da convocação, com a data mínima e o atraso, se houver."""

    chave: str
    titulo: str
    data_minima: date
    data: date | None
    atrasado: bool


def checklist_da_convocacao(regras, data_reuniao, datas=None) -> list[PassoDaConvocacao]:
    """O checklist da convocação, com a data mínima de cada passo.

    O edital, o aviso no quadro e a pauta precisam estar prontos com a
    antecedência da convenção — daí a data mínima. Um passo feito depois dessa
    data fica atrasado e aparece em vermelho; um passo ainda não feito aparece
    sem data, esperando.
    """
    datas = datas or {}
    minimo = data_reuniao - timedelta(days=regras.antecedencia_convocacao_dias)
    return [
        PassoDaConvocacao(
            chave=chave,
            titulo=titulo,
            data_minima=minimo,
            data=datas.get(chave),
            atrasado=bool(datas.get(chave) and datas[chave] > minimo),
        )
        for chave, titulo in PASSOS_DA_CONVOCACAO
    ]


def segunda_convocacao(data_reuniao, hora_reuniao: time) -> datetime:
    """O momento da segunda convocação: meia hora depois, com qualquer número."""
    return datetime.combine(data_reuniao, hora_reuniao) + timedelta(
        minutes=MINUTOS_DA_SEGUNDA_CONVOCACAO
    )


def minimo_para_quorum(regras, aptos: int) -> int:
    """Quantas unidades precisam estar presentes na primeira convocação.

    É a fração da convenção sobre as unidades aptas a votar, arredondada para
    cima: quórum é um piso, e meio voto não existe.
    """
    if aptos <= 0:
        return 0
    exato = Decimal(aptos) * Decimal(regras.quorum_primeira_convocacao)
    return int(exato.to_integral_value(rounding=ROUND_CEILING))


def quorum_atingido(regras, presentes: int, aptos: int) -> bool:
    """Diz se a primeira convocação já tem quórum."""
    return presentes >= minimo_para_quorum(regras, aptos)


# -- Aptos a votar, atrasos e procurações --------------------------------------


@dataclass(frozen=True)
class AptoAVotar:
    """Uma unidade na lista de presença, com o direito de voto já lido."""

    unidade: object
    vota: bool
    motivo: str


def unidades_aptas(condominio) -> list[AptoAVotar]:
    """As unidades ativas do condomínio, com quem vota e quem não vota.

    A unidade em atraso não vota — a convenção diz (Art. 5 §6º) —, mas o valor
    devido nunca entra aqui: a tela de apresentação mostra só o direito, não a
    dívida.
    """
    from apps.comunidade.models import Unidade

    regras = getattr(condominio, "regras_da_convencao", None)
    inadimplente_vota = bool(regras and regras.inadimplente_vota)
    em_atraso = set(
        condominio.unidades_em_atraso.values_list("unidade_id", flat=True)
    )
    aptos = []
    for unidade in Unidade.objects.do_condominio(condominio).ativas():
        deve = unidade.pk in em_atraso
        vota = inadimplente_vota or not deve
        aptos.append(
            AptoAVotar(
                unidade=unidade,
                vota=vota,
                motivo="Em atraso" if deve and not vota else "",
            )
        )
    return aptos


def procurador_responde_pela_gestao(procurador, condominio) -> bool:
    """Diz se o procurador é síndica ou administradora deste condomínio.

    Quem responde pela gestão não acumula voto por procuração. O papel mora no
    vínculo com o condomínio; a pessoa chega nele pela conta ligada ao cadastro.
    """
    from apps.condominios.models import AcessoUsuarioCondominio

    if procurador is None or procurador.usuario_id is None:
        return False
    return AcessoUsuarioCondominio.objects.filter(
        condominio=condominio,
        usuario_id=procurador.usuario_id,
        papel__in=PAPEIS_DE_GESTAO,
        ativo=True,
    ).exists()


def validar_procuracao(regras, outorgante, procurador, *, quantas_recebidas: int) -> str:
    """Recusa a procuração que a convenção não permite, ou devolve vazio.

    São duas recusas: o procurador que já acumula o máximo de procurações
    (Art. 7) e o que responde pela gestão. A recusa é do domínio, no ato de
    registrar — a tela apenas repete o motivo.
    """
    if procurador is None or outorgante is None:
        return "Escolha quem outorga e quem procura."
    if outorgante.pk == procurador.pk:
        return "Ninguém pode ser procurador de si mesmo."
    if quantas_recebidas >= regras.procuracoes_por_pessoa:
        return "Esta pessoa já recebeu o máximo de procurações da convenção (Art. 7)."
    if procurador_responde_pela_gestao(procurador, regras.condominio):
        return "Quem responde pela gestão não pode votar por procuração (Art. 7)."
    return ""


# -- Ocorrências e multas -------------------------------------------------------


def cota_da_unidade(condominio, unidade) -> Decimal | None:
    """A taxa ordinária da unidade — a cota sobre a qual a multa é calculada.

    É a fração ideal aplicada à arrecadação ordinária mensal. Sem fração
    conhecida, não há cota: o sistema sugere a medida e deixa o valor para a
    síndica, em vez de ratear por um número que ninguém confirmou.
    """
    fracao = getattr(unidade, "fracao_ideal", None)
    base = getattr(condominio, "arrecadacao_ordinaria_mensal", None)
    if fracao is None or base is None:
        return None
    return (Decimal(base) * Decimal(fracao)).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def gravidade_sugerida(item: str) -> str:
    """A gravidade que o item do regimento costuma ter."""
    return GRAVIDADE_SUGERIDA.get(item, GravidadeDaOcorrencia.LEVE)


def cotas_da_multa(item: str, gravidade: str) -> Decimal:
    """Quantas cotas a multa integral vale, dadas a infração e a gravidade.

    A obra sem autorização que compromete a estrutura pesa mais que qualquer
    gravidade: cinco cotas.
    """
    if item == ItemDoRegimento.OBRA_SEM_AUTORIZACAO:
        return COTAS_OBRA_SEM_AUTORIZACAO
    return COTAS_DA_MULTA.get(gravidade, COTAS_DA_MULTA[GravidadeDaOcorrencia.LEVE])


@dataclass(frozen=True)
class SugestaoDeMedida:
    """O que o sistema sugere aplicar, a partir da reincidência."""

    ordem: int
    medida: str
    titulo: str
    cotas: Decimal
    valor: Decimal | None
    artigo: str


def sugerir_medida(
    condominio, unidade, item: str, gravidade: str, *, data_ocorrencia: date | None = None
) -> SugestaoDeMedida:
    """Sugere advertência ou multa pela reincidência em doze meses.

    A primeira vez é advertência por escrito; a segunda, metade da multa; da
    terceira em diante, a multa integral. O sistema só sugere — a síndica
    confirma, sempre depois de consultar o conselho.
    """
    from .models import OcorrenciaRegimento

    referencia = data_ocorrencia or date.today()
    inicio = referencia - timedelta(days=DIAS_DE_REINCIDENCIA)
    anteriores = (
        OcorrenciaRegimento.objects.filter(
            condominio=condominio,
            unidade=unidade,
            item=item,
            data__gte=inicio,
            data__lt=referencia,
        ).count()
    )
    ordem = anteriores + 1
    integral = cotas_da_multa(item, gravidade)
    if ordem == 1:
        medida = MedidaDaOcorrencia.ADVERTENCIA
        cotas = ZERO
    elif ordem == 2:
        medida = MedidaDaOcorrencia.MULTA_PARCIAL
        cotas = (integral / Decimal("2")).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    else:
        medida = MedidaDaOcorrencia.MULTA_INTEGRAL
        cotas = integral

    cota = cota_da_unidade(condominio, unidade)
    valor = (cotas * cota).quantize(CENTAVO, rounding=ROUND_HALF_UP) if cota is not None else None
    titulos = {
        MedidaDaOcorrencia.ADVERTENCIA: "Advertência por escrito",
        MedidaDaOcorrencia.MULTA_PARCIAL: "Multa de metade",
        MedidaDaOcorrencia.MULTA_INTEGRAL: "Multa integral",
    }
    return SugestaoDeMedida(
        ordem=ordem,
        medida=medida,
        titulo=titulos[medida],
        cotas=cotas,
        valor=valor,
        artigo="Regimento — reincidência em 12 meses",
    )


def texto_da_notificacao(
    regras, ocorrencia, *, hoje: date | None = None
) -> str:
    """O texto da advertência ou da notificação de multa, pronto para enviar.

    Cita o item do regimento, a data da ocorrência e o prazo de recurso da
    convenção — o que a pessoa precisa saber para se defender.
    """
    referencia = hoje or date.today()
    prazo = referencia + timedelta(days=regras.recurso_multa_dias)
    item = ItemDoRegimento(ocorrencia.item).label
    return (
        f"Comunicamos a ocorrência registrada em {ocorrencia.data:%d/%m/%Y} "
        f"referente a {item.lower()}, conforme o regimento interno. "
        f"Caso queira recorrer, o prazo é de {regras.recurso_multa_dias} dias, "
        f"até {prazo:%d/%m/%Y}."
    )


def descreve_item(item: str) -> str:
    """O rótulo humano de um item do regimento."""
    try:
        return ItemDoRegimento(item).label
    except ValueError:
        return item


# -- Consulta ---------------------------------------------------------------

# As regras mais pedidas, em linguagem simples, cada uma com o artigo. É a
# fonte da página "Regras do prédio" e da função ``regras_sobre``.
REGRAS_DO_PREDITO = (
    {
        "termos": ("barulho", "silencio", "silêncio", "som", "festa", "ruido", "ruído"),
        "titulo": "Silêncio e barulho",
        "texto": "Das 22h às 8h, evite barulho que incomode os vizinhos.",
        "artigo": "Regimento, item 10",
    },
    {
        "termos": ("mudanca", "mudança", "mudanca", "caminhao", "caminhão"),
        "titulo": "Mudanças",
        "texto": "Mudanças podem acontecer das 8h às 18h.",
        "artigo": "Regimento, item 15",
    },
    {
        "termos": ("lixo", "entulho", "coleta"),
        "titulo": "Descarte de lixo",
        "texto": "O lixo deve ser deixado na área de descarte, nunca em área comum.",
        "artigo": "Regimento, itens próprios",
    },
    {
        "termos": ("animal", "pet", "cachorro", "gato"),
        "titulo": "Animais de estimação",
        "texto": "Animais podem circular com o tutor e coleira, respeitando o silêncio e as áreas comuns.",
        "artigo": "Regimento, itens próprios",
    },
    {
        "termos": ("piscina", "banho", "traje"),
        "titulo": "Uso da área social e da piscina",
        "texto": "Traje de banho é de uso restrito à piscina, não à área social.",
        "artigo": "Regimento, itens próprios",
    },
    {
        "termos": ("obra", "reforma", "autorizacao", "autorização"),
        "titulo": "Obras e reformas",
        "texto": "Toda obra precisa de autorização da gestão e respeita o horário permitido.",
        "artigo": "Regimento, itens próprios",
    },
    {
        "termos": ("comercial", "uso nao residencial", "uso não residencial", "loja", "negocio", "negócio"),
        "titulo": "Uso das unidades",
        "texto": "A unidade é residencial; uso comercial depende do que a convenção permite.",
        "artigo": "Convenção — destinação das unidades",
    },
    {
        "termos": ("assembleia", "votacao", "votação", "quorum", "quórum"),
        "titulo": "Assembleias",
        "texto": "A convocação chega com antecedência e a primeira chamada exige quórum; 30 minutos depois, vale o número presente.",
        "artigo": "Art. 5",
    },
    {
        "termos": ("procuracao", "procuração", "procurador", "voto"),
        "titulo": "Procurações",
        "texto": "Cada pessoa representa no máximo três unidades, e quem responde pela gestão não vota por procuração.",
        "artigo": "Art. 7",
    },
    {
        "termos": ("aprovacao", "aprovação", "despesa", "gasto", "limite", "conselho"),
        "titulo": "Quem aprova os gastos",
        "texto": "O conselho aprova a despesa extraordinária até o limite da convenção; acima disso, a assembleia decide.",
        "artigo": "Art. 6",
    },
    {
        "termos": ("multa", "advertencia", "advertência", "recurso", "infração", "infracao"),
        "titulo": "Advertências e multas",
        "texto": "A reincidência em doze meses agrava a medida, e cabe recurso no prazo da convenção.",
        "artigo": "Convenção e regimento",
    },
)


def regras_sobre(termo: str) -> tuple[dict, ...]:
    """As regras do prédio que respondem a um termo, em linguagem simples.

    Cada regra traz o artigo de onde veio. É a leitura usada pela página "Regras
    do prédio" e a que o "Pergunte ao prédio" consulta antes de responder —
    texto institucional, nunca dado de morador.
    """
    alvo = _sem_acento((termo or "").strip().lower())
    if not alvo:
        return tuple(REGRAS_DO_PREDITO)
    encontradas = []
    for regra in REGRAS_DO_PREDITO:
        base = " ".join(
            [_sem_acento(regra["titulo"].lower()), _sem_acento(regra["texto"].lower())]
        )
        termos = tuple(_sem_acento(t) for t in regra["termos"])
        if alvo in base or any(alvo in t or t in alvo for t in termos):
            encontradas.append(regra)
    return tuple(encontradas)


def _sem_acento(texto: str) -> str:
    """Tira os acentos para a busca casar com ou sem eles."""
    tabela = str.maketrans(
        "áàâãäéèêëíìîïóòôõöúùûüç",
        "aaaaaeeeeiiiiooooouuuuc",
    )
    return texto.translate(tabela)
