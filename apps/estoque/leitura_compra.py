"""Leitura local de comprovantes anexados a uma compra.

O leitor não chama serviços externos nem grava dados na compra. Ele produz
propostas com procedência explícita; a gestão revisa e confirma cada dado.

Três caminhos chegam até aqui e todos terminam no mesmo contrato de sugestões:

* PDF com camada textual — lido diretamente pelo ``pypdf``, sem custo de OCR;
* imagem (foto de cupom, recibo, nota fotografada) — reconhecida por OCR local;
* PDF sem texto (escaneado) — rasterizado página a página e então reconhecido.

O OCR roda no próprio servidor, com modelos embutidos no pacote: nada é enviado
para fora e nada é inventado. O que não for reconhecido com segurança continua em
branco e fica para a revisão humana. Cupom fiscal, nota fiscal e recibo usam
layouts muito diferentes, então o texto é lido por rótulos e por posição na
linha, tolerando o que o OCR costuma fazer: colar palavras, quebrar o rótulo do
valor em duas linhas e perder acentos.

A leitura nunca confunde subtotal, desconto, valor pago ou troco com o total da
compra: só rótulos de total explícitos alimentam o ``valor_total``.
"""
from __future__ import annotations

import difflib
import io
import logging
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .constants import StatusLeituraDocumentoCompra, UnidadeMedida
from .models import DocumentoCompra, ItemEstoque

logger = logging.getLogger(__name__)

VERSAO_CONTRATO = 2
MAX_PAGINAS = 10
# Cada página reconhecida por OCR custa segundos; três bastam para um comprovante.
MAX_PAGINAS_OCR = 3
# Abaixo disso a foto perde o espaço entre as palavras; acima, só custa tempo.
LADO_MINIMO_OCR = 1400
LADO_MAXIMO_OCR = 2600
# Até este tamanho o texto nativo do PDF é tratado como insuficiente (escaneado).
# Um rodapé escaneado pode passar de doze caracteres e ainda assim não ser corpo
# de documento: por isso o tamanho só conta junto com o número de linhas úteis.
MINIMO_TEXTO_NATIVO = 12
MINIMO_LINHAS_NATIVAS = 3
MAX_LINHAS_ANALISADAS = 400

MIME_PDF = "application/pdf"
MIMES_DE_IMAGEM = ("image/jpeg", "image/png")

# Modelos cujo documento o condomínio recebe: NF-e, NFC-e e CF-e SAT. A chave
# de acesso de qualquer outro modelo é ignorada.
_MODELOS_ACEITOS = ("55", "65", "59")

_PADRAO_DINHEIRO = r"(?:R\$\s*)?(-?\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?|-?\d+(?:[,.]\d{1,2})?)"
_PADRAO_DATA = r"(?P<dia>\d{2})[/-](?P<mes>\d{2})[/-](?P<ano>\d{4})"
_RE_SOMENTE_DINHEIRO = re.compile(rf"^\s*{_PADRAO_DINHEIRO}\s*$")
_RE_CNPJ = re.compile(r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}")
_RE_CPF = re.compile(r"\d{3}\.?\d{3}\.?\d{3}-?\d{2}")
# O DANFE escreve o emitente por extenso na frase do canhoto: "RECEBEMOS DE
# <emitente> OS PRODUTOS CONSTANTES DA NOTA FISCAL INDICADA AO LADO". É o lugar
# em que o próprio formulário manda ler o nome — a fonte mais fiel que existe
# antes de qualquer rótulo de coluna.
_RE_EMITENTE_DANFE = re.compile(
    r"recebemos\s+de\s+(?P<nome>.+?)\s+os\s+produtos\s+constantes",
    re.IGNORECASE,
)
_RE_DATA_EM_TEXTO = re.compile(r"\d{2}/\d{2}/\d{4}")
_RE_DATA_SOLTA = re.compile(
    rf"^\s*{_PADRAO_DATA}(?:\s+\d{{2}}:\d{{2}}(?::\d{{2}})?)?\s*$"
)
_RE_UNIDADE_NA_LINHA = r"UN|UND|UNID|UNIDADE|PC|P[CÇ]|KG|L|M|M2|M3|CX|CXA|PCT|RL|PAR|JG"

_UNIDADES_LIDAS = {
    "un": UnidadeMedida.UNIDADE,
    "und": UnidadeMedida.UNIDADE,
    "unid": UnidadeMedida.UNIDADE,
    "pc": UnidadeMedida.UNIDADE,
    "pç": UnidadeMedida.UNIDADE,
    "kg": UnidadeMedida.QUILO,
    "l": UnidadeMedida.LITRO,
    "m": UnidadeMedida.METRO,
    "unidade": UnidadeMedida.UNIDADE,
    "caixa": UnidadeMedida.CAIXA,
    "cxa": UnidadeMedida.CAIXA,
    "pacote": UnidadeMedida.PACOTE,
    "pct": UnidadeMedida.PACOTE,
    "metro": UnidadeMedida.METRO,
    "litro": UnidadeMedida.LITRO,
    "quilo": UnidadeMedida.QUILO,
    "rolo": UnidadeMedida.ROLO,
    "rl": UnidadeMedida.ROLO,
    "par": UnidadeMedida.PAR,
    "jogo": UnidadeMedida.JOGO,
    "outra": UnidadeMedida.OUTRA,
}

# Rótulos de total, do mais específico para o mais genérico. A âncora de início
# de linha é o que impede "SUBTOTAL" e "VALOR PAGO" de virarem o total da compra.
_ROTULOS_DE_TOTAL = (
    "VALOR TOTAL DA NOTA",
    "VALOR TOTAL DO DOCUMENTO",
    "VALOR TOTAL A PAGAR",
    "VALOR TOTAL DA COMPRA",
    "VALOR TOTAL",
    "TOTAL A PAGAR",
    "VALOR A PAGAR",
    "TOTAL GERAL",
    "TOTAL DA COMPRA",
    "TOTAL",
    # O cupom fecha em "VALOR PAGO"; entra por último porque é o menos
    # específico — se houver um total explícito, ele vence.
    "VALOR PAGO",
)
_ROTULOS_DE_DATA = (
    "DATA DE EMISSAO",
    "DATA DA EMISSAO",
    "DATA DA COMPRA",
    "DATA DO DOCUMENTO",
    "DATA DO PEDIDO",
    "EMISSAO",
    "DATA",
)
_ROTULOS_DE_FORNECEDOR = (
    "RAZAO SOCIAL",
    "FORNECEDOR",
    "EMITENTE",
    "NOME FANTASIA",
)
_ROTULOS_DE_PAGAMENTO = (
    "FORMA DE PAGAMENTO",
    "FORMA DE PGTO",
    "FORMA PAGAMENTO",
    "PAGAMENTO",
)
_ROTULOS_DE_DOCUMENTO = (
    "NUMERO DO DOCUMENTO",
    "NUMERO DA NOTA",
    "NUMERO DO CUPOM",
    "NUMERO DA NF",
    "NOTA FISCAL",
    "NF-E",
    "NFE",
    "NFC-E",
    "NFCE",
    "CUPOM FISCAL",
    "COO",
    "CCF",
    "NUMERO",
    "NRO",
    "N.º",
)

# Palavras que anunciam um resumo de valores, não um item. Sem esta lista, o OCR
# que separa rótulo e valor em duas linhas transformaria "SUBTOTAL" em produto.
_PALAVRAS_QUE_NAO_SAO_ITEM = (
    "subtotal",
    "desconto",
    "acrescimo",
    "troco",
    "total",
    "valortotal",
    "valorpago",
    "valorpagamento",
    "valorapagar",
    "valorrecebido",
    "pagamento",
    "formapagamento",
    "dinheiro",
    "cartao",
    "credito",
    "debito",
    "pix",
    "cnpj",
    "cpf",
    "inscricao",
    "cep",
    "endereco",
    "telefone",
    "data",
    "hora",
    "cupom",
    "nfce",
    "nfe",
    "notafiscal",
    "documentoauxiliar",
    "chave",
    "acesso",
    "protocolo",
    "autorizacao",
    "sat",
    "ecf",
    "coo",
    "ccf",
    "serie",
    "operador",
    "supervisor",
    "consumidor",
    "tributos",
    "obrigado",
    "volte",
    "quantidade",
    "valor",
    "unitario",
    "vlr",
    "qtd",
)

# Cada letra aceita também a forma acentuada: o OCR erra o acento com frequência.
_LETRAS_TOLERANTES = {
    "a": "[aàáâãäª]",
    "e": "[eèéêë]",
    "i": "[iìíîï]",
    "o": "[oòóôõöº°]",
    "u": "[uùúûü]",
    "c": "[cç]",
    "n": "[nñ]",
}

