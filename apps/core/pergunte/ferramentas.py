"""As ferramentas do "Pergunte ao prédio": funções puras, só de leitura.

Cada ferramenta recebe o condomínio e parâmetros já validados, procura **só
naquele condomínio** e devolve sempre a mesma forma: ``ferramenta``, ``titulo``,
``resumo`` (com os números já calculados aqui, no código) e ``itens`` — no
máximo 20 linhas, cada uma com o texto e o link de origem. Nenhuma delas grava,
altera ou apaga nada.

A busca de texto é sem acento e sem maiúsculas, feita por palavras: todas as
palavras importantes da pergunta precisam aparecer em algum campo do registro.
Um dicionário fixo de sinônimos abre o vocabulário do dia a dia para o do
cadastro — "limpeza" alcança "saco de lixo", "elevador" alcança "Atlas".

Quem lê os resultados e escreve a resposta é o ``servico``; aqui só se procura,
soma e aponta a fonte.
"""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from apps.balancos.constants import StatusBalanco
from apps.balancos.correcoes import despesas_efetivas
from apps.balancos.models import BalancoMensal
from apps.balancos.services import saldo_final_conferido
from apps.core import memoria
from apps.core.pergunte import MESES, _competencia, _dec, _dias, _moeda, _nome, _texto
from apps.demandas.constants import StatusDemanda
from apps.governanca.models import ContratoFornecedor, DocumentoOperacional, Garantia, ItemAta
from apps.manutencoes.casa import casa_do_servico
from apps.manutencoes.models import Manutencao

ZERO = Decimal("0.00")

# Quantas linhas cada ferramenta devolve, no máximo, e quantos candidatos ela
# chega a olhar antes de parar — a resposta é curta e a consulta é limitada.
LIMITE_LINHAS = 20
LIMITE_CANDIDATOS = 400

# Palavras que não distinguem um registro de outro: perguntar por elas é o
# mesmo que não perguntar por nada.
_PALAVRAS_VAZIAS = frozenset(
    {
        "a", "as", "o", "os", "de", "da", "das", "do", "dos", "em", "no", "na",
        "nos", "nas", "um", "uma", "e", "ou", "que", "qual", "quais", "quando",
        "quanto", "quanta", "quantos", "quantas", "como", "onde", "tem", "ter",
        "foi", "fez", "feita", "feito", "esta", "estao", "sao", "ser", "por",
        "para", "com", "sem", "sobre", "ao", "aos", "se", "mais", "ultimo",
        "ultima", "ultimos", "ultimas", "compra", "compras", "material",
        "materiais", "gasto", "gastos", "pagamento", "pagamentos", "pagamos",
        "pago", "valor", "valores", "preco", "precos", "quero", "saber", "qual",
        "sobre", "nos", "aqui", "meu", "minha",
    }
)

# O dicionário fixo de sinônimos: a palavra do dia a dia à esquerda, o que ela
# alcança no cadastro à direita. Nada vem de fora — é uma lista curta e revisada.
SINONIMOS = {
    "limpeza": (
        "higiene", "saco de lixo", "papel higienico", "desinfetante",
        "detergente", "material de limpeza",
    ),
    "elevador": ("atlas", "casa de maquinas"),
    "portao": ("motor do portao", "portao eletronico"),
}


def ferramentas_disponiveis() -> list[dict]:
    """O catálogo que a IA recebe: nome, para que serve e que parâmetros aceita."""
    return [
        {"nome": nome, "para_que": descricao, "parametros": list(PARAMETROS[nome])}
        for nome, descricao in DESCRICOES.items()
    ]


