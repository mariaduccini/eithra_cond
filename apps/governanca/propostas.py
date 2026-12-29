"""Leitura, verificação e comparação de propostas de fornecedor.

Nada aqui usa IA: a proposta é lida por regras, e o que as regras não fecham
vira pergunta pronta para mandar ao fornecedor. Três perguntas governam o
módulo — o que o fornecedor propôs (leitura), o que disso não fecha
(verificação) e como as propostas se comparam (comparação).

A leitura é conservadora: só entra o que está escrito no texto. Um número que
não aparece literalmente não é adivinhado — vira atenção.
"""
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.conf import settings

from apps.condominios.models import somente_digitos

from .constants import CategoriaDoAchado, NivelDaVerificacao

# O resumo de uma linha não precisa ser longo: é o bastante para reconhecer o
# item na comparação.
LIMITE_DA_DESCRICAO = 160

# Tolerância da conferência entre a soma dos itens e o total declarado.
TOLERANCIA_DA_SOMA = Decimal("1.00")

_VALOR = re.compile(r"R\$\s*([\d\.\,]+)")
_QUANTIDADE_UNIDADE = re.compile(
    r"\b(\d{1,4}(?:[.,]\d{1,3})?)\s*(UN|VB|M2|M²|M|KG|CX|PC|GL|H|DIA|MES|MÊS)\b",
    re.IGNORECASE,
)
# A verba escrita sem número — "VB" ou "verba" sozinho. É o item que não diz
# quanto inclui, e por isso vira atenção na conferência.
_VERBA_SOZINHA = re.compile(r"\b(VB|VERBA)\b", re.IGNORECASE)
# O rótulo do preço do serviço. O total nem sempre se chama "valor total": pode
# ser "preço global", "preço fechado", "investimento", "honorários", "valor do
# serviço", "remuneração". O sentido vem da expressão, não de um nome só.
_TOTAL = re.compile(
    r"valor\s+total|total\s+geral|total\s+da\s+proposta|total\s+do(?:s)?\s+servi|"
    r"valor\s+global|pre[çc]o\s+global|pre[çc]o\s+total|pre[çc]o\s+fechado|"
    r"pre[çc]o\s+do(?:s)?\s+servi|valor\s+final|valor\s+da\s+contrata|"
    r"valor\s+do(?:s)?\s+servi|valor\s+da\s+proposta|valor\s+da\s+obra|"
    r"investimento|honor[áa]?rios|remunera|importe|montante|empreitada|"
    r"^\s*total\b",
    re.IGNORECASE | re.MULTILINE,
)
# Um percentual solto no texto: parcela de pagamento, desconto, retenção.
_PERCENTUAL = re.compile(r"\b(\d{1,3})(?:[.,]\d+)?\s*%")
# Um compromisso com número: o que a proposta promete entregar em quantidade.
# Não é uma lista de substantivos de um caso — é a estrutura: um limite ("até N
# <coisa>") ou uma fração de algo ("N% de <coisa>"). Preso à forma, vale para
# qualquer objeto, e não só para uma vistoria de fachada.
_COMPROMISSO = re.compile(
    r"at[ée]\s+\d{1,4}\s+[a-zà-ú]{4,}"
    r"|\d{1,3}\s*%\s+(?:d[aeo]s?\s+)[a-zà-ú]{4,}",
    re.IGNORECASE,
)
_CNPJ = re.compile(r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}")
_EMPRESA = re.compile(r"\b(ltda|eireli|epp|s\.?\s?a\.?|me)\b", re.IGNORECASE)

# --- P1: o que é serviço e o que é condição ---------------------------------

# Começo de linha de lista: "-", "•", "*", "1.", "1)", "1.2", "a)", "II -".
# Número solto ("15 dias") não é marcador: precisa de ponto, parêntese ou subnível.
_MARCADOR = re.compile(
    r"^\s*(?:[-–•*▪●◦·]|\(?[a-z]\)|\d{1,2}[.)]|\d{1,2}(?:\.\d{1,2})+[.)]?|[ivx]{1,4}\s*[-–.)])\s+",
    re.IGNORECASE,
)
# Linha de condição comercial: nunca é serviço, nunca vira entrega.
_CONDICAO = re.compile(
    r"forma\s+de\s+pagamento|\bpagamentos?\b|entrada\s+de\s+\d|\bparcelas?\b|\bsinal\b|"
    r"[àa]\s+vista|\bboleto|\bpix\b|dados\s+banc|\bbanco\s*[:\-]|ag[eê]ncia|conta\s+corrente|"
    r"\bprazos?\b|\bvalidade\b|v[aá]lida\s+por|\bgarantia\b|\bimpostos?\b|\btributos?\b|"
    r"nota\s+fiscal|\breajuste|\bmulta\b|\bvencimento|condi[cç][oõ]es",
    re.IGNORECASE,
)
# Endereço, contato e site: não é serviço.
_CONTATO = re.compile(
    r"@|www\.|https?://|\btel\b|telefone|whats|\(\d{2}\)\s*\d|\bcep\b|^\s*(rua|avenida|av\.)\b",
    re.IGNORECASE,
)
# Título de seção que abre a lista de serviços.
_CABECALHO_ESCOPO = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*[.)]?\s*)?"
    r"(escopo|servi[cç]os?|descri[cç][aã]o|itens|discrimina[cç][aã]o|composi[cç][aã]o|"
    r"especifica[cç][oõ]es|o\s+que\s+ser[aá]\s+feito|objeto|atividades)\b",
    re.IGNORECASE,
)
# Título de seção de condições: o que vem embaixo dele é condição.
_CABECALHO_CONDICAO = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*[.)]?\s*)?"
    r"(condi[cç][oõ]es|forma\s+de\s+pagamento|pagamento|prazos?|garantia|validade|"
    r"observa[cç][oõ]es|considera[cç][oõ]es|exclus[oõ]es|n[aã]o\s+incluso|dados\s+banc[aá]rios)\b",
    re.IGNORECASE,
)
# Fim da proposta: depois da despedida e da assinatura não há mais serviço.
_FIM_DA_PROPOSTA = re.compile(r"^\s*(atenciosamente|cordialmente|sem\s+mais|assinatura)\b", re.IGNORECASE)
LIMITE_DO_CABECALHO = 70
LIMITE_DA_LINHA_DE_ESCOPO = 140
LIMITE_DE_SERVICOS = 80

# Uma linha fala de prazo quando trata de prazo, entrega, execução, conclusão,
# vigência ou duração — e traz um tempo em dias, meses, semanas, horas ou anos.
# Nem toda linha com número é prazo: "30 dias" de validade não é prazo de execução.
_MENCAO_DE_PRAZO = re.compile(
    r"\bprazo\b|entrega|execu[cç][aã]o|conclus[aã]o|vig[êe]ncia|dura[cç][aã]o"
)
_UNIDADE_DE_TEMPO = re.compile(r"\b\d{1,4}\s*(?:dias?|meses?|semanas?|horas?|anos?)")
# O que torna o prazo parcial: depende de um marco, e não diz quando o serviço
# termina. Sem isso, o prazo é global.
_PRAZO_CONDICIONADO = re.compile(r"apos|a contar|condicionad|ultima vistoria")