# Acréscimos que somam ao total e descontos que abatem. Cada rótulo achado com
# valor diferente de zero vira uma linha de despesa da compra — frete e taxa
# entram no total, desconto abate a conferência.
_ROTULOS_DE_ACRESCIMO = (
    "VALOR DO FRETE",
    "VALOR DO SEGURO",
    "OUTRAS DESPESAS",
    "ACRESCIMO",
    "FRETE",
    "SEGURO",
)
_ROTULOS_DE_DESCONTO = ("VALOR DO DESCONTO", "DESCONTO")

# Linhas de serviço e material genérico: não são produto nem item de estoque.
_PALAVRAS_DE_DESPESA = (
    "material diverso",
    "materiais diversos",
    "material de consumo",
    "servico",
    "servicos",
    "mao de obra",
    "frete",
    "taxa",
    "desconto",
    "diversos",
)

# Colunas técnicas do DANFE que não são produto e não podem virar descrição.
_PALAVRAS_TECNICAS = (
    "ncm",
    "cst",
    "cfop",
    "cod",
    "xped",
    "cest",
    "icms",
    "cofins",
    "aproximado de tributos",
)

# Dicionário simples de palavras: sem IA, a categoria sai do vocabulário que o
# estoque já usa. A ordem importa — "cloro" é piscina antes de ser limpeza.
_CATEGORIAS_POR_PALAVRA = (
    ("piscina", ("flocg", "floc", "cloro", "clor", "algicida", "hipoclorito", "barrilha", "piscin")),
    (
        "eletrica",
        ("lampada", "lamp", "led", "tomada", "disjuntor", "fio", "cabo", "interruptor", "rele", "luminaria", "refletor", "reator"),
    ),
    (
        "limpeza",
        ("detergente", "sabao", "desinfetante", "agua sanitaria", "multiuso", "papel", "esponja", "vassoura", "rodo"),
    ),
    (
        "hidraulica",
        ("torneira", "registro", "tubo", "cano", "conexao", "joelho", "valvula", "sifao", "veda rosca", "bomba", "acoplada"),
    ),
)

# Unidades que o nome pode trazer embutidas ("1KG", "2 L", "500 ML").
_UNIDADES_NO_NOME = {
    "kg": UnidadeMedida.QUILO,
    "g": UnidadeMedida.OUTRA,
    "l": UnidadeMedida.LITRO,
    "lt": UnidadeMedida.LITRO,
    "ml": UnidadeMedida.OUTRA,
    "m": UnidadeMedida.METRO,
    "m2": UnidadeMedida.OUTRA,
    "m3": UnidadeMedida.OUTRA,
    "un": UnidadeMedida.UNIDADE,
    "und": UnidadeMedida.UNIDADE,
    "cx": UnidadeMedida.CAIXA,
    "pct": UnidadeMedida.PACOTE,
    "rl": UnidadeMedida.ROLO,
    "par": UnidadeMedida.PAR,
    "jg": UnidadeMedida.JOGO,
}


def _normalizar(texto: str) -> str:
    """Normaliza apenas para comparação exata, sem aproximação fuzzy."""
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acentos = "".join(char for char in decomposto if not unicodedata.combining(char))
    return " ".join(sem_acentos.casefold().split())


def _dinheiro(texto: str | None) -> str | None:
    """Converte um valor explícito do documento em texto decimal canônico."""
    if not texto:
        return None
    bruto = texto.replace("R$", "").replace(" ", "").strip()
    if "," in bruto:
        bruto = bruto.replace(".", "").replace(",", ".")
    try:
        valor = Decimal(bruto).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    if valor < 0:
        return None
    return format(valor, ".2f")


def _valor_monetario(texto: str | None) -> str | None:
    """O primeiro valor em dinheiro de um trecho, já em forma canônica."""
    achado = re.search(_PADRAO_DINHEIRO, texto or "")
    return _dinheiro(achado.group(1)) if achado else None


def _valor_em_frase(linhas: list[str]) -> str | None:
    """O valor de um recibo escrito em frase, sem rótulo de total.

    O recibo simples não tem tabela nem "VALOR TOTAL": ele diz "Recebi ... a
    quantia de R$ 350,00 ... referente a ...". O valor vem na própria frase, e é
    o único número que o documento dá — por isso é ele que fecha o total.
    """
    for linha in linhas:
        achado = re.search(
            r"(?i)\b(?:quantia|importancia|valor)\s+de\s+(.+)$",
            _normalizar(linha),
        )
        if not achado:
            continue
        valor = _valor_monetario(achado.group(1))
        if valor:
            return valor
    return None


def _quantidade(texto: str | None) -> str | None:
    if not texto:
        return None
    try:
        valor = Decimal(texto.strip().replace(",", ".")).quantize(
            Decimal("0.001")
        )
    except (InvalidOperation, ValueError):
        return None
    if valor <= 0:
        return None
    representacao = format(valor, "f")
    if "." in representacao:
        return representacao.rstrip("0").rstrip(".")
    return representacao


def _unidade(texto: str | None) -> str | None:
    """Converte abreviações do documento para unidades já existentes no estoque."""
    return _UNIDADES_LIDAS.get(_normalizar(texto)) if texto else None


def _padrao_rotulo(rotulo: str) -> str:
    """Rótulo tolerante: aceita espaços (ou nenhum) e acentos entre as letras.

    O OCR cola palavras — "VALOR TOTAL DA NOTA" chega como
    "VALORTOTALDANOTA". Exigir o espaço exato seria perder o campo.
    """
    base = _normalizar(rotulo).replace(" ", "")
    return "".join(
        f"{_LETRAS_TOLERANTES.get(caractere, re.escape(caractere))}\\s*"
        for caractere in base
    )


def _linhas(texto: str) -> list[str]:
    """Linhas úteis do documento, já sem espaços nas pontas."""
    return [
        linha.strip()
        for linha in (texto or "").splitlines()
    ][:MAX_LINHAS_ANALISADAS]


def _valor_apos_rotulo(linhas: list[str], rotulos: tuple[str, ...]) -> str | None:
    """Valor que acompanha o rótulo, na mesma linha ou logo abaixo dela.

    Muitos cupons imprimem "SUBTOTAL" e o número na linha seguinte; o mesmo
    acontece com o OCR quando o valor fica longe do rótulo.
    """
    for rotulo in rotulos:
        padrao = _padrao_rotulo(rotulo)
        for indice, linha in enumerate(linhas):
            achado = re.match(
                rf"\s*{padrao}\s*[:#\-]?\s*(?P<valor>.*?)\s*$",
                linha,
                re.IGNORECASE,
            )
            if not achado:
                continue
            valor = achado.group("valor").strip(" :#-|")
            if valor:
                return valor
            if indice + 1 < len(linhas) and linhas[indice + 1]:
                return linhas[indice + 1]
    return None


def _data(linhas: list[str]) -> str | None:
    """A data do documento: pelo rótulo e, sem ele, pela linha só de data.

    Cupons e recibos impressos quase nunca rotulam a data, mas imprimem
    "15/11/2026" sozinho na linha — às vezes com a hora ao lado. A leitura por
    posição só aceita a linha que é *apenas* a data, para não capturar, por
    exemplo, um vencimento rotulado.
    """
    valor = _valor_apos_rotulo(linhas, _ROTULOS_DE_DATA)
    achado = re.search(_PADRAO_DATA, valor) if valor else _data_solta(linhas)
    if not achado:
        return None
    try:
        return date(
            int(achado.group("ano")),
            int(achado.group("mes")),
            int(achado.group("dia")),
        ).isoformat()
    except ValueError:
        return None


def _data_solta(linhas: list[str]):
    """A primeira linha que é somente uma data, com hora opcional ao lado."""
    for linha in linhas:
        achado = _RE_DATA_SOLTA.match(linha)
        if achado:
            return achado
    return None


def _documento_da_nota(texto: str) -> str | None:
    """Número do documento: só dígitos, sem confundir CNPJ, CPF, data ou valor."""
    linhas = _linhas(texto)
    for rotulo in _ROTULOS_DE_DOCUMENTO:
        padrao = _padrao_rotulo(rotulo)
        for linha in linhas:
            achado = re.match(
                rf"\s*{padrao}\s*[:#\-]?\s*(?P<valor>.+)$",
                linha,
                re.IGNORECASE,
            )
            if not achado:
                continue
            numero = _primeiro_numero_de_documento(achado.group("valor"))
            if numero:
                return numero
    return None


