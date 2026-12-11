"""Leitura local da etiqueta de uma encomenda na Portaria.

O porteiro fotografa a encomenda e o Eithra propõe a unidade e o morador a
partir do que está escrito na etiqueta. A leitura usa o mesmo motor OCR local
das compras do estoque — nada é enviado para fora e nenhum modelo de linguagem
participa: o texto é reconhecido e casado com o cadastro do condomínio por
regras determinísticas.

O que sai daqui é sempre uma sugestão para o porteiro conferir, nunca um
registro: a leitura não grava nada e nunca decide sozinha para quem a encomenda
vai. Quando o documento não permite concluir com segurança, o campo volta vazio
e a confiança é baixa — melhor nada do que um destino inventado.
"""
from __future__ import annotations

import difflib
import io
import re
import unicodedata

from apps.comunidade.models import Unidade, VinculoPessoaUnidade
from apps.estoque.leitura_compra import (
    _ajustar_para_ocr,
    _blocos_do_resultado,
    _motor_ocr,
    _texto_de_blocos,
    ocr_disponivel,
)

from .forms import TIPOS_DE_RESIDENTE

# Acima disto dois nomes são a mesma pessoa para a portaria. O limiar é alto de
# propósito: casar "João" com "Joana" mandaria a encomenda para a unidade
# errada, e a sugestão existe para poupar digitação, não para adivinhar.
LIMIAR_DE_NOME = 0.75

# As transportadoras que aparecem com mais frequência em etiqueta no Brasil.
# Não é catálogo fechado: o que não estiver aqui simplesmente não é reconhecido,
# e o porteiro segue digitando o que precisar.
TRANSPORTADORAS = (
    "Correios",
    "Mercado Livre",
    "Amazon",
    "Shopee",
    "Magalu",
    "Jadlog",
    "Loggi",
    "Total Express",
    "Sequoia",
    "J&T",
)

# As marcas que a etiqueta de triagem imprime antes de a encomenda chegar à
# portaria. Nem toda marca é transportadora: "Hub_" com GAIOLA ou Parada é só
# o centro de distribuição, e aí a transportadora fica vazia — melhor nada do
# que um nome inventado.
_MARCAS_DE_TRANSPORTADORA = (
    (re.compile(r"(?i)\bspx\b|\bshopee\b"), "Shopee"),
    (
        re.compile(r"(?i)\bmercado\s*envios\b|\bmercado\s*livre\b|\bmlb\b"),
        "Mercado Livre",
    ),
    (re.compile(r"(?i)\bsedex\b|\bpac\b|\b[a-z]{2}\d{9}br\b"), "Correios"),
)

# O número da unidade vem precedido de um rótulo. A alternância vai do mais
# longo para o mais curto para "apartamento" não ser lido como "ap"; o
# complemento entra porque a etiqueta de triagem escreve "Complemento: 1502"
# onde a transportadora escreveria "Apto 1502".
_RE_UNIDADE = re.compile(
    r"(?i)\b(?:apartamento|apto|unidade|complemento|compl|comp|casa|apt|unid|ap)"
    r"\b\.?\s*(?:n[º°o]?\.?|numero)?\s*[:#\-]?\s*(?P<numero>\d{1,5})"
)
# O rótulo colado no número, sem espaço: "AP1502", comum em etiqueta impressa.
# Não há \b entre a letra e o dígito, então a regra de cima não o alcança.
_RE_UNIDADE_COLADA = re.compile(
    r"(?i)\b(?:apto|unidade|compl|comp|apt|unid|ap)\s*[:#\-]?\s*"
    r"(?P<numero>\d{3,5})(?!\d)"
)
# Bloco ou torre, quando a etiqueta distingue prédios: "Bloco A", "Torre 2".
_RE_BLOCO = re.compile(
    r"(?i)\b(?:bloco|torre|bl)\b\.?\s*[:#\-]?\s*(?P<bloco>[A-Za-z0-9]{1,6})"
)
# O que a etiqueta de triagem escreve depois do nome: a data da postagem, o
# CEP, o código de rastreio e as palavras de logística. O nome acaba na
# primeira delas.
_PALAVRAS_DE_TRIAGEM = (
    "corredor",
    "gaiola",
    "hub",
    "parada",
    "rota",
    "lote",
    "pacote",
    "pacotes",
)
_RE_DATA = re.compile(r"\b\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}\b")
_RE_CEP = re.compile(r"\b\d{5}-?\d{3}\b")
_RE_CODIGO_BR = re.compile(r"(?i)\b[a-z]{2}\d{9}br\b")
_RE_SO_DIGITOS = re.compile(r"^\d+$")
# Rótulos que anunciam o destinatário; o valor é o que vem depois, na mesma
# linha ou na linha seguinte.
_ROTULOS_DE_DESTINATARIO = (
    "destinatario",
    "destinataria",
    "dest",
    "para",
    "entregar a",
    "nome do destinatario",
)