# Frases que deixam o custo em aberto. Cada uma diz uma coisa diferente: o que
# fica de fora do preço, o que depende de uma condição, ou o que o preço não
# fecha. Vão em conferências separadas — a gestão precisa saber qual é qual.
# (frase, chave, rótulo, categoria)
FRASES_EM_ABERTO = (
    ("proposta complementar", "custo_em_aberto", "Custo em aberto", "custo_em_aberto"),
    ("podera haver", "condicao_de_execucao", "Condição de execução", "condicao"),
    ("podera ser necessario", "condicao_de_execucao", "Condição de execução", "condicao"),
    ("condicionado a", "condicao_de_execucao", "Condição de execução", "condicao"),
    ("sujeito a", "condicao_de_execucao", "Condição de execução", "condicao"),
    ("nao incluso", "exclusao_de_escopo", "Exclusão de escopo", "exclusao"),
    ("nao inclusos", "exclusao_de_escopo", "Exclusão de escopo", "exclusao"),
    ("a parte", "exclusao_de_escopo", "Exclusão de escopo", "exclusao"),
)

# O que limita a execução, sem ser exclusão nem condição: falta de acesso, o que
# o método não alcança, a dependência de algo externo.
LIMITACOES_TECNICAS = (
    "area inacessivel",
    "areas inacessiveis",
    "nao alcança",
    "nao alcanca",
    "nao e possivel acessar",
    "sem acesso",
    "limitacao tecnica",
    "sujeito a disponibilidade",
    "depende da documentacao",
)

# O que a proposta costuma precisar dizer. Sem a palavra-chave, é falta — mas
# nem toda palavra se aplica a toda proposta (ver verificar).
_PALAVRAS = {
    "validade": (r"validade|valido ate|válido até", "validade da proposta"),
    "pagamento": (r"pagamento|parcelas|a vista|à vista|entrada|sinal", "forma de pagamento"),
    "prazo": (r"\bprazo\b", "prazo de execução"),
    "garantia": (r"garantia", "garantia"),
    "art": (r"\bart\b|\brrt\b|responsabilidade tecnica|responsabilidade técnica", "ART/RRT"),
    "impostos": (r"imposto|tributo|\biss\b|\bicms\b|\bissqn\b", "menção a impostos"),
}

# A que natureza pertence cada conferência do checklist. A natureza (a categoria)
# decide o peso do achado na decisão — e não muda com a proposta: o que muda é se
# ela se aplica (ver _palavras_aplicaveis).
_CATEGORIA_DA_PALAVRA = {
    "validade": CategoriaDoAchado.VALIDADE,
    "pagamento": CategoriaDoAchado.PAGAMENTO,
    "prazo": CategoriaDoAchado.PRAZO,
    "garantia": CategoriaDoAchado.GARANTIA,
    "art": CategoriaDoAchado.RESPONSABILIDADE_TECNICA,
    "impostos": CategoriaDoAchado.IMPOSTOS,
}

# A natureza do objeto muda o que faz sentido cobrar. Uma inspeção técnica não
# tem "garantia de produto"; um fornecimento não tem ART de projeto. Estas
# palavras decidem a natureza — e a natureza decide quais conferências valem.
_PISTAS_DE_NATUREZA = {
    "inspecao_tecnica": (
        "inspecao",
        "laudo",
        "vistoria",
        "termografia",
        "termografico",
        "pericia",
        "auditoria",
        "diagnostico tecnico",
        "relatorio tecnico",
    ),
    "obra": (
        "obra",
        "construcao",
        "reforma",
        "instalacao",
        "ampliacao",
        "pintura",
        "revestimento",
        "reparo",
        "impermeabilizacao",
        "alvenaria",
    ),
    "servico_continuado": (
        "mensal",
        "mensalidade",
        "continuado",
        "preventiva",
        "corretiva",
        "limpeza",
        "portaria",
        "conservacao",
        "vigilancia",
        "por mes",
    ),
    "fornecimento": (
        "fornecimento",
        "aquisicao",
        "compra de",
        "material",
        "equipamento",
        "pecas",
        "suprimento",
    ),
}


def _sem_acento(texto: str) -> str:
    """Baixa o texto para comparar palavras-chave sem esbarrar em acento."""
    trocas = str.maketrans(
        "áàãâäéèêëíìîïóòõôöúùûüçÁÀÃÂÄÉÈÊËÍÌÎÏÓÒÕÔÖÚÙÛÜÇ",
        "aaaaaeeeeiiiiooooouuuucAAAAAEEEEIIIIOOOOOUUUUC",
    )
    return (texto or "").translate(trocas).lower()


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


# Um número também se escreve por extenso. O total pode vir só como "quarenta e
# nove mil, quatrocentos e quarenta e nove reais" — e continua sendo o total.
_NUMEROS_EM_PALAVRAS = {
    "zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3,
    "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
    "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14,
    "catorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17,
    "dezoito": 18, "dezenove": 19, "vinte": 20, "trinta": 30, "quarenta": 40,
    "cinquenta": 50, "sessenta": 60, "setenta": 70, "oitenta": 80,
    "noventa": 90, "cem": 100, "cento": 100, "duzentos": 200,
    "trezentos": 300, "quatrocentos": 400, "quinhentos": 500,
    "seiscentos": 600, "setecentos": 700, "oitocentos": 800, "novecentos": 900,
}
_MULTIPLICADORES_EM_PALAVRAS = {
    "mil": 1000, "milhao": 1000000, "milhoes": 1000000,
    "bilhao": 1000000000, "bilhoes": 1000000000,
}
_FIM_DOS_CENTAVOS = {"centavo", "centavos"}


def _decimal_por_extenso(texto: str) -> Decimal | None:
    """Lê o valor escrito em palavras portuguesas. Sem número escrito, ``None``.

    É deliberadamente simples: junta unidades, dezenas e centenas e aplica os
    multiplicadores "mil", "milhão" e "bilhão". Ignora os centavos — o total por
    extenso de uma proposta raramente chega a eles.
    """
    if not texto:
        return None
    palavras = re.findall(r"[a-z]+", _sem_acento(texto))
    total = Decimal("0")
    parcela = Decimal("0")
    achou = False
    for palavra in palavras:
        if palavra in _FIM_DOS_CENTAVOS:
            break
        if palavra in _NUMEROS_EM_PALAVRAS:
            parcela += _NUMEROS_EM_PALAVRAS[palavra]
            achou = True
        elif palavra in _MULTIPLICADORES_EM_PALAVRAS:
            total += (parcela if parcela else Decimal("1")) * _MULTIPLICADORES_EM_PALAVRAS[palavra]
            parcela = Decimal("0")
            achou = True
        elif palavra in ("e", "reais", "real"):
            # "e" liga as partes do número; "reais" fecha o valor.
            if palavra in ("reais", "real"):
                total += parcela
                parcela = Decimal("0")
        else:
            # Qualquer outra palavra encerra a sequência numérica corrente.
            total += parcela
            parcela = Decimal("0")
    total += parcela
    return total if achou else None


