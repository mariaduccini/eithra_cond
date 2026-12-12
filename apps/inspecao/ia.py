"""O resumo do Inspetor, escrito pela IA local — e só ele.

As regras já decidiram o que está errado: este módulo não confere nada e não
escolhe achado. Ele pega **os achados abertos que as regras encontraram** e pede
à IA local — o Ollama desta máquina — duas coisas em linguagem simples: um
resumo curto e perguntas para a síndica. Nada mais.

Três compromissos:

* **a IA nunca decide.** O que entra na tela já veio das regras. A IA pode,
  no máximo, propor a ordem dentro da mesma gravidade — e a ordem é conferida:
  a chave que ela inventar é descartada, e ela nunca sobe um "atenção" acima de
  um "urgente".
* **nada de pessoa.** O que sai daqui para o serviço é só o essencial do
  achado — chave, ficha, gravidade, título e motivo. Sem nome de gente, sem
  unidade, sem telefone, sem valor. O motivo já é uma frase do sistema, escrita
  nas regras.
* **falha não quebra nada.** Serviço desligado, demora acima do limite, resposta
  ilegível ou data inventada: tudo isso termina em ``erro_ia`` gravado e resumo
  vazio. A inspeção continua inteira, com o que as regras acharam.

A configuração é própria e reaproveitável — ``EITHRA_INSPETOR_*`` —, para que o
resto do sistema continue falando com o provedor externo sem se misturar com o
modelo local.
"""
from __future__ import annotations

import json
import logging
import re

from django.conf import settings

from apps.core import llm

from .models import AchadoInspecao, InspecaoPredio, SituacaoAchado

logger = logging.getLogger(__name__)

# Quanto o resumo e as perguntas podem ter. Um resumo que se estende demais
# deixa de ser resumo; muitas perguntas viram um questionário.
MAXIMO_DE_PERGUNTAS = 5

SISTEMA = (
    "Você ajuda a síndica de um condomínio a entender, em linguagem simples, o "
    "resultado de uma conferência do prédio feita por regras. Você NÃO decide "
    "nada e NÃO inventa fatos: use somente os achados que receber. Responda "
    "apenas com um JSON, no formato "
    '{"resumo": "...", "ordem": ["chave", "..."], "perguntas": ["...", "..."]}.'
)


def resumir_com_ia(inspecao) -> InspecaoPredio:
    """Pede o resumo à IA local e guarda o que ela devolveu na inspeção.

    Só os achados abertos do condomínio entram no pedido. Quando a IA não
    responde — desligada, fora do ar, fora do prazo —, a inspeção continua
    válida e o motivo da falha fica em ``erro_ia``. Nada é levantado.
    """
    achados = list(
        AchadoInspecao.objects.filter(
            condominio=inspecao.condominio, situacao=SituacaoAchado.ABERTO
        )
    )

    inspecao.modelo_ia = _modelo()
    inspecao.resumo_ia = ""
    inspecao.perguntas_ia = []
    inspecao.ordem_ia = []
    inspecao.erro_ia = ""

    if not achados:
        inspecao.save(
            update_fields=["resumo_ia", "perguntas_ia", "ordem_ia", "modelo_ia", "erro_ia"]
        )
        return inspecao

    try:
        resposta = llm.pedir_json_para(
            sistema=SISTEMA,
            pedido=_pedido(achados),
            base_url=getattr(settings, "EITHRA_INSPETOR_BASE_URL", ""),
            modelo=_modelo(),
            api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
            timeout=getattr(settings, "EITHRA_INSPETOR_TIMEOUT", 600.0),
            detalhar_recusa=True,
        )
    except llm.RecusaDaLeitura as recusa:
        # A recusa tem motivo — como um modelo que não existe —, e ele vai
        # para ``erro_ia``: assim a próxima falha dessas aparece em vez de se
        # esconder atrás da frase genérica.
        inspecao.erro_ia = _falha(recusa)
        inspecao.save(update_fields=["resumo_ia", "perguntas_ia", "ordem_ia", "modelo_ia", "erro_ia"])
        return inspecao

    if resposta is None:
        inspecao.erro_ia = _falha(None)
        inspecao.save(update_fields=["resumo_ia", "perguntas_ia", "ordem_ia", "modelo_ia", "erro_ia"])
        return inspecao

    resumo = str(resposta.get("resumo") or "").strip()
    problema = _problema_com_o_resumo(resumo, achados)
    if problema:
        # Uma data que não está em nenhum achado é invenção: vale mais não
        # mostrar resumo nenhum do que mostrar um número inventado.
        inspecao.erro_ia = problema
        inspecao.save(update_fields=["resumo_ia", "perguntas_ia", "ordem_ia", "modelo_ia", "erro_ia"])
        return inspecao

    inspecao.resumo_ia = resumo
    inspecao.ordem_ia = _ordem_valida(resposta.get("ordem"), achados)
    inspecao.perguntas_ia = _perguntas_validas(resposta.get("perguntas"))
    inspecao.erro_ia = ""
    inspecao.save(
        update_fields=["resumo_ia", "perguntas_ia", "ordem_ia", "modelo_ia", "erro_ia"]
    )
    return inspecao