DESCRICOES = {
    "compras": "compras de material ou de serviço (data, fornecedor, valor, situação)",
    "pagamentos_balancete": "linhas de despesa dos balancetes (competência, descrição, valor)",
    "saldo_balancete": "receitas, despesas e saldo final de um mês do balancete",
    "atas": "o que as atas decidiram ou registraram sobre um assunto",
    "predio": "locais e equipamentos do prédio (onde fica, que tipo, situação)",
    "manutencoes": "manutenções (data, tipo, fornecedor, custo)",
    "demandas": "demandas (título, local, situação, prazo) — inclui a aba No plano",
    "contratos": "contratos, garantias e documentos (fornecedor, valor, vigência)",
}

PARAMETROS = {
    "compras": ("texto", "fornecedor", "de", "ate"),
    "pagamentos_balancete": ("texto", "fornecedor", "de", "ate"),
    "saldo_balancete": ("competencia",),
    "atas": ("texto",),
    "predio": ("texto",),
    "manutencoes": ("texto", "equipamento", "local"),
    "demandas": ("texto", "situacao"),
    "contratos": ("texto", "vencendo_em_dias"),
}


# ---------------------------------------------------------------------------
# As ferramentas
# ---------------------------------------------------------------------------


def compras(condominio, *, texto="", fornecedor="", de=None, ate=None) -> dict:
    """Compras do condomínio, por fornecedor, observação, documento ou item."""
    from apps.estoque.models import Compra

    consulta = (
        Compra.objects.do_condominio(condominio)
        .select_related("fornecedor")
        .prefetch_related("itens")
    )
    if de:
        consulta = consulta.filter(data_compra__gte=de)
    if ate:
        consulta = consulta.filter(data_compra__lte=ate)
    consulta = consulta.order_by("-data_compra", "-criado_em")[:LIMITE_CANDIDATOS]

    grupos = _termos(texto)
    grupo_fornecedor = _termos(fornecedor)
    itens = []
    achados = 0
    total = ZERO
    for compra in consulta:
        nome = _nome_do_fornecedor(compra)
        descricoes = " ".join(item.descricao for item in compra.itens.all())
        if not _casa(grupos, nome, compra.observacao, compra.numero_documento, descricoes):
            continue
        if fornecedor and not _casa(grupo_fornecedor, nome):
            continue
        valor = sum((item.valor_total or ZERO for item in compra.itens.all()), ZERO)
        achados += 1
        total += valor
        itens.append(
            {
                "texto": (
                    f"{_data(compra.data_compra)} · {nome or 'sem fornecedor'} · "
                    f"{_moeda(valor)} · {compra.get_status_display()}"
                ),
                "url": reverse("compras:detalhe", kwargs={"pk": compra.pk}),
            }
        )
    return _resultado(
        "compras",
        "Compras",
        itens[:LIMITE_LINHAS],
        achados,
        f"{_plural(achados, 'compra', 'compras')} no período, somando {_moeda(total)}"
        if achados
        else "Nenhuma compra encontrada no período",
    )


def pagamentos_balancete(condominio, *, texto="", fornecedor="", de=None, ate=None) -> dict:
    """Lançamentos de despesa dos balancetes: descrição, grupo e fornecedor."""
    grupos = _termos(texto)
    grupo_fornecedor = _termos(fornecedor)
    itens = []
    achados = 0
    total = ZERO
    for balanco in _balancos(condominio, de, ate):
        url = reverse("balancos:balanco", kwargs={"pk": balanco.pk})
        rotulo = _rotulo(balanco.competencia)
        for despesa in despesas_efetivas(_leitura(balanco)):
            campos = (despesa.get("descricao"), despesa.get("fornecedor"), despesa.get("grupo"))
            if not _casa(grupos, *campos):
                continue
            if fornecedor and not _casa(grupo_fornecedor, despesa.get("fornecedor")):
                continue
            valor = _dec(despesa.get("valor")) or ZERO
            achados += 1
            total += valor
            itens.append(
                {
                    "texto": f"{rotulo} · {despesa.get('descricao') or 'despesa'} · {_moeda(valor)}",
                    "url": url,
                }
            )
    return _resultado(
        "pagamentos_balancete",
        "Pagamentos dos balancetes",
        itens[:LIMITE_LINHAS],
        achados,
        f"{_plural(achados, 'lançamento', 'lançamentos')} de despesa, somando {_moeda(total)}"
        if achados
        else "Nenhum lançamento encontrado",
    )


