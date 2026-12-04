"""A leitura da validade de um documento que chegou em arquivo.

A síndica anexa o PDF de um AVCB, de uma apólice, de um laudo ou de um contrato
e recebe os campos já preenchidos para conferir: o tipo, o emissor, o número e,
acima de tudo, até quando aquilo vale. Assim os Vencimentos e o Inspetor ficam
certos sem digitação.

O trabalho acontece em duas camadas, nesta ordem:

1. **Regras (sempre rodam).** Acham o que tem forma fixa: as datas depois de
   "válido até", "validade", "vigência", "vencimento" e "até"; os números depois
   de "nº", "apólice", "certificado"; o CNPJ; e o tipo pelas palavras-chave de
   cada documento (AVCB, apólice, SPDA, estanqueidade, inspeção predial,
   extintor, contrato). Determinístico e suficiente para a maioria dos casos.
2. **IA local (só se estiver ligada e for local).** Entra quando a regra não
   achou a validade. O documento pode ter dado pessoal, então a camada de IA só
   roda quando o endereço do Inspetor é a própria máquina ou a rede local, e usa
   o Ollama configurado em ``EITHRA_INSPETOR_*``.

Um compromisso atravessa as duas: **a IA nunca inventa data**. A validade que
ela propõe só entra se a mesma data aparecer literalmente no texto — mesmo dia,
mês e ano; senão fica vazia e vira o chip âmbar "+ validade" na conferência. A
leitura é proposta, não fato: quem grava é a síndica, depois de conferir.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date

from django.conf import settings

from apps.core import llm

from .importacao import endereco_local, ia_ligada, texto_do_arquivo

# Onde a IA local mora. A camada de IA só roda para endereços da própria
# máquina ou da rede local — documento pode ter dado pessoal e não sai do
# condomínio.
SISTEMA = (
    "Você lê um documento de condomínio (AVCB, apólice, laudo, contrato) e "
    "devolve o que ele registra, em JSON. Responda apenas com um objeto JSON no "
    'formato {"tipo": "avcb|apolice|spda|estanqueidade|inspecao_predial|'
    'extintor|contrato|", "emissor": "", "numero": "", "validade": "AAAA-MM-DD"}. '
    "Use o campo validade apenas quando a data estiver escrita no documento; "
    "senão deixe vazio. NUNCA invente data, número nem emissor."
)

# -- As regras ------------------------------------------------------------------

# Os meses por extenso, sem acento, como a normalização os deixa.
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
_MESES_ALT = "|".join(MESES)

# Uma data numérica (15/03/2027, 15-03-2027) ou por extenso (15 de março de 2027).
_DATA_NUMERICA = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\b")
_DATA_EXTENSO = re.compile(
    rf"\b(\d{{1,2}})\s+de\s+({_MESES_ALT})\s+de\s+(\d{{4}})\b", re.IGNORECASE
)

# O rótulo que diz que a data seguinte é a validade. "Até" sozinho vale, porque
# é assim que a maioria dos certificados escreve ("Até 15/03/2027").
_ROTULO_VALIDADE = (
    r"(?:v[aá]lid[oa]\s+at[eé]|validade|vig[eê]ncia|vencimento|vence\s+em|at[eé])"
)
_VALIDADE_NUMERICA = re.compile(
    rf"{_ROTULO_VALIDADE}\D{{0,20}}?(\d{{1,2}}[/.\-]\d{{1,2}}[/.\-]\d{{2,4}})",
    re.IGNORECASE,
)
_VALIDADE_EXTENSO = re.compile(
    rf"{_ROTULO_VALIDADE}\D{{0,20}}?(\d{{1,2}}\s+de\s+(?:{_MESES_ALT})\s+de\s+\d{{4}})",
    re.IGNORECASE,
)

# O número do documento vem depois do rótulo dele.
_NUMERO = re.compile(
    r"(?:n[º°o]\.?|n[uú]mero|ap[oó]lice|certificado|processo)\s*"
    r"(?:n[º°o]\.?)?\s*[:\-]?\s*([A-Z0-9][A-Z0-9./\-]{3,})",
    re.IGNORECASE,
)
_CNPJ = re.compile(r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}")

# O tipo pelas palavras que o documento traz. A ordem importa: o primeiro que
# casa vence, então o mais específico vem antes.
PALAVRAS_DE_TIPO = (
    ("avcb", ("avcb", "auto de vistoria", "corpo de bombeiros")),
    ("inspecao_predial", ("inspecao predial", "nbr 16747")),
    ("spda", ("spda", "para-raios", "para raios", "descarga atmosferica")),
    ("estanqueidade", ("estanqueidade", "glp", "gas canalizado")),
    ("extintor", ("extintor",)),
    ("apolice", ("apolice", "seguradora", "seguro")),
    ("contrato", ("contrato",)),
)

# Como o tipo lido casa com o nome de um tipo de documento já cadastrado. A
# comparação é por palavra, sem acento e em minúsculas, como o sistema casa
# nomes em outros lugares; sem palavra conhecida, nada é escolhido.
PALAVRAS_DO_TIPO_NO_CATALOGO = {
    "avcb": ("avcb",),
    "inspecao_predial": ("inspecao predial",),
    "spda": ("spda",),
    "estanqueidade": ("estanqueidade",),
    "extintor": ("extintor",),
    "apolice": ("apolice", "seguro"),
    "contrato": ("contrato",),
}


def _sem_acento(texto: str) -> str:
    """O texto em minúsculas e sem acento, para as palavras casarem."""
    base = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in base if not unicodedata.combining(c)).lower()


def _data_iso(dia: int, mes: int, ano: int) -> str | None:
    """A data em AAAA-MM-DD, ou ``None`` quando o dia ou o mês não existem."""
    if ano < 100:
        ano += 2000
    try:
        return date(ano, mes, dia).isoformat()
    except ValueError:
        return None


def _iso_da_numerica(texto: str) -> str | None:
    partes = re.match(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", texto)
    if not partes:
        return None
    return _data_iso(int(partes.group(1)), int(partes.group(2)), int(partes.group(3)))


def _iso_do_extenso(texto: str) -> str | None:
    partes = re.match(r"(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})", texto, re.IGNORECASE)
    if not partes:
        return None
    mes = MESES.get(_sem_acento(partes.group(2)))
    if not mes:
        return None
    return _data_iso(int(partes.group(1)), mes, int(partes.group(3)))


def candidatos_de_data(texto: str) -> list[str]:
    """Todas as datas que o texto traz, em AAAA-MM-DD, na ordem, sem repetir."""
    vistas: list[str] = []
    for achado in _DATA_NUMERICA.finditer(texto or ""):
        iso = _iso_da_numerica(achado.group(0))
        if iso and iso not in vistas:
            vistas.append(iso)
    for achado in _DATA_EXTENSO.finditer(_sem_acento(texto or "")):
        iso = _iso_do_extenso(achado.group(0))
        if iso and iso not in vistas:
            vistas.append(iso)
    return vistas


def validade_rotulada(texto: str) -> str | None:
    """A data que vem logo depois de um rótulo de validade, se houver alguma."""
    achado = _VALIDADE_NUMERICA.search(texto or "")
    if achado:
        return _iso_da_numerica(achado.group(1))
    achado = _VALIDADE_EXTENSO.search(_sem_acento(texto or ""))
    if achado:
        return _iso_do_extenso(achado.group(1))
    return None


def _emissor_do_texto(texto: str) -> str:
    """O emissor provável: o que vem antes do CNPJ, na linha dele.

    É a leitura mais simples que funciona: "Nome da empresa CNPJ 12.345..."
    vira "Nome da empresa". Sem CNPJ, o emissor fica para a IA ou para a mão.
    """
    for linha in (texto or "").splitlines():
        achado = _CNPJ.search(linha)
        if not achado:
            continue
        nome = linha[: achado.start()].strip(" \t-–:.,")
        if nome and len(nome) <= 120:
            return nome
    return ""


def _numero_do_texto(texto: str) -> str:
    """O número que segue um rótulo de número, apólice ou certificado."""
    achado = _NUMERO.search(texto or "")
    return achado.group(1).strip() if achado else ""


def _tipo_do_texto(texto: str) -> str:
    """O tipo do documento pelas palavras que ele traz."""
    normalizado = _sem_acento(texto or "")
    for tipo, palavras in PALAVRAS_DE_TIPO:
        if any(palavra in normalizado for palavra in palavras):
            return tipo
    return ""


def sugerir_do_texto(texto: str) -> dict:
    """O que as regras sozinhas conseguem ler do texto.

    Devolve o tipo, o emissor, o número, a validade rotulada e todas as datas
    candidatas. Um texto sem rótulo de validade fica com ``validade`` vazia e
    ``candidatos`` preenchido — é o que a tela usa para oferecer as datas em
    botões em vez de escolher uma por conta própria.
    """
    candidatos = candidatos_de_data(texto)
    return {
        "tipo": _tipo_do_texto(texto),
        "emissor": _emissor_do_texto(texto),
        "numero": _numero_do_texto(texto),
        "validade": validade_rotulada(texto) or "",
        "candidatos": candidatos,
        "usou_ia": False,
    }


# -- A camada de IA local -------------------------------------------------------


def _slug_tipo(valor) -> str:
    """O tipo que a IA devolveu, reduzido a uma das palavras conhecidas."""
    normalizado = _sem_acento(str(valor or "")).strip().replace(" ", "_")
    for tipo, _palavras in PALAVRAS_DE_TIPO:
        if normalizado == tipo:
            return tipo
    return ""


def _pedido(texto: str) -> str:
    """O texto entregue à IA, sem mais nada."""
    return (
        "Documento do condomínio, lido do arquivo:\n"
        f"{texto.strip()}\n\n"
        "Devolva somente o JSON pedido. Não invente valores, números nem datas "
        "que não estejam literalmente no texto."
    )


def ler_com_ia(
    texto: str,
    *,
    base_url: str,
    modelo: str,
    api_key: str = "",
    timeout: float | None = None,
) -> dict | None:
    """Pede a leitura à IA local. Sem IA local, devolve ``None``.

    O endereço só é aceito se for local. A chamada em si é do transporte comum,
    ``llm.pedir_json_para``; aqui só se decide se ela pode acontecer.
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