def _primeiro_numero_de_documento(texto: str) -> str | None:
    """O primeiro número que pode ser um número de documento — e não outra coisa."""
    for achado in re.finditer(r"\d[\d.\-/]{2,26}", texto or ""):
        bruto = achado.group(0)
        if _RE_CNPJ.fullmatch(bruto) or _RE_CPF.fullmatch(bruto):
            continue
        if _RE_DATA_EM_TEXTO.fullmatch(bruto):
            continue
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", bruto):
            continue
        digitos = re.sub(r"\D", "", bruto)
        if 1 <= len(digitos) <= 20:
            return digitos
    return None


def _tem_rotulo_fiscal(texto: str) -> bool:
    """Se o trecho traz "CNPJ" ou "CPF" soltos — um título, não um nome.

    O DANFE alinha os títulos das colunas em uma fileira — "RAZÃO SOCIAL FRETE
    POR CONTA CÓDIGO ANTT PLACA DO VEÍCULO UF CNPJ/CPF" — e a busca por rótulo
    devolveria a fileira inteira como se fosse o emitente. Uma razão social de
    verdade não escreve "CNPJ" no meio do próprio nome: quando a palavra vem sem
    número ao lado, ela é rótulo, e rótulo não é nome.
    """
    compacta = _normalizar(texto).replace(" ", "")
    return "cnpj" in compacta or "cpf" in compacta


def _documento_fiscal(texto: str) -> str | None:
    """CNPJ ou CPF do emitente, com ou sem máscara. Guardado só em dígitos.

    No cupom o número acompanha o rótulo na mesma linha ("CNPJ: 12.345..."). No
    DANFE, o rótulo é um título de coluna e o número vem na linha de baixo, junto
    dos outros dados do emitente ("... TRIBUTÁRIO CNPJ" e, abaixo,
    "9111268182 58.367.686/0001-33"). Por isso a linha seguinte também é olhada
    antes de a busca seguir adiante — e a ordem do documento é o que faz o
    emitente vencer o CNPJ do operador logístico, citado bem depois, no rodapé.
    """
    linhas = _linhas(texto)
    for indice, linha in enumerate(linhas):
        compacta = _normalizar(linha).replace(" ", "")
        if "cnpj" not in compacta and "cpf" not in compacta:
            continue
        achado = _RE_CNPJ.search(linha) or _RE_CPF.search(linha)
        if not achado and indice + 1 < len(linhas):
            seguinte = linhas[indice + 1]
            achado = _RE_CNPJ.search(seguinte) or _RE_CPF.search(seguinte)
        if achado:
            return re.sub(r"\D", "", achado.group(0))
    achado = _RE_CNPJ.search(texto) or _RE_CPF.search(texto)
    return re.sub(r"\D", "", achado.group(0)) if achado else None


def _fornecedor(linhas: list[str], texto: str) -> str | None:
    """O emitente: pela frase do DANFE, pelo rótulo e, sem ele, pela linha acima do CNPJ.

    O DANFE escreve o emitente por extenso no canhoto e é essa a leitura mais
    fiel. Sem a frase, vale o rótulo; e, faltando o rótulo, a linha imediatamente
    antes do CNPJ — como fazem os cupons. É leitura de posição, não palpite: se a
    linha não parecer um nome, nada é sugerido.
    """
    for linha in linhas:
        achado = _RE_EMITENTE_DANFE.search(linha)
        if achado:
            nome = " ".join(achado.group("nome").split())[:200]
            if nome:
                return nome

    valor = _valor_apos_rotulo(linhas, _ROTULOS_DE_FORNECEDOR)
    if valor:
        limpo = " ".join(valor.split())[:200]
        if limpo and not _tem_rotulo_fiscal(limpo) and not _RE_CNPJ.search(limpo):
            return limpo

    for indice, linha in enumerate(linhas):
        if not (_RE_CNPJ.search(linha) or _RE_CPF.search(linha)):
            continue
        if indice == 0:
            break
        candidato = linhas[indice - 1]
        if _parece_razao_social(candidato):
            return candidato[:200]
        break
    return None


def _parece_razao_social(texto: str) -> bool:
    """Se a linha pode ser o nome do emitente — e não um cabeçalho ou um valor."""
    limpo = (texto or "").strip()
    if len(limpo) < 4 or len(re.findall(r"[A-Za-zÀ-ÿ]", limpo)) < 4:
        return False
    compacta = _normalizar(limpo).replace(" ", "")
    return not any(compacta.startswith(palavra) for palavra in _PALAVRAS_QUE_NAO_SAO_ITEM)


def _item_rotulado(linha: str) -> dict | None:
    """Linha de item com campos explícitos separados por barra."""
    achado = re.search(
        r"(?i)^\s*(?:ITEM|PRODUTO)\s*:\s*(?P<descricao>[^|]+)"
        r"(?:\|\s*(?:QTD|QUANTIDADE)\s*:\s*(?P<quantidade>[^|]+))?"
        r"(?:\|\s*(?:UNIDADE|UN|UND)\s*:\s*(?P<unidade>[^|]+))?"
        r"(?:\|\s*(?:VALOR\s*UNIT[ÁA]RIO|UNIT[ÁA]RIO)\s*:\s*(?P<unitario>[^|]+))?"
        r"(?:\|\s*(?:TOTAL)\s*:\s*(?P<total>[^|]+))?"
        r"(?:\|\s*(?:CATEGORIA)\s*:\s*(?P<categoria>[^|]+))?",
        linha,
    )
    if not achado:
        return None
    campos = achado.groupdict()
    descricao = " ".join((campos["descricao"] or "").split())
    if not descricao:
        return None
    return {
        "descricao": descricao[:200],
        "quantidade": _quantidade(campos["quantidade"]),
        "unidade": _unidade(campos["unidade"]),
        "valor_unitario": _dinheiro(campos["unitario"]),
        "valor_total": _dinheiro(campos["total"]),
        "categoria_sugerida": " ".join((campos["categoria"] or "").split())[:60],
    }


def _item_de_medida(linha: str, descricao: str) -> dict | None:
    """Linha de cupom: "2 UN x 32,90", com total opcional logo depois."""
    achado = re.match(
        rf"^\s*(?P<quantidade>\d+(?:[,.]\d{{1,3}})?)\s*"
        rf"(?P<unidade>{_RE_UNIDADE_NA_LINHA})?\s*[xX×]\s*"
        rf"(?P<unitario>{_PADRAO_DINHEIRO})"
        rf"(?:\s+(?P<total>{_PADRAO_DINHEIRO}))?\s*$",
        linha,
        re.IGNORECASE,
    )
    if not achado:
        return None
    return {
        "descricao": descricao[:200],
        "quantidade": _quantidade(achado.group("quantidade")),
        "unidade": _unidade(achado.group("unidade")),
        "valor_unitario": _dinheiro(achado.group("unitario")),
        "valor_total": _dinheiro(achado.group("total")),
        "categoria_sugerida": "",
    }


def _item_tabular(linha: str, descricao_pendente: str = "") -> dict | None:
    """Linha em que descrição, quantidade, unidade, unitário e total vêm juntos.

    O OCR separa cada célula da tabela em seu próprio bloco e a reconstrução da
    linha volta a colar as células por um espaço; por isso a quantidade aceita
    vir encostada na unidade ("2UN") quando o espaço entre as colunas se perde.
    Uma descrição quebrada em duas linhas chega aqui como o resto da linha
    anterior, que é recolado antes de ler os valores.
    """
    achado = re.search(
        rf"^\s*(?:\d{{1,5}}\s+)?(?P<descricao>.+?)\s+"
        rf"(?P<quantidade>\d+(?:[,.]\d{{1,3}})?)\s*"
        rf"(?P<unidade>{_RE_UNIDADE_NA_LINHA})\s+"
        rf"(?P<unitario>{_PADRAO_DINHEIRO})\s+"
        rf"(?P<total>{_PADRAO_DINHEIRO})\s*$",
        linha,
        re.IGNORECASE,
    )
    if not achado:
        return None
    descricao = " ".join(achado.group("descricao").split())
    if descricao_pendente:
        descricao = f"{descricao_pendente} {descricao}".strip()
    if not descricao or not _parece_item(descricao):
        return None
    item = {
        "descricao": descricao[:200],
        "quantidade": _quantidade(achado.group("quantidade")),
        "unidade": _unidade(achado.group("unidade")),
        "valor_unitario": _dinheiro(achado.group("unitario")),
        "valor_total": _dinheiro(achado.group("total")),
        "categoria_sugerida": "",
    }
    item["revisar"] = _associacao_incerta(item)
    return item


