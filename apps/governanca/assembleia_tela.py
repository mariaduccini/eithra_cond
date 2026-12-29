"""70 — o que a tela da assembleia precisa para ser mostrada no telão.

Nada aqui calcula dinheiro: só arruma o que os outros módulos já leram.

- ``sem_unidade``: tira o número do apartamento de um texto ("Vazamento 301" →
  "Vazamento em apartamento"). A tela da assembleia é projetada: unidade nunca.
- ``separar_saldos``: no "Onde está o dinheiro", separa as contas de banco (o
  dinheiro que existe) dos grupos do balancete (onde o gasto foi lançado).
- ``predio_para_assembleia``: o prédio hoje, por nível — quantidade e tipo das
  pendências abertas. Nunca título, unidade ou nome.
"""
import re

from apps.cadastros.niveis import PREDIO
from apps.core.predio import BAIXOS, DUPLEX, TITULOS, URGENTE, fora_de_uso, niveis_do_predio
from apps.demandas.constants import OrigemDemanda, TipoProblema

# Apartamentos do prédio: andar 1 a 16 + final 01 a 09 (101 … 1609). Não pega
# ano (2025), norma (NBR 16747) nem valor.
_NUM = r"(?:[1-9]|1[0-6])0[1-9]"
_UNIDADE = re.compile(
    r"\s*\b(?:(?:n[oa]|d[oa]|ao|em)\s+)?(?:(?:apto?|apartamento|unidade|unid)s?\.?\s*)?"
    + _NUM + r"\b(?:\s*(?:,|e|/)\s*" + _NUM + r"\b)*",
    re.IGNORECASE,
)


def sem_unidade(texto) -> str:
    """O texto sem número de apartamento. Sem número, volta igual."""
    texto = str(texto or "")
    if not _UNIDADE.search(texto):
        return texto
    limpo = _UNIDADE.sub(" em apartamento", texto)
    return re.sub(r"\s{2,}", " ", limpo).strip()


_E_CONTA = re.compile(
    r"corrente|cdb|invest|poupan|aplica|banco|bradesco|ita[uú]|santander|sicoob|sicredi|caixa econ",
    re.IGNORECASE,
)
_E_APLICACAO = re.compile(r"cdb|invest|poupan|aplica", re.IGNORECASE)


def _numero(texto) -> float:
    limpo = str(texto).replace("R$", "").replace("−", "-").replace(".", "").replace(",", ".").strip()
    try:
        return float(limpo)
    except ValueError:
        return 0.0


def separar_saldos(dinheiro):
    """Divide ``dinheiro["saldos"]`` em ``contas`` e ``grupos``. Não muda o resto."""
    if not dinheiro:
        return dinheiro
    contas, grupos = [], []
    for saldo in dinheiro.get("saldos") or []:
        if _E_CONTA.search(saldo["nome"]):
            aplicacao = bool(_E_APLICACAO.search(saldo["nome"]))
            contas.append({
                **saldo,
                "icone": "bx-trending-up" if aplicacao else "bxs-bank",
                "dica": (
                    "Aplicação: o dinheiro parado rende e é resgatado quando precisa."
                    if aplicacao
                    else "Conta do dia a dia: entra a taxa e saem os pagamentos."
                ),
            })
        else:
            grupos.append(saldo)
    soma = round(sum(_numero(c["valor"]) for c in contas), 2)
    caixa = round(_numero(dinheiro.get("caixa")), 2)
    return {
        **dinheiro,
        "contas": contas,
        "grupos": grupos,
        "contas_nao_fecham": bool(contas) and abs(soma - caixa) > 0.01,
        "soma_das_contas": soma,
    }


_TIPOS = dict(TipoProblema.choices)
_ORDEM = {chave: i for i, chave in enumerate(TITULOS)}
SIGLA = {"cobertura": "Cob.", "duplex": "9º–16º", "baixos": "1º–8º", "playground": "Play",
         "g1": "G1", "g2": "G2", "g3": "G3", "g4": "G4", PREDIO: "Todo"}


def _sem_criticidade(leitura) -> None:
    """Na assembleia ninguém vê "urgente": todo nível com pendência fica no mesmo tom.

    Quem escolhe o que é prioridade são os moradores. O desenho perde o vermelho
    (ponto, destaque e selo) e o selo diz só quantas pendências há.
    """
    from apps.core.predio import ATENCAO, OK
    from apps.core.predio_desenho import ABERTA, selo

    for nivel in leitura.lista:
        agora = nivel.get("agora") or []
        nivel["status"] = ATENCAO if agora else OK
        for item in agora:
            item["tom"] = ABERTA
        if nivel.get("andares_tom"):
            nivel["andares_tom"] = {andar: ABERTA for andar in nivel["andares_tom"]}
        antigo = nivel.get("selo")
        if antigo:
            novo = selo(0, len(agora)) if agora else None
            if novo is not None:
                novo["y"] = antigo.get("y")
            nivel["selo"] = novo


