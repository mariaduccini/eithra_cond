"""Pergunte ao prédio: a IA escolhe a consulta, o sistema responde.

A pergunta da síndica — "quanto gastamos com a piscina em 2025?", "quando foi a
última limpeza da caixa d'água?", "o que a AGE decidiu sobre a fachada?" — não
é respondida pela IA. A IA lê a pergunta e escolhe **uma consulta** de um
catálogo fechado de funções do sistema, preenchendo os parâmetros. Quem executa
é o Eithra, com os números reais das fontes; a resposta nasce de um modelo de
texto fixo por função, e nenhum número entra nela que não venha da consulta.

Três compromissos, na mesma ordem do resto da inteligência:

* **a IA só local.** A escolha só roda com o inspetor local (``EITHRA_INSPETOR_*``
  num endereço local) — o mesmo gate da prestação de contas. Sem ele, a tela
  avisa que a busca inteligente não está disponível e nada quebra.
* **a IA não responde de cabeça.** Fora do catálogo, a resposta é "ainda não sei
  responder isso", com a lista do que o sistema sabe procurar. Nada é inventado.
* **a fonte acompanha a resposta.** Cada resposta traz os links de onde ela veio
  — o balanço do mês, a ata, a manutenção —, para quem perguntou conferir.

O catálogo é a fonte única do que existe: acrescentar uma consulta é acrescentar
uma função e a sua descrição, sem tocar no resto.
"""
from __future__ import annotations

import logging
import re
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.urls import reverse

from apps.balancos.constants import StatusBalanco
from apps.balancos.contratos import de_dicionario_validado
from apps.balancos.correcoes import despesas_efetivas
from apps.balancos.models import BalancoMensal
from apps.balancos.normalizadores import texto_para_decimal
from apps.balancos.services import saldo_final_conferido
from apps.condominios.acesso import condominios_com_papel
from apps.condominios.constants import Papel
from apps.core import economia, llm, memoria
from apps.demandas.constants import StatusDemanda
from apps.demandas.models import Demanda
from apps.governanca.models import ItemAta
from apps.governanca.vencimentos import vencimentos_proximos
from apps.manutencoes.constants import StatusManutencao
from apps.manutencoes.models import Manutencao
from apps.rotinas.constants import StatusExecucao
from apps.rotinas.models import ExecucaoRotina

logger = logging.getLogger(__name__)

# As situações que contam como "ainda em aberto" para a pergunta de situação.
_STATUS_ABERTOS_DEMANDA = (
    StatusDemanda.ABERTA,
    StatusDemanda.EM_ANDAMENTO,
    StatusDemanda.AGUARDANDO,
)

# Quem responde pelo condomínio é quem pergunta: a síndica, a administradora e a
# supervisão. É a mesma lista que o backend usa e que o ícone do topo consulta —
# declarada uma vez, aqui.
PAPEIS_DA_PERGUNTA = frozenset(
    {Papel.SINDICA, Papel.ADMINISTRADORA, Papel.SUPERVISORA}
)


def pode_perguntar(user) -> bool:
    """Diz se a pessoa responde por algum condomínio e pode usar as perguntas.

    O menu e o ícone do topo fazem a mesma pergunta na mesma requisição, e ela
    custa uma consulta: a resposta fica presa à pessoa, para não se repetir.
    """
    if user is None:
        return False
    marca = getattr(user, "_pode_perguntar", None)
    if marca is None:
        marca = condominios_com_papel(user, PAPEIS_DA_PERGUNTA).exists()
        user._pode_perguntar = marca
    return marca


# Quantas fontes cada resposta mostra, no máximo: a resposta é curta e a lista
# não pode virar um despejo de links.
LIMITE_DE_FONTES = 6
# Quantos itens a consulta de decisões traz antes de listar.
LIMITE_DE_ITENS = 8

MESES = (
    "",
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)