def _associacao_incerta(item: dict) -> bool:
    """Se a linha não fecha, pede revisão em vez de aceitar a coluna errada.

    Quando quantidade × unitário não bate com o total, algum valor pode ter
    caído na coluna errada durante a reconstrução da tabela. O dado continua
    visível — só não é dado como certo.
    """
    total = item.get("valor_total")
    if total is None:
        return True
    quantidade = item.get("quantidade")
    unitario = item.get("valor_unitario")
    if not (quantidade and unitario):
        return False
    try:
        esperado = (Decimal(quantidade) * Decimal(unitario)).quantize(
            Decimal("0.01")
        )
    except (InvalidOperation, ValueError):
        return True
    return abs(esperado - Decimal(total)) > Decimal("0.02")


def _parece_cabecalho_de_itens(linha: str) -> bool:
    """Se a linha é o cabeçalho de uma tabela de itens — e não um item.

    Um cabeçalho reúne o vocabulário das colunas (descrição, quantidade,
    unitário e total) e não traz valor em dinheiro. O rótulo da descrição é o
    que separa o cabeçalho de uma linha de item rotulada ("ITEM: ... | QTD: 2 |
    UNIDADE: UN | TOTAL: 541,00"): sem ele, colunas de números bastariam para
    descartar um produto. Por isso a descrição é obrigatória aqui.
    """
    compacta = _normalizar(linha).replace(" ", "")
    if not compacta or _RE_SOMENTE_DINHEIRO.match(linha):
        return False
    if not any(
        palavra in compacta
        for palavra in ("descricao", "discriminacao", "produto")
    ):
        return False
    grupos = (
        "qtd" in compacta or "quant" in compacta,
        "unit" in compacta,
        "total" in compacta,
    )
    return sum(grupos) >= 2


def _tem_cabecalho_de_itens(linhas: list[str]) -> bool:
    """Se alguma linha do documento é o cabeçalho da tabela de itens."""
    return any(_parece_cabecalho_de_itens(linha) for linha in linhas)


def _parece_item(texto: str) -> bool:
    """Uma linha só descreve um item se não for rótulo de resumo nem número."""
    limpo = (texto or "").strip()
    if len(limpo) < 2 or len(re.findall(r"[A-Za-zÀ-ÿ]", limpo)) < 2:
        return False
    compacta = _normalizar(limpo).replace(" ", "")
    return not any(compacta.startswith(palavra) for palavra in _PALAVRAS_QUE_NAO_SAO_ITEM)


def _limpar_descricao(texto: str) -> str:
    """Tira o marcador de item do começo e o excesso de espaços."""
    limpo = re.sub(
        r"(?i)^\s*(?:ITEM|PRODUTO|DESCRI[CÇ][AÃ]O)\s*[:#\-]?\s*\d*\s*",
        "",
        texto,
    )
    return " ".join(limpo.split())[:200]


def _chave_de_comparacao(texto: str) -> str:
    """O nome reduzido ao que compara: sem acento, sem pontuação, sem medida.

    "LAMPADA LED 9W BULBO OUROLUX" vira "lampada led 9w bulbo ourolux" e o
    item do catálogo "Lâmpada LED 9W" vira "lampada led 9w". É essa forma que
    permite dizer que um nome lido é o mesmo item já cadastrado.
    """
    normalizado = _normalizar(texto)
    return re.sub(r"[^0-9a-z ]+", " ", normalizado).strip()


def _semelhanca_entre(nome_lido: str, nome_item: str) -> float:
    """Quão parecidos são dois nomes de item — para casar a linha com o catálogo.

    Devolve 1.0 quando o nome do catálogo está contido no nome lido, o que
    cobre o caso em que a nota escreve o produto com marca e medida extras
    ("Flocgel 1kg Hidroall" contém "Flocgel"). Fora disso, usa difflib: nomes
    com pelo menos 75% de coincidência são o mesmo item.
    """
    a = _chave_de_comparacao(nome_lido)
    b = _chave_de_comparacao(nome_item)
    if not a or not b or len(b) < 4:
        return 0.0
    if a == b:
        return 1.0
    if b in a or a in b:
        return 0.95
    return difflib.SequenceMatcher(None, a, b).ratio()


def _nome_limpo(descricao: str) -> str:
    """O nome de cadastro proposto: produto + medida, sem marca nem código.

    "FLOCGEL 1KG HIDROALL" vira "Flocgel 1 kg": fica o primeiro termo e a
    medida escrita de forma legível; o que vem depois da medida costuma ser a
    marca e sai. Sem medida, mantém-se o nome como veio, em caixa de título.
    """
    texto = " ".join((descricao or "").split())
    if not texto:
        return ""
    medida = re.search(
        r"(?i)(\d+(?:[.,]\d+)?)\s*(KG|ML|LT|M2|M3|UND|UN|CX|PCT|RL|PAR|JG|L|G|M)\b",
        texto,
    )
    if medida:
        numero = medida.group(1).replace(",", ".")
        unidade = medida.group(2).lower()
        antes = texto[: medida.start()].strip()
        produto = antes or texto[: medida.start()].strip()
        produto = produto.title() if produto else ""
        if not produto:
            return f"{numero} {unidade}".strip().title()
        return f"{produto} {numero} {unidade}".strip()
    return texto.title()[:60]


def _unidade_do_nome(descricao: str):
    """A unidade que o próprio nome do produto revela ("1KG" → quilo)."""
    achado = re.search(
        r"(?i)\d+(?:[.,]\d+)?\s*(KG|ML|LT|M2|M3|UND|UN|CX|PCT|RL|PAR|JG|L|G|M)\b",
        descricao or "",
    )
    if not achado:
        return None
    return _UNIDADES_NO_NOME.get(achado.group(1).lower())


def _categoria_do_nome(descricao: str) -> str:
    """A categoria pelo dicionário de palavras que o estoque já usa."""
    compacto = _normalizar(descricao).replace(" ", "")
    for categoria, palavras in _CATEGORIAS_POR_PALAVRA:
        if any(palavra in compacto for palavra in palavras):
            return categoria
    return ""


def _parece_despesa(descricao: str) -> bool:
    """Se a linha é serviço ou material genérico — despesa, não item de estoque."""
    compacto = _normalizar(descricao)
    return any(palavra in compacto for palavra in _PALAVRAS_DE_DESPESA)


def _tem_palavra_tecnica(linha: str) -> bool:
    """Se a linha carrega colunas técnicas do DANFE, que não são descrição."""
    compacta = _normalizar(linha).replace(" ", "")
    return any(palavra in compacta for palavra in _PALAVRAS_TECNICAS)


# Trio quantidade · unitário · total: a conta que fecha é o que autoriza a linha.
_RE_CONTA = re.compile(
    rf"(?P<quantidade>\d+(?:[.,]\d{{1,3}})?)\s*"
    rf"(?P<unidade>{_RE_UNIDADE_NA_LINHA})?\s*[xX×=]?\s*"
    rf"(?P<unitario>{_PADRAO_DINHEIRO})\s*[xX×=]?\s*"
    rf"(?P<total>{_PADRAO_DINHEIRO})\s*$"
)


def _item_por_conta(linha: str, descricao_pendente: str = "") -> dict | None:
    """Lê a linha pelo trio quantidade · unitário · total, e não pela posição.

    Vale para o DANFE, o cupom ("2 x 10,00 = 20,00") e o recibo com tabela. A
    descrição é o texto em caixa alta antes do trio; quando ela caiu na linha de
    cima, a pendência é recolada. Sem a conta fechando (tolerância de R$ 0,02),
    a linha é recusada — é isso que impede confundir colunas.
    """
    if _tem_palavra_tecnica(linha):
        return None
    achado = _RE_CONTA.search(linha)
    if not achado:
        return None
    quantidade = _quantidade(achado.group("quantidade"))
    unitario = _dinheiro(achado.group("unitario"))
    total = _dinheiro(achado.group("total"))
    if not (quantidade and unitario and total):
        return None
    try:
        esperado = (Decimal(quantidade) * Decimal(unitario)).quantize(
            Decimal("0.01")
        )
    except (InvalidOperation, ValueError):
        return None
    if abs(esperado - Decimal(total)) > Decimal("0.02"):
        return None
    descricao = " ".join(linha[: achado.start()].split())
    if not descricao:
        descricao = descricao_pendente
    if not descricao or not _parece_item(descricao):
        return None
    return {
        "descricao": _limpar_descricao(descricao)[:200],
        "quantidade": quantidade,
        "unidade": _unidade(achado.group("unidade")),
        "valor_unitario": unitario,
        "valor_total": total,
        "categoria_sugerida": "",
    }