def saldo_balancete(condominio, *, competencia=None) -> dict:
    """Receitas, despesas e saldo final de um mês do balancete."""
    if isinstance(competencia, str):
        competencia = _competencia(competencia)
    if competencia is None:
        return _resultado(
            "saldo_balancete", "Saldo do balancete", [], 0, "Diga o mês no formato AAAA-MM"
        )
    balanco = (
        BalancoMensal.objects.filter(condominio=condominio, competencia=competencia)
        .exclude(status=StatusBalanco.SUBSTITUIDO)
        .order_by("-versao")
        .first()
    )
    rotulo = _rotulo(competencia)
    if balanco is None:
        return _resultado(
            "saldo_balancete", "Saldo do balancete", [], 0, f"Não tenho balancete de {rotulo}"
        )
    dados = balanco.dados_validados if isinstance(balanco.dados_validados, dict) else {}
    receitas = _dec(dados.get("receitas_total"))
    despesas = _dec(dados.get("despesas_total"))
    saldo = saldo_final_conferido(balanco)
    resumo = (
        f"Em {rotulo}: receitas {_moeda(receitas)}, despesas {_moeda(despesas)}, "
        f"saldo final {_moeda(saldo)}"
    )
    itens = [
        {
            "texto": f"Balanço de {rotulo}",
            "url": reverse("balancos:balanco", kwargs={"pk": balanco.pk}),
        }
    ]
    return _resultado("saldo_balancete", "Saldo do balancete", itens, 1, resumo)


def atas(condominio, *, texto="") -> dict:
    """Trechos das atas: data, tipo (AGO/AGE), página e link."""
    grupos = _termos(texto)
    itens = []
    achados = 0
    consulta = (
        ItemAta.objects.filter(ata__condominio=condominio)
        .select_related("ata")
        .order_by("-ata__data")[:LIMITE_CANDIDATOS]
    )
    for item in consulta:
        ata = item.ata
        if not _casa(grupos, item.resumo, item.trecho, ata.assunto, ata.pauta, ata.observacao):
            continue
        achados += 1
        pagina = f", pág. {item.pagina}" if item.pagina else ""
        itens.append(
            {
                "texto": f"{ata.get_tipo_display()} de {ata.data:%d/%m/%Y}{pagina}: {item.resumo}",
                "url": reverse("governanca:conferir_ata", kwargs={"pk": ata.pk}),
            }
        )
    return _resultado(
        "atas",
        "Atas",
        itens[:LIMITE_LINHAS],
        achados,
        f"{_plural(achados, 'item de ata', 'itens de ata')} encontrado"
        if achados
        else "Nada nas atas sobre isso",
    )


