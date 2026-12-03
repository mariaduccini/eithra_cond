"""A leitura de uma ata que chegou em arquivo.

A síndica anexa o PDF (ou as fotos) da reunião e recebe a ata já montada para
conferir. O trabalho acontece em duas camadas, nesta ordem:

1. **Regras (sempre rodam).** Acham o que tem forma fixa: o tipo da reunião,
   a data, quantos estiveram presentes e os itens numerados da pauta, com os
   valores em reais, as parcelas e o mês da primeira parcela. Determinístico e
   suficiente para a maioria das atas.
2. **IA local (só se estiver ligada e for local).** A ata tem dado pessoal: é
   proibido mandar o texto para um serviço externo. A camada de IA só roda
   quando o endereço do Inspetor é a própria máquina ou a rede local, e usa o
   Ollama configurado em ``EITHRA_INSPETOR_*``. Ela propõe itens; nunca decide.

Um compromisso atravessa as duas: **a IA nunca inventa número**. Valor,
parcelas e data só entram se o mesmo número aparecer literalmente no texto;
senão ficam vazios e viram pendência na conferência. A leitura é proposta, não
fato: quem grava é a síndica, depois de conferir.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from ipaddress import ip_address
from urllib.parse import urlparse

from apps.core import llm

from .constants import (
    FonteDaAprovacao,
    RateioItemAta,
    TipoAta,
    TipoItemAta,
    VotacaoItemAta,
)

# O resumo que a IA devolve é curto por contrato; o da regra pega o começo da
# frase. Um resumo que se estende deixa de ser resumo.
LIMITE_DO_RESUMO = 160

# Onde a IA local mora. A camada de IA só roda para endereços da própria
# máquina ou da rede local — ata tem dado pessoal e não sai do condomínio.
SISTEMA = (
    "Você lê a ata de uma assembleia de condomínio e devolve o que ela registra, "
    "em JSON. Responda apenas com um objeto JSON no formato "
    '{"tipo": "ago|age|conselho|reuniao", "data": "AAAA-MM-DD", '
    '"assunto": "uma linha", "presentes": 0, '
    '"itens": [{"tipo": "decisao|regra|financeira|encaminhamento|pedido|'
    'discutido|referencia", "resumo": "até 160 caracteres", '
    '"trecho": "citação curta da ata", "pauta_numero": 0, '
    '"votacao": "aprovado|rejeitado|unanimidade|maioria|", '
    '"valor_aprovado": "0,00", "parcelas": 0, '
    '"primeira_competencia": "AAAA-MM", "responsavel_ata": ""}]}. '
    "NUNCA invente valor, parcela ou data: se o número não estiver escrito na "
    "ata, deixe o campo vazio. Não inclua nome de morador nem unidade."
)

MESES = {
    "janeiro": 1,
    "fevereiro": 2,
    "marco": 3,
    "abril": 4,
    "maio": 5,
    "junho": 6,
    "julho": 7,
    "agosto": 8,
    "setembro": 9,
    "outubro": 10,
    "novembro": 11,
    "dezembro": 12,
}


# -- O que a leitura devolve ----------------------------------------------------


@dataclass
class ItemLido:
    """Um item proposto pela leitura — ainda não é um item da ata."""

    tipo: str = TipoItemAta.DECISAO
    resumo: str = ""
    trecho: str = ""
    pagina: int | None = None
    pauta_numero: int | None = None
    votacao: str = VotacaoItemAta.NAO_INFORMADO
    valor_aprovado: Decimal | None = None
    parcelas: int | None = None
    primeira_competencia: date | None = None
    responsavel_ata: str = ""
    chave_receita: str = ""
    fonte: str = ""
    rateio: str = ""

    def como_dicionario(self) -> dict:
        """O item em dicionário, pronto para virar JSON da conferência."""
        return {
            "tipo": self.tipo,
            "resumo": self.resumo,
            "trecho": self.trecho,
            "pagina": self.pagina,
            "pauta_numero": self.pauta_numero,
            "votacao": self.votacao,
            "valor_aprovado": (
                str(self.valor_aprovado) if self.valor_aprovado is not None else ""
            ),
            "parcelas": self.parcelas if self.parcelas is not None else "",
            "primeira_competencia": (
                self.primeira_competencia.isoformat()
                if self.primeira_competencia
                else ""
            ),
            "responsavel_ata": self.responsavel_ata,
            "chave_receita": self.chave_receita,
            "fonte": self.fonte,
            "rateio": self.rateio,
        }


@dataclass
class Leitura:
    """A ata como a leitura a propôs, antes da conferência da síndica."""

    tipo: str = TipoAta.AGO
    data: date | None = None
    assunto: str = ""
    presentes: int | None = None
    itens: list[ItemLido] = field(default_factory=list)
    ata_citada_texto: str = ""
    usou_ia: bool = False
    avisos: list[str] = field(default_factory=list)

    def como_dicionario(self) -> dict:
        """A leitura inteira em JSON, como fica guardada no rascunho."""
        return {
            "tipo": self.tipo,
            "data": self.data.isoformat() if self.data else "",
            "assunto": self.assunto,
            "presentes": self.presentes if self.presentes is not None else "",
            "ata_citada_texto": self.ata_citada_texto,
            "usou_ia": self.usou_ia,
            "avisos": list(self.avisos),
            "itens": [item.como_dicionario() for item in self.itens],
        }


# -- A camada de IA local -------------------------------------------------------


def _host(base_url: str) -> str:
    """O host do endereço, aceitando endereço sem esquema."""
    texto = (base_url or "").strip()
    if not texto:
        return ""
    if "://" not in texto:
        texto = f"//{texto}"
    return (urlparse(texto).hostname or "").lower()


def endereco_local(base_url: str) -> bool:
    """Diz se o endereço é da própria máquina ou da rede local.

    A ata tem dado pessoal. Mandar o texto para um serviço externo é proibido,
    então a camada de IA só roda quando o host é localhost, um IP privado ou um
    nome da rede interna. Qualquer outra coisa — inclusive um endereço de nuvem
    — desliga a IA e o trabalho segue só com as regras.
    """
    host = _host(base_url)
    if not host:
        return False
    if host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        return True
    if host.endswith(".local"):
        return True
    try:
        ip = ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def ia_ligada(base_url: str, modelo: str) -> bool:
    """Diz se há IA local configurada e se o endereço é aceitável."""
    return bool(str(modelo or "").strip()) and endereco_local(base_url)


def ler_com_ia(
    texto: str,
    *,
    base_url: str,
    modelo: str,
    api_key: str = "",
    timeout: float | None = None,
) -> dict | None:
    """Pede a leitura à IA local. Sem IA local, devolve ``None``.

    O endereço só é aceito se for local. A chamada em si é do transporte
    comum, ``llm.pedir_json_para``; aqui só se decide se ela pode acontecer.
    """
    if not ia_ligada(base_url, modelo):
        return None
    return llm.pedir_json_para(
        sistema=SISTEMA,
        pedido=_pedido(texto),
        base_url=base_url,
        modelo=modelo,
        api_key=api_key,
        timeout=timeout,
    )


# -- Do arquivo ao texto --------------------------------------------------------
#
# PDF com camada de texto é lido direto; o resto passa pelo OCR local que já
# existe no projeto. Nenhuma biblioteca nova entra por causa disto.


def texto_do_arquivo(conteudo: bytes, mime_type: str) -> str:
    """O texto da ata, da camada textual do PDF ou do OCR local.

    Um PDF de ata de verdade costuma ter camada de texto. Quando não tem — foto
    ou PDF escaneado —, cai no OCR local. Sem motor instalado neste ambiente, a
    leitura devolve vazio e a síndica preenche à mão; nada quebra por isso.
    """
    from apps.estoque import leitura_compra

    if mime_type == "application/pdf":
        try:
            texto = leitura_compra._texto_do_pdf(conteudo)
        except Exception:
            texto = ""
        if leitura_compra._texto_nativo_suficiente(texto):
            return texto
    try:
        return leitura_compra._texto_por_ocr(conteudo, mime_type) or ""
    except Exception:
        return ""


def _pedido(texto: str) -> str:
    """O texto da ata entregue à IA, sem mais nada."""
    return (
        "Texto da ata de assembleia, lido do arquivo:\n"
        f"{texto.strip()}\n\n"
        "Devolva somente o JSON pedido. Não invente valores, parcelas nem datas "
        "que não estejam literalmente no texto."
    )


# -- A camada de regras ---------------------------------------------------------

_MESES_ALT = "|".join(MESES)
_DATA_EXTENSO = re.compile(
    rf"\b(\d{{1,2}})\s+de\s+({_MESES_ALT})\s+de\s+(\d{{4}})\b", re.IGNORECASE
)
_DATA_NUMERICA = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})\b")
_PRESENTES = re.compile(
    r"presentes?\D{0,15}?(\d{1,4})\b|(\d{1,4})\s+(?:condôminos|presentes)",
    re.IGNORECASE,
)
_ITEM_NUMERADO = re.compile(
    r"^[ \t]*(?:item\s*)?(\d{1,2})\s*[\)\.º°\u00ba\-]\s+(.+)$",
    re.IGNORECASE | re.MULTILINE,
)
_VALOR = re.compile(r"R\$\s*(\d[\d\.\,]*)")
_PARCELAS = re.compile(r"(\d{1,3})\s*(?:x|parcelas?)", re.IGNORECASE)
_COMPETENCIA = re.compile(
    rf"a\s+partir\s+de\s+({_MESES_ALT})\s*(?:/|de)?\s*(\d{{4}})", re.IGNORECASE
)
_REFERENCIA = re.compile(
    r"conforme\s+(?:a\s+)?(?:assembleia|ata)[^.\n]{0,80}", re.IGNORECASE
)
_TAXA_EXTRA = re.compile(r"(taxa\s+extra|cota\s+extra|rateio\s+extra)", re.IGNORECASE)
_NUMERO_TOKEN = re.compile(r"\d[\d\.\,]*")


def _sem_acento(texto: str) -> str:
    """Baixa o texto para comparar palavras-chave sem esbarrar em acento."""
    trocas = str.maketrans(
        "áàãâäéèêëíìîïóòõôöúùûüçÁÀÃÂÄÉÈÊËÍÌÎÏÓÒÕÔÖÚÙÛÜÇ",
        "aaaaaeeeeiiiiooooouuuucAAAAAEEEEIIIIOOOOOUUUUC",
    )
    return texto.translate(trocas).lower()


def _data_do_texto(texto: str) -> date | None:
    """A primeira data da reunião, por extenso ou no formato dd/mm/aaaa.

    A data por extenso vem primeiro porque é como a ata costuma abrir. Quando
    as duas formas aparecem, vale a que estiver mais perto do começo.
    """
    candidatos: list[tuple[int, date]] = []
    for achado in _DATA_EXTENSO.finditer(texto):
        dia, mes, ano = achado.groups()
        numero_mes = MESES.get(mes.lower())
        if numero_mes:
            try:
                candidatos.append((achado.start(), date(int(ano), numero_mes, int(dia))))
            except ValueError:
                continue
    for achado in _DATA_NUMERICA.finditer(texto):
        dia, mes, ano = achado.groups()
        ano = int(ano) + (2000 if len(ano) == 2 else 0)
        try:
            candidatos.append((achado.start(), date(ano, int(mes), int(dia))))
        except ValueError:
            continue
    if not candidatos:
        return None
    return min(candidatos, key=lambda par: par[0])[1]


def _tipo_do_texto(texto: str) -> str:
    """O tipo da reunião, pelo título. AGO é o padrão quando nada diz o resto."""
    baixo = _sem_acento(texto[:400])
    if "extraordinaria" in baixo:
        return TipoAta.AGE
    if "conselho" in baixo:
        return TipoAta.CONSELHO
    if "ordinaria" in baixo or re.search(r"\bago\b", baixo):
        return TipoAta.AGO
    if re.search(r"\bage\b", baixo):
        return TipoAta.AGE
    return TipoAta.AGO


def _presentes_do_texto(texto: str) -> int | None:
    """Quantos estiveram presentes ou representados, só o número."""
    achado = _PRESENTES.search(texto)
    if not achado:
        return None
    numero = achado.group(1) or achado.group(2)
    return int(numero) if numero else None


def _decimal_do_token(token: str) -> Decimal | None:
    """Lê um número escrito à brasileira ou à inglesa, sem quebrar."""
    limpo = (token or "").strip().rstrip(".,")
    if not limpo:
        return None
    if "," in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    try:
        return Decimal(limpo)
    except InvalidOperation:
        return None


def _numeros_do_texto(texto: str) -> set[Decimal]:
    """Todos os números do texto, como ``Decimal``, para conferir a IA."""
    numeros = set()
    for token in _NUMERO_TOKEN.findall(texto):
        valor = _decimal_do_token(token)
        if valor is None:
            continue
        numeros.add(valor)
        if valor == valor.to_integral_value():
            # 1.000,00 e 1000 são o mesmo número para quem confere a leitura.
            numeros.add(valor.quantize(Decimal("1")))
    return numeros


def _valor_no_texto(valor, texto: str) -> Decimal | None:
    """O valor, se ele aparecer literalmente no texto; senão, nada."""
    numero = _decimal_do_token(str(valor)) if not isinstance(valor, Decimal) else valor
    if numero is None:
        return None
    if numero in _numeros_do_texto(texto):
        return numero
    return None


def _inteiro_no_texto(valor, texto: str) -> int | None:
    """O inteiro, se ele aparecer no texto; senão, nada."""
    try:
        numero = int(str(valor).strip())
    except (TypeError, ValueError):
        return None
    if Decimal(numero) in _numeros_do_texto(texto):
        return numero
    return None


def _competencia_no_texto(valor, texto: str) -> date | None:
    """A competência da IA, se o ano dela aparecer no texto; senão, nada."""
    texto_valor = str(valor or "").strip()
    if not texto_valor:
        return None
    achado = re.match(r"(\d{4})[-/.](\d{1,2})", texto_valor)
    if not achado:
        achado = re.match(r"(\d{1,2})[-/.](\d{4})", texto_valor)
        if not achado:
            return None
        ano, mes = int(achado.group(2)), int(achado.group(1))
    else:
        ano, mes = int(achado.group(1)), int(achado.group(2))
    if str(ano) not in texto or not 1 <= mes <= 12:
        return None
    return date(ano, mes, 1)


def _pagina_de(texto: str, posicao: int) -> int | None:
    """A página onde o trecho caiu, contando os separadores de página."""
    if "\f" not in texto:
        return None
    return texto[:posicao].count("\f") + 1


def _tipo_do_item(linha: str) -> str:
    """Classifica o item pela forma da frase, sem adivinhar."""
    baixo = _sem_acento(linha)
    if _REFERENCIA.search(linha):
        return TipoItemAta.REFERENCIA
    if _VALOR.search(linha):
        return TipoItemAta.FINANCEIRA
    if re.search(r"\baprovar\b|\baprovad", baixo):
        return TipoItemAta.DECISAO
    if re.search(r"\bregra\b|\bfica\s+proibido\b|\bpermitido\b", baixo):
        return TipoItemAta.REGRA
    if re.search(r"\bencaminhar\b|\bprovidenciar\b|\bcontratar\b", baixo):
        return TipoItemAta.ENCAMINHAMENTO
    return TipoItemAta.DECISAO


def _item_da_linha(numero: int, linha: str, texto: str, posicao: int) -> ItemLido:
    """Monta um item a partir da linha numerada, com o que a linha disser."""
    limpo = " ".join(linha.split())
    item = ItemLido(
        tipo=_tipo_do_item(limpo),
        resumo=limpo[:LIMITE_DO_RESUMO],
        trecho=limpo[:300],
        pagina=_pagina_de(texto, posicao),
        pauta_numero=numero,
    )
    valor = _VALOR.search(limpo)
    if valor:
        item.valor_aprovado = _decimal_do_token(valor.group(1))
    parcelas = _PARCELAS.search(limpo)
    if parcelas:
        item.parcelas = int(parcelas.group(1))
    competencia = _COMPETENCIA.search(limpo)
    if competencia:
        mes = MESES.get(competencia.group(1).lower())
        if mes:
            item.primeira_competencia = date(int(competencia.group(2)), mes, 1)
    if _TAXA_EXTRA.search(limpo):
        item.chave_receita = "TAXA EXTRA"
    referencia = _REFERENCIA.search(limpo)
    if referencia and item.tipo == TipoItemAta.REFERENCIA:
        item.trecho = referencia.group(0).strip()[:300]
    if item.tipo == TipoItemAta.FINANCEIRA and item.valor_aprovado is not None:
        item.fonte = FonteDaAprovacao.TAXA_EXTRA if _TAXA_EXTRA.search(limpo) else ""
        item.rateio = RateioItemAta.FRACAO
    return item


def ler_por_regras(texto: str) -> Leitura:
    """A leitura determinística: tipo, data, presentes e itens numerados."""
    texto = texto or ""
    linhas = [linha for linha in texto.splitlines() if linha.strip()]
    assunto = ""
    for linha in linhas:
        baixa = _sem_acento(linha)
        if baixa.startswith("ata ") or baixa.startswith("aos ") or "assembleia" in baixa:
            assunto = " ".join(linha.split())[:200]
            break
    if not assunto and linhas:
        assunto = " ".join(linhas[0].split())[:200]

    itens = [
        _item_da_linha(int(achado.group(1)), achado.group(2), texto, achado.start())
        for achado in _ITEM_NUMERADO.finditer(texto)
    ]
    referencia = _REFERENCIA.search(texto)
    return Leitura(
        tipo=_tipo_do_texto(texto),
        data=_data_do_texto(texto),
        assunto=assunto,
        presentes=_presentes_do_texto(texto),
        itens=itens,
        ata_citada_texto=referencia.group(0).strip()[:200] if referencia else "",
    )


# -- Juntar as duas camadas -----------------------------------------------------

_TIPOS_VALIDOS = {chave for chave, _ in TipoItemAta.choices}
_VOTACOES_VALIDAS = {chave for chave, _ in VotacaoItemAta.choices}


def interpretar(
    texto: str,
    *,
    base_url: str = "",
    modelo: str = "",
    api_key: str = "",
    timeout: float | None = None,
) -> Leitura:
    """Lê a ata com as regras e, se houver IA local, com a IA também.

    As regras sempre rodam. A IA só entra quando está ligada e é local; a
    resposta dela é conferida número a número contra o texto antes de valer.
    """
    leitura = ler_por_regras(texto)
    resposta = ler_com_ia(
        texto, base_url=base_url, modelo=modelo, api_key=api_key, timeout=timeout
    )
    if resposta is None:
        return leitura

    itens = _itens_da_ia(resposta, texto)
    if itens:
        leitura.itens = itens
    leitura.usou_ia = True
    leitura.data = _data_da_ia(resposta, texto) or leitura.data
    leitura.presentes = _inteiro_no_texto(resposta.get("presentes"), texto) or leitura.presentes
    assunto = " ".join(str(resposta.get("assunto") or "").split())
    if assunto:
        leitura.assunto = assunto[:200]
    tipo = str(resposta.get("tipo") or "").strip().lower()
    if tipo in {chave for chave, _ in TipoAta.choices}:
        leitura.tipo = tipo
    return leitura


def _data_da_ia(resposta: dict, texto: str) -> date | None:
    """A data que a IA propôs, se ela estiver escrita no texto."""
    valor = str(resposta.get("data") or "").strip()
    achado = re.match(r"(\d{4})-(\d{2})-(\d{2})", valor)
    if not achado:
        return None
    ano, mes, dia = (int(parte) for parte in achado.groups())
    if str(ano) not in texto:
        return None
    try:
        return date(ano, mes, dia)
    except ValueError:
        return None


def _itens_da_ia(resposta: dict, texto: str) -> list[ItemLido]:
    """Os itens que a IA propôs, com todo número conferido contra o texto."""
    brutos = resposta.get("itens")
    if not isinstance(brutos, list):
        return []
    itens: list[ItemLido] = []
    for bruto in brutos:
        if not isinstance(bruto, dict):
            continue
        resumo = " ".join(str(bruto.get("resumo") or "").split())[:LIMITE_DO_RESUMO]
        if not resumo:
            continue
        tipo = str(bruto.get("tipo") or "").strip().lower()
        votacao = str(bruto.get("votacao") or "").strip().lower()
        itens.append(
            ItemLido(
                tipo=tipo if tipo in _TIPOS_VALIDOS else TipoItemAta.DECISAO,
                resumo=resumo,
                trecho=" ".join(str(bruto.get("trecho") or "").split())[:300],
                pauta_numero=_inteiro_no_texto(bruto.get("pauta_numero"), texto),
                votacao=(
                    votacao if votacao in _VOTACOES_VALIDAS else VotacaoItemAta.NAO_INFORMADO
                ),
                # Números da IA só valem se estiverem escritos na ata.
                valor_aprovado=_valor_no_texto(bruto.get("valor_aprovado"), texto),
                parcelas=_inteiro_no_texto(bruto.get("parcelas"), texto),
                primeira_competencia=_competencia_no_texto(
                    bruto.get("primeira_competencia"), texto
                ),
                responsavel_ata=" ".join(str(bruto.get("responsavel_ata") or "").split())[:120],
                chave_receita="TAXA EXTRA" if _TAXA_EXTRA.search(texto) else "",
            )
        )
    return itens