def _valor_da_linha(linha: str) -> Decimal | None:
    """O valor de uma linha: em reais, quando escrito; senão, por extenso."""
    achados = _VALOR.findall(linha)
    if achados:
        return _decimal_do_token(achados[0])
    return _decimal_por_extenso(linha)


def _texto_do_valor(valor) -> str:
    """O valor como texto para o JSON, sem perder centavos. Vazio é vazio."""
    if valor is None:
        return ""
    return f"{Decimal(valor):.2f}"


def cnpj_valido(cnpj: str) -> bool:
    """Diz se o CNPJ tem 14 dígitos e os dois verificadores corretos."""
    digitos = somente_digitos(cnpj)
    if len(digitos) != 14 or len(set(digitos)) == 1:
        return False
    pesos = (
        [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2],
        [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2],
    )

    def verificador(base: str, peso: list[int]) -> str:
        soma = sum(int(d) * p for d, p in zip(base, peso))
        resto = soma % 11
        return str(0 if resto < 2 else 11 - resto)

    primeiro = verificador(digitos[:12], pesos[0])
    segundo = verificador(digitos[:12] + primeiro, pesos[1])
    return digitos[12:] == primeiro + segundo


def _cnpj_legivel(cnpj: str) -> str:
    """O CNPJ pontuado, para a pergunta citar exatamente o que foi lido.

    Com os 14 dígitos, sai pontuado; fora disso, sai como veio — a pergunta
    precisa mostrar o que está no documento, e não uma máscara inventada.
    """
    digitos = somente_digitos(cnpj)
    if len(digitos) != 14:
        return cnpj or ""
    return f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/{digitos[8:12]}-{digitos[12:]}"


@dataclass
class ItemProposta:
    """Uma linha da proposta: o que, quanto e por quanto."""

    descricao: str
    quantidade: Decimal | None = None
    unidade: str = ""
    valor: Decimal | None = None
    origem: str = "regra"

    def como_dicionario(self) -> dict:
        """A linha como ela é guardada no JSON da proposta."""
        return {
            "descricao": self.descricao,
            "quantidade": _texto_do_valor(self.quantidade) if self.quantidade is not None else "",
            "unidade": self.unidade,
            "valor": _texto_do_valor(self.valor),
            "origem": self.origem,
        }


@dataclass
class LeituraProposta:
    """O que as regras tiraram do texto da proposta."""

    itens: list[ItemProposta] = field(default_factory=list)
    valor_total_declarado: Decimal | None = None
    cnpj: str = ""
    fornecedor_nome: str = ""
    valores_soltos: list[Decimal] = field(default_factory=list)
    condicoes: list[str] = field(default_factory=list)


def _descricao_da_linha(linha: str) -> str:
    """O texto que descreve o item, sem quantidade, unidade e valor."""
    corte = len(linha)
    achado_valor = _VALOR.search(linha)
    if achado_valor:
        corte = min(corte, achado_valor.start())
    achado_quantidade = _QUANTIDADE_UNIDADE.search(linha)
    if achado_quantidade:
        corte = min(corte, achado_quantidade.start())
    return " ".join(linha[:corte].split())[:LIMITE_DA_DESCRICAO].strip(" -·:")


def _item_da_linha(linha: str) -> ItemProposta | None:
    """Monta um item a partir de uma linha com valor em reais."""
    valores = _VALOR.findall(linha)
    if not valores:
        return None
    descricao = _descricao_da_linha(linha)
    if not descricao:
        return None
    item = ItemProposta(descricao=descricao, valor=_decimal_do_token(valores[0]))
    quantidade = _QUANTIDADE_UNIDADE.search(linha)
    if quantidade:
        item.quantidade = _decimal_do_token(quantidade.group(1))
        item.unidade = quantidade.group(2).upper().replace("²", "2")
    elif _VERBA_SOZINHA.search(linha):
        # Verba escrita sem número: fica a unidade, sem quantidade — e a
        # conferência pergunta o que está incluso.
        item.unidade = "VB"
    return item


def _eh_cabecalho(linha: str, padrao) -> bool:
    """Um título curto de seção ("ESCOPO DOS SERVIÇOS", "3. Condições:").

    Linha com conteúdo depois dos dois-pontos ("Forma de pagamento: 30% de
    entrada") não é título: é a própria condição, ou o próprio serviço.
    """
    if len(linha) > LIMITE_DO_CABECALHO or _VALOR.search(linha):
        return False
    antes, _, depois = linha.partition(":")
    if depois.strip():
        return False
    if len(antes.split()) > 6:
        return False
    return bool(padrao.match(linha))


def _servico_sem_valor(linha: str) -> ItemProposta | None:
    """Um serviço que a proposta lista sem preço próprio ("incluso no total")."""
    texto = _MARCADOR.sub("", linha, count=1)
    texto = " ".join(texto.split()).strip(" -·:;")
    if len(texto) < 4 or len(texto) > LIMITE_DA_DESCRICAO:
        return None
    if linha.rstrip().endswith(":"):
        return None  # subtítulo dentro do escopo, não um serviço
    if len(re.findall(r"[A-Za-zÀ-ÿ]{2,}", texto)) < 2:
        return None  # uma palavra solta ou só números
    item = ItemProposta(descricao=texto)
    quantidade = _QUANTIDADE_UNIDADE.search(linha)
    if quantidade:
        item.quantidade = _decimal_do_token(quantidade.group(1))
        item.unidade = quantidade.group(2).upper().replace("²", "2")
    return item


def ler_proposta(texto: str) -> LeituraProposta:
    """A leitura determinística: serviços, condições, total, CNPJ e fornecedor.

    P1 — Todo serviço da proposta entra, com ou sem preço: as linhas com valor em
    reais, os itens de lista e as linhas da seção de escopo. Forma de pagamento,
    prazo, validade, garantia, dados bancários e impostos vão para ``condicoes``
    e nunca viram serviço. O total continua vindo da linha de total.
    """
    texto = texto or ""
    leitura = LeituraProposta()
    achado_cnpj = _CNPJ.search(texto)
    if achado_cnpj:
        leitura.cnpj = somente_digitos(achado_cnpj.group(0))

    usados: set[Decimal] = set()
    vistos: set[str] = set()
    primeira_linha = ""
    linha_da_empresa = ""
    secao = ""  # "escopo", "condicoes", "fim" ou vazio
    for linha in texto.splitlines():
        limpa = linha.strip()
        if not limpa:
            continue
        if not primeira_linha:
            primeira_linha = limpa
        if not linha_da_empresa and _EMPRESA.search(limpa):
            linha_da_empresa = limpa
        if _TOTAL.search(limpa):
            total = _valor_da_linha(limpa)
            if total is not None:
                leitura.valor_total_declarado = total
                usados.add(total)
                usados.add(total.quantize(Decimal("1")))
                continue
        if _FIM_DA_PROPOSTA.match(limpa):
            secao = "fim"
            continue
        if secao == "fim":
            continue
        if _eh_cabecalho(limpa, _CABECALHO_CONDICAO):
            secao = "condicoes"
            if len(limpa.split()) > 2:  # "Garantia de 90 dias" é título e condição
                leitura.condicoes.append(_recorte(limpa))
            continue
        if _eh_cabecalho(limpa, _CABECALHO_ESCOPO):
            secao = "escopo"
            continue
        if secao == "condicoes" or _CONDICAO.search(limpa):
            recorte = _recorte(limpa)
            if recorte and recorte not in leitura.condicoes:
                leitura.condicoes.append(recorte)
            continue
        if _CONTATO.search(limpa) or _CNPJ.search(limpa):
            continue
        item = _item_da_linha(limpa)
        if item is None and (
            _MARCADOR.match(limpa)
            or (secao == "escopo" and len(limpa) <= LIMITE_DA_LINHA_DE_ESCOPO)
        ):
            item = _servico_sem_valor(limpa)
        if item is None:
            continue
        chave = _normalizar(item.descricao)
        if not chave or chave in vistos or len(leitura.itens) >= LIMITE_DE_SERVICOS:
            continue
        vistos.add(chave)
        leitura.itens.append(item)
        if item.valor is not None:
            usados.add(item.valor)

    # O nome do fornecedor: a linha com cara de empresa, ou a primeira linha.
    nome = linha_da_empresa or primeira_linha
    nome = _CNPJ.sub("", nome)
    leitura.fornecedor_nome = " ".join(nome.split())[:180].strip(" -·,:")

    # Valores que aparecem no texto e não são nem o total nem um item.
    for achado in _VALOR.finditer(texto):
        valor = _decimal_do_token(achado.group(1))
        if valor is None:
            continue
        if valor in usados or valor.quantize(Decimal("1")) in usados:
            continue
        if valor not in leitura.valores_soltos:
            leitura.valores_soltos.append(valor)
    return leitura


