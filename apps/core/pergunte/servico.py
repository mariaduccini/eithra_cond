"""Pergunte ao prédio: a IA entende a pergunta e escolhe onde procurar.

Quem responde é o **código**. A IA local recebe a pergunta e a lista das
ferramentas e devolve até três chamadas ``{"ferramenta": ..., "parametros":
{...}}``; o Eithra confere cada chamada, executa as ferramentas, soma e data
sozinho, e depois pede à IA **apenas** que escreva até quatro frases citando as
linhas pelo número — sem calcular nada, sem afirmar o que não está nos
resultados.

Três compromissos, na mesma ordem do resto da inteligência:

* **a IA só local.** Nada vai para a nuvem: a pergunta e os resultados seguem só
  para o Ollama local (``EITHRA_INSPETOR_*``). Sem ele, o plano B responde.
* **a IA não calcula e não inventa.** Os totais vêm prontos das ferramentas, e a
  resposta só pode citar as linhas encontradas.
* **a pergunta nunca fica sem retorno.** Se o Ollama não responder em 40 s, der
  erro ou devolver JSON inválido, o plano B roda todas as ferramentas com as
  palavras da pergunta e mostra as fontes agrupadas.

Datas relativas ("este ano", "mês passado") viram ``de``/``ate`` aqui, no
código — nunca na IA.
"""
from __future__ import annotations

import logging
import re
import time
from datetime import date, timedelta

from django.conf import settings
from django.utils import timezone

from apps.core import llm, memoria
from apps.core.pergunte import _competencia, _dias
from apps.core.pergunte.ferramentas import (
    DESCRICOES,
    FERRAMENTAS,
    PARAMETROS,
)

logger = logging.getLogger(__name__)

# O teto de toda a conversa com a IA: passado ele, o código responde sozinho.
# Como o transporte repete uma vez em caso de tempo esgotado, cada chamada
# recebe metade do que ainda resta — as duas tentativas cabem no orçamento, e
# nenhuma pergunta passa dos 40 segundos.
SEGUNDOS_DA_IA = 40
MINIMO_PARA_A_IA = 2.0

# Quantas chamadas a IA pode pedir e quantas fontes a tela mostra. As linhas
# enviadas à IA são menos que as mostradas: ler 40 linhas em 4 frases custa
# mais tempo do que o orçamento permite num modelo pequeno.
MAXIMO_DE_CHAMADAS = 3
LIMITE_DE_FONTES = 40
LINHAS_PARA_A_IA = 20

NAO_ENCONTREI = "Não encontrei isso no sistema."
AVISO_PLANO_B = "Mostrei o que achei; o assistente não respondeu a tempo."

SISTEMA_DO_PLANO = (
    "Você ajuda uma síndica a achar informação no sistema Eithra. Você NÃO "
    "responde à pergunta: apenas escolhe até 3 ferramentas que podem conter a "
    "resposta e preenche os parâmetros. Responda apenas com um JSON no formato "
    '{"chamadas": [{"ferramenta": "<nome>", "parametros": {...}}]}, sem texto '
    "em volta. As ferramentas são:\n"
    "- compras: parâmetros {\"texto\": \"<assunto/material>\", \"fornecedor\": "
    "\"<nome>\", \"de\": \"<AAAA-MM-DD>\", \"ate\": \"<AAAA-MM-DD>\"}.\n"
    "- pagamentos_balancete: parâmetros {\"texto\": \"<assunto>\", \"fornecedor\": "
    "\"<nome>\", \"de\": \"<AAAA-MM-DD>\", \"ate\": \"<AAAA-MM-DD>\"}.\n"
    "- saldo_balancete: parâmetro {\"competencia\": \"<AAAA-MM>\"}.\n"
    "- atas: parâmetro {\"texto\": \"<assunto>\"}.\n"
    "- predio: parâmetro {\"texto\": \"<local ou equipamento>\"}.\n"
    "- manutencoes: parâmetros {\"texto\": \"<assunto>\", \"equipamento\": "
    "\"<nome>\", \"local\": \"<nome>\"}.\n"
    "- demandas: parâmetros {\"texto\": \"<assunto>\", \"situacao\": "
    "\"<aberta|em_andamento|aguardando|concluida|cancelada>\"}.\n"
    "- contratos: parâmetros {\"texto\": \"<assunto/fornecedor>\", "
    "\"vencendo_em_dias\": \"<número>\"}.\n"
    "Não calcule datas relativas: deixe \"de\"/\"ate\" em branco quando a "
    'pergunta disser "este ano" ou "mês passado". Se nenhuma servir, responda '
    '{"chamadas": []}.'
)