def predio(condominio, *, texto="") -> dict:
    """Locais e equipamentos do prédio, com a contagem por local.

    A situação acompanha cada registro: quando o equipamento ou o lugar está
    marcado "fora de uso" numa pendência aberta, a linha diz isso — a mesma
    leitura da portaria, e não a situação "parado".
    """
    from apps.cadastros.models import Equipamento, LocalOperacional
    from apps.core.predio import fora_de_uso_agora

    grupos = _termos(texto)
    fora = {item["titulo"]: item for item in fora_de_uso_agora(condominio)}
    itens = []
    achados = 0
    fora_no_resultado = 0
    por_local: dict[str, int] = {}
    for local in LocalOperacional.objects.filter(condominio=condominio, ativo=True).order_by("nome"):
        if not _casa(grupos, local.nome, local.tipo, local.descricao):
            continue
        achados += 1
        marca = _fora_de_uso_no_nome(fora, local.nome)
        fora_no_resultado += 1 if marca else 0
        itens.append(
            {
                "texto": f"Local: {local.nome} · {local.tipo or 'sem tipo'}{marca}",
                "url": reverse("cadastros:local", args=[local.pk]),
            }
        )
    for equipamento in (
        Equipamento.objects.filter(condominio=condominio)
        .select_related("local")
        .order_by("nome")
    ):
        nome_local = _nome(equipamento.local)
        if not _casa(grupos, equipamento.nome, equipamento.tipo_texto, nome_local):
            continue
        achados += 1
        marca = _fora_de_uso_no_nome(fora, equipamento.nome)
        fora_no_resultado += 1 if marca else 0
        por_local[nome_local or "sem local"] = por_local.get(nome_local or "sem local", 0) + 1
        itens.append(
            {
                "texto": (
                    f"Equipamento: {equipamento.nome}"
                    + (f" · {nome_local}" if nome_local else "")
                    + f" · {equipamento.tipo_texto or 'sem tipo'}{marca}"
                ),
                "url": reverse("cadastros:equipamento", args=[equipamento.pk]),
            }
        )
    if por_local:
        contagem = "; ".join(f"{local}: {n}" for local, n in sorted(por_local.items()))
        resumo = f"{_plural(achados, 'registro', 'registros')} no prédio. Por local — {contagem}"
    else:
        resumo = f"{_plural(achados, 'registro', 'registros')} no prédio" if achados else "Nada no prédio sobre isso"
    if fora_no_resultado:
        resumo += f" · {fora_no_resultado} fora de uso"
    return _resultado("predio", "Prédio", itens[:LIMITE_LINHAS], achados, resumo)


def manutencoes(condominio, *, texto="", equipamento="", local="") -> dict:
    """Últimas manutenções: data, tipo, fornecedor e custo."""
    grupos = _termos(texto)
    grupo_equipamento = _termos(equipamento)
    grupo_local = _termos(local)
    itens = []
    achados = 0
    consulta = (
        Manutencao.objects.do_condominio(condominio)
        .select_related("local", "equipamento", "fornecedor")
        .order_by("-data_execucao", "-proximo_passo_ate")[:LIMITE_CANDIDATOS]
    )
    for manutencao in consulta:
        nome_local = _nome(manutencao.local)
        nome_equipamento = _nome(manutencao.equipamento)
        if not _casa(
            grupos,
            manutencao.titulo,
            manutencao.descricao_problema,
            manutencao.descricao_servico,
            nome_local,
            nome_equipamento,
        ):
            continue
        if equipamento and not _casa(grupo_equipamento, nome_equipamento):
            continue
        if local and not _casa(grupo_local, nome_local):
            continue
        achados += 1
        quando = manutencao.data_execucao or manutencao.data_conclusao or manutencao.proximo_passo_ate
        custo = manutencao.custo_real if manutencao.custo_real is not None else manutencao.custo_previsto
        itens.append(
            {
                "texto": (
                    f"{_data(quando)} · {manutencao.titulo} · "
                    f"{manutencao.get_tipo_display()} · "
                    f"{_nome(manutencao.fornecedor) or 'sem fornecedor'} · "
                    f"{_moeda(custo) if custo is not None else 'sem custo'}"
                ),
                "url": casa_do_servico(manutencao)["url"],
            }
        )
    return _resultado(
        "manutencoes",
        "Manutenções",
        itens[:LIMITE_LINHAS],
        achados,
        f"{_plural(achados, 'manutenção', 'manutenções')} encontrada"
        if achados
        else "Nenhuma manutenção encontrada",
    )