def servicos_completos(leitura: "LeituraProposta", escopo: dict | None) -> list[dict]:
    """Os serviços lidos pelas regras e, quando faltam, os que a IA nomeou.

    Com menos de 2 serviços pelas regras (proposta em texto corrido), entram os
    itens que a IA leu, marcados ``origem: ia`` e sempre sem valor: número
    nunca vem da IA. Item da IA parecido com um das regras não repete.
    """
    servicos = [item.como_dicionario() for item in leitura.itens]
    ia = (escopo or {}).get("itens") or []
    if len(servicos) >= 2 or not ia:
        return servicos
    chaves = {_normalizar(s["descricao"]) for s in servicos}
    for descricao in ia:
        chave = _normalizar(descricao)
        if not chave or chave in chaves or len(servicos) >= LIMITE_DE_SERVICOS:
            continue
        chaves.add(chave)
        servicos.append(
            {"descricao": descricao[:LIMITE_DA_DESCRICAO], "quantidade": "", "unidade": "", "valor": "", "origem": "ia"}
        )
    return servicos


def _linha(
    chave: str,
    nivel: str,
    rotulo: str,
    pergunta: str = "",
    categoria: str = "",
    trecho: str = "",
    secao: str = "",
) -> dict:
    """Uma conferência no formato guardado na proposta.

    A ``categoria`` separa o que a conferência representa — preço, prazo,
    exclusão de escopo, condição de execução, limitação técnica, risco comercial.
    É o que permite apresentar cada achado com o peso que ele tem.

    O ``trecho`` e a ``secao`` são a fundamentação: onde, no documento, está o
    que sustenta o achado. Um achado de ausência não tem trecho — e é justamente
    a ausência que ele afirma.
    """
    return {
        "chave": chave,
        "nivel": nivel,
        "rotulo": rotulo,
        "pergunta": pergunta,
        "categoria": categoria,
        "trecho": trecho,
        "secao": secao,
    }


# A numeração de seção ou cláusula no começo da linha ("3.4 ...", "9.1 ...").
_SECAO = re.compile(r"^\s*(\d+(?:\.\d+)*)\s")

# Quanto do trecho de origem cabe na fundamentação, sem virar parágrafo.
LIMITE_DO_TRECHO = 240


def _recorte(linha: str) -> str:
    """O trecho que fundamenta um achado, em uma linha e num tamanho legível."""
    return " ".join((linha or "").split())[:LIMITE_DO_TRECHO]


def _trechos(texto: str) -> list[tuple[str, str, str]]:
    """As linhas da proposta com a seção vigente, para fundamentar cada achado.

    Cada item é ``(linha original, linha sem acento, seção)``. A seção é a última
    numeração de cláusula vista antes da linha — o "onde" do achado no documento.
    A leitura roda sobre o texto inteiro: a informação não se perde por estar numa
    tabela, num parágrafo ou depois de outro assunto.
    """
    secao = ""
    itens: list[tuple[str, str, str]] = []
    for bruto in (texto or "").splitlines():
        limpa = bruto.strip()
        if not limpa:
            continue
        achado = _SECAO.match(limpa)
        if achado:
            secao = achado.group(1)
        itens.append((limpa, _sem_acento(limpa), secao))
    return itens


def _onde(texto: str, padrao: str) -> tuple[str, str]:
    """O primeiro trecho que casa com o padrão e a seção onde ele está.

    É a rastreabilidade do achado. Quando nada casa, devolve vazio — e o achado
    que usar isso é um achado de ausência, que se sustenta justamente por não
    haver trecho em nenhuma parte do documento.
    """
    for linha, baixa, secao in _trechos(texto):
        if re.search(padrao, baixa):
            return _recorte(linha), secao
    return "", ""


def _onde_valor(texto: str, valores) -> tuple[str, str]:
    """O trecho onde um dos valores aparece — a origem de um valor solto."""
    alvos = {str(valor) for valor in valores}
    for linha, _, secao in _trechos(texto):
        for achado in _VALOR.findall(linha):
            if str(_decimal_do_token(achado)) in alvos:
                return _recorte(linha), secao
    return "", ""


def _moeda(valor: Decimal) -> str:
    """O valor escrito à brasileira, para a pergunta ficar legível."""
    inteiro, _, centavos = f"{valor:.2f}".partition(".")
    casas = []
    while len(inteiro) > 3:
        casas.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    casas.insert(0, inteiro)
    return f"{'.'.join(casas)},{centavos}"


def _natureza_do_documento(baixo: str) -> str:
    """Deduz a natureza do objeto a partir do vocabulário do documento.

    A inspeção técnica tem prioridade: uma vistoria cita pintura e revestimento,
    mas o que se contrata é o laudo, e é o laudo que decide o que faz sentido
    conferir. Fora disso, vale a natureza com mais pistas.
    """
    pontuacao = {
        natureza: sum(1 for pista in pistas if pista in baixo)
        for natureza, pistas in _PISTAS_DE_NATUREZA.items()
    }
    if pontuacao.get("inspecao_tecnica"):
        return "inspecao_tecnica"
    melhor = max(pontuacao, key=lambda chave: pontuacao[chave])
    return melhor if pontuacao[melhor] else "indefinida"


def _tem_escopo_tecnico(texto: str) -> bool:
    """Diz se o documento descreve um escopo em texto, além de preços.

    Uma proposta de preço global não traz linha de item com valor, mas detalha o
    serviço em parágrafos e itens numerados. Isso é escopo — e não falta de item.
    """
    linhas = [linha.strip() for linha in (texto or "").splitlines() if linha.strip()]
    descritivas = [
        linha
        for linha in linhas
        if len(linha) >= 40 and not _VALOR.search(linha) and not _TOTAL.search(linha)
    ]
    secoes = re.findall(r"\b\d+\.\d+\b", texto or "")
    return len(descritivas) >= 3 or len(secoes) >= 2