# O que o sistema sabe procurar, em linguagem de quem pergunta. É esta lista
# que a resposta "ainda não sei" devolve.
DESCRICOES = {
    "gasto_por_assunto": "quanto gastamos com um assunto, por período",
    "ultima_vez": "quando um serviço ou equipamento foi feito pela última vez",
    "decisoes_sobre": "o que a assembleia decidiu sobre um assunto",
    "situacao_de": "o que está em aberto sobre um assunto",
    "vencimentos": "o que está vencido ou vencendo",
    "caixa_em": "o saldo conferido de um mês",
    "o_que_os_documentos_dizem": "onde fica, como é, o que o projeto, o laudo, a ata ou a convenção dizem, quantos existem",
}

MENSAGEM_FORA = (
    "Ainda não sei responder isso. Posso procurar por: "
    + "; ".join(DESCRICOES.values())
    + "."
)
MENSAGEM_INDISPONIVEL = (
    "A busca inteligente não está disponível agora. Tente mais tarde."
)

SISTEMA_DA_IA = (
    "Você escolhe UMA consulta do sistema Eithra para responder à pergunta de "
    "uma síndica sobre o condomínio. Você NÃO responde à pergunta: apenas "
    "escolhe a consulta certa e preenche os parâmetros. Responda apenas com um "
    'JSON no formato {"funcao": "<nome>", "parametros": {...}}, sem texto '
    "nenhum em volta. As consultas são:\n"
    "- gasto_por_assunto: parâmetros {\"termo\": \"<assunto>\", \"periodo\": "
    "\"<AAAA ou AAAA-MM ou vazio>\"}. Despesas dos balanços.\n"
    "- ultima_vez: parâmetro {\"servico_ou_equipamento\": \"<o que se procura>\"}. "
    "Manutenções e rotinas já concluídas.\n"
    "- decisoes_sobre: parâmetro {\"termo\": \"<assunto>\"}. Itens de ata.\n"
    "- situacao_de: parâmetro {\"termo\": \"<assunto>\"}. Demandas e manutenções "
    "ainda abertas.\n"
    "- vencimentos: parâmetro {\"periodo\": \"<dias, ou vazio>\"}. Contratos, "
    "garantias e documentos vencidos ou vencendo.\n"
    "- caixa_em: parâmetro {\"mes\": \"<AAAA-MM>\"}. Saldo conferido do mês.\n"
    "- o_que_os_documentos_dizem: parâmetro {\"pergunta\": \"<a pergunta inteira>\"}. "
    "O que as pranchas, os laudos, as atas e a convenção do prédio dizem.\n"
    'Se nenhuma consulta servir, responda {"funcao": "", "parametros": {}}.'
)


# ---------------------------------------------------------------------------
# A escolha da consulta
# ---------------------------------------------------------------------------


def escolher(pergunta: str, condominio) -> dict:
    """Interpreta a pergunta, executa a consulta escolhida e devolve a resposta.

    Devolve sempre a mesma forma: ``resposta`` (frase pronta), ``fontes``
    (links de origem), ``funcao`` (a consulta usada, ou vazio) e ``numeros``
    (os valores que a resposta pode citar). Nada aqui levanta: pergunta vazia,
    fora do catálogo, IA indisponível ou consulta que falhou terminam em uma
    mensagem humana.
    """
    pergunta = (pergunta or "").strip()
    if not pergunta:
        return _fora_do_catalogo()

    escolha = _pedir_escolha(pergunta)
    funcao = str((escolha or {}).get("funcao") or "").strip()
    if escolha is None or funcao not in CONSULTAS:
        # O documento é a rede de segurança das perguntas que o catálogo não
        # cobre: antes de recusar, o sistema procura nas pranchas, nos laudos,
        # nas atas e na convenção.
        achado = _documentos(condominio, {"pergunta": pergunta})
        if not str(achado.get("resposta") or "").startswith(memoria.NAO_ENCONTREI):
            return {**achado, "funcao": "o_que_os_documentos_dizem"}
        if escolha is None:
            return {"resposta": MENSAGEM_INDISPONIVEL, "fontes": [], "funcao": "", "numeros": []}
        return _fora_do_catalogo()

    parametros = escolha.get("parametros")
    parametros = parametros if isinstance(parametros, dict) else {}
    try:
        resultado = CONSULTAS[funcao](condominio, parametros)
    except Exception:  # uma consulta que falha não derruba a tela
        logger.warning("Consulta de 'pergunte ao prédio' falhou: %s", funcao)
        return {"resposta": "Não consegui consultar isso agora.", "fontes": [], "funcao": funcao, "numeros": []}
    return {**resultado, "funcao": funcao}