def _normalizar(texto: str | None) -> str:
    """Compara sem acento e sem caixa — o OCR erra acento e quem lê não vê."""
    decomposto = unicodedata.normalize("NFKD", texto or "")
    sem_acentos = "".join(c for c in decomposto if not unicodedata.combining(c))
    return " ".join(sem_acentos.casefold().split())


def _digitos(texto: str | None) -> str:
    return re.sub(r"\D", "", texto or "")


def _linhas(texto: str) -> list[str]:
    return [linha.strip() for linha in (texto or "").splitlines() if linha.strip()]


def _texto_da_foto(conteudo: bytes) -> str:
    """Texto reconhecido por OCR local — o único ponto que fala com o motor.

    É a costura que os testes substituem: o resto da leitura é determinístico.
    """
    from PIL import Image

    with Image.open(io.BytesIO(conteudo)) as imagem:
        resultado, _confianca = _motor_ocr()(_ajustar_para_ocr(imagem.convert("RGB")))
    return _texto_de_blocos(_blocos_do_resultado(resultado))


def _numero_e_bloco(texto: str) -> tuple[str, str]:
    """O número da unidade e o bloco/torre, como estiverem escritos na etiqueta."""
    achado_unidade = _RE_UNIDADE.search(texto or "") or _RE_UNIDADE_COLADA.search(
        texto or ""
    )
    achado_bloco = _RE_BLOCO.search(texto or "")
    numero = achado_unidade.group("numero") if achado_unidade else ""
    bloco = achado_bloco.group("bloco") if achado_bloco else ""
    return numero, bloco


def _e_ruido_de_triagem(token: str) -> bool:
    """O token que a etiqueta escreve depois do nome e que nome não é."""
    plano = _normalizar(token)
    if not plano:
        return True
    if _RE_SO_DIGITOS.match(plano):
        return True
    if _RE_DATA.search(plano) or _RE_CEP.search(plano) or _RE_CODIGO_BR.search(plano):
        return True
    return plano in _PALAVRAS_DE_TRIAGEM


def _limpar_nome(valor: str) -> str:
    """O nome entre o rótulo e o primeiro token que não é nome.

    A etiqueta de triagem junta tudo na mesma linha — "Mara Femanda DuccImi
    13/11/2026 B CORREDOR". O que é nome vem antes; da data em diante é
    logística e não entra. Fica de 2 a 5 palavras.
    """
    palavras: list[str] = []
    for token in re.split(r"\s+", (valor or "").strip()):
        if not token:
            continue
        if _e_ruido_de_triagem(token):
            break
        limpo = token.strip(".,;:|-")
        if len(limpo) < 2 or not limpo.isalpha():
            break
        palavras.append(limpo)
        if len(palavras) == 5:
            break
    return " ".join(palavras)