def _modelo_comercial(leitura: "LeituraProposta", baixo: str, tem_escopo: bool) -> str:
    """O modelo comercial da proposta: preço por item, global ou indefinido."""
    if any(item.valor is not None for item in leitura.itens):
        return "por_item"
    if any(
        termo in baixo
        for termo in (
            "preco global",
            "valor global",
            "preco fechado",
            "preco total",
            "empreitada",
        )
    ):
        return "global"
    if leitura.valor_total_declarado is not None and tem_escopo:
        return "global"
    return "indefinido"


def _palavras_aplicaveis(natureza: str) -> list[str]:
    """Quais conferências do checklist fazem sentido para esta natureza."""
    chaves = list(_PALAVRAS.keys())
    if natureza == "inspecao_tecnica":
        # Inspeção técnica não tem garantia de produto: tem responsabilidade
        # técnica pelo laudo. Cobrar "garantia" aqui seria ruído.
        chaves = [chave for chave in chaves if chave != "garantia"]
    elif natureza == "fornecimento":
        # Compra de material não tem ART/RRT de projeto.
        chaves = [chave for chave in chaves if chave != "art"]
    return chaves


# O que a proposta deve cobrir: as palavras do objeto pedido. As de ligação e as
# genéricas ficam de fora — "de", "e" ou "serviço" sozinho não identificam o que
# foi pedido, e dariam uma conferência sem sentido.
_VAZIAS_DO_OBJETO = frozenset(
    {
        "de", "da", "do", "das", "dos", "e", "para", "com", "em", "a", "o", "os",
        "as", "no", "na", "nos", "nas", "por", "ao", "servico", "servicos",
        "obra", "obras",
    }
)


def _palavras_do_objeto(objeto: str) -> list[str]:
    """As palavras que identificam o objeto pedido, sem as de ligação.

    O contexto institucional é o que o sistema já sabe daquele destino: o nome
    da entrega, o título da demanda. São as palavras desse pedido — e não uma
    lista fixa — que a conferência confronta com o texto da proposta.
    """
    baixo = _sem_acento(objeto)
    palavras = re.findall(r"[a-z0-9]{4,}", baixo)
    return [palavra for palavra in palavras if palavra not in _VAZIAS_DO_OBJETO]


def _eh_linha_de_prazo(linha: str) -> bool:
    """Diz se a linha traz um prazo: fala de prazo e dá um tempo em dias ou meses."""
    return bool(_MENCAO_DE_PRAZO.search(linha) and _UNIDADE_DE_TEMPO.search(linha))


def _tem_prazo_global(baixo: str) -> tuple[bool, bool]:
    """Diz se há prazo global e se há apenas prazo condicionado.

    "Prazo de execução: 30 dias" é global. "60 dias após a última vistoria para
    entregar o laudo" é parcial: depende de um marco, e não diz quando o serviço
    termina. A busca vale para o documento inteiro — o prazo não se perde por
    estar escrito como "entrega em 45 dias", sem a palavra "prazo".
    """
    tem_global = False
    tem_parcial = False
    for linha in baixo.splitlines():
        if not _eh_linha_de_prazo(linha):
            continue
        if _PRAZO_CONDICIONADO.search(linha):
            tem_parcial = True
        else:
            tem_global = True
    return tem_global, tem_parcial


def _trecho_do_prazo(texto: str, *, parcial: bool) -> tuple[str, str]:
    """O trecho do prazo global ou do prazo condicionado, e a seção de origem."""
    for linha, baixa, secao in _trechos(texto):
        if not _eh_linha_de_prazo(baixa):
            continue
        if bool(_PRAZO_CONDICIONADO.search(baixa)) == parcial:
            return _recorte(linha), secao
    return "", ""


def _percentuais_de_pagamento(texto: str) -> list[int]:
    """Os percentuais citados em contexto de pagamento.

    Um "100%" de cobertura de fachada não é parcela. Só entram os percentuais de
    linhas que falam de pagamento, parcela, entrada, sinal, desconto ou retenção.
    """
    valores: list[int] = []
    for linha in (texto or "").splitlines():
        baixo = _sem_acento(linha)
        if not re.search(
            r"pagamento|parcela|entrada|sinal|a vista|desconto|retenc", baixo
        ):
            continue
        for achado in _PERCENTUAL.findall(linha):
            try:
                valores.append(int(achado))
            except ValueError:
                continue
    return valores


def _pagamento_adiantado(baixo: str) -> int | None:
    """O maior percentual pago antes de um marco, quando há adiantamento.

    Pagamento concentrado antes da entrega é risco comercial: o condomínio paga
    quase tudo e ainda não recebeu o produto. Devolve o percentual, ou ``None``.
    """
    maior: int | None = None
    for linha in baixo.splitlines():
        if not re.search(r"antes|antecipad|adiantad", linha):
            continue
        for achado in _PERCENTUAL.findall(linha):
            try:
                valor = int(achado)
            except ValueError:
                continue
            if valor >= 50 and (maior is None or valor > maior):
                maior = valor
    return maior


def _rotulos_dos_valores(valores) -> str:
    """Os valores escritos em reais, juntos, para nomear a atenção."""
    return ", ".join(f"R$ {_moeda(valor)}" for valor in valores)


def _compromissos_quantitativos(texto: str) -> list[str]:
    """Os compromissos com número que a proposta assume, sem repetir.

    "Cobertura de 100% das fachadas", "até 20 visitas": são o que a proposta
    promete entregar em quantidade. Ficam em destaque — e não somem no meio do
    texto. A lista é curta de propósito: compromisso é o que importa à decisão.
    """
    vistos: list[str] = []
    for achado in _COMPROMISSO.findall(texto or ""):
        frase = " ".join(achado.split())
        if frase and frase.lower() not in {visto.lower() for visto in vistos}:
            vistos.append(frase)
        if len(vistos) >= 6:
            break
    return vistos