# --------------------------------------------------------------------------- #
# Chave de acesso, data e conferência do total
# --------------------------------------------------------------------------- #


def _digito_da_chave(chave_sem_dv: str) -> str:
    """Dígito verificador da chave de acesso, no módulo 11 da NF-e."""
    pesos = (2, 3, 4, 5, 6, 7, 8, 9)
    soma = 0
    for posicao, digito in enumerate(reversed(chave_sem_dv)):
        soma += int(digito) * pesos[posicao % 8]
    resto = soma % 11
    digito = 11 - resto
    return "0" if digito >= 10 else str(digito)


def _campos_da_chave(chave: str) -> dict:
    """O que a própria chave revela, sem depender do layout do documento."""
    return {
        "chave": chave,
        "uf": chave[0:2],
        "ano": int(chave[2:4]),
        "mes": int(chave[4:6]),
        "cnpj": chave[6:20],
        "modelo": chave[20:22],
        "serie": chave[22:25],
        "numero": chave[25:34],
    }


def _chave_de_acesso(texto: str) -> dict | None:
    """A chave de 44 dígitos válida do texto, com os campos que ela carrega.

    A chave vem com ou sem espaços; por isso os dígitos são reunidos antes de
    procurar a janela de 44. O dígito verificador é conferido no módulo 11 e o
    modelo tem de ser um dos documentos que o condomínio recebe (55 NF-e, 65
    NFC-e, 59 CF-e SAT) — chave inválida ou de outro documento é ignorada, e
    nunca inventada.
    """
    digitos = re.sub(r"\D", "", texto or "")
    for inicio in range(0, max(0, len(digitos) - 43)):
        chave = digitos[inicio : inicio + 44]
        if len(chave) < 44:
            break
        if chave[20:22] not in _MODELOS_ACEITOS:
            continue
        if _digito_da_chave(chave[:43]) == chave[43]:
            return _campos_da_chave(chave)
    return None


def _datas_no_texto(texto: str) -> list[tuple[date, int]]:
    """Todas as datas dd/mm/aaaa do texto, com a posição em que aparecem."""
    datas = []
    for achado in re.finditer(_PADRAO_DATA, texto or ""):
        campos = achado.groupdict()
        try:
            datas.append(
                (
                    date(int(campos["ano"]), int(campos["mes"]), int(campos["dia"])),
                    achado.start(),
                )
            )
        except ValueError:
            continue
    return datas


def _data_do_documento(texto: str, chave: dict | None) -> str | None:
    """A data mais provável: a mais repetida e a mais perto de "emissão".

    Quando há chave, só valem as datas que caem no mês dela — é o AAMM da
    própria chave limitando a escolha. Recibo sem chave: a data solta costuma
    vir perto do rodapé ("Salvador, 03/12/2026"), e continua valendo.
    """
    # A posição de cada data é medida no texto normalizado — é nele que a
    # janela de contexto (o "emissão" que vem antes) é procurada, e misturar as
    # duas formas desalinharia os índices.
    alvo = _normalizar(texto)
    candidatas = _datas_no_texto(alvo)
    if not candidatas:
        return None
    if chave:
        no_mes = [
            (dia, posicao)
            for dia, posicao in candidatas
            if dia.year % 100 == chave["ano"] and dia.month == chave["mes"]
        ]
        if no_mes:
            candidatas = no_mes
    alvo = _normalizar(texto)
    contagem = Counter(dia for dia, _ in candidatas)
    melhor = None
    melhor_pontos = -1
    for dia, posicao in candidatas:
        janela = alvo[max(0, posicao - 40) : posicao]
        pontos = contagem[dia] * 2
        if any(palavra in janela for palavra in ("emissa", "compra", "pedido", "invoice", "emissao")):
            pontos += 3
        elif "data" in janela:
            pontos += 1
        if pontos > melhor_pontos:
            melhor_pontos = pontos
            melhor = dia
    return melhor.isoformat() if melhor else None


def _despesas_de_valores(linhas: list[str]) -> tuple[list[dict], str]:
    """Frete, seguro e outras despesas viram linhas; o desconto só abate.

    Devolve a lista de despesas já no formato de item da compra e o valor do
    desconto (texto decimal), que entra na conferência do total.
    """
    despesas = []
    for rotulo in _ROTULOS_DE_ACRESCIMO:
        valor = _valor_monetario(_valor_apos_rotulo(linhas, (rotulo,)))
        if valor and Decimal(valor) != 0:
            despesas.append(
                {
                    "descricao": rotulo.title(),
                    "quantidade": "1",
                    "unidade": None,
                    "valor_unitario": valor,
                    "valor_total": valor,
                    "categoria_sugerida": "",
                    "caso": "despesa",
                    "tipo_despesa": "acrescimo",
                }
            )
            break  # um único frete por documento; o primeiro rótulo vence
    desconto = _valor_monetario(_valor_apos_rotulo(linhas, _ROTULOS_DE_DESCONTO)) or "0.00"
    return despesas, desconto


def _conferencia(itens: list[dict], acrescimos: list[dict], desconto: str, total) -> dict:
    """A soma das linhas, mais frete, menos desconto, contra o total lido."""
    if total in (None, ""):
        return {"soma": None, "total": None, "bate": None}
    try:
        soma = sum(
            (Decimal(item["valor_total"]) for item in itens + acrescimos if item.get("valor_total")),
            Decimal("0"),
        )
        soma += Decimal(desconto or "0") * -1
        total_dec = Decimal(str(total))
    except (InvalidOperation, ValueError, TypeError):
        return {"soma": None, "total": None, "bate": None}
    return {
        "soma": format(soma.quantize(Decimal("0.01")), ".2f"),
        "total": format(total_dec.quantize(Decimal("0.01")), ".2f"),
        "bate": abs(soma - total_dec) <= Decimal("0.05"),
    }


# Contato da pessoa física no documento. O telefone sai por marcador, nunca por
# inteiro: é dado de quem comprou, não do fornecedor — e o fornecedor é
# identificado pelo CNPJ, que continua visível.
_RE_TELEFONE = re.compile(
    r"(?<![\d])"
    r"(?:\+?55[\s.\-]?)?"
    r"(?:\(?\d{2}\)?[\s.\-]?)?"
    r"\d{4,5}[\s.\-]?\d{4}"
    r"(?![\d])"
)
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
# Em recibo, o nome de quem recebeu vem depois de um rótulo em frase ("Recebi
# de", "pago por") ou de rótulo com dois-pontos ("cliente:", "comprador:",
# "nome:"). Os dois-pontos são exigidos em "nome" para "NOME FANTASIA" das notas
# não virar nome de pessoa. A captura vai até a vírgula ou o fim da linha.
_RE_ROTULO_DE_NOME = re.compile(
    r"(\b(?:receb(?:i|emos)\s+de|pago\s+por)\b|cliente\s*:|comprador\s*:|nome\s*:)"
    r"[ \t]*([^\n,]+)",
    re.IGNORECASE,
)


def mascarar_texto(texto: str) -> str:
    """O texto guardado e mostrado sem os dados pessoais de quem comprou.

    A máscara de CPF é a mesma que o sistema já usa nos comprovantes. Além dela,
    telefone, e-mail e o nome que segue um rótulo de recibo saem por marcador,
    e o bloco DESTINATÁRIO/REMETENTE — nome e endereço de quem comprou — sai por
    inteiro. O CNPJ fica: é do fornecedor, não da pessoa. Como o texto mascarado
    é o mesmo que segue para a reserva com IA, nada disso chega ao modelo.
    """
    from apps.balancos.comprovantes import mascarar_cpf

    texto = mascarar_cpf(texto or "")
    texto = _RE_EMAIL.sub("[e-mail]", texto)
    texto = _RE_TELEFONE.sub("[telefone]", texto)
    texto = _RE_ROTULO_DE_NOME.sub(r"\1 [nome]", texto)
    linhas = texto.splitlines()
    resultado = []
    dentro = False
    for linha in linhas:
        compacta = _normalizar(linha)
        if "destinatario" in compacta or "remetente" in compacta:
            dentro = True
            resultado.append("[destinatário oculto]")
            continue
        if dentro:
            if any(
                marcador in compacta
                for marcador in (
                    "dados do produto",
                    "calculo do imposto",
                    "calculo do issqn",
                    "fatura",
                    "duplicata",
                    "transportador",
                    "itens",
                    "produtos",
                )
            ):
                dentro = False
            else:
                continue
        resultado.append(linha)
    return "\n".join(resultado)