def _nome_do_destinatario(linhas: list[str]) -> str:
    """O destinatário: pelo rótulo e, sem ele, pela linha em maiúsculas mais longa."""
    for indice, linha in enumerate(linhas):
        compacta = _normalizar(linha).replace(" ", "")
        for rotulo in _ROTULOS_DE_DESTINATARIO:
            chave = rotulo.replace(" ", "")
            if not compacta.startswith(chave):
                continue
            achado = re.match(
                rf"(?i)^\s*{re.escape(rotulo)}\s*[:#\-]?\s*(?P<valor>.*)$",
                linha,
            )
            valor = (achado.group("valor") if achado else "").strip(" :#-|")
            if valor:
                return _limpar_nome(valor)
            if indice + 1 < len(linhas):
                return _limpar_nome(linhas[indice + 1])
    return _limpar_nome(_linha_em_maiusculas(linhas))


def _linha_em_maiusculas(linhas: list[str]) -> str:
    """A linha mais longa escrita só em maiúsculas — o nome costuma vir assim."""
    candidatas = []
    for linha in linhas:
        letras = [c for c in linha if c.isalpha()]
        if len(letras) < 4:
            continue
        if not all(c.isupper() for c in letras):
            continue
        # Uma linha só de dígitos e símbolos não é nome; exige ao menos uma
        # sequência de letras que pareça uma palavra.
        if not re.search(r"[A-ZÀ-Ý]{2,}", linha):
            continue
        candidatas.append(linha)
    if not candidatas:
        return ""
    return max(candidatas, key=len).strip()


def _transportadora(texto: str) -> str:
    """A transportadora: pelas marcas de triagem e, depois, pelos nomes conhecidos."""
    plano = _normalizar(texto)
    for marca, nome in _MARCAS_DE_TRANSPORTADORA:
        if marca.search(plano):
            return nome
    for nome in TRANSPORTADORAS:
        if _normalizar(nome) in plano:
            return nome
    return ""


def _bloco_normalizado(valor: str | None) -> str:
    """O bloco/torre sem o rótulo: "Bloco A" e "A" são o mesmo bloco."""
    limpo = re.sub(r"(?i)\b(?:bloco|torre|bl)\b\.?", " ", valor or "")
    return re.sub(r"[^0-9a-z]", "", _normalizar(limpo))


def _casar_unidade(numero: str, bloco: str, condominio):
    """A unidade do cadastro que corresponde ao que foi lido, se houver uma só."""
    if not numero and not bloco:
        return None
    unidades = list(Unidade.objects.do_condominio(condominio).ativas())

    def exata(unidade) -> bool:
        return bool(numero) and _digitos(unidade.identificador) == numero

    def contem(unidade) -> bool:
        return bool(numero) and numero in _digitos(unidade.identificador)

    bloco_lido = _bloco_normalizado(bloco)

    def confere_bloco(unidade) -> bool:
        if not bloco_lido:
            return True
        return _bloco_normalizado(unidade.bloco_torre) == bloco_lido

    for filtro in (exata, contem):
        candidatas = [u for u in unidades if filtro(u) and confere_bloco(u)]
        if candidatas:
            return candidatas[0]
    return None


def _palavras_do_nome(nome: str) -> list[str]:
    return [palavra for palavra in _normalizar(nome).split() if palavra]


def _palavras_parecidas(lida: str, cadastrada: str) -> bool:
    """A palavra lida e a do cadastro, apesar do erro do OCR."""
    return difflib.SequenceMatcher(None, lida, cadastrada).ratio() >= LIMIAR_DE_NOME


def _nomes_parecidos(lido: list[str], cadastrado: list[str]) -> bool:
    """Casa quando o primeiro nome e o último sobrenome se parecem.

    O OCR troca letras — "Mara Femanda DuccImi" por "Maria Fernanda Duccini" —,
    então a comparação é palavra a palavra, tolerante. O que precisa estar certo
    é o começo e o fim: sem o primeiro nome ou o último sobrenome, a sugestão
    poderia mandar a encomenda para outra família.
    """
    if len(lido) < 2 or len(cadastrado) < 2:
        return False
    return _palavras_parecidas(lido[0], cadastrado[0]) and _palavras_parecidas(
        lido[-1], cadastrado[-1]
    )


