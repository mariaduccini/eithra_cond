"""Leitura do relato de uma manutenção nova, no vocabulário da gestão.

O "Problema" do modal é o mesmo relato que as Demandas já sabem ler. Local e
prioridade continuam vindo de ``apps.demandas.interpretacao`` — não há aqui uma
segunda leitura do mesmo texto. O que é próprio da manutenção é acrescentado
por cima: o tipo, o equipamento, o fornecedor, a data e o custo, e um título
curto.

Nada é gravado e nada é decidido. O que sai daqui é proposta para o formulário,
e quem registra confere antes de salvar; o que a leitura não souber fica vazio,
e é justamente isso que a tela mostra como faltando.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from apps.cadastros.models import Equipamento, Fornecedor
from apps.core import texto
from apps.core.constants import Prioridade
from apps.demandas import interpretacao as interpretacao_demanda

from .constants import TipoManutencao

# ---------------------------------------------------------------------------
# Vocabulário do tipo
# ---------------------------------------------------------------------------
# O que a gestão fala diz o sentido do serviço. As listas são curtas porque
# cada palavra já decide sozinha: "trocar" é corrigir o que quebrou, "revisão" é
# evitar que quebre.
#
# "Instalar", "novo" e "melhorar" descrevem uma melhoria, mas o domínio só tem
# dois tipos — corretiva e preventiva. Enquanto uma melhoria não for um tipo do
# cadastro, ela entra como corretiva: continua sendo intervenção, e não serviço
# de rotina.
PALAVRAS_DE_MELHORIA = (
    "instalar",
    "instalacao",
    "melhorar",
    "melhoria",
    "trocar por novo",
    "substituir por novo",
)
PALAVRAS_DE_PREVENTIVA = (
    "revisao",
    "revisar",
    "preventiva",
    "limpeza programada",
    "inspecao programada",
    "manutencao programada",
)
PALAVRAS_DE_CORRETIVA = (
    "trocar",
    "troca",
    "consertar",
    "conserto",
    "quebrou",
    "quebrado",
    "vazando",
    "vazamento",
    "parou",
    "parado",
    "defeito",
    "arrumar",
    "nao funciona",
    "nao esta funcionando",
)

# ---------------------------------------------------------------------------
# Vocabulário do custo
# ---------------------------------------------------------------------------
# Um número só vira valor quando alguém disse que era dinheiro. Sem marcador,
# "7" de "7º andar", "2" de "bomba 2" e "104" de um apartamento ficam de fora.
MARCADORES_DE_CUSTO = (
    "r$",
    "reais",
    "real",
    "deu",
    "custa",
    "custe",
    "orcamento",
    "valor",
    "sai por",
    "ficou em",
)

# Um número em português: milhar com ponto e centavos com vírgula, ou inteiro.
_NUMERO_EM_BR = re.compile(
    r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:,\d{1,2})?"
)

# ---------------------------------------------------------------------------
# Vocabulário da data
# ---------------------------------------------------------------------------
DIAS_DA_SEMANA = {
    "segunda": 0,
    "terca": 1,
    "quarta": 2,
    "quinta": 3,
    "sexta": 4,
    "sabado": 5,
    "domingo": 6,
}

# Conectores que sobram quando um trecho é retirado do título: "bomba 2 **da**
# casa de bombas" perde o "da" junto com o lugar.
CONECTORES = frozenset(
    {"a", "o", "as", "os", "um", "uma", "de", "do", "da", "dos", "das", "no", "na"}
)

CATEGORIAS_VAZIAS = ("equipamento", "fornecedor", "data_prevista")


@dataclass(frozen=True)
class Leitura:
    """O que a fala sustenta para o formulário — e o que ficou em aberto.

    Cada campo preenchido é proposta: a tela mostra, quem registra confere.
    Quando a fala deixa dois equipamentos ou dois fornecedores possíveis, o
    campo fica vazio e o candidato vai para a lista própria — quem escolhe é a
    pessoa, nunca a leitura.
    """

    titulo: str = ""
    tipo: str = ""
    local: object | None = None
    equipamento: Equipamento | None = None
    equipamentos: tuple[Equipamento, ...] = ()
    fornecedor: Fornecedor | None = None
    fornecedores: tuple[Fornecedor, ...] = ()
    prioridade: str = Prioridade.NORMAL
    data_prevista: date | None = None
    custo_previsto: Decimal | None = None

    @property
    def faltando(self) -> tuple[str, ...]:
        """O importante que a fala não disse e a tela deve pedir em chip âmbar."""
        return tuple(
            nome
            for nome in CATEGORIAS_VAZIAS
            if getattr(self, nome, None) is None
            and not getattr(self, nome + "s", ())
        )


def interpretar(relato, condominio=None, hoje=None) -> Leitura:
    """Lê o relato e devolve o que ele sustenta para o formulário de manutenção.

    A leitura de Demandas entra primeiro e traz o local e a prioridade; o resto
    é lido aqui. Sem relato, ou sem condomínio, o resultado é vazio — e a tela
    não é preenchida com suposição.
    """
    relato = (relato or "").strip()
    if not relato:
        return Leitura()

    hoje = hoje or date.today()
    lido = texto.normalizar(relato)
    da_demanda = interpretacao_demanda.interpretar(
        relato, condominio=condominio, hoje=hoje
    )

    equipamento, equipamentos = _equipamentos_do_relato(lido, condominio)
    fornecedor, fornecedores = _fornecedores_do_relato(lido, condominio)
    local = da_demanda.local

    return Leitura(
        titulo=_titulo_do_relato(relato, local=local, fornecedor=fornecedor),
        tipo=_tipo_do_relato(lido),
        local=local,
        equipamento=equipamento,
        equipamentos=equipamentos,
        fornecedor=fornecedor,
        fornecedores=fornecedores,
        prioridade=da_demanda.prioridade or Prioridade.NORMAL,
        data_prevista=_data_do_relato(lido, hoje),
        custo_previsto=_custo_do_relato(lido),
    )


def _tipo_do_relato(lido: str) -> str:
    """O tipo que o verbo sustenta. Melhoria entra como corretiva (ver topo)."""
    if texto.contem(lido, PALAVRAS_DE_MELHORIA):
        return TipoManutencao.CORRETIVA
    if texto.contem(lido, PALAVRAS_DE_PREVENTIVA):
        return TipoManutencao.PREVENTIVA
    if texto.contem(lido, PALAVRAS_DE_CORRETIVA):
        return TipoManutencao.CORRETIVA
    return ""


# ---------------------------------------------------------------------------
# Equipamento
# ---------------------------------------------------------------------------


def _palavras_do_nome(nome: str) -> list[str]:
    """As palavras de um nome cadastrado, sem conectores nem acento."""
    return [
        palavra
        for palavra in texto.normalizar(nome).split()
        if palavra not in CONECTORES
    ]


def _equipamentos_do_relato(lido: str, condominio):
    """Os equipamentos que a fala nomeia — um, vários (empate) ou nenhum.

    Casa por palavra: "bomba 2" alcança "Bomba de recalque 2" porque as duas
    palavras da fala estão no nome do cadastro. Exige-se pelo menos metade das
    palavras do nome: assim a menção de uma só palavra não arrasta todo
    equipamento que a contenha, e dois aparelhos parecidos empatam de verdade —
    e o empate vira escolha da pessoa, não palpite.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return None, ()

    palavras_da_fala = set(lido.split())
    achados = []
    for equipamento in Equipamento.objects.do_condominio(condominio).ativos():
        do_nome = _palavras_do_nome(equipamento.nome)
        if not do_nome:
            continue
        casadas = [palavra for palavra in do_nome if palavra in palavras_da_fala]
        if len(casadas) * 2 < len(do_nome):
            continue
        achados.append((len(casadas), equipamento))

    if not achados:
        return None, ()
    melhor = max(escore for escore, _ in achados)
    vencedores = tuple(item for escore, item in achados if escore == melhor)
    if len(vencedores) == 1:
        return vencedores[0], ()
    return None, vencedores