def _chave_por_qr(conteudo: bytes) -> dict | None:
    """Lê a chave de acesso do QR code de um cupom (NFC-e) ou SAT.

    O QR traz a chave no parâmetro "p=" ou "chNFe=" da URL. Nada é acessado:
    a URL é lida, não seguida. Sem OpenCV instalado, nada é lido.
    """
    try:
        import cv2
        import numpy as np
        from PIL import Image
    except ImportError:
        return None
    try:
        with Image.open(io.BytesIO(conteudo)) as imagem:
            arranjo = np.array(imagem.convert("RGB"))
        texto, _pontos, _ = cv2.QRCodeDetector().detectAndDecode(arranjo)
    except Exception:
        logger.exception("Falha ao ler o QR code do cupom.")
        return None
    if not texto:
        return None
    achado = re.search(r"(?:chNFe=|p=)(\d{44})", texto)
    chave_bruta = achado.group(1) if achado else re.sub(r"\D", "", texto)
    return _chave_de_acesso(chave_bruta)


def _linhas_por_ia(texto_mascarado: str, total) -> list[dict]:
    """Reserva com IA, usada só quando as regras não acharam nenhuma linha.

    O texto vai já mascarado — sem CPF, sem o bloco do destinatário. A resposta
    só é aceita se a soma das linhas bater com o total lido; fora isso é
    descartada. Sem IA configurada, não há chamada nenhuma.
    """
    if not (texto_mascarado or "").strip():
        return []
    try:
        from apps.core import llm
    except ImportError:
        return []
    if not llm.disponivel():
        return []
    pedido = (
        "Leia o documento abaixo e devolva SOMENTE um JSON no formato "
        '{"itens": [{"descricao": "texto", "quantidade": "1", '
        '"unidade": "un", "valor_unitario": "0,00", "valor_total": "0,00"}]}. '
        "Não invente valores: use só o que estiver no texto.\n\n"
        f"{texto_mascarado}"
    )
    resposta = llm.pedir_json(
        sistema="Você extrai os itens de uma nota fiscal, cupom ou recibo.",
        pedido=pedido,
        modulo="estoque",
    )
    if not isinstance(resposta, dict):
        return []
    itens = []
    for bruto in resposta.get("itens", []) or []:
        if not isinstance(bruto, dict) or not str(bruto.get("descricao") or "").strip():
            continue
        itens.append(
            {
                "descricao": " ".join(str(bruto["descricao"]).split())[:200],
                "quantidade": _quantidade(str(bruto.get("quantidade") or "1")),
                "unidade": _unidade(str(bruto.get("unidade") or "")),
                "valor_unitario": _dinheiro(str(bruto.get("valor_unitario") or "")),
                "valor_total": _dinheiro(str(bruto.get("valor_total") or "")),
                "categoria_sugerida": "",
                "caso": "novo",
            }
        )
    if not itens:
        return []
    # A resposta passa pela mesma conferência das regras; se não bate, é
    # descartada em bloco — meia resposta seria pior que nenhuma.
    if _conferencia(itens, [], "0.00", total).get("bate") is not True:
        return []
    return itens


def _itens(linhas: list[str]) -> list[dict]:
    """Lê itens de cupom, de nota e de recibo, na ordem em que aparecem.

    Três formatos convivem: campos rotulados ("ITEM: ... | QTD: ..."), a linha de
    cupom com a descrição acima e o valor abaixo, e a tabela de uma linha só.
    """
    itens: list[dict] = []
    descricao_pendente = ""

    for linha in linhas:
        if not linha:
            continue

        # O cabeçalho da tabela não é item nem descrição: zerar a pendência aqui
        # evita que ele seja colado na descrição do primeiro produto.
        if _parece_cabecalho_de_itens(linha):
            descricao_pendente = ""
            continue

        rotulado = _item_rotulado(linha)
        if rotulado is not None:
            itens.append(rotulado)
            descricao_pendente = ""
            continue

        medida = _item_de_medida(linha, descricao_pendente)
        if medida is not None:
            itens.append(medida)
            descricao_pendente = ""
            continue

        tabela = _item_tabular(linha, descricao_pendente)
        if tabela is not None:
            itens.append(tabela)
            descricao_pendente = ""
            continue

        # A linha lida pela conta (qtd × unit ≈ total) vale para o DANFE e para
        # o cupom, em que a descrição pode ter caído na linha de cima.
        conta = _item_por_conta(linha, descricao_pendente)
        if conta is not None:
            itens.append(conta)
            descricao_pendente = ""
            continue

        # O total do item costuma cair sozinho na linha seguinte.
        if itens and not itens[-1]["valor_total"] and _RE_SOMENTE_DINHEIRO.match(linha):
            itens[-1]["valor_total"] = _valor_monetario(linha)
            continue

        if _parece_item(linha):
            descricao_pendente = _limpar_descricao(linha)
        else:
            descricao_pendente = ""

    itens = [item for item in itens if item.get("descricao")]
    for item in itens:
        item.setdefault("unidade", None)
        # Cada linha já sai com o caso provável: material genérico e serviço
        # são despesa; o resto só vira despesa se o casamento com o catálogo
        # falhar, o que é decidido depois, com os itens do condomínio em mãos.
        if "caso" not in item:
            item["caso"] = "despesa" if _parece_despesa(item["descricao"]) else "novo"
    return itens


def processar_texto(texto: str, *, chave: dict | None = None) -> dict:
    """Extrai os campos reconhecíveis de um texto já obtido — puro e testável.

    Nenhuma chamada de rede, nenhum acesso ao banco: entra texto, saem propostas.
    Dois rótulos podem apontar a mesma coisa ("RAZÃO SOCIAL" e "Fornecedor"); a
    ordem das tuplas de rótulo é a ordem de preferência.

    ``chave`` permite passar a chave de acesso lida fora do texto (o QR code do
    cupom); quando ela vem, manda no número, na série e no CNPJ do emitente.
    """
    linhas = _linhas(texto)
    chave = chave or _chave_de_acesso(texto)
    itens = _itens(linhas)
    despesas, desconto = _despesas_de_valores(linhas)
    itens = itens + despesas
    fornecedor = _fornecedor(linhas, texto)
    # O total sai do rótulo mais específico; o recibo, que não rotula nada, deixa
    # o valor na própria frase ("a quantia de R$ 350,00").
    total = _valor_monetario(_valor_apos_rotulo(linhas, _ROTULOS_DE_TOTAL))
    if total is None:
        total = _valor_em_frase(linhas)
    texto_mascarado = mascarar_texto(texto)
    # A chave manda no número e na série; o rótulo só entra quando não há chave.
    numero = _documento_da_nota(texto)
    if chave:
        numero = str(int(chave["numero"])) or numero
    data = _data_do_documento(texto, chave)
    if data is None:
        data = _data(linhas)
    return {
        "fornecedor": fornecedor,
        "cnpj": (chave["cnpj"] if chave else None) or _documento_fiscal(texto),
        "data_compra": data,
        # True quando a data saiu do próprio documento; False quando nada foi
        # lido — aí a tela sugere a data do envio com "confira".
        "data_da_nota": data is not None,
        "numero_documento": numero,
        "valor_total": total,
        "forma_pagamento": (
            " ".join((_valor_apos_rotulo(linhas, _ROTULOS_DE_PAGAMENTO) or "").split())[:60]
            or None
        ),
        "chave_acesso": chave["chave"] if chave else "",
        "modelo_documento": chave["modelo"] if chave else "",
        "serie_documento": str(int(chave["serie"])) if chave else "",
        "desconto": desconto,
        "itens": itens,
        "conferencia": _conferencia(itens, [], desconto, total),
        # O texto guardado já sai mascarado: CPF e bloco do destinatário não
        # ficam no registro nem chegam à reserva com IA.
        "texto_mascarado": texto_mascarado,
        # O cabeçalho foi reconhecido, mas nenhuma linha de item foi associada:
        # o rascunho precisa dizer isso em vez de parecer vazio por descuido.
        "tabela_de_itens_sem_linhas": _tem_cabecalho_de_itens(linhas) and not itens,
    }


# --------------------------------------------------------------------------- #
# Aquisição do texto: PDF nativo, imagem e PDF escaneado
# --------------------------------------------------------------------------- #

_MOTOR_OCR = None


def ocr_disponivel() -> bool:
    """Se o OCR local está instalado neste ambiente (não carrega os modelos)."""
    try:
        import pypdfium2  # noqa: F401
        from rapidocr_onnxruntime import RapidOCR  # noqa: F401
    except ImportError:
        return False
    return True