def verificar(
    leitura: LeituraProposta, texto: str, *, fornecedor=None, objeto: str = ""
) -> list[dict]:
    """As conferências automáticas, na ordem em que importam.

    A conferência se adapta à proposta: o que importa numa inspeção técnica não é
    o mesmo que importa numa obra, num serviço continuado ou numa compra. Nada
    aqui inventa — só confronta o que a leitura achou com o que aquela natureza
    de contratação costuma exigir.

    O ``objeto`` é o contexto institucional: o que a instituição pediu para
    aquele destino (o nome da entrega, o título da demanda). Com ele, a
    conferência confronta a proposta com o pedido — e não só consigo mesma.
    """
    baixo = _sem_acento(texto)
    resultado: list[dict] = []
    natureza = _natureza_do_documento(baixo)
    tem_escopo = _tem_escopo_tecnico(texto)
    modelo = _modelo_comercial(leitura, baixo, tem_escopo)

    # 1. O preço: por item (a soma contra o total) ou global (só o total).
    total = leitura.valor_total_declarado
    itens_com_valor = [item for item in leitura.itens if item.valor is not None]
    soma = sum((item.valor for item in itens_com_valor), Decimal("0"))
    trecho_do_total, secao_do_total = _onde(texto, _TOTAL.pattern)
    if itens_com_valor:
        if total is None:
            resultado.append(
                _linha(
                    "soma",
                    NivelDaVerificacao.ATENCAO,
                    "Sem total declarado",
                    "A proposta não traz o valor total. Pode confirmar o total?",
                    CategoriaDoAchado.PRECO,
                )
            )
        elif abs(soma - total) > TOLERANCIA_DA_SOMA:
            resultado.append(
                _linha(
                    "soma",
                    NivelDaVerificacao.ATENCAO,
                    "Soma não bate com o total",
                    f"A soma dos {len(itens_com_valor)} itens (R$ {_moeda(soma)}) não "
                    f"bate com o total declarado (R$ {_moeda(total)}). Pode revisar?",
                    CategoriaDoAchado.PRECO,
                    trecho_do_total,
                    secao_do_total,
                )
            )
        else:
            resultado.append(
                _linha(
                    "soma",
                    NivelDaVerificacao.OK,
                    "Soma confere",
                    "",
                    CategoriaDoAchado.PRECO,
                    trecho_do_total,
                    secao_do_total,
                )
            )
    elif total is not None:
        # Preço global: não há item a somar, e isso não é falta. O escopo técnico
        # faz o papel do detalhamento quando não há composição de preço.
        rotulo = "Preço global declarado" if modelo == "global" else "Total declarado"
        resultado.append(
            _linha(
                "soma",
                NivelDaVerificacao.OK,
                rotulo,
                "",
                CategoriaDoAchado.PRECO,
                trecho_do_total,
                secao_do_total,
            )
        )
    elif tem_escopo:
        resultado.append(
            _linha(
                "soma",
                NivelDaVerificacao.ATENCAO,
                "Sem total declarado",
                "A proposta detalha o escopo, mas não traz o valor total. Pode confirmar?",
                CategoriaDoAchado.PRECO,
            )
        )
    else:
        resultado.append(
            _linha(
                "soma",
                NivelDaVerificacao.FALTA,
                "Sem itens detalhados",
                "A proposta não detalha os itens. Pode enviar o orçamento item a item?",
                CategoriaDoAchado.PRECO,
            )
        )

    # 1b. Os compromissos com número: o que a proposta promete entregar. Não é
    #     alerta — é destaque do que a gestão precisa ter à vista.
    compromissos = _compromissos_quantitativos(texto)
    if compromissos:
        trecho_do_compromisso, secao_do_compromisso = _onde(texto, _COMPROMISSO.pattern)
        resultado.append(
            _linha(
                "compromissos",
                NivelDaVerificacao.OK,
                "Compromissos: " + " · ".join(compromissos),
                "",
                CategoriaDoAchado.COMPROMISSO,
                trecho_do_compromisso,
                secao_do_compromisso,
            )
        )

    # 2. O CNPJ: presente, válido e igual ao do cadastro.
    trecho_do_cnpj, secao_do_cnpj = _onde(texto, _CNPJ.pattern)
    if not leitura.cnpj:
        resultado.append(
            _linha(
                "cnpj",
                NivelDaVerificacao.FALTA,
                "CNPJ não encontrado",
                "Não encontrei o CNPJ na proposta. Pode enviar o CNPJ do fornecedor?",
                CategoriaDoAchado.CADASTRO,
            )
        )
    elif not cnpj_valido(leitura.cnpj):
        resultado.append(
            _linha(
                "cnpj",
                NivelDaVerificacao.FALTA,
                "CNPJ inválido",
                f"O CNPJ {_cnpj_legivel(leitura.cnpj)} não é válido. "
                "Pode confirmar o CNPJ do fornecedor?",
                CategoriaDoAchado.CADASTRO,
                trecho_do_cnpj,
                secao_do_cnpj,
            )
        )
    elif (
        fornecedor is not None
        and fornecedor.documento
        and fornecedor.documento != leitura.cnpj
    ):
        resultado.append(
            _linha(
                "cnpj",
                NivelDaVerificacao.ATENCAO,
                "CNPJ diferente do cadastro",
                f"O CNPJ da proposta ({_cnpj_legivel(leitura.cnpj)}) é diferente do "
                f"cadastro do fornecedor ({_cnpj_legivel(fornecedor.documento)}). "
                "Qual está certo?",
                CategoriaDoAchado.CADASTRO,
                trecho_do_cnpj,
                secao_do_cnpj,
            )
        )
    else:
        resultado.append(
            _linha(
                "cnpj",
                NivelDaVerificacao.OK,
                "CNPJ confere",
                "",
                CategoriaDoAchado.CADASTRO,
                trecho_do_cnpj,
                secao_do_cnpj,
            )
        )

    # 3. O que a proposta precisa dizer — conforme a natureza do objeto.
    for chave in _palavras_aplicaveis(natureza):
        padrao, assunto = _PALAVRAS[chave]
        categoria = _CATEGORIA_DA_PALAVRA[chave]
        if chave == "prazo":
            tem_global, tem_parcial = _tem_prazo_global(baixo)
            if tem_global:
                trecho, secao = _trecho_do_prazo(texto, parcial=False)
                resultado.append(
                    _linha(
                        "prazo",
                        NivelDaVerificacao.OK,
                        "Prazo de execução informado",
                        "",
                        categoria,
                        trecho,
                        secao,
                    )
                )
            elif tem_parcial:
                trecho, secao = _trecho_do_prazo(texto, parcial=True)
                resultado.append(
                    _linha(
                        "prazo",
                        NivelDaVerificacao.ATENCAO,
                        "Prazo global não definido",
                        "A proposta traz prazo só para uma etapa, condicionado a um "
                        "marco. Qual é o prazo global do serviço?",
                        categoria,
                        trecho,
                        secao,
                    )
                )
            else:
                resultado.append(
                    _linha(
                        "prazo",
                        NivelDaVerificacao.FALTA,
                        "Sem prazo de execução",
                        "A proposta não informa o prazo. Qual é o prazo de execução?",
                        categoria,
                    )
                )
        elif re.search(padrao, baixo):
            trecho, secao = _onde(texto, padrao)
            resultado.append(
                _linha(
                    chave,
                    NivelDaVerificacao.OK,
                    f"{assunto} informado",
                    "",
                    categoria,
                    trecho,
                    secao,
                )
            )
        else:
            resultado.append(
                _linha(
                    chave,
                    NivelDaVerificacao.FALTA,
                    f"Sem {assunto}",
                    f"A proposta não informa {assunto}. Pode esclarecer?",
                    categoria,
                )
            )

    # 3b. O objeto pedido: a proposta responde ao que a instituição pediu? O
    #     contexto institucional é o que o sistema já sabe daquele destino — o
    #     nome da entrega ou o título da demanda. Quando nada desse pedido
    #     aparece no documento, a proposta pode estar respondendo a outro objeto.
    palavras_objeto = _palavras_do_objeto(objeto)
    if palavras_objeto and not any(palavra in baixo for palavra in palavras_objeto):
        resultado.append(
            _linha(
                "cobertura",
                NivelDaVerificacao.ATENCAO,
                "Não menciona o objeto pedido",
                f"A proposta não menciona o que foi pedido ({objeto[:120].strip()}). "
                "Ela responde a este pedido?",
                CategoriaDoAchado.COBERTURA,
            )
        )

    # 4. Verba (VB) sem quantidade: não se sabe o quanto está incluso.
    for item in leitura.itens:
        if item.unidade == "VB" and item.quantidade is None:
            resultado.append(
                _linha(
                    "verba_sem_quantidade",
                    NivelDaVerificacao.ATENCAO,
                    "Verba sem quantidade",
                    f"O item \"{item.descricao}\" está como verba (VB) sem "
                    "quantidade. O que exatamente está incluso?",
                    CategoriaDoAchado.PRECO,
                )
            )

    # 5. Frases que deixam o custo em aberto — agrupadas por natureza. Várias
    #    frases do mesmo assunto viram uma conferência só: a gestão pergunta uma
    #    vez por assunto, citando tudo o que encontrou, em vez de repetir a mesma
    #    pergunta a cada frase do documento.
    em_aberto: dict[str, dict] = {}
    for frase, chave, rotulo, categoria in FRASES_EM_ABERTO:
        if frase not in baixo:
            continue
        grupo = em_aberto.setdefault(
            chave, {"rotulo": rotulo, "categoria": categoria, "frases": []}
        )
        grupo["frases"].append(frase)
    for chave, grupo in em_aberto.items():
        categoria = grupo["categoria"]
        frases = grupo["frases"]
        citadas = ", ".join(f'"{frase}"' for frase in frases)
        if categoria == "exclusao":
            pergunta = (
                f"A proposta exclui do preço ({citadas}). O que fica de fora e "
                "quanto custaria incluir?"
            )
        elif categoria == "condicao":
            pergunta = (
                f"A execução está condicionada ({citadas}). Sob que condições, e com "
                "que impacto no preço?"
            )
        else:
            pergunta = (
                f"A proposta usa {citadas}. Pode fechar o valor total, sem valores "
                "a parte?"
            )
        trecho, secao = _onde(texto, re.escape(frases[0]))
        resultado.append(
            _linha(
                chave,
                NivelDaVerificacao.ATENCAO,
                grupo["rotulo"],
                pergunta,
                categoria,
                trecho,
                secao,
            )
        )

    # 5b. Limitações técnicas: reduzem o alcance sem serem exclusão nem condição.
    for frase in LIMITACOES_TECNICAS:
        if frase in baixo:
            trecho, secao = _onde(texto, re.escape(frase))
            resultado.append(
                _linha(
                    "limitacao_tecnica",
                    NivelDaVerificacao.ATENCAO,
                    "Limitação técnica",
                    f'A proposta registra uma limitação ("{frase}"). Isso reduz a '
                    "cobertura do serviço. Vale esclarecer o alcance?",
                    CategoriaDoAchado.LIMITACAO,
                    trecho,
                    secao,
                )
            )

    # 6. O pagamento: os percentuais e o adiantamento.
    percentuais = _percentuais_de_pagamento(texto)
    if percentuais:
        trecho, secao = _onde(
            texto, r"(?=.*(?:pagamento|parcela|entrada|sinal))(?=.*\d+\s*%)"
        )
        if sum(percentuais) == 100:
            resultado.append(
                _linha(
                    "pagamento_percentuais",
                    NivelDaVerificacao.OK,
                    "Percentuais de pagamento somam 100%",
                    "",
                    CategoriaDoAchado.PAGAMENTO,
                    trecho,
                    secao,
                )
            )
        else:
            lista = ", ".join(f"{valor}%" for valor in percentuais)
            resultado.append(
                _linha(
                    "pagamento_percentuais",
                    NivelDaVerificacao.ATENCAO,
                    "Percentuais de pagamento não somam 100%",
                    f"Os percentuais de pagamento ({lista}) somam {sum(percentuais)}%. "
                    "Pode ajustar as parcelas?",
                    CategoriaDoAchado.PAGAMENTO,
                    trecho,
                    secao,
                )
            )
    adiantado = _pagamento_adiantado(baixo)
    if adiantado is not None:
        trecho, secao = _onde(texto, r"antes|antecipad|adiantad")
        resultado.append(
            _linha(
                "risco_pagamento",
                NivelDaVerificacao.ATENCAO,
                "Pagamento concentrado antes da entrega",
                f"A proposta paga {adiantado}% antes da entrega. Pode vincular as "
                "parcelas às etapas efetivamente entregues?",
                CategoriaDoAchado.RISCO_COMERCIAL,
                trecho,
                secao,
            )
        )

    # 7. Valores soltos: aparecem no texto e não entram no total nem nos itens.
    #    Quando a soma deles fecha com o total, são parcelas — não divergência.
    if leitura.valores_soltos:
        soma_soltos = sum(leitura.valores_soltos, Decimal("0"))
        trecho, secao = _onde_valor(texto, leitura.valores_soltos)
        if total is not None and abs(soma_soltos - total) <= TOLERANCIA_DA_SOMA:
            resultado.append(
                _linha(
                    "valores_soltos",
                    NivelDaVerificacao.OK,
                    "Parcelas do pagamento conferem",
                    "",
                    CategoriaDoAchado.PRECO,
                    trecho,
                    secao,
                )
            )
        else:
            rotulo = _rotulos_dos_valores(leitura.valores_soltos)
            resultado.append(
                _linha(
                    "valores_soltos",
                    NivelDaVerificacao.ATENCAO,
                    "Valores que não fecham",
                    f"Estes valores não entram no total nem nos itens: {rotulo}. "
                    "Pode esclarecer a que se referem?",
                    CategoriaDoAchado.PRECO,
                    trecho,
                    secao,
                )
            )
    return resultado