SISTEMA_DA_RESPOSTA = (
    "Você escreve a resposta de uma síndica com base SÓ nos resultados "
    "listados. Escreva no máximo 4 frases em português simples. Não calcule "
    "nada: os totais já vêm prontos. Cite as linhas que usar pelo número, "
    "assim: [1], [2]. É proibido afirmar qualquer coisa que não esteja nos "
    'resultados. Responda apenas com um JSON no formato {"resposta": "<texto>"}.'
)


def responder(pergunta: str, condominio, hoje: date | None = None) -> dict:
    """Interpreta a pergunta, procura com as ferramentas e devolve a resposta.

    Devolve sempre a mesma forma: ``resposta`` (frase pronta), ``fontes`` (as
    linhas usadas, numeradas), ``grupos`` (só no plano B), ``ferramentas`` (as
    usadas), ``plano_b`` e ``segundos``. Nada aqui levanta: pergunta vazia, IA
    fora do ar ou sem resultado terminam em uma mensagem humana.
    """
    inicio = time.monotonic()
    pergunta = (pergunta or "").strip()
    if not pergunta:
        return _vazio(inicio)

    hoje = hoje or timezone.localdate()
    limite = inicio + SEGUNDOS_DA_IA

    plano = _pedir_plano(pergunta, hoje, limite)
    if plano is None:
        logger.info("pergunte: plano B (sem escolha da IA).")
        return _plano_b(condominio, pergunta, hoje, inicio)

    resultados = _executar(condominio, plano, pergunta, hoje)
    if not _tem_itens(resultados):
        # A escolha da IA não achou nada: procura amplo antes de desistir.
        largos = _executar_todas(condominio, pergunta, hoje)
        if _tem_itens(largos):
            resultados = largos
        else:
            return _sem_resultado(condominio, largos, inicio)

    fontes = _fontes(resultados)
    resposta = _resposta_da_ia(pergunta, resultados, limite) or _resumo_dos_resultados(resultados)
    return _resultado(
        resposta=resposta,
        fontes=fontes,
        grupos=[],
        ferramentas=[r["ferramenta"] for r in resultados],
        plano_b=False,
        inicio=inicio,
    )


# ---------------------------------------------------------------------------
# O plano da IA
# ---------------------------------------------------------------------------


def _pedir_plano(pergunta: str, hoje: date, limite: float) -> list[dict] | None:
    """Pede à IA a lista de ferramentas; ``None`` quando não houve resposta útil."""
    base, modelo = _config()
    from apps.governanca.importacao import ia_ligada

    if not ia_ligada(base, modelo):
        return None
    orcamento = _orcamento(limite)
    if orcamento is None:
        return None
    pedido = f"Hoje é {hoje:%d/%m/%Y}.\nPergunta: {memoria.mascarar(pergunta)}"
    resposta = llm.pedir_json_para(
        sistema=SISTEMA_DO_PLANO,
        pedido=pedido,
        base_url=base,
        modelo=modelo,
        api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        timeout=orcamento,
    )
    chamadas = _chamadas_da_resposta(resposta)
    if chamadas is None:
        return None
    return chamadas[:MAXIMO_DE_CHAMADAS]


def _chamadas_da_resposta(resposta) -> list[dict] | None:
    """Lê as chamadas do JSON da IA; ``None`` quando o JSON não serve."""
    if not isinstance(resposta, dict):
        return None
    bruto = resposta.get("chamadas")
    if bruto is None and "ferramenta" in resposta:
        bruto = [resposta]
    if not isinstance(bruto, list):
        return None
    chamadas = []
    for item in bruto:
        if not isinstance(item, dict):
            continue
        nome = str(item.get("ferramenta") or "").strip()
        if not nome:
            continue
        parametros = item.get("parametros")
        chamadas.append(
            {"ferramenta": nome, "parametros": parametros if isinstance(parametros, dict) else {}}
        )
    return chamadas


# ---------------------------------------------------------------------------
# A execução das ferramentas
# ---------------------------------------------------------------------------


def _executar(condominio, plano, pergunta: str, hoje: date) -> list[dict]:
    """Valida cada chamada, executa a ferramenta e reúne os resultados."""
    resultados = []
    for chamada in plano:
        nome = chamada["ferramenta"]
        if nome not in FERRAMENTAS:
            logger.info("pergunte: ferramenta desconhecida ignorada: %s", nome)
            continue
        parametros = _parametros(nome, chamada.get("parametros"), pergunta, hoje)
        try:
            resultados.append(FERRAMENTAS[nome](condominio, **parametros))
        except Exception:  # uma ferramenta que falha não derruba a tela
            logger.warning("pergunte: ferramenta falhou: %s", nome)
    return resultados