def _modelo() -> str:
    return str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "").strip()


def _falha(recusa) -> str:
    """A frase da falha — sem o conteúdo enviado, sem segredo.

    Com uma recusa do serviço, mostra o motivo que ele mesmo deu (``HTTP 404:
    model 'X' not found``); sem recusa — desligado, fora do prazo, ilegível —,
    fica a frase discreta de sempre.
    """
    if recusa is None:
        return "A IA local não respondeu nesta rodada."
    if recusa.mensagem:
        return f"A IA local recusou o pedido (HTTP {recusa.status}: {recusa.mensagem})."
    return f"A IA local recusou o pedido (HTTP {recusa.status})."


def _pedido(achados) -> str:
    """O texto que vai para a IA: só o essencial do achado, nada de pessoa.

    Cada achado vira um objeto com a chave, a ficha, a gravidade, o título e o
    motivo — as mesmas palavras que as regras escreveram. Nada mais é enviado:
    o que não está nesta lista não existe para a IA.
    """
    enxuto = [
        {
            "chave": achado.chave,
            "ficha": achado.ficha,
            "gravidade": achado.gravidade,
            "titulo": achado.titulo,
            "motivo": achado.motivo,
        }
        for achado in achados
    ]
    return (
        "Achados abertos da conferência, em JSON:\n"
        f"{json.dumps(enxuto, ensure_ascii=False)}\n\n"
        "Escreva um resumo de até 5 frases, na ordem em que a síndica deveria "
        "olhar os casos, e até 5 perguntas úteis para ela. Use somente as "
        "chaves que aparecem acima, no campo \"ordem\". Não invente datas nem "
        "quantidades que não estejam nos achados."
    )


# ---------------------------------------------------------------------------
# Validação do que a IA devolveu
# ---------------------------------------------------------------------------

_DATA = re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b")
_DIAS = re.compile(r"\b(\d{1,4})\s*dias?\b", re.IGNORECASE)
_NUMERO = re.compile(r"\b\d{1,4}\b")


def _texto_dos_achados(achados) -> str:
    partes = []
    for achado in achados:
        partes.append(f"{achado.titulo} {achado.motivo}")
    return " ".join(partes)


def _datas_do_texto(texto) -> set[str]:
    return {_somente_dia_mes(achado) for achado in _DATA.findall(texto)}


def _somente_dia_mes(data: str) -> str:
    """Reduz "01/12/2026" e "01/12" à mesma forma "01/12"."""
    partes = data.split("/")
    return f"{partes[0].zfill(2)}/{partes[1].zfill(2)}"


def _problema_com_o_resumo(resumo: str, achados) -> str:
    """Devolve a frase do problema, ou vazio quando o resumo se sustenta.

    Duas coisas fazem um resumo ser recusado: uma data que não aparece em
    nenhum achado e uma quantidade de dias que também não aparece. As duas
    seriam invenção — e invenção não vai para a tela da síndica.
    """
    if not resumo:
        return "A IA local não escreveu resumo."

    base = _texto_dos_achados(achados)
    datas_conhecidas = _datas_do_texto(base)
    for data in _DATA.findall(resumo):
        if _somente_dia_mes(data) not in datas_conhecidas:
            return f"A IA local citou uma data que não está nos achados ({data})."

    numeros_conhecidos = set(_NUMERO.findall(base))
    for quantidade in _DIAS.findall(resumo):
        if quantidade not in numeros_conhecidos:
            return "A IA local citou uma quantidade de dias que não está nos achados."
    return ""


def _ordem_valida(ordem, achados) -> list[str]:
    """A ordem proposta pela IA, sem chave inventada.

    A chave que não está entre os achados é descartada: a IA não acrescenta nem
    remove nada da lista. A gravidade continua mandando — quem ordena de verdade
    é ``servicos.ordenar_achados``, que só usa esta ordem dentro de cada
    gravidade.
    """
    if not isinstance(ordem, list):
        return []
    conhecidas = {achado.chave for achado in achados}
    vistas = []
    for chave in ordem:
        texto = str(chave or "").strip()
        if texto and texto in conhecidas and texto not in vistas:
            vistas.append(texto)
    return vistas


def _perguntas_validas(perguntas) -> list[str]:
    """As perguntas da IA, em frases limpas e no máximo cinco."""
    if not isinstance(perguntas, list):
        return []
    limpas = [str(p).strip() for p in perguntas if str(p or "").strip()]
    return limpas[:MAXIMO_DE_PERGUNTAS]