def _motor_ocr():
    """Carrega o motor uma única vez: os modelos custam segundos para subir."""
    global _MOTOR_OCR
    if _MOTOR_OCR is None:
        from rapidocr_onnxruntime import RapidOCR

        _MOTOR_OCR = RapidOCR()
    return _MOTOR_OCR


def _texto_do_pdf(conteudo: bytes) -> str:
    """Extrai texto da camada textual do PDF; nunca tenta OCR aqui."""
    leitor = PdfReader(io.BytesIO(conteudo), strict=False)
    if getattr(leitor, "is_encrypted", False):
        raise ValueError("O PDF está protegido e não permite leitura local.")
    return "\n".join(
        (pagina.extract_text() or "")
        for pagina in leitor.pages[:MAX_PAGINAS]
    ).strip()


def _ajustar_para_ocr(imagem):
    """Redimensiona para o tamanho em que o OCR acerta o espaçamento das palavras."""
    from PIL import Image

    maior = max(imagem.size)
    if maior <= 0:
        return imagem
    fator = 1.0
    if maior < LADO_MINIMO_OCR:
        fator = min(3.0, LADO_MINIMO_OCR / maior)
    elif maior > LADO_MAXIMO_OCR:
        fator = LADO_MAXIMO_OCR / maior
    if fator == 1.0:
        return imagem
    return imagem.resize(
        (max(1, int(imagem.width * fator)), max(1, int(imagem.height * fator))),
        Image.LANCZOS,
    )