def _casar_pessoas(nome: str, unidade, condominio) -> list[dict]:
    """Os moradores cujo nome se parece com o destinatário lido.

    Devolve um item por vínculo ativo. Quando mais de um casa, quem escolhe é a
    portaria — adivinhar entre dois homônimos é o caminho para a encomenda ir
    para a unidade errada.
    """
    lido = _palavras_do_nome(nome)
    if len(lido) < 2:
        return []
    vinculos = (
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(tipo_vinculo__in=TIPOS_DE_RESIDENTE)
        .select_related("pessoa", "unidade")
    )
    if unidade is not None:
        vinculos = vinculos.filter(unidade=unidade)

    achados: list[dict] = []
    vistos: set[tuple[str, str]] = set()
    for vinculo in vinculos:
        pessoa = vinculo.pessoa
        if not pessoa.ativa:
            continue
        if not _nomes_parecidos(lido, _palavras_do_nome(str(pessoa))):
            continue
        chave = (str(pessoa.pk), str(vinculo.unidade_id))
        if chave in vistos:
            continue
        vistos.add(chave)
        achados.append(
            {
                "pessoa_id": str(pessoa.pk),
                "nome": str(pessoa),
                "unidade_id": str(vinculo.unidade_id),
                "unidade_rotulo": vinculo.unidade.rotulo,
            }
        )
    return achados


def _contrato_vazio() -> dict:
    return {
        "unidade_id": "",
        "unidade_rotulo": "",
        "pessoa_id": "",
        "nome": "",
        "transportadora": "",
        "confianca": "baixa",
        "opcoes": [],
    }


def ler_etiqueta(conteudo: bytes, condominio) -> dict:
    """Lê a etiqueta e propõe unidade, morador e transportadora — sem gravar nada.

    Devolve sempre o mesmo contrato; o que não foi reconhecido volta vazio e a
    confiança diz o quanto se pode confiar: alta quando a etiqueta trouxe o
    número da unidade e o morador, média quando só um dos dois pôde ser lido,
    baixa quando nada casou. Quando o nome casa com mais de um morador, a
    escolha não é feita: as opções voltam para o porteiro tocar.
    """
    texto = _texto_da_foto(conteudo)
    if not texto.strip():
        return _contrato_vazio()

    numero, bloco = _numero_e_bloco(texto)
    unidade = _casar_unidade(numero, bloco, condominio)
    nome_lido = _nome_do_destinatario(_linhas(texto))
    pessoas = _casar_pessoas(nome_lido, unidade, condominio)
    transportadora = _transportadora(texto)

    dados = _contrato_vazio()
    dados["transportadora"] = transportadora

    pessoa = None
    if len(pessoas) == 1:
        pessoa = pessoas[0]
        if unidade is None and not numero and not bloco:
            # A etiqueta não trouxe o número, mas o nome casa com um só vínculo:
            # a unidade dele é a melhor resposta — ainda média, porque o
            # apartamento não foi lido na etiqueta.
            unidade = Unidade.objects.filter(pk=pessoa["unidade_id"]).first()
    elif len(pessoas) > 1:
        dados["opcoes"] = pessoas[:3]

    if unidade is not None:
        dados["unidade_id"] = str(unidade.pk)
        dados["unidade_rotulo"] = unidade.rotulo
    if pessoa is not None:
        dados["pessoa_id"] = pessoa["pessoa_id"]
        dados["nome"] = pessoa["nome"]
    elif nome_lido:
        dados["nome"] = nome_lido

    if unidade is not None and pessoa is not None and numero:
        dados["confianca"] = "alta"
    elif unidade is not None or pessoa is not None:
        dados["confianca"] = "media"
    return dados


__all__ = ["TRANSPORTADORAS", "ler_etiqueta", "ocr_disponivel"]
