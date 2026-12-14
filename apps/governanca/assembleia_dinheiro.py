"""0. Onde está o dinheiro — lido dos balanços confirmados, nunca escrito à mão.

Importou e confirmou um mês novo, a seção muda sozinha:
- os saldos do último mês, como o balancete os escreve (bancos, aplicações e grupos);
- o caixa ao longo do tempo: o ponto mais baixo antes da gestão, o início da gestão,
  o mais alto, o mais baixo depois dele e o mês atual.

O caixa de cada mês é o saldo pela conta do mês (saldo anterior + receitas − despesas),
a mesma fonte que o resto da assembleia usa.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

from apps.balancos.models import BalancoMensal
from apps.balancos.services import saldo_final_conferido

# Quando a gestão atual começou (AGO de 19/02/2025). Marca "início da gestão" no caixa.
INICIO_DA_GESTAO = date(2025, 2, 1)
MESES = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")


def _mes(competencia) -> str:
    return f"{MESES[competencia.month - 1]}/{competencia.year}"


def _moeda(valor) -> str:
    texto = f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"−R$ {texto[1:]}" if valor < 0 else f"R$ {texto}"


def _decimal(valor):
    if valor in (None, ""):
        return None
    try:
        return Decimal(str(valor).replace(" ", ""))
    except (InvalidOperation, ValueError):
        return None


def _meses_confirmados(condominio):
    """Um balanço por mês (a versão mais nova), do mais antigo ao mais novo."""
    vistos, meses = set(), []
    for balanco in BalancoMensal.objects.filter(condominio=condominio).order_by("-competencia", "-versao"):
        if balanco.competencia in vistos or not balanco.dados_validados:
            continue
        vistos.add(balanco.competencia)
        caixa = saldo_final_conferido(balanco)
        if caixa is not None:
            meses.append((balanco, caixa))
    meses.reverse()
    return meses


def onde_esta_o_dinheiro(condominio) -> dict | None:
    if condominio is None or not getattr(condominio, "pk", None):
        return None
    meses = _meses_confirmados(condominio)
    if not meses:
        return None

    ultimo, caixa_atual = meses[-1]
    dados = ultimo.dados_validados if isinstance(ultimo.dados_validados, dict) else {}
    saldos = []
    for item in (dados.get("leitura") or {}).get("saldos") or dados.get("saldos") or []:
        valor = _decimal(item.get("saldo_final") or item.get("valor"))
        nome = (item.get("identificacao") or "").strip()
        if nome and valor is not None:
            saldos.append({"nome": nome, "valor": _moeda(valor), "negativo": valor < 0})

    marcos = []

    def marcar(rotulo, par):
        if par and all(m["mes"] != _mes(par[0].competencia) for m in marcos):
            marcos.append({"rotulo": rotulo, "mes": _mes(par[0].competencia), "valor": par[1]})

    antes = [m for m in meses if m[0].competencia < INICIO_DA_GESTAO]
    depois = [m for m in meses if m[0].competencia >= INICIO_DA_GESTAO]
    if antes:
        marcar("mais baixo antes da gestão", min(antes, key=lambda m: m[1]))
    if depois:
        marcar("início da gestão", depois[0])
        maior = max(depois, key=lambda m: m[1])
        marcar("mais alto", maior)
        seguintes = [m for m in depois if m[0].competencia > maior[0].competencia]
        if seguintes:
            marcar("mais baixo depois disso", min(seguintes, key=lambda m: m[1]))
    marcar("hoje (último balanço)", meses[-1])
    marcos.sort(key=lambda m: (int(m["mes"].split("/")[1]), MESES.index(m["mes"].split("/")[0])))

    teto = max((abs(m["valor"]) for m in marcos), default=Decimal("1")) or Decimal("1")
    for m in marcos:
        m["largura"] = max(1, int(abs(m["valor"]) / teto * 100))
        m["negativo"] = m["valor"] < 0
        m["valor"] = _moeda(m["valor"])

    return {
        "mes": _mes(ultimo.competencia),
        "caixa": _moeda(caixa_atual),
        "saldos": saldos,
        "marcos": marcos,
        "meses_lidos": len(meses),
    }