def registrar_escolha(pergunta: str, resultado: dict, condominio) -> None:
    """Anota a pergunta e a consulta escolhida — sem guardar a resposta.

    Serve para melhorar o catálogo: o que se registra é a consulta usada e o
    tamanho da pergunta, nunca o texto dela nem a resposta. O tempo é o próprio
    instante da linha; o módulo carrega o nome da função escolhida.
    """
    funcao = resultado.get("funcao") or "fora"
    economia.registrar_uso(
        tipo="texto",
        modulo=f"pergunte:{funcao}"[:40],
        condominio=condominio,
        caracteres=len(pergunta or ""),
    )


def _pedir_escolha(pergunta: str) -> dict | None:
    """Pede à IA local a consulta e os parâmetros; ``None`` sem IA configurada."""
    from apps.governanca.importacao import ia_ligada

    base = str(getattr(settings, "EITHRA_INSPETOR_BASE_URL", "") or "")
    modelo = str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "").strip()
    if not ia_ligada(base, modelo):
        return None
    resposta = llm.pedir_json_para(
        sistema=SISTEMA_DA_IA,
        pedido=pergunta,
        base_url=base,
        modelo=modelo,
        api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        timeout=getattr(settings, "EITHRA_INSPETOR_TIMEOUT", None),
    )
    return resposta if isinstance(resposta, dict) else None


def _fora_do_catalogo() -> dict:
    return {"resposta": MENSAGEM_FORA, "fontes": [], "funcao": "", "numeros": []}


# ---------------------------------------------------------------------------
# As consultas do catálogo
# ---------------------------------------------------------------------------


def gasto_por_assunto(condominio, parametros) -> dict:
    """Quanto foi gasto com um assunto, somando as linhas dos balanços.

    Filtra as despesas efetivas dos meses em vigor pela descrição ou pelo
    fornecedor; sem termo, considera todas as despesas do período.
    """
    termo = _texto(parametros.get("termo"))
    ano, mes = _periodo(parametros.get("periodo"))
    total = Decimal("0.00")
    lancamentos = 0
    fontes = []
    for balanco in _balancos_do_periodo(condominio, ano, mes):
        achou = False
        for despesa in despesas_efetivas(_leitura(balanco)):
            if not _combina(termo, despesa.get("descricao"), despesa.get("fornecedor")):
                continue
            valor = _dec(despesa.get("valor"))
            if valor is not None:
                total += valor
            lancamentos += 1
            achou = True
        if achou and len(fontes) < LIMITE_DE_FONTES:
            fontes.append(_fonte_do_balanco(balanco))

    rotulo = _rotulo_periodo(ano, mes)
    alvo = f"«{termo}»" if termo else "as despesas"
    if lancamentos:
        resposta = (
            f"{rotulo}, {alvo} somaram {_moeda(total)} "
            f"em {lancamentos} {'lançamento' if lancamentos == 1 else 'lançamentos'}."
        )
    else:
        resposta = f"{rotulo}, não encontrei despesas de {alvo}."
    return {"resposta": resposta, "fontes": fontes, "numeros": [_moeda(total)]}


def ultima_vez(condominio, parametros) -> dict:
    """Quando um serviço ou equipamento foi executado pela última vez.

    Olha as manutenções concluídas e as execuções de rotina concluídas, e
    devolve a mais recente. Sem nada concluído, diz que não encontrou.
    """
    termo = _texto(
        parametros.get("servico_ou_equipamento") or parametros.get("termo")
    )
    candidatos = _ultimas_manutencoes(condominio, termo)
    candidatos += _ultimas_rotinas(condominio, termo)
    candidatos = [item for item in candidatos if item[0] is not None]
    if not candidatos:
        return {
            "resposta": f"Não encontrei nenhuma execução concluída de «{termo}».",
            "fontes": [],
            "numeros": [],
        }
    quando, descricao, fonte = max(candidatos, key=lambda item: item[0])
    resposta = f"A última vez que «{termo}» foi feito foi em {quando:%d/%m/%Y}: {descricao}."
    return {"resposta": resposta, "fontes": [fonte], "numeros": [f"{quando:%d/%m/%Y}"]}