# -- Escopo com IA (opcional) ---------------------------------------------------
#
# A leitura por regras diz o que está escrito; a IA diz o que aquilo significa:
# o que a proposta cobre, o que deixa de fora e o que ainda precisa ser
# perguntado. Ela nunca dá número — valor e quantidade continuam vindo da
# extração determinística. Sem serviço configurado, nada muda.

# O que se pede ao serviço. Instrução curta e sem número: a IA só descreve.
INSTRUCAO_DO_ESCOPO = (
    "Você lê propostas de fornecedor para um condomínio. Responda apenas com um "
    "objeto JSON, sem texto em volta, com as chaves: \"itens\" (lista de frases "
    "curtas descrevendo o que a proposta oferece), \"cobre\" (lista do que está "
    "claramente incluso), \"nao_cobre\" (lista do que a proposta deixa de fora ou "
    "condiciona) e \"perguntas\" (no máximo 5 perguntas objetivas para esclarecer o "
    "que ficou em aberto). Não escreva valores em reais nem quantidades: só "
    "descreva o escopo e faça as perguntas."
)

# Quanto do texto da proposta vai no pedido. É um recorte generoso; a proposta
# que passar disso é lida pela parte final, que é onde ficam preço e condições.
LIMITE_DO_TEXTO_PARA_IA = 12000
LIMITE_DE_ITENS_DA_IA = 40
LIMITE_DE_PERGUNTAS_DA_IA = 5


