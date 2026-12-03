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

from .constants import NivelDaVerificacao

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
_TOTAL = re.compile(
    r"valor\s+total|total\s+geral|total\s+da\s+proposta|valor\s+global|^\s*total\b",
    re.IGNORECASE | re.MULTILINE,
)
_CNPJ = re.compile(r"\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}")
_EMPRESA = re.compile(r"\b(ltda|eireli|epp|s\.?\s?a\.?|me)\b", re.IGNORECASE)

# Frases que deixam o custo em aberto. Uma proposta com qualquer uma delas não
# fecha o preço, mesmo que apresente um total.
FRASES_EM_ABERTO = (
    "proposta complementar",
    "podera haver",
    "podera ser necessario",
    "nao incluso",
    "nao inclusos",
    "a parte",
)

# O que a proposta precisa dizer. Sem a palavra-chave, é falta.
_PALAVRAS = {
    "validade": (r"validade|valido ate|válido até", "validade da proposta"),
    "prazo": (r"\bprazo\b", "prazo de execução"),
    "pagamento": (r"pagamento|parcelas|a vista|à vista|entrada|sinal", "forma de pagamento"),
    "garantia": (r"garantia", "garantia"),
    "art": (r"\bart\b|\brrt\b|responsabilidade tecnica|responsabilidade técnica", "ART/RRT"),
    "impostos": (r"imposto|tributo|\biss\b|\bicms\b|\bissqn\b", "menção a impostos"),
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


@dataclass
class ItemProposta:
    """Uma linha da proposta: o que, quanto e por quanto."""

    descricao: str
    quantidade: Decimal | None = None
    unidade: str = ""
    valor: Decimal | None = None

    def como_dicionario(self) -> dict:
        """A linha como ela é guardada no JSON da proposta."""
        return {
            "descricao": self.descricao,
            "quantidade": _texto_do_valor(self.quantidade) if self.quantidade is not None else "",
            "unidade": self.unidade,
            "valor": _texto_do_valor(self.valor),
        }


@dataclass
class LeituraProposta:
    """O que as regras tiraram do texto da proposta."""

    itens: list[ItemProposta] = field(default_factory=list)
    valor_total_declarado: Decimal | None = None
    cnpj: str = ""
    fornecedor_nome: str = ""
    valores_soltos: list[Decimal] = field(default_factory=list)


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


def ler_proposta(texto: str) -> LeituraProposta:
    """A leitura determinística: itens, total, CNPJ e nome do fornecedor."""
    texto = texto or ""
    leitura = LeituraProposta()
    achado_cnpj = _CNPJ.search(texto)
    if achado_cnpj:
        leitura.cnpj = somente_digitos(achado_cnpj.group(0))

    usados: set[Decimal] = set()
    primeira_linha = ""
    linha_da_empresa = ""
    for linha in texto.splitlines():
        limpa = linha.strip()
        if not limpa:
            continue
        if not primeira_linha:
            primeira_linha = limpa
        if not linha_da_empresa and _EMPRESA.search(limpa):
            linha_da_empresa = limpa
        valores = _VALOR.findall(limpa)
        if _TOTAL.search(limpa):
            total = _decimal_do_token(valores[0]) if valores else None
            if total is not None:
                leitura.valor_total_declarado = total
                usados.add(total)
                usados.add(total.quantize(Decimal("1")))
                continue
        item = _item_da_linha(limpa)
        if item is not None:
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


def _linha(chave: str, nivel: str, rotulo: str, pergunta: str = "") -> dict:
    """Uma conferência no formato guardado na proposta."""
    return {"chave": chave, "nivel": nivel, "rotulo": rotulo, "pergunta": pergunta}


def _moeda(valor: Decimal) -> str:
    """O valor escrito à brasileira, para a pergunta ficar legível."""
    inteiro, _, centavos = f"{valor:.2f}".partition(".")
    casas = []
    while len(inteiro) > 3:
        casas.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    casas.insert(0, inteiro)
    return f"{'.'.join(casas)},{centavos}"


def verificar(leitura: LeituraProposta, texto: str, *, fornecedor=None) -> list[dict]:
    """As conferências automáticas, na ordem em que importam.

    Cada linha traz o nível (confere, atenção, falta) e, quando pede ação, a
    pergunta pronta para o fornecedor. Nada aqui inventa: só confronta o que a
    leitura achou com o que a proposta deveria dizer.
    """
    baixo = _sem_acento(texto)
    resultado: list[dict] = []

    # 1. A soma dos itens contra o total declarado.
    total = leitura.valor_total_declarado
    soma = sum((item.valor or Decimal("0") for item in leitura.itens), Decimal("0"))
    if not leitura.itens:
        resultado.append(
            _linha(
                "soma",
                NivelDaVerificacao.FALTA,
                "Sem itens detalhados",
                "A proposta não detalha os itens. Pode enviar o orçamento item a item?",
            )
        )
    elif total is None:
        resultado.append(
            _linha(
                "soma",
                NivelDaVerificacao.ATENCAO,
                "Sem total declarado",
                "A proposta não traz o valor total. Pode confirmar o total?",
            )
        )
    elif abs(soma - total) > TOLERANCIA_DA_SOMA:
        resultado.append(
            _linha(
                "soma",
                NivelDaVerificacao.ATENCAO,
                "Soma não bate com o total",
                f"A soma dos itens (R$ {_moeda(soma)}) não bate com o total "
                f"declarado (R$ {_moeda(total)}). Pode revisar a proposta?",
            )
        )
    else:
        resultado.append(_linha("soma", NivelDaVerificacao.OK, "Soma confere"))

    # 2. O CNPJ: presente, válido e igual ao do cadastro.
    if not leitura.cnpj:
        resultado.append(
            _linha(
                "cnpj",
                NivelDaVerificacao.FALTA,
                "CNPJ não encontrado",
                "Não encontrei o CNPJ na proposta. Pode enviar o CNPJ do fornecedor?",
            )
        )
    elif not cnpj_valido(leitura.cnpj):
        resultado.append(
            _linha(
                "cnpj",
                NivelDaVerificacao.FALTA,
                "CNPJ inválido",
                "O CNPJ da proposta não é válido. Pode confirmar o CNPJ?",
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
                "O CNPJ da proposta é diferente do cadastro do fornecedor. "
                "Pode confirmar qual está certo?",
            )
        )
    else:
        resultado.append(_linha("cnpj", NivelDaVerificacao.OK, "CNPJ confere"))

    # 3. O que a proposta precisa dizer e não disse.
    for chave, (padrao, assunto) in _PALAVRAS.items():
        if re.search(padrao, baixo):
            resultado.append(_linha(chave, NivelDaVerificacao.OK, f"{assunto} informado"))
        else:
            resultado.append(
                _linha(
                    chave,
                    NivelDaVerificacao.FALTA,
                    f"Sem {assunto}",
                    f"A proposta não informa {assunto}. Pode esclarecer?",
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
                )
            )

    # 5. Frases que deixam o custo em aberto.
    for frase in FRASES_EM_ABERTO:
        if frase in baixo:
            resultado.append(
                _linha(
                    "custo_em_aberto",
                    NivelDaVerificacao.ATENCAO,
                    "Custo em aberto",
                    f"A proposta usa \"{frase}\". Pode fechar o valor total, "
                    "sem valores a parte?",
                )
            )

    # 6. Valores soltos: aparecem no texto e não entram no total nem nos itens.
    if leitura.valores_soltos:
        resultado.append(
            _linha(
                "valores_soltos",
                NivelDaVerificacao.ATENCAO,
                "Valores que não fecham",
                "Há valores na proposta que não entram no total nem nos itens. "
                "Pode esclarecer a que se referem?",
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