def decisoes_sobre(condominio, parametros) -> dict:
    """O que a assembleia registrou sobre um assunto, do mais recente."""
    termo = _texto(parametros.get("termo"))
    itens = (
        ItemAta.objects.filter(ata__condominio=condominio)
        .filter(_filtro_texto(termo, "resumo", "trecho"))
        .select_related("ata")
        .order_by("-ata__data")[:LIMITE_DE_ITENS]
    )
    itens = list(itens)
    if not itens:
        return {
            "resposta": f"Não encontrei nenhum item de ata sobre «{termo}».",
            "fontes": [],
            "numeros": [],
        }
    fontes = []
    vistos = set()
    for item in itens:
        if item.ata_id in vistos:
            continue
        vistos.add(item.ata_id)
        fontes.append(
            {
                "texto": f"{item.ata.get_tipo_display()} de {item.ata.data:%d/%m/%Y}",
                "url": reverse("governanca:conferir_ata", kwargs={"pk": item.ata_id}),
            }
        )
        if len(fontes) >= LIMITE_DE_FONTES:
            break
    mais_recente = itens[0]
    resposta = (
        f"A assembleia tratou de «{termo}» em {len(itens)} "
        f"{'item' if len(itens) == 1 else 'itens'}. O mais recente: "
        f"«{mais_recente.resumo}»."
    )
    return {"resposta": resposta, "fontes": fontes, "numeros": [str(len(itens))]}


def situacao_de(condominio, parametros) -> dict:
    """O que continua em aberto sobre um assunto: demandas e manutenções."""
    termo = _texto(parametros.get("termo"))
    demandas = list(
        Demanda.objects.filter(
            condominio=condominio,
            status__in=_STATUS_ABERTOS_DEMANDA,
        ).filter(_filtro_texto(termo, "titulo", "local_contexto"))[:LIMITE_DE_ITENS]
    )
    manutencoes = list(
        Manutencao.objects.do_condominio(condominio)
        .abertas()
        .filter(_filtro_texto(termo, "titulo"))
        .select_related("local", "equipamento")[:LIMITE_DE_ITENS]
    )
    fontes = [
        {
            "texto": f"Demanda: {demanda.titulo}",
            "url": reverse("demandas:detalhe", kwargs={"pk": demanda.pk}),
        }
        for demanda in demandas
    ]
    fontes += [
        {
            "texto": f"Manutenção: {manutencao.titulo}",
            "url": reverse("manutencoes:detalhe", kwargs={"pk": manutencao.pk}),
        }
        for manutencao in manutencoes
    ]
    if not demandas and not manutencoes:
        return {
            "resposta": f"Não há nada em aberto sobre «{termo}».",
            "fontes": [],
            "numeros": ["0"],
        }
    resposta = (
        f"Há {len(demandas)} {'demanda' if len(demandas) == 1 else 'demandas'} "
        f"aberta{'s' if len(demandas) != 1 else ''} e {len(manutencoes)} "
        f"{'manutenção' if len(manutencoes) == 1 else 'manutenções'} em aberto "
        f"sobre «{termo}»."
    )
    return {
        "resposta": resposta,
        "fontes": fontes[:LIMITE_DE_FONTES],
        "numeros": [str(len(demandas)), str(len(manutencoes))],
    }