def predio_para_assembleia(condominio, leitura=None) -> dict:
    """Os níveis com pendência aberta, para a seção "O prédio hoje".

    Usa a mesma leitura da tela do prédio (``niveis_do_predio`` já completada por
    ``preparar_para_o_desenho``). Volta também o que o desenho precisa, com o
    motivo do "fora de uso" trocado por um texto neutro.
    """
    from apps.demandas.models import Demanda

    if leitura is None:
        from apps.core.predio_desenho import preparar_para_o_desenho

        leitura = niveis_do_predio(condominio)
        preparar_para_o_desenho(leitura, condominio)

    _sem_criticidade(leitura)

    pks = {d["pk"] for nivel in leitura.lista for d in nivel.get("agora") or nivel["demandas"]}
    tipo_por_pk = dict(
        Demanda.objects.filter(pk__in=pks).values_list("pk", "tipo_problema")
    ) if pks else {}

    # Pedido de morador nunca aparece pelo texto dele: pelo assunto curto, ou "Pedido de morador".
    # O pedido já marcado como sugestão para o plano não expõe nem o assunto — a
    # assembleia não mostra a sugestão do morador; ele aparece como "Pedido de morador".
    from django.db.models import Q

    pedido_de_morador = set(
        Demanda.objects.filter(pk__in=pks)
        .filter(Q(origem=OrigemDemanda.MORADOR) | Q(solicitante__isnull=False))
        .values_list("pk", flat=True)
    ) if pks else set()
    assunto_do_pedido = dict(
        Demanda.objects.filter(pk__in=pedido_de_morador, sugestao_para_plano=False)
        .values_list("pk", "assunto_do_plano")
    ) if pedido_de_morador else {}

    linhas = []
    for nivel in leitura.lista:
        demandas = nivel.get("agora") or []
        if not demandas:
            continue
        urgentes = sum(1 for d in demandas if d.get("tom") == URGENTE)
        tipos = sorted({_TIPOS.get(tipo_por_pk.get(d["pk"]), "Outros") for d in demandas})
        andares = ""
        if nivel["chave"] in (BAIXOS, DUPLEX) and nivel.get("andares_tom"):
            numeros = sorted(int(a) for a in nivel["andares_tom"])
            andares = " e ".join(f"{n}º" for n in numeros) + (" andares" if len(numeros) > 1 else " andar")
        itens = sorted(
            (
                {
                    "pk": str(d["pk"]),
                    "titulo": sem_unidade(
                        (assunto_do_pedido.get(d["pk"]) or "Pedido de morador")
                        if d["pk"] in pedido_de_morador
                        else (d.get("titulo") or "")
                    ),
                    "onde": sem_unidade(d.get("onde") or "") or "Outros locais",
                }
                for d in demandas
            ),
            key=lambda i: (i["onde"] == "Outros locais", i["onde"].lower(), i["titulo"].lower()),
        )
        locais = list(dict.fromkeys(i["onde"] for i in itens))
        resumo_locais = " · ".join(locais[:4]) + (f" e mais {len(locais) - 4}" if len(locais) > 4 else "")
        linhas.append({
            "chave": nivel["chave"],
            "sigla": SIGLA.get(nivel["chave"], nivel["titulo"]),
            "titulo": nivel["titulo"],
            "andares": andares,
            "quantidade": len(demandas),
            "urgentes": 0,
            "tom": "atencao",
            "tipos": " · ".join(tipos),
            "itens": itens,
            "locais": resumo_locais,
        })
    linhas.sort(key=lambda l: _ORDEM.get(l["chave"], 99))

    parados = [{"sinal": item["sinal"], "titulo": "Fechada"} for item in fora_de_uso(condominio) if item["sinal"] == "piscina"]
    return {
        "linhas": linhas,
        "total": sum(l["quantidade"] for l in linhas),
        "niveis": leitura.niveis,
        "niveis_lista": leitura.lista,
        "fora_de_uso": parados,
        "sinais_acesos": {p["sinal"] for p in parados},
    }


_TOM_POR_BORDA = {"danger": "critica", "warning": "necessaria"}


def plano_em_grupos(linhas) -> list[dict]:
    """A seção 2 em cartões: um grupo por classe, na ordem que já vem.

    Crítica e necessária mostram todos os itens. Nas outras classes, o que ainda
    não tem orçamento fica recolhido num chip ("+ 8 ainda sem orçamento").
    """
    grupos, por_titulo = [], {}
    for linha in linhas:
        titulo = linha.get("classe_titulo") or "Sem classe"
        if titulo not in por_titulo:
            tom = _TOM_POR_BORDA.get(linha.get("borda"), "neutro")
            por_titulo[titulo] = {"titulo": titulo, "tom": tom, "itens": [], "recolhidos": []}
            grupos.append(por_titulo[titulo])
        grupo = por_titulo[titulo]
        if linha.get("sem_valor") and grupo["tom"] == "neutro":
            grupo["recolhidos"].append(linha)
        else:
            grupo["itens"].append(linha)
    return grupos


# 74 — Etapas no texto de um assunto da pauta. Uma etapa por linha:
#   - [x] Aprovada na AGE | nov/2025      → feita
#   - [ ] Decisão: laudo ou acordo | próximo passo   → a fazer
# O que vem depois de " | " é a legenda curta. As outras linhas continuam texto.
_ETAPA = re.compile(r"^\s*[-*]\s*\[( |x|X)\]\s*(.+?)\s*$")


def partes_da_proposta(texto) -> dict:
    """Separa o texto livre das etapas. Sem etapa, volta só o texto, como antes."""
    linhas_de_texto, etapas = [], []
    for linha in str(texto or "").splitlines():
        achado = _ETAPA.match(linha)
        if not achado:
            linhas_de_texto.append(linha)
            continue
        rotulo, _, legenda = achado.group(2).partition(" | ")
        etapas.append({
            "rotulo": rotulo.strip(),
            "legenda": legenda.strip(),
            "feito": achado.group(1).lower() == "x",
            "antes_de_pendente": False,
        })
    for atual, seguinte in zip(etapas, etapas[1:]):
        atual["antes_de_pendente"] = not seguinte["feito"]
    return {"texto": "\n".join(linhas_de_texto).strip(), "etapas": etapas}