def _executar_todas(condominio, pergunta: str, hoje: date) -> list[dict]:
    """O plano B: roda todas as ferramentas com as palavras da pergunta."""
    plano = [
        {"ferramenta": nome, "parametros": {"texto": pergunta}}
        for nome in FERRAMENTAS
    ]
    return _executar(condominio, plano, pergunta, hoje)


def _parametros(nome: str, brutos, pergunta: str, hoje: date) -> dict:
    """Só o que a ferramenta conhece; o resto é descartado.

    As datas relativas da pergunta viram ``de``/``ate`` aqui: quando a IA não
    informou uma data e a pergunta fala de "este ano" ou "mês passado", o
    recorte vem do código.
    """
    permitidos = PARAMETROS[nome]
    limpos: dict = {}
    for chave, valor in (brutos or {}).items():
        if chave in permitidos:
            limpos[chave] = valor

    de, ate = _periodo_da_pergunta(pergunta, hoje)
    if "de" in permitidos:
        limpos["de"] = _data_do_valor(limpos.get("de")) or de
        limpos["ate"] = _data_do_valor(limpos.get("ate")) or ate
    if "competencia" in permitidos:
        if _competencia(limpos.get("competencia")) is None:
            limpos["competencia"] = _competencia_do_texto(pergunta) or limpos.get("competencia")
    if "vencendo_em_dias" in permitidos:
        limpos["vencendo_em_dias"] = _dias(limpos.get("vencendo_em_dias"))
    return limpos


# ---------------------------------------------------------------------------
# A resposta da IA
# ---------------------------------------------------------------------------


def _resposta_da_ia(pergunta: str, resultados: list[dict], limite: float) -> str | None:
    """Pede à IA as frases finais, sobre as linhas já encontradas.

    Sem tempo no orçamento, não há pedido: quem escreve é o código, com os
    resumos que as próprias ferramentas já calcularam.
    """
    orcamento = _orcamento(limite)
    if orcamento is None:
        return None
    base, modelo = _config()
    resultado = llm.pedir_json_para(
        sistema=SISTEMA_DA_RESPOSTA,
        pedido=_pedido_da_resposta(pergunta, resultados),
        base_url=base,
        modelo=modelo,
        api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        timeout=orcamento,
    )
    if not isinstance(resultado, dict):
        return None
    texto = str(resultado.get("resposta") or "").strip()
    return texto or None


def _pedido_da_resposta(pergunta: str, resultados: list[dict]) -> str:
    """A pergunta e SÓ as linhas encontradas, numeradas, para a IA escrever."""
    linhas = []
    numero = 0
    for resultado in resultados:
        for item in resultado["itens"]:
            numero += 1
            if numero > LINHAS_PARA_A_IA:
                break
            linhas.append(f"[{numero}] {memoria.mascarar(item['texto'])}")
        if numero > LINHAS_PARA_A_IA:
            break
    corpo = "\n".join(linhas) if linhas else "(nenhuma linha)"
    return (
        f"Pergunta: {memoria.mascarar(pergunta)}\n\n"
        f"Resultados:\n{corpo}"
    )


# ---------------------------------------------------------------------------
# O plano B e os casos sem resultado
# ---------------------------------------------------------------------------


def _plano_b(condominio, pergunta: str, hoje: date, inicio: float) -> dict:
    """Sem a IA: roda tudo, mostra as fontes agrupadas e avisa."""
    resultados = _executar_todas(condominio, pergunta, hoje)
    if not _tem_itens(resultados):
        return _sem_resultado(condominio, resultados, inicio, plano_b=True)
    return _resultado(
        resposta=AVISO_PLANO_B,
        fontes=_fontes(resultados),
        grupos=_grupos(resultados),
        ferramentas=[r["ferramenta"] for r in resultados if r["itens"]],
        plano_b=True,
        inicio=inicio,
    )


def _sem_resultado(condominio, resultados, inicio: float, plano_b: bool = False) -> dict:
    sugestao = _sugestao(condominio)
    resposta = f"{NAO_ENCONTREI} {sugestao}".strip()
    return _resultado(
        resposta=resposta,
        fontes=_fontes(resultados),
        grupos=[],
        ferramentas=[],
        plano_b=plano_b,
        inicio=inicio,
    )


def _sugestao(condominio) -> str:
    """Uma dica de onde olhar, lida dos dados do próprio condomínio."""
    from apps.estoque.models import Compra

    ultima = (
        Compra.objects.do_condominio(condominio)
        .filter(data_compra__isnull=False)
        .order_by("-data_compra")
        .values_list("data_compra", flat=True)
        .first()
    )
    if ultima:
        return f"As compras registradas vão até {ultima:%m/%Y}."
    return "Tente outras palavras ou outro período."


