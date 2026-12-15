"""83 — Seção 0: as contas mês a mês, na versão dos moradores.

Lê só os balanços confirmados do ano do último balanço. Para cada mês: quanto
havia, quanto entrou, quanto saiu, quanto ficou, de onde veio, para onde foi e
em que contas estava. "Todos" soma os meses do ano.

Regras da versão dos moradores (as mesmas da prestação mensal):
- nunca o histórico do banco (traz nome de pessoa, fornecedor, nota);
- lançamento aparece só pelo rótulo do grupo do balancete;
- nada de número de apartamento (sem_unidade).
Nada é gravado e nada passa pela IA.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

from apps.balancos.categorias import rotulo as rotulo_da_categoria
from apps.balancos.correcoes import despesas_efetivas
from apps.balancos.models import BalancoMensal
from apps.balancos.services import saldo_final_conferido
from apps.governanca.assembleia_tela import _E_APLICACAO, _E_CONTA, sem_unidade

MESES = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")
MESES_LONGOS = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)
TODOS = "todos"
MAXIMO_DE_ORIGENS = 5
ZERO = Decimal("0")


def _dec(valor) -> Decimal | None:
    if valor in (None, ""):
        return None
    try:
        return Decimal(str(valor).replace(" ", ""))
    except (InvalidOperation, ValueError):
        return None


def _moeda(valor) -> str:
    if valor is None:
        return "—"
    texto = f"{abs(valor):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"−R$ {texto}" if valor < 0 else f"R$ {texto}"


def _chave(competencia) -> str:
    return f"{competencia.year}-{competencia.month:02d}"


def _curto(competencia) -> str:
    return f"{MESES[competencia.month - 1]}/{competencia.year}"


def _dados(balanco) -> dict:
    return balanco.dados_validados if isinstance(balanco.dados_validados, dict) else {}


def _leitura(balanco) -> dict:
    """O detalhamento do mês com as correções da gestão; cai no lido se falhar."""
    try:
        from apps.balancos.prestacao import _leitura as leitura_oficial

        return leitura_oficial(balanco) or {}
    except Exception:  # um balanço antigo com formato diferente não derruba a tela
        return _dados(balanco).get("leitura") or {}


def meses_do_ano(condominio) -> list[BalancoMensal]:
    """Um balanço por mês (a versão mais nova), só do ano do último balanço."""
    vistos, meses = set(), []
    consulta = BalancoMensal.objects.filter(condominio=condominio).order_by("-competencia", "-versao")
    for balanco in consulta:
        if balanco.competencia in vistos or not balanco.dados_validados:
            continue
        if getattr(balanco, "status", "") == "substituido":
            continue
        vistos.add(balanco.competencia)
        meses.append(balanco)
    if not meses:
        return []
    ano = meses[0].competencia.year
    return sorted((b for b in meses if b.competencia.year == ano), key=lambda b: b.competencia)


def _receitas(leitura: dict) -> dict[str, Decimal]:
    """De onde veio: somado pelo grupo da receita, sem movimentação interna."""
    somas: dict[str, Decimal] = {}
    for item in leitura.get("receitas") or []:
        if item.get("interna"):
            continue
        valor = _dec(item.get("valor"))
        if valor is None or valor <= ZERO:
            continue
        nome = (item.get("categoria_original") or item.get("descricao_normalizada") or "").strip()
        nome = sem_unidade(nome)[:60].strip(" -·:") or "Outras receitas"
        nome = nome[:1].upper() + nome[1:].lower()
        somas[nome] = somas.get(nome, ZERO) + valor
    return somas


def _despesas(leitura: dict) -> dict[str, Decimal]:
    """Para onde foi: o total de cada categoria do mês."""
    somas: dict[str, Decimal] = {}
    for item in leitura.get("categorias") or []:
        total = _dec(item.get("total"))
        if total is None or total <= ZERO:
            continue
        nome = rotulo_da_categoria(item.get("categoria") or "")
        somas[nome] = somas.get(nome, ZERO) + total
    return somas


def _grupos_da_categoria(leitura: dict) -> dict[str, list[dict]]:
    """Dentro de cada categoria, os grupos do balancete somados. Nunca o histórico."""
    por_categoria: dict[str, dict[str, Decimal]] = {}
    try:
        linhas = despesas_efetivas(leitura)
    except Exception:
        return {}
    for item in linhas:
        valor = _dec(item.get("valor"))
        if valor is None or valor <= ZERO:
            continue
        categoria = rotulo_da_categoria(item.get("categoria_eithra") or "")
        grupo = sem_unidade((item.get("grupo") or "").strip()) or categoria
        grupos = por_categoria.setdefault(categoria, {})
        grupos[grupo] = grupos.get(grupo, ZERO) + valor
    return {
        categoria: [
            {"nome": nome, "valor": _moeda(valor)}
            for nome, valor in sorted(grupos.items(), key=lambda par: par[1], reverse=True)
        ]
        for categoria, grupos in por_categoria.items()
    }


def _barras(somas: dict[str, Decimal], *, limite: int | None = None) -> list[dict]:
    pares = sorted(somas.items(), key=lambda par: par[1], reverse=True)
    if limite and len(pares) > limite + 1:
        resto = sum((valor for _, valor in pares[limite:]), ZERO)
        pares = pares[:limite] + [("Outras", resto)]
    teto = max((valor for _, valor in pares), default=ZERO)
    return [
        {
            "nome": nome,
            "valor": _moeda(valor),
            "largura": max(1, round(float(valor / teto) * 100, 1)) if teto else 0,
        }
        for nome, valor in pares
    ]


def _contas(balanco) -> list[dict]:
    """Em que contas estava o dinheiro no fim do mês (só bancos e aplicações)."""
    dados = _dados(balanco)
    contas = []
    for item in (dados.get("leitura") or {}).get("saldos") or dados.get("saldos") or []:
        nome = (item.get("identificacao") or "").strip()
        valor = _dec(item.get("saldo_final") or item.get("valor"))
        if nome and valor is not None and _E_CONTA.search(nome):
            contas.append({
                "nome": nome,
                "valor": _moeda(valor),
                "aplicacao": bool(_E_APLICACAO.search(nome)),
                "negativo": valor < 0,
            })
    return contas


def visao(condominio, escolha: str | None) -> dict | None:
    """O que a seção 0 mostra para o mês escolhido (ou para o ano todo)."""
    meses = meses_do_ano(condominio)
    if not meses:
        return None
    por_chave = {_chave(b.competencia): b for b in meses}
    escolha = (escolha or "").strip()
    if escolha not in por_chave and escolha != TODOS:
        escolha = TODOS

    selecionados = meses if escolha == TODOS else [por_chave[escolha]]
    primeiro, ultimo = selecionados[0], selecionados[-1]

    entrou = saiu = ZERO
    faltou_numero = False
    receitas: dict[str, Decimal] = {}
    despesas: dict[str, Decimal] = {}
    for balanco in selecionados:
        dados = _dados(balanco)
        e, s = _dec(dados.get("receitas_total")), _dec(dados.get("despesas_total"))
        if e is None or s is None:
            faltou_numero = True
        entrou += e or ZERO
        saiu += s or ZERO
        leitura = _leitura(balanco)
        for nome, valor in _receitas(leitura).items():
            receitas[nome] = receitas.get(nome, ZERO) + valor
        for nome, valor in _despesas(leitura).items():
            despesas[nome] = despesas.get(nome, ZERO) + valor

    saldo_inicial = _dec(_dados(primeiro).get("saldo_anterior"))
    saldo_final = saldo_final_conferido(ultimo)
    quantidade = len(selecionados)

    if escolha == TODOS:
        titulo = f"Todos os meses de {ultimo.competencia.year}"
        if quantidade > 1:
            periodo = f"{_curto(primeiro.competencia)} a {_curto(ultimo.competencia)} · {quantidade} balancetes"
        else:
            periodo = f"{_curto(primeiro.competencia)} · 1 balancete"
    else:
        titulo = f"{MESES_LONGOS[primeiro.competencia.month - 1].capitalize()} de {primeiro.competencia.year}"
        periodo = "balancete do mês"

    grupos = _grupos_da_categoria(_leitura(primeiro)) if escolha != TODOS else {}
    para_onde = _barras(despesas)
    for linha in para_onde:
        linha["grupos"] = grupos.get(linha["nome"], [])

    resultado = entrou - saiu
    return {
        "escolha": escolha,
        "opcoes": [{"valor": TODOS, "rotulo": f"Todos os meses de {meses[-1].competencia.year}"}]
        + [
            {"valor": _chave(b.competencia), "rotulo": MESES_LONGOS[b.competencia.month - 1].capitalize()}
            for b in reversed(meses)
        ],
        "titulo": titulo,
        "periodo": periodo,
        "varios": quantidade > 1,
        "inicio_rotulo": f"Saldo no início de {_curto(primeiro.competencia)}",
        "fim_rotulo": f"Saldo no fim de {_curto(ultimo.competencia)}",
        "fim_mes": _curto(ultimo.competencia),
        "saldo_inicial": _moeda(saldo_inicial),
        "entrou": _moeda(entrou),
        "saiu": _moeda(saiu),
        "entrou_mes": _moeda(entrou / quantidade) if quantidade > 1 else "",
        "saiu_mes": _moeda(saiu / quantidade) if quantidade > 1 else "",
        "resultado": _moeda(resultado),
        "resultado_negativo": resultado < 0,
        "saldo_final": _moeda(saldo_final),
        "de_onde": _barras(receitas, limite=MAXIMO_DE_ORIGENS),
        "para_onde": para_onde,
        "contas": _contas(ultimo),
        "faltou_numero": faltou_numero,
    }