def vencimentos(condominio, parametros) -> dict:
    """O que está vencido ou vencendo: contratos, garantias e documentos.

    ``periodo`` é a janela em dias à frente; sem ele, vale a janela curta do
    painel — vencidos e os que vencem em até 30 dias.
    """
    dias = _dias(parametros.get("periodo"))
    todos = _todos_vencimentos(condominio)
    if dias is None:
        itens = vencimentos_proximos(condominio)
        janela = "vencidos ou vencendo em até 30 dias"
    else:
        itens = [item for item in todos if item["dias"] <= dias]
        janela = f"vencidos ou vencendo em até {dias} dias"
    if not itens:
        return {
            "resposta": f"Não há vencimentos {janela}.",
            "fontes": [],
            "numeros": ["0"],
        }
    fontes = [
        {"texto": f"{item['tipo']}: {item['titulo']} ({item['data_texto']})", "url": item["destino"]}
        for item in itens[:LIMITE_DE_FONTES]
    ]
    vencidos = sum(1 for item in itens if item["faixa"] == "vencido")
    resposta = (
        f"Há {len(itens)} vencimento{'s' if len(itens) != 1 else ''} "
        f"{janela}; {vencidos} já vencido{'s' if vencidos != 1 else ''}. "
        f"O mais próximo é «{itens[0]['titulo']}» ({itens[0]['quando']})."
    )
    return {"resposta": resposta, "fontes": fontes, "numeros": [str(len(itens)), str(vencidos)]}


def caixa_em(condominio, parametros) -> dict:
    """O saldo conferido de um mês, lido do balanço em vigor."""
    competencia = _competencia(parametros.get("mes"))
    if competencia is None:
        return {
            "resposta": "Diga o mês no formato AAAA-MM para eu buscar o saldo.",
            "fontes": [],
            "numeros": [],
        }
    balanco = (
        BalancoMensal.objects.filter(condominio=condominio, competencia=competencia)
        .exclude(status=StatusBalanco.SUBSTITUIDO)
        .order_by("-versao")
        .first()
    )
    rotulo = f"{MESES[competencia.month]}/{competencia.year}"
    if balanco is None:
        return {
            "resposta": f"Não tenho balanço de {rotulo}.",
            "fontes": [],
            "numeros": [],
        }
    saldo = saldo_final_conferido(balanco)
    if saldo is None:
        return {
            "resposta": f"O balanço de {rotulo} ainda não tem saldo conferido.",
            "fontes": [_fonte_do_balanco(balanco)],
            "numeros": [],
        }
    return {
        "resposta": f"O saldo conferido de {rotulo} foi {_moeda(saldo)}.",
        "fontes": [_fonte_do_balanco(balanco)],
        "numeros": [_moeda(saldo)],
    }


def _documentos(condominio, parametros) -> dict:
    """Responde pelo que os documentos do prédio dizem.

    A pergunta inteira vai para o ``memoria``, que monta os trechos das
    pranchas, dos laudos, dos itens de ata e da convenção e responde com a IA
    local. Sem a IA, o próprio módulo devolve os trechos encontrados.
    """
    pergunta = _texto(parametros.get("pergunta")) or _texto(parametros.get("termo"))
    r = memoria.responder(condominio, pergunta)
    return {
        "resposta": r["resposta"],
        "fontes": [
            {"texto": f"[{f['numero']}] {f['texto']}", "url": f["url"]} for f in r["fontes"]
        ],
        "numeros": [],
        "locais_ids": r["locais_ids"],
        "niveis": r["niveis"],
    }


# O catálogo: o nome que a IA escolhe e a função que o executa.
CONSULTAS = {
    "gasto_por_assunto": gasto_por_assunto,
    "ultima_vez": ultima_vez,
    "decisoes_sobre": decisoes_sobre,
    "situacao_de": situacao_de,
    "vencimentos": vencimentos,
    "caixa_em": caixa_em,
    "o_que_os_documentos_dizem": _documentos,
}


# ---------------------------------------------------------------------------
# Apoio
# ---------------------------------------------------------------------------


def _texto(valor) -> str:
    return str(valor or "").strip()


def _nome(objeto) -> str:
    return getattr(objeto, "nome", "") if objeto is not None else ""


def _dec(valor) -> Decimal | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, Decimal):
        return valor
    return texto_para_decimal(str(valor))


def _moeda(valor: Decimal | None) -> str:
    if valor is None:
        return "R$ 0,00"
    formatado = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatado}"


def _rotulo_periodo(ano, mes) -> str:
    if ano and mes:
        return f"Em {MESES[mes]}/{ano}"
    if ano:
        return f"Em {ano}"
    return "No período"


def _combina(termo: str, *campos) -> bool:
    """Diz se o termo aparece em algum dos campos; sem termo, tudo combina."""
    if not termo:
        return True
    alvo = termo.casefold()
    return any(alvo in (campo or "").casefold() for campo in campos if campo is not None)