def demandas(condominio, *, texto="", situacao="") -> dict:
    """Demandas do condomínio — inclui as que estão na aba "No plano"."""
    from apps.demandas.models import Demanda

    grupos = _termos(texto)
    consulta = Demanda.objects.filter(condominio=condominio).select_related("local")
    situacao = _texto(situacao)
    if situacao in dict(StatusDemanda.choices):
        consulta = consulta.filter(status=situacao)
    consulta = consulta.order_by("proximo_passo_ate", "-criado_em")[:LIMITE_CANDIDATOS]

    itens = []
    achados = 0
    for demanda in consulta:
        local = _nome(demanda.local) or _texto(demanda.local_contexto)
        if not _casa(grupos, demanda.titulo, demanda.descricao, local):
            continue
        achados += 1
        plano = " · no plano" if demanda.sugestao_para_plano else ""
        itens.append(
            {
                "texto": (
                    f"{demanda.titulo} · {local or 'sem local'} · "
                    f"{demanda.get_status_display()} · "
                    f"{'prazo ' + _data(demanda.proximo_passo_ate) if demanda.proximo_passo_ate else 'sem prazo'}{plano}"
                ),
                "url": reverse("demandas:detalhe", kwargs={"pk": demanda.pk}),
            }
        )
    return _resultado(
        "demandas",
        "Demandas",
        itens[:LIMITE_LINHAS],
        achados,
        f"{_plural(achados, 'demanda', 'demandas')} encontrada"
        if achados
        else "Nenhuma demanda encontrada",
    )


def contratos(condominio, *, texto="", vencendo_em_dias=None) -> dict:
    """Contratos, garantias e documentos: fornecedor, valor e vigência."""
    grupos = _termos(texto)
    dias = _dias(vencendo_em_dias)
    limite = timezone.localdate() + timedelta(days=dias) if dias is not None else None
    itens = []
    achados = 0

    contratos_qs = (
        ContratoFornecedor.objects.filter(condominio=condominio)
        .select_related("fornecedor")
        .order_by("-data_inicio")[:LIMITE_CANDIDATOS]
    )
    for contrato in contratos_qs:
        nome = _nome_do_fornecedor(contrato)
        if not _casa(grupos, contrato.objeto, contrato.descricao, contrato.numero_referencia, nome):
            continue
        if limite is not None and (contrato.data_fim is None or contrato.data_fim > limite):
            continue
        achados += 1
        itens.append(
            {
                "texto": (
                    f"Contrato · {nome} · {contrato.objeto} · "
                    f"vigência {_vigencia(contrato.data_inicio, contrato.data_fim)} · "
                    f"{_moeda(contrato.valor) if contrato.valor is not None else 'sem valor'}"
                ),
                "url": reverse("governanca:contratos"),
            }
        )

    garantias_qs = (
        Garantia.objects.filter(condominio=condominio)
        .select_related("fornecedor")
        .order_by("-data_inicio")[:LIMITE_CANDIDATOS]
    )
    for garantia in garantias_qs:
        nome = _nome_do_fornecedor(garantia)
        if not _casa(grupos, garantia.descricao, garantia.numero_referencia, nome):
            continue
        if limite is not None and (garantia.data_fim is None or garantia.data_fim > limite):
            continue
        achados += 1
        itens.append(
            {
                "texto": (
                    f"Garantia · {nome or 'sem fornecedor'} · {garantia.descricao} · "
                    f"vale {_vigencia(garantia.data_inicio, garantia.data_fim)}"
                ),
                "url": reverse("governanca:garantias"),
            }
        )

    documentos_qs = (
        DocumentoOperacional.objects.filter(condominio=condominio)
        .order_by("-data_emissao")[:LIMITE_CANDIDATOS]
    )
    for documento in documentos_qs:
        if not _casa(grupos, documento.titulo, documento.numero_referencia, documento.emissor):
            continue
        if limite is not None and (
            documento.data_validade is None or documento.data_validade > limite
        ):
            continue
        achados += 1
        itens.append(
            {
                "texto": (
                    f"Documento · {documento.titulo} · "
                    f"{'validade ' + _data(documento.data_validade) if documento.data_validade else 'sem validade'}"
                ),
                "url": reverse("governanca:documentos"),
            }
        )

    return _resultado(
        "contratos",
        "Contratos, garantias e documentos",
        itens[:LIMITE_LINHAS],
        achados,
        f"{_plural(achados, 'registro', 'registros')} encontrado"
        if achados
        else "Nenhum contrato, garantia ou documento encontrado",
    )