def _limpar_lista_de_texto(valor, limite: int = 0) -> list[str]:
    """As frases de uma lista, sem vazios e sem número solto.

    A IA só devolve descrição: item que seja só número ou valor em reais é
    descartado, porque valor e quantidade não vêm dela.
    """
    if not isinstance(valor, list):
        return []
    frases: list[str] = []
    for bruto in valor:
        if not isinstance(bruto, str):
            continue
        frase = " ".join(bruto.split())[:200]
        if not frase or _e_so_numero(frase):
            continue
        frases.append(frase)
        if limite and len(frases) >= limite:
            break
    return frases


def _e_so_numero(frase: str) -> bool:
    """Diz se a frase é apenas um valor em reais ou uma quantidade."""
    sem_moeda = re.sub(r"R\$", "", frase).strip()
    return bool(sem_moeda) and not re.search(r"[A-Za-zÀ-ÿ]", sem_moeda)


def _pedido_do_escopo(texto: str, entregas) -> str:
    """O texto enviado ao serviço: o escopo esperado e a proposta lida."""
    partes = []
    if entregas:
        partes.append("Entregas previstas nesta etapa:")
        partes.extend(f"- {nome}" for nome in entregas)
        partes.append("")
    partes.append("Proposta do fornecedor:")
    partes.append((texto or "")[-LIMITE_DO_TEXTO_PARA_IA:])
    return "\n".join(partes)


def _leitor_padrao(sistema: str, pedido: str):
    """Chama o serviço de leitura com o limite longo de documento."""
    from apps.core import llm

    return llm.pedir_json_para(
        sistema=sistema,
        pedido=pedido,
        base_url=getattr(settings, "EITHRA_LLM_BASE_URL", ""),
        modelo=getattr(settings, "EITHRA_LLM_MODEL", ""),
        api_key=getattr(settings, "EITHRA_LLM_API_KEY", ""),
        timeout=getattr(settings, "EITHRA_LLM_TIMEOUT_DOCUMENTO", 60.0),
    )


def escopo_com_ia(texto: str, entregas=None, *, leitor=None) -> dict | None:
    """O escopo e as perguntas que a IA leu, ou ``None`` quando não há IA.

    Sem serviço configurado — ou com qualquer falha — a resposta é ``None`` e a
    tela fica exatamente como na leitura por regras. Nenhum número da IA é
    guardado: valor e quantidade continuam vindo da extração determinística.
    """
    from apps.core import llm

    if not (texto or "").strip():
        return None
    if leitor is None:
        if not llm.disponivel():
            return None
        leitor = _leitor_padrao

    objeto = leitor(INSTRUCAO_DO_ESCOPO, _pedido_do_escopo(texto, entregas))
    if not isinstance(objeto, dict):
        return None
    return {
        "itens": _limpar_lista_de_texto(objeto.get("itens"), LIMITE_DE_ITENS_DA_IA),
        "cobre": _limpar_lista_de_texto(objeto.get("cobre")),
        "nao_cobre": _limpar_lista_de_texto(objeto.get("nao_cobre")),
        "perguntas": _limpar_lista_de_texto(
            objeto.get("perguntas"), LIMITE_DE_PERGUNTAS_DA_IA
        ),
        "modelo": getattr(settings, "EITHRA_LLM_MODEL", ""),
    }


# -- Comparação -----------------------------------------------------------------


def _normalizar(descricao: str) -> str:
    """A descrição reduzida a palavras, para casar itens parecidos."""
    base = _sem_acento(descricao)
    base = re.sub(r"[^a-z0-9 ]", " ", base)
    return re.sub(r"\s+", " ", base).strip()


def _palavras(chave: str) -> set[str]:
    """As palavras úteis de uma descrição, sem as vazias de ligação."""
    vazias = {"de", "da", "do", "das", "dos", "e", "para", "com", "em", "a", "o"}
    return {palavra for palavra in chave.split() if palavra not in vazias}


def _parecido(mapa: dict, chave: str) -> dict | None:
    """O item do mapa mais parecido com a chave, pela sobreposição de palavras."""
    alvo = _palavras(chave)
    if not alvo:
        return None
    melhor, melhor_grau = None, 0.0
    for outra, item in mapa.items():
        candidato = _palavras(outra)
        if not candidato:
            continue
        grau = len(alvo & candidato) / len(alvo | candidato)
        if grau >= 0.6 and grau > melhor_grau:
            melhor, melhor_grau = item, grau
    return melhor


def _celula(item: dict | None) -> dict:
    """Uma célula da comparação: o item nesta coluna, ou a marca de ausente."""
    if item is None:
        return {"presente": False, "quantidade": "", "unidade": "", "valor": "", "unitario": ""}
    valor = _decimal_do_token(str(item.get("valor") or ""))
    quantidade = _decimal_do_token(str(item.get("quantidade") or ""))
    unitario = ""
    if valor is not None and quantidade:
        unitario = _texto_do_valor(valor / quantidade)
    return {
        "presente": True,
        "quantidade": _texto_do_valor(quantidade) if quantidade is not None else "",
        "unidade": item.get("unidade", ""),
        "valor": _texto_do_valor(valor) if valor is not None else "",
        "unitario": unitario,
    }


def comparar(propostas) -> dict:
    """As propostas lado a lado: total, itens parecidos e o que uma tem e a outra não.

    As linhas são alinhadas pela descrição normalizada — o mesmo item escrito em
    duas propostas cai na mesma linha. Quando não há descrição igual, tenta-se a
    parecida. O que só uma proposta tem fica marcado na coluna em que falta.
    """
    propostas = list(propostas)
    colunas = [
        {
            "pk": str(proposta.pk),
            "fornecedor": proposta.fornecedor_nome or "Fornecedor não identificado",
            "total": _texto_do_valor(proposta.valor_total_declarado),
            "atencoes": proposta.atencoes(),
            "situacao": proposta.situacao,
        }
        for proposta in propostas
    ]
    mapas = [{_normalizar(item.get("descricao", "")): item for item in (p.itens or [])} for p in propostas]

    chaves: list[str] = []
    for mapa in mapas:
        for chave in mapa:
            if chave and chave not in chaves:
                chaves.append(chave)

    linhas = []
    for chave in chaves:
        celulas = []
        descricao = ""
        unidade = ""
        for mapa in mapas:
            item = mapa.get(chave)
            if item is None:
                item = _parecido(mapa, chave)
            if item is not None and not descricao:
                descricao = item.get("descricao", "")
                unidade = item.get("unidade", "")
            celulas.append(_celula(item))
        if not descricao:
            continue
        linhas.append(
            {
                "descricao": descricao,
                "unidade": unidade,
                "celulas": celulas,
                "so_em": [i for i, celula in enumerate(celulas) if celula["presente"]],
            }
        )

    return {"colunas": colunas, "linhas": linhas}


def servico_mensal(itens) -> bool:
    """Diz se a proposta é de serviço mensal, pelas palavras dos itens."""
    for item in itens or []:
        baixo = _sem_acento(item.get("descricao", "") if isinstance(item, dict) else str(item))
        if "mensal" in baixo or "mensalidade" in baixo or "por mes" in baixo:
            return True
    return False