def _filtro_texto(termo: str, *campos):
    """O ``Q`` que casa o termo em qualquer dos campos; vazio casa tudo."""
    from django.db.models import Q

    if not termo:
        return Q()
    filtro = Q()
    for campo in campos:
        filtro |= Q(**{f"{campo}__icontains": termo})
    return filtro


def _periodo(valor) -> tuple[int | None, int | None]:
    """Interpreta o período como ano e, quando houver, mês."""
    bruto = _texto(valor)
    if not bruto:
        return None, None
    partes = re.split(r"[-/]", bruto)
    try:
        if len(partes) >= 2:
            # "2025-03" ou "03/2025"
            primeiro, segundo = partes[0], partes[1]
            if len(primeiro) == 4:
                return int(primeiro), int(segundo)
            return int(segundo), int(primeiro)
        if len(partes[0]) == 4:
            return int(partes[0]), None
    except (ValueError, IndexError):
        return None, None
    return None, None


def _competencia(valor) -> date | None:
    ano, mes = _periodo(valor)
    if ano is None or mes is None:
        return None
    try:
        return date(ano, mes, 1)
    except ValueError:
        return None


def _dias(valor) -> int | None:
    bruto = _texto(valor)
    if not bruto:
        return None
    try:
        return max(0, int(float(bruto)))
    except (ValueError, TypeError):
        return None


def _leitura(balanco) -> dict:
    return de_dicionario_validado(balanco.dados_validados).leitura or {}


def _balancos_do_periodo(condominio, ano, mes):
    """Os balanços em vigor do condomínio, filtrados pelo período escolhido."""
    balancos = BalancoMensal.objects.filter(condominio=condominio).exclude(
        status=StatusBalanco.SUBSTITUIDO
    )
    if ano:
        balancos = balancos.filter(competencia__year=ano)
    if mes:
        balancos = balancos.filter(competencia__month=mes)
    return balancos.order_by("-competencia")


def _fonte_do_balanco(balanco) -> dict:
    return {
        "texto": f"Balanço {balanco.competencia:%m/%Y}",
        "url": reverse("balancos:balanco", kwargs={"pk": balanco.pk}),
    }


def _ultimas_manutencoes(condominio, termo):
    """As manutenções concluídas que falam do termo, como candidatos."""
    consulta = (
        Manutencao.objects.do_condominio(condominio)
        .filter(status=StatusManutencao.CONCLUIDA)
        .select_related("local", "equipamento")
    )
    candidatos = []
    for manutencao in consulta:
        if not _combina(termo, manutencao.titulo, _nome(manutencao.local), _nome(manutencao.equipamento)):
            continue
        quando = manutencao.data_conclusao or manutencao.data_execucao or manutencao.proximo_passo_ate
        candidatos.append(
            (
                quando,
                f"manutenção «{manutencao.titulo}»",
                {
                    "texto": f"Manutenção: {manutencao.titulo}",
                    "url": reverse("manutencoes:detalhe", kwargs={"pk": manutencao.pk}),
                },
            )
        )
    return candidatos


def _ultimas_rotinas(condominio, termo):
    """As execuções de rotina concluídas que falam do termo, como candidatas."""
    consulta = (
        ExecucaoRotina.objects.filter(
            condominio=condominio, status=StatusExecucao.CONCLUIDA
        )
        .select_related("rotina", "rotina__local", "rotina__equipamento")
    )
    candidatos = []
    for execucao in consulta:
        rotina = execucao.rotina
        if not _combina(termo, rotina.titulo, _nome(rotina.local), _nome(rotina.equipamento)):
            continue
        candidatos.append(
            (
                execucao.data_prevista,
                f"a atividade «{rotina.titulo}»",
                {
                    "texto": f"Atividade: {rotina.titulo}",
                    "url": reverse("rotinas:execucao", kwargs={"pk": execucao.pk}),
                },
            )
        )
    return candidatos


def _todos_vencimentos(condominio):
    """Todos os vencimentos do condomínio, sem recorte de janela."""
    from apps.governanca.vencimentos import coletar_vencimentos

    return coletar_vencimentos(condominio)