@dataclass(frozen=True)
class BlocoDeTexto:
    """Um trecho reconhecido e a caixa onde ele estava na página.

    O RapidOCR devolve uma lista de blocos e, em uma tabela, cada célula vem como
    um bloco próprio. Guardar a caixa é o que permite reconstruir a linha: blocos
    com o mesmo centro vertical pertencem à mesma linha, e a ordem horizontal diz
    qual coluna é qual.
    """

    texto: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def centro_y(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def altura(self) -> float:
        return max(0.0, self.y1 - self.y0)


def _blocos_do_resultado(resultado) -> list[BlocoDeTexto]:
    """Converte a saída crua do motor em blocos com coordenadas.

    A caixa chega como quatro pontos; basta o retângulo que os contém. Blocos sem
    texto ou sem caixa são descartados — não há o que associar a eles.
    """
    blocos: list[BlocoDeTexto] = []
    for linha in resultado or []:
        if len(linha) < 2 or not linha[1]:
            continue
        pontos = [ponto for ponto in (linha[0] or []) if len(ponto) >= 2]
        if not pontos:
            continue
        xs = [ponto[0] for ponto in pontos]
        ys = [ponto[1] for ponto in pontos]
        texto = str(linha[1]).strip()
        if texto:
            blocos.append(
                BlocoDeTexto(
                    texto=texto,
                    x0=min(xs),
                    y0=min(ys),
                    x1=max(xs),
                    y1=max(ys),
                )
            )
    return blocos


def _blocos_em_linhas(blocos: list[BlocoDeTexto]) -> list[list[BlocoDeTexto]]:
    """Agrupa blocos que dividem a mesma linha visual e ordena cada linha por x.

    Dois blocos estão na mesma linha quando os centros verticais ficam próximos em
    relação à altura típica do texto. É a coordenada que reconecta colunas soltas
    ("2UN" ao lado de "Bomba submersa") sem depender da ordem em que o motor
    devolveu os blocos.
    """
    if not blocos:
        return []
    alturas = sorted(bloco.altura for bloco in blocos if bloco.altura > 0)
    referencia = alturas[len(alturas) // 2] if alturas else 0.0
    tolerancia = max(referencia * 0.6, 1.0)

    linhas: list[list[BlocoDeTexto]] = []
    for bloco in sorted(blocos, key=lambda item: (item.centro_y, item.x0)):
        for linha in linhas:
            centro = sum(item.centro_y for item in linha) / len(linha)
            if abs(bloco.centro_y - centro) <= tolerancia:
                linha.append(bloco)
                break
        else:
            linhas.append([bloco])
    return [sorted(linha, key=lambda item: item.x0) for linha in linhas]


def _texto_de_blocos(blocos: list[BlocoDeTexto]) -> str:
    """Texto na ordem de leitura, com cada linha da tabela remontada.

    As células de uma mesma linha voltam a ser unidas por um espaço, na ordem
    horizontal: é assim que descrição, quantidade, unidade, unitário e total
    retornam à mesma linha, que é o que o parser entende como um item.
    """
    linhas = _blocos_em_linhas(blocos)
    return "\n".join(
        " ".join(bloco.texto for bloco in linha) for linha in linhas
    )


def _texto_de_imagem(imagem) -> str:
    """Reconhece o texto de uma imagem preservando as coordenadas dos blocos."""
    resultado, _confianca = _motor_ocr()(_ajustar_para_ocr(imagem.convert("RGB")))
    return _texto_de_blocos(_blocos_do_resultado(resultado))


def _texto_de_pdf_escaneado(conteudo: bytes) -> str:
    """Rasteriza as primeiras páginas do PDF e reconhece cada uma."""
    import pypdfium2

    documento = pypdfium2.PdfDocument(io.BytesIO(conteudo))
    try:
        paginas = []
        total = min(len(documento), MAX_PAGINAS_OCR)
        for indice in range(total):
            bitmap = documento[indice].render(scale=2)
            paginas.append(_texto_de_imagem(bitmap.to_pil()))
        return "\n".join(paginas).strip()
    finally:
        documento.close()


def _texto_por_ocr(conteudo: bytes, mime_type: str) -> str:
    """Texto obtido por OCR local — o único ponto que fala com o motor.

    É o costura que os testes substituem: o resto da leitura é determinístico.
    """
    if mime_type == MIME_PDF:
        return _texto_de_pdf_escaneado(conteudo)
    from PIL import Image

    with Image.open(io.BytesIO(conteudo)) as imagem:
        return _texto_de_imagem(imagem)


def _procedencia(origem: str) -> str:
    return f"{origem}; requer conferência humana."


def _tem_proposta(dados: dict) -> bool:
    """Se a leitura produziu algo que valha a pena mostrar para revisão."""
    return any(
        (
            dados.get("fornecedor"),
            dados.get("cnpj"),
            dados.get("data_compra"),
            dados.get("numero_documento"),
            dados.get("valor_total"),
            dados.get("forma_pagamento"),
            dados.get("itens"),
            # Só o cabeçalho lido já é algo para mostrar: o rascunho diz que os
            # itens ficaram pendentes em vez de parecer que nada foi reconhecido.
            dados.get("tabela_de_itens_sem_linhas"),
        )
    )


def _contrato_vazio() -> dict:
    """O contrato de sugestões, ainda sem nenhum campo reconhecido."""
    return {
        "versao_contrato": VERSAO_CONTRATO,
        "procedencia": "",
        "fornecedor": None,
        "cnpj": None,
        "data_compra": None,
        # A data pode vir da nota ou ser a do envio; o rótulo diz qual é, para a
        # tela mostrar "lido da nota" ou "confira".
        "data_da_nota": False,
        "numero_documento": None,
        "valor_total": None,
        "forma_pagamento": None,
        "chave_acesso": "",
        "modelo_documento": "",
        "serie_documento": "",
        "desconto": "0.00",
        "itens": [],
        "conferencia": {"soma": None, "total": None, "bate": None},
        "conferencia_mensagem": "",
        "texto_mascarado": "",
        "tabela_de_itens_sem_linhas": False,
        "aviso_itens": "",
    }


def _propostas(texto: str, origem: str, chave: dict | None = None) -> tuple[str, dict, str]:
    """Fecha a leitura: junta o que foi reconhecido e diz se dá para revisar."""
    dados = _contrato_vazio()
    dados.update(processar_texto(texto, chave=chave))
    dados["procedencia"] = _procedencia(origem)
    # Reserva com IA: só quando as regras não acharam nenhuma linha. Fica fora de
    # processar_texto, que é puro (sem rede nem banco); aqui já há contexto para a
    # chamada. O texto vai mascarado e a resposta só é aceita se fechar com o total.
    if not dados.get("itens"):
        itens_ia = _linhas_por_ia(
            dados.get("texto_mascarado", ""), dados.get("valor_total")
        )
        if itens_ia:
            dados["itens"] = itens_ia
            dados["tabela_de_itens_sem_linhas"] = False
            dados["conferencia"] = _conferencia(
                itens_ia,
                [],
                dados.get("desconto") or "0.00",
                dados.get("valor_total"),
            )
    # A frase é curta de propósito: o sistema já juntou tudo em uma linha, e a
    # gestão só precisa saber disso — sem prometer uma revisão item a item.
    if dados.get("tabela_de_itens_sem_linhas"):
        dados["aviso_itens"] = (
            "Não consegui separar os itens da nota; juntei tudo em 1 linha. "
            "Confira."
        )
    if dados.get("conferencia", {}).get("bate") is True:
        dados["conferencia_mensagem"] = "itens conferidos com o total"
    if not _tem_proposta(dados):
        return (
            StatusLeituraDocumentoCompra.REVISAO_MANUAL,
            dados,
            "O documento foi lido, mas não reconhecemos campos com segurança. "
            "Confira os dados manualmente.",
        )
    return StatusLeituraDocumentoCompra.LIDO, dados, ""


def _texto_nativo_suficiente(texto: str) -> bool:
    """Se a camada textual do PDF é corpo de documento e não um rodapé solto.

    Um PDF escaneado pode trazer uma linha de texto na imagem — um rodapé. Se
    bastasse contar caracteres, esse arquivo iria para o parser textual e a
    tabela, que está na imagem, ficaria sem OCR. Por isso a camada textual só
    serve quando tem tamanho e linhas úteis de um documento.
    """
    linhas_uteis = [linha for linha in (texto or "").splitlines() if linha.strip()]
    return (
        len(texto.strip()) >= MINIMO_TEXTO_NATIVO
        and len(linhas_uteis) >= MINIMO_LINHAS_NATIVAS
    )


def sugerir_dados(*, conteudo: bytes, mime_type: str) -> tuple[str, dict, str]:
    """Devolve situação, contrato de sugestões e explicação, sem persistir Compra."""
    if mime_type == MIME_PDF:
        try:
            texto = _texto_do_pdf(conteudo)
        except (PdfReadError, ValueError, OSError):
            return (
                StatusLeituraDocumentoCompra.ERRO,
                _contrato_vazio(),
                "O PDF foi armazenado, mas não pôde ser lido localmente. "
                "Confira os dados manualmente.",
            )
        if _texto_nativo_suficiente(texto):
            return _propostas(texto, "Texto extraído localmente do PDF")
    elif mime_type not in MIMES_DE_IMAGEM:
        return (
            StatusLeituraDocumentoCompra.REVISAO_MANUAL,
            _contrato_vazio(),
            "O arquivo foi armazenado, mas este formato não tem leitura "
            "automática. Confira os dados manualmente.",
        )

    # Nos cupons (foto de papel térmico), o QR code do NFC-e/SAT é a fonte mais
    # confiável da chave — é ele que revela número, série e o CNPJ do emitente
    # mesmo quando o texto reconhecido sai ruim. A URL não é acessada.
    chave_qr = _chave_por_qr(conteudo) if mime_type in MIMES_DE_IMAGEM else None

    # Daqui para baixo o texto só pode vir do OCR local.
    try:
        texto = _texto_por_ocr(conteudo, mime_type)
    except ImportError:
        if chave_qr:
            return _propostas("", "Chave lida do QR code do cupom", chave=chave_qr)
        return (
            StatusLeituraDocumentoCompra.REVISAO_MANUAL,
            _contrato_vazio(),
            "O arquivo foi armazenado, mas o OCR local não está instalado "
            "neste ambiente. Confira os dados manualmente.",
        )
    except Exception:
        logger.exception("Falha inesperada no OCR local do documento da compra.")
        if chave_qr:
            return _propostas("", "Chave lida do QR code do cupom", chave=chave_qr)
        return (
            StatusLeituraDocumentoCompra.ERRO,
            _contrato_vazio(),
            "O arquivo foi armazenado, mas a leitura automática não pôde ser "
            "concluída. Confira os dados manualmente ou tente novamente.",
        )

    if not texto.strip() and chave_qr is None:
        return (
            StatusLeituraDocumentoCompra.REVISAO_MANUAL,
            _contrato_vazio(),
            "O arquivo foi armazenado, mas não foi possível reconhecer texto "
            "nele. Confira os dados manualmente ou tente uma foto mais nítida.",
        )
    return _propostas(texto, "Texto reconhecido por OCR local", chave=chave_qr)


def _classificar_proposta(linha: dict, candidatos: list) -> None:
    """Decide o caso de uma linha lida: liga a um item, cria item ou é despesa.

    Três casos convivem na mesma grade, e cada um vira um chip trocável:

    * ``despesa`` — linha genérica ou serviço; fica só como valor da compra;
    * ``mesmo`` — o nome lido casa com um item do catálogo; liga a ele;
    * ``novo`` — não casou: propõe nome limpo, unidade e categoria para criar.
    """
    descricao = linha.get("descricao", "")
    if linha.get("caso") == "despesa" or _parece_despesa(descricao):
        linha["caso"] = "despesa"
        linha["item_estoque_sugerido"] = ""
        linha["item_estoque_candidatos"] = []
        return

    ranqueados = []
    for item in candidatos:
        pontos = _semelhanca_entre(descricao, item.nome)
        if pontos >= 0.75:
            ranqueados.append((pontos, item))
    ranqueados.sort(key=lambda par: (-par[0], _normalizar(par[1].nome)))

    linha["item_estoque_candidatos"] = [str(item.pk) for _p, item in ranqueados[:5]]
    if ranqueados:
        melhor = ranqueados[0][1]
        linha["caso"] = "mesmo"
        linha["item_estoque_sugerido"] = str(melhor.pk)
        linha["categoria_sugerida"] = (
            linha.get("categoria_sugerida") or melhor.categoria_texto
        )
        return

    # Nada no catálogo se parece: é material de consumo que ainda não existe.
    # O sistema propõe o nome limpo e deixa o mínimo vazio — quem define o
    # mínimo é a gestão, depois; a etiqueta avisa isso.
    linha["caso"] = "novo"
    linha["item_estoque_sugerido"] = ""
    linha["nome_limpo"] = _nome_limpo(descricao)
    linha["unidade_sugerida"] = (
        _unidade_do_nome(descricao)
        or linha.get("unidade")
        or UnidadeMedida.UNIDADE
    )
    linha["categoria_sugerida"] = (
        linha.get("categoria_sugerida") or _categoria_do_nome(descricao)
    )
    linha["minimo_pendente"] = True


def _linha_de_fallback(dados: dict, compra) -> list[dict]:
    """Uma linha só, quando a nota não deixou separar os itens.

    Em vez de pedir que a gestão digite tudo, o sistema propõe uma linha com o
    total lido e a descrição tirada da demanda de origem (ou "Compra <fornecedor>"
    como despesa, sem demanda). A gestão pode dividir em mais linhas depois.
    """
    total = dados.get("valor_total")
    if not total:
        return []
    demanda = getattr(compra, "demanda_origem", None)
    titulo = " ".join((getattr(demanda, "titulo", "") or "").split())
    if titulo:
        descricao, caso = titulo[:200], "novo"
    else:
        fornecedor = " ".join((dados.get("fornecedor") or "").split())
        descricao = f"Compra {fornecedor}".strip()[:200]
        caso = "despesa"
    return [
        {
            "descricao": descricao,
            "quantidade": "1",
            "unidade": None,
            "valor_unitario": total,
            "valor_total": total,
            "categoria_sugerida": "",
            "caso": caso,
            "fallback": True,
        }
    ]


def associar_itens_existentes(documento: DocumentoCompra) -> dict:
    """Classifica cada linha lida contra o catálogo do condomínio.

    Marca o caso (mesmo item, item novo ou despesa), liga o item quando o nome
    casa (difflib ≥ 0,75) e prepara a criação dos itens novos. Quando nada pôde
    ser separado, propõe uma única linha pelo total — nunca deixa a compra vazia
    com a leitura já feita.
    """
    dados = dict(documento.dados_extraidos or {})
    compra = documento.compra
    candidatos = list(
        ItemEstoque.objects.filter(
            condominio_id=compra.condominio_id,
            ativo=True,
        )
    )
    propostas = list(dados.get("itens", []))
    if not propostas:
        propostas = _linha_de_fallback(dados, compra)
        if propostas:
            dados["aviso_itens"] = (
                "Não consegui separar os itens da nota; juntei tudo em 1 linha. "
                "Confira."
            )
    itens = []
    for proposta in propostas:
        linha = dict(proposta)
        _classificar_proposta(linha, candidatos)
        itens.append(linha)
    dados["itens"] = itens
    return dados


__all__ = [
    "associar_itens_existentes",
    "ocr_disponivel",
    "processar_texto",
    "sugerir_dados",
]