# ---------------------------------------------------------------------------
# Apoio
# ---------------------------------------------------------------------------


def _config() -> tuple[str, str]:
    return (
        str(getattr(settings, "EITHRA_INSPETOR_BASE_URL", "") or ""),
        str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "").strip(),
    )


def _orcamento(limite: float) -> float | None:
    """Metade do tempo que resta até o limite — o transporte repete uma vez.

    ``None`` quando o orçamento acabou: é o sinal de parar de perguntar à IA e
    responder com o que o código já sabe.
    """
    restante = limite - time.monotonic()
    if restante < MINIMO_PARA_A_IA:
        return None
    return restante / 2


def _tem_itens(resultados) -> bool:
    return any(resultado["itens"] for resultado in resultados)


def _fontes(resultados) -> list[dict]:
    """As linhas usadas, numeradas na ordem em que aparecem."""
    fontes = []
    for resultado in resultados:
        for item in resultado["itens"]:
            if len(fontes) >= LIMITE_DE_FONTES:
                return fontes
            fontes.append({"numero": len(fontes) + 1, "texto": item["texto"], "url": item["url"]})
    return fontes


def _grupos(resultados) -> list[dict]:
    """As mesmas linhas, agrupadas por ferramenta — para a tela do plano B."""
    grupos = []
    for resultado in resultados:
        if not resultado["itens"]:
            continue
        grupos.append(
            {
                "titulo": resultado["titulo"],
                "resumo": resultado["resumo"],
                "itens": resultado["itens"],
            }
        )
    return grupos


def _resumo_dos_resultados(resultados) -> str:
    """Sem a IA escrevendo: junta os resumos que as ferramentas já calcularam."""
    partes = [resultado["resumo"] for resultado in resultados if resultado["itens"]]
    return ". ".join(partes) + "." if partes else NAO_ENCONTREI


def _resultado(*, resposta, fontes, grupos, ferramentas, plano_b, inicio) -> dict:
    segundos = round(time.monotonic() - inicio, 2)
    logger.info(
        "pergunte: %.2fs · %s · %s",
        segundos,
        "plano B" if plano_b else "IA",
        ", ".join(ferramentas) or "sem ferramenta",
    )
    return {
        "resposta": resposta,
        "fontes": fontes,
        "grupos": grupos,
        "ferramentas": ferramentas,
        "plano_b": plano_b,
        "segundos": segundos,
    }


def _vazio(inicio: float) -> dict:
    return _resultado(
        resposta="", fontes=[], grupos=[], ferramentas=[], plano_b=False, inicio=inicio
    )


def _data_do_valor(valor) -> date | None:
    """Uma data vinda da IA, se ela for uma data mesmo."""
    if isinstance(valor, date):
        return valor
    bruto = str(valor or "").strip()
    if not bruto:
        return None
    try:
        return date.fromisoformat(bruto[:10])
    except ValueError:
        return None


def _periodo_da_pergunta(pergunta: str, hoje: date) -> tuple[date | None, date | None]:
    """As datas relativas da pergunta viram de/ate — aqui, no código."""
    texto = memoria.norm(pergunta)
    if "mes passado" in texto:
        primeiro = date(hoje.year, hoje.month, 1)
        fim = primeiro - _UM_DIA
        return date(fim.year, fim.month, 1), fim
    if "este ano" in texto or "esse ano" in texto or "neste ano" in texto:
        return date(hoje.year, 1, 1), date(hoje.year, 12, 31)
    if "ano passado" in texto:
        return date(hoje.year - 1, 1, 1), date(hoje.year - 1, 12, 31)
    if "este mes" in texto or "esse mes" in texto or "neste mes" in texto:
        return date(hoje.year, hoje.month, 1), hoje
    ano = _ano_do_texto(pergunta)
    if ano:
        return date(ano, 1, 1), date(ano, 12, 31)
    return None, None


def _ano_do_texto(pergunta: str) -> int | None:
    achado = re.search(r"\b(20\d{2})\b", pergunta or "")
    return int(achado.group(1)) if achado else None


def _competencia_do_texto(pergunta: str) -> date | None:
    achado = re.search(r"\b(20\d{2})[-/](\d{1,2})\b", pergunta or "")
    if not achado:
        return None
    return _competencia(f"{achado.group(1)}-{achado.group(2)}")


# `date` não expõe "um dia"; a constante evita repetir o `timedelta` no código.
_UM_DIA = timedelta(days=1)