def _aplicar_ia(dados: dict, resposta: dict, texto: str) -> None:
    """Junta o que a IA achou ao que as regras já tinham, sem inventar nada.

    Cada campo só é preenchido quando a regra o deixou vazio. O número e a
    validade da IA só entram se aparecerem literalmente no texto — a validade,
    pela lista de datas candidatas; o número, por conter o próprio valor.
    """
    if not dados["tipo"]:
        dados["tipo"] = _slug_tipo(resposta.get("tipo"))
    if not dados["emissor"]:
        dados["emissor"] = str(resposta.get("emissor") or "").strip()
    if not dados["numero"]:
        numero = str(resposta.get("numero") or "").strip()
        if numero and numero in texto:
            dados["numero"] = numero
    if not dados["validade"]:
        validade = _iso_da_valor(resposta.get("validade"))
        if validade and validade in dados["candidatos"]:
            dados["validade"] = validade
    dados["usou_ia"] = True


def _iso_da_valor(valor) -> str:
    """A data que a IA devolveu, em AAAA-MM-DD, aceitando ISO ou d/m/AAAA."""
    texto = str(valor or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", texto):
        return texto
    return _iso_da_numerica(texto) or ""


def interpretar(
    texto: str,
    *,
    base_url: str = "",
    modelo: str = "",
    api_key: str = "",
    timeout: float | None = None,
) -> dict:
    """Lê o texto pelas regras e, se preciso e possível, pela IA local.

    A IA só é chamada quando as regras não acharam a validade e há IA local
    configurada. O que ela propõe passa pela mesma conferência das regras: nada
    que não esteja no texto entra.
    """
    dados = sugerir_do_texto(texto)
    if dados["validade"]:
        return dados

    resposta = ler_com_ia(
        texto, base_url=base_url, modelo=modelo, api_key=api_key, timeout=timeout
    )
    if resposta is None:
        return dados

    _aplicar_ia(dados, resposta, texto)
    return dados


def ler_arquivo(
    conteudo: bytes,
    mime_type: str,
    *,
    base_url: str = "",
    modelo: str = "",
    api_key: str = "",
    timeout: float | None = None,
) -> dict:
    """Lê o arquivo — camada de texto do PDF ou OCR local — e propõe os campos."""
    texto = texto_do_arquivo(conteudo, mime_type)
    return interpretar(
        texto, base_url=base_url, modelo=modelo, api_key=api_key, timeout=timeout
    )


def endereco_aceito(base_url: str) -> bool:
    """Se o endereço da IA é local — a mesma regra da leitura de ata."""
    return endereco_local(base_url)


def configuracao_do_inspetor() -> dict:
    """A IA local do Inspetor, como o resto do sistema a lê.

    Vive aqui para que o cadastro e a leitura do arquivo guardado usem a mesma
    configuração — e para que trocar de modelo não exija mexer em duas telas.
    """
    return {
        "base_url": getattr(settings, "EITHRA_INSPETOR_BASE_URL", ""),
        "modelo": str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "").strip(),
        "api_key": getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        "timeout": getattr(settings, "EITHRA_INSPETOR_TIMEOUT", 600.0),
    }


def tipo_no_catalogo(slug: str, tipos) -> str:
    """A chave do tipo cadastrado que casa com o tipo lido, se houver.

    ``tipos`` é uma lista de pares ``(chave, nome)``. O casamento é por palavra,
    sem acento e em minúsculas; sem tipo lido ou sem tipo cadastrado que caiba,
    devolve vazio — a tela continua como estava, sem escolher por conta própria.
    """
    palavras = PALAVRAS_DO_TIPO_NO_CATALOGO.get(slug or "", ())
    if not palavras:
        return ""
    for chave, nome in tipos:
        normalizado = _sem_acento(nome)
        if any(palavra in normalizado for palavra in palavras):
            return str(chave)
    return ""