# O catálogo: o nome que a IA escolhe e a função que executa. É a fonte única do
# que existe — acrescentar uma ferramenta é acrescentar uma função e a descrição.
FERRAMENTAS = {
    "compras": compras,
    "pagamentos_balancete": pagamentos_balancete,
    "saldo_balancete": saldo_balancete,
    "atas": atas,
    "predio": predio,
    "manutencoes": manutencoes,
    "demandas": demandas,
    "contratos": contratos,
}


# ---------------------------------------------------------------------------
# Apoio
# ---------------------------------------------------------------------------


def _resultado(ferramenta, titulo, itens, achados, resumo) -> dict:
    return {
        "ferramenta": ferramenta,
        "titulo": titulo,
        "itens": itens,
        "achados": achados,
        "resumo": resumo,
    }


def _termos(texto) -> list[list[str]]:
    """As palavras da busca como grupos: um grupo satisfeito por qualquer sinônimo."""
    base = [
        palavra
        for palavra in re.findall(r"[a-z0-9'-]+", memoria.norm(texto))
        if len(palavra) >= 2 and palavra not in _PALAVRAS_VAZIAS
    ]
    grupos = []
    vistos = set()
    for palavra in base:
        grupo = [palavra]
        for chave, extras in SINONIMOS.items():
            if palavra == chave or palavra.startswith(chave):
                grupo += [memoria.norm(extra) for extra in extras]
        grupo = list(dict.fromkeys(grupo))
        marca = tuple(sorted(set(grupo)))
        if marca in vistos:
            continue
        vistos.add(marca)
        grupos.append(grupo)
    return grupos


def _casa(grupos, *campos) -> bool:
    """Diz se todos os grupos aparecem em algum dos campos; sem grupos, casa tudo."""
    if not grupos:
        return True
    alvo = memoria.norm(" ".join(_texto(campo) for campo in campos if campo))
    return all(any(termo in alvo for termo in grupo) for grupo in grupos)


def _balancos(condominio, de=None, ate=None):
    """Os balancetes em vigor do condomínio, recortados pelo período."""
    consulta = BalancoMensal.objects.filter(condominio=condominio).exclude(
        status=StatusBalanco.SUBSTITUIDO
    )
    if de:
        consulta = consulta.filter(competencia__gte=de)
    if ate:
        consulta = consulta.filter(competencia__lte=ate)
    return consulta.order_by("-competencia")


def _leitura(balanco) -> dict:
    from apps.balancos.contratos import de_dicionario_validado

    return de_dicionario_validado(balanco.dados_validados).leitura or {}


def _nome_do_fornecedor(registro) -> str:
    fornecedor = getattr(registro, "fornecedor", None)
    if fornecedor is None:
        return ""
    return _texto(getattr(fornecedor, "nome_razao_social", "")) or _texto(
        getattr(fornecedor, "nome_fantasia", "")
    )


def _data(valor) -> str:
    return f"{valor:%d/%m/%Y}" if valor else "sem data"


def _fora_de_uso_no_nome(fora, nome) -> str:
    """O sufixo que diz que o equipamento ou o lugar está fora de uso agora."""
    item = fora.get(nome)
    if not item:
        return ""
    if item.get("desde"):
        return f" · fora de uso desde {item['desde']:%d/%m}"
    return " · fora de uso"


def _vigencia(inicio, fim) -> str:
    if not inicio:
        return "sem data"
    if not fim:
        return f"desde {inicio:%d/%m/%Y}"
    return f"{inicio:%d/%m/%Y} a {fim:%d/%m/%Y}"


def _rotulo(competencia) -> str:
    return f"{MESES[competencia.month]}/{competencia.year}"


def _plural(quantidade: int, singular: str, plural: str) -> str:
    return f"{quantidade} {singular if quantidade == 1 else plural}"