# ---------------------------------------------------------------------------
# Fornecedor
# ---------------------------------------------------------------------------


def _fornecedores_do_relato(lido: str, condominio):
    """Os fornecedores que a fala cita — um, vários (empate) ou nenhum.

    Vale o nome fantasia e a razão social. Cada palavra do nome é procurada na
    fala, e uma letra trocada ainda casa quando o nome é longo o bastante para
    isso não reescrever outra palavra — a mesma régua da Portaria.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return None, ()

    palavras_da_fala = set(lido.split())
    achados = []
    for fornecedor in Fornecedor.objects.do_condominio(condominio).ativos():
        nomes = [fornecedor.nome_fantasia, fornecedor.nome_razao_social]
        casadas = 0
        for nome in nomes:
            for palavra in _palavras_do_nome(nome):
                if palavra in palavras_da_fala or any(
                    texto.diferem_por_um_erro(palavra, dita)
                    for dita in palavras_da_fala
                ):
                    casadas += 1
                    break
        if casadas:
            achados.append((casadas, fornecedor))

    if not achados:
        return None, ()
    melhor = max(escore for escore, _ in achados)
    vencedores = tuple(item for escore, item in achados if escore == melhor)
    if len(vencedores) == 1:
        return vencedores[0], ()
    return None, vencedores


# ---------------------------------------------------------------------------
# Data prevista
# ---------------------------------------------------------------------------


def _data_do_relato(lido: str, hoje: date) -> date | None:
    """A data que a fala marca — sempre a próxima ocorrência, nunca no passado."""
    if texto.citado(lido, "depois de amanha"):
        return hoje + timedelta(days=2)
    if texto.contem(lido, ("amanha",)):
        return hoje + timedelta(days=1)
    if texto.citado(lido, "hoje"):
        return hoje

    if texto.contem(lido, ("mes que vem", "proximo mes")):
        return _primeiro_dia_do_mes_seguinte(hoje)

    for palavra, indice in DIAS_DA_SEMANA.items():
        if texto.citado(lido, palavra):
            adiante = (indice - hoje.weekday()) % 7
            return hoje + timedelta(days=adiante or 7)

    dia_do_mes = re.search(r"\bdia\s+(\d{1,2})\b", lido)
    if dia_do_mes:
        return _proximo_dia_do_mes(hoje, int(dia_do_mes.group(1)))

    data_escrita = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", lido)
    if data_escrita:
        return _data_escrita(data_escrita, hoje)

    return None


def _primeiro_dia_do_mes_seguinte(hoje: date) -> date:
    if hoje.month == 12:
        return date(hoje.year + 1, 1, 1)
    return date(hoje.year, hoje.month + 1, 1)


def _proximo_dia_do_mes(hoje: date, dia: int) -> date | None:
    """O próximo dia N que ainda não passou, no mês que vem se for o caso."""
    for adiante in range(0, 2):
        mes = hoje.month + adiante
        ano = hoje.year
        if mes > 12:
            mes, ano = 1, ano + 1
        try:
            candidata = date(ano, mes, dia)
        except ValueError:
            continue
        if candidata >= hoje:
            return candidata
    return None


def _data_escrita(achado: "re.Match", hoje: date) -> date | None:
    dia, mes = int(achado.group(1)), int(achado.group(2))
    bruto = achado.group(3)
    if bruto:
        ano = int(bruto)
        ano = ano + 2000 if ano < 100 else ano
    else:
        ano = hoje.year
    try:
        candidata = date(ano, mes, dia)
    except ValueError:
        return None
    if not bruto and candidata < hoje:
        try:
            candidata = date(ano + 1, mes, dia)
        except ValueError:
            return None
    return candidata


# ---------------------------------------------------------------------------
# Custo previsto
# ---------------------------------------------------------------------------


def _custo_do_relato(lido: str) -> Decimal | None:
    """O valor dito como dinheiro, e só ele.

    Só é valor o número que vem depois de um marcador de dinheiro ("deu",
    "R$", "custa", "orçamento de"). Um número solto — andar, apto, número de
    equipamento — não é custo.
    """
    for marcador in MARCADORES_DE_CUSTO:
        posicao = lido.find(marcador)
        if posicao < 0:
            continue
        achado = _NUMERO_EM_BR.search(lido[posicao + len(marcador) :])
        if not achado:
            continue
        valor = _decimal_brasileiro(achado.group(0))
        if valor is not None:
            return valor
    return None


def _decimal_brasileiro(bruto: str) -> Decimal | None:
    """Um número escrito à brasileira: "1.800" é mil e oitocentos, não 1,8."""
    try:
        if "," in bruto:
            inteiro, _, centavos = bruto.rpartition(",")
            return Decimal(f"{inteiro.replace('.', '')}.{centavos}")
        return Decimal(bruto.replace(".", ""))
    except (InvalidOperation, ValueError):
        return None


# ---------------------------------------------------------------------------
# Título
# ---------------------------------------------------------------------------


def _titulo_do_relato(relato: str, *, local=None, fornecedor=None) -> str:
    """O serviço em poucas palavras: verbo e objeto, sem lugar nem valor.

    O lugar, o fornecedor, a data e o custo moram nos seus próprios campos do
    formulário — repeti-los no título transformaria a manutenção na frase
    inteira que a pessoa falou. Fica a primeira oração, sem esses trechos.
    """
    oracao = relato.split(",")[0]
    oracao = _sem_custo(oracao)
    oracao = _sem_data(oracao)

    tokens = oracao.split()
    if local is not None:
        tokens = _sem_trecho(tokens, _palavras_do_nome(local.nome))
    if fornecedor is not None:
        tokens = _sem_trecho(tokens, _palavras_do_nome(fornecedor.nome_fantasia or ""))
        tokens = _sem_trecho(tokens, _palavras_do_nome(fornecedor.nome_razao_social))

    return _capitalizar(_sem_conectores_iniciais(tokens))


def _sem_custo(oracao: str) -> str:
    padrao = "|".join(re.escape(marcador) for marcador in MARCADORES_DE_CUSTO)
    return re.sub(
        rf"(?:{padrao})\s*\d[\d.,]*", " ", oracao, flags=re.IGNORECASE
    )


def _sem_data(oracao: str) -> str:
    padrao = (
        r"\b(?:depois de amanh[aã]|amanh[aã]|hoje|m[eê]s que vem|pr[oó]ximo m[eê]s|"
        r"segunda|ter[cç]a|quarta|quinta|sexta|s[aá]bado|domingo|"
        r"dia\s+\d{1,2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?)\b"
    )
    return re.sub(padrao, " ", oracao, flags=re.IGNORECASE)


def _sem_trecho(tokens: list[str], alvo: list[str]) -> list[str]:
    """Remove dos tokens o trecho que casa com o alvo, e o conector antes.

    O alvo já vem sem conectores (``_palavras_do_nome``), mas a fala os traz:
    "casa de bombas" casa com o alvo ``["casa", "bombas"]`` mesmo com o "de"
    no meio. O conector que sobra antes do trecho morre junto — "bomba 2 **da**
    casa de bombas" perde o "da".
    """
    if not alvo:
        return tokens
    norm = [_normal(token) for token in tokens]
    saida: list[str] = []
    i = 0
    while i < len(tokens):
        fim = _fim_do_trecho(norm, i, alvo)
        if fim is not None:
            while saida and _normal(saida[-1]) in CONECTORES:
                saida.pop()
            i = fim
            continue
        saida.append(tokens[i])
        i += 1
    return saida


def _fim_do_trecho(norm: list[str], inicio: int, alvo: list[str]) -> int | None:
    """O índice logo depois do trecho, ou ``None`` se não casar a partir daqui."""
    j = inicio
    for palavra in alvo:
        while j < len(norm) and norm[j] in CONECTORES:
            j += 1
        if j >= len(norm) or norm[j] != palavra:
            return None
        j += 1
    return j


def _normal(token: str) -> str:
    return texto.normalizar(token)


def _sem_conectores_iniciais(tokens: list[str]) -> list[str]:
    """Tira os conectores logo depois da primeira palavra: "trocar **a** bomba"."""
    if not tokens:
        return tokens
    i = 1
    while i < len(tokens) and _normal(tokens[i]) in CONECTORES:
        i += 1
    return [tokens[0]] + tokens[i:]


def _capitalizar(tokens: list[str]) -> str:
    if not tokens:
        return ""
    primeira, *resto = tokens
    return " ".join([primeira[:1].upper() + primeira[1:]] + resto).strip()
