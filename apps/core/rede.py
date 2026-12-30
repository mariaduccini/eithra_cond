"""A rede viva do prédio: nós e ligações montados das ligações que já existem.

Nenhum modelo novo. Nunca nós de Pessoa ou Unidade. Textos passam pela
máscara. O grafo completo fica em cache por 5 minutos por condomínio; o foco e
a profundidade recortam dele.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict, deque
from datetime import timedelta

from django.core.cache import cache
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

LIMITE_NOS = 250
JANELA_RECENTE = 365
CACHE_SEGUNDOS = 300
LIMITE_BUSCA = 8

_RE_UNIDADE_NOME = re.compile(r"\b(apto?\.?|apartamento|unidade|ap)\s*\d{1,4}\b", re.I)


def _rotulo(texto) -> str:
    return _RE_UNIDADE_NOME.sub("unidade", str(texto or ""))[:80]


def _sem_acento(texto) -> str:
    """Caixa baixa e sem acento: quem digita "elevador" acha "Elevador"."""
    normalizado = unicodedata.normalize("NFKD", str(texto or "").lower())
    return "".join(letra for letra in normalizado if not unicodedata.combining(letra))


def _url(nome, pk) -> str:
    try:
        return reverse(nome, args=[pk])
    except NoReverseMatch:
        return ""


class _Grafo:
    def __init__(self):
        self.nos = {}
        self.pesos = Counter()          # (a, b) -> peso
        self.tipos_ligacao = {}

    def no(self, tipo, pk, rotulo, *, nivel="", aberto=False, url=""):
        chave = f"{tipo}:{pk}"
        atual = self.nos.get(chave)
        if atual is None:
            self.nos[chave] = {"id": chave, "tipo": tipo, "rotulo": _rotulo(rotulo),
                               "nivel": nivel, "aberto": aberto, "url": url}
        elif aberto:
            atual["aberto"] = True
        return chave

    def liga(self, a, b, tipo, peso=1):
        if not a or not b or a == b:
            return
        par = tuple(sorted((a, b)))
        self.pesos[par] += peso
        self.tipos_ligacao[par] = tipo


def _montar(condominio) -> dict:
    from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
    from apps.cadastros.niveis import nivel_do_local
    from apps.demandas.models import Demanda
    from apps.estoque.models import ItemEstoque, MovimentacaoEstoque
    from apps.governanca.models import (ContratoEquipamento, ContratoFornecedor, ContratoLocal,
                                        DocumentoOperacional, ProjetoDemanda)
    from apps.manutencoes.casa import casa_do_servico
    from apps.manutencoes.models import Manutencao, PlanoPreventivo
    from apps.cadastros.models import Dependencia
    from apps.cadastros.niveis import andar_do_nome
    from apps.core.predio import TITULOS

    g = _Grafo()
    hoje = timezone.localdate()
    recente = hoje - timedelta(days=JANELA_RECENTE)
    reforco = lambda data: 2 if data and data >= recente else 1  # noqa: E731

    locais = {}
    andar_do_local = {}
    niveis_nos = {}

    def no_do_nivel(chave):
        if chave not in niveis_nos:
            niveis_nos[chave] = g.no("nivel", chave, TITULOS.get(chave, chave), nivel=chave)
        return niveis_nos[chave]

    for l in LocalOperacional.objects.filter(condominio=condominio, ativo=True):
        chave_nivel = nivel_do_local(l.nome)
        locais[l.pk] = g.no("local", l.pk, l.nome, nivel=chave_nivel)
        andar_do_local[l.pk] = andar_do_nome(l.nome)
        g.liga(locais[l.pk], no_do_nivel(chave_nivel), "fica em")
    for chave_nivel in list(niveis_nos):
        if chave_nivel != "predio":
            g.liga(niveis_nos[chave_nivel], no_do_nivel("predio"), "parte de")
    for e in Equipamento.objects.filter(condominio=condominio).select_related("local"):
        if str(e.nome).lower().startswith("dvr"):
            continue
        k = g.no("equipamento", e.pk, e.nome, nivel=nivel_do_local(e.local.nome) if e.local else "",
                 url=_url("cadastros:equipamento", e.pk))
        g.liga(k, locais.get(e.local_id), "fica em")
    fornecedores = {}
    def forn(f):
        if f is None:
            return None
        if f.pk not in fornecedores:
            fornecedores[f.pk] = g.no("fornecedor", f.pk, f.nome_fantasia or f.nome_razao_social)
        return fornecedores[f.pk]

    for d in (Demanda.objects.filter(condominio=condominio, ativo=True)
              .select_related("local", "equipamento")):
        aberta = d.status not in ("concluida", "cancelada")
        if not aberta and d.criado_em.date() < recente:
            continue
        k = g.no("demanda", d.pk, d.titulo, aberto=aberta, url=_url("demandas:detalhe", d.pk),
                 nivel=nivel_do_local(d.local.nome) if d.local else "")
        g.liga(k, f"equipamento:{d.equipamento_id}" if d.equipamento_id else locais.get(d.local_id), "sobre")
    for m in (Manutencao.objects.filter(condominio=condominio)
              .select_related("fornecedor", "local")):
        aberta = m.status not in ("concluida", "cancelada")
        data = (m.data_conclusao or m.criado_em).date() if (m.data_conclusao or m.criado_em) else None
        if not aberta and data and data < recente - timedelta(days=JANELA_RECENTE):
            continue
        k = g.no("servico", m.pk, m.titulo, aberto=aberta, url=casa_do_servico(m)["url"])
        alvo = f"equipamento:{m.equipamento_id}" if m.equipamento_id else locais.get(m.local_id)
        g.liga(k, alvo, "serviço em", reforco(data))
        f = forn(m.fornecedor)
        g.liga(k, f, "feito por")
        if m.equipamento_id and f:
            g.liga(f"equipamento:{m.equipamento_id}", f, "atende", reforco(data))
        if m.demanda_origem_id:
            g.liga(k, f"demanda:{m.demanda_origem_id}", "resolve")
        if m.plano_preventivo_id:
            g.liga(k, f"plano:{m.plano_preventivo_id}", "vez do plano")
    for p in PlanoPreventivo.objects.filter(condominio=condominio, ativo=True):
        atrasado = bool(p.proxima_data_prevista and p.proxima_data_prevista < hoje)
        k = g.no("plano", p.pk, p.titulo, aberto=atrasado)
        g.liga(k, f"equipamento:{p.equipamento_id}" if p.equipamento_id else locais.get(p.local_id), "cuida de")
        g.liga(k, forn(p.fornecedor), "prestador")
    for c in ContratoFornecedor.objects.do_condominio(condominio).vigentes(hoje).select_related("fornecedor"):
        f = forn(c.fornecedor)
        for ce in ContratoEquipamento.objects.filter(contrato=c):
            g.liga(f, f"equipamento:{ce.equipamento_id}", "contrato", 3)
        for cl in ContratoLocal.objects.filter(contrato=c):
            g.liga(f, locais.get(cl.local_id), "contrato", 3)
    for doc in (DocumentoOperacional.objects
                .filter(condominio=condominio, substituido_por__isnull=True)
                .exclude(disciplina="").prefetch_related("locais", "equipamentos")):
        k = g.no("documento", doc.pk, doc.titulo,
                 url=_url("governanca:abrir_documento_tecnico", doc.pk))
        for l in doc.locais.all():
            g.liga(k, locais.get(l.pk), "mostra")
        for e in doc.equipamentos.all():
            g.liga(k, f"equipamento:{e.pk}", "mostra")
    for pd in ProjetoDemanda.objects.filter(projeto__condominio=condominio).select_related("projeto"):
        k = g.no("obra", pd.projeto_id, pd.projeto.nome, aberto=True,
                 url=_url("projetos:detalhe", pd.projeto_id))
        g.liga(k, f"demanda:{pd.demanda_id}", "inclui")
    for dep in Dependencia.objects.do_condominio(condominio).valendo():
        origem = (f"equipamento:{dep.origem_equipamento_id}" if dep.origem_equipamento_id
                  else locais.get(dep.origem_local_id))
        rotulo = f"alimenta ({dep.get_tipo_display().lower()})"
        if dep.destino_equipamento_id:
            g.liga(origem, f"equipamento:{dep.destino_equipamento_id}", rotulo, 2)
        elif dep.destino_local_id:
            g.liga(origem, locais.get(dep.destino_local_id), rotulo, 2)
        elif dep.andar_de:
            ate = dep.andar_ate or dep.andar_de
            for pk, andar in andar_do_local.items():
                if andar and dep.andar_de <= andar <= ate:
                    g.liga(origem, locais[pk], rotulo, 2)

    saidas = Counter()
    for mov in (MovimentacaoEstoque.objects.do_condominio(condominio)
                .filter(criado_em__date__gte=recente).select_related("item")):
        if not mov.item_id:
            continue
        k = g.no("material", mov.item_id, mov.item.nome)
        destino = (f"servico:{mov.manutencao_id}" if mov.manutencao_id else
                   f"demanda:{mov.demanda_id}" if mov.demanda_id else locais.get(mov.local_id))
        g.liga(k, destino, "usado em")
        saidas[k] += 1
    for item in ItemEstoque.objects.filter(condominio=condominio, ativo=True, local_armazenamento__isnull=False):
        k = g.no("material", item.pk, item.nome)
        g.liga(k, locais.get(item.local_armazenamento_id), "guardado em")

    nos = {k: v for k, v in g.nos.items()}
    ligacoes = [{"de": a, "para": b, "tipo": g.tipos_ligacao[(a, b)], "peso": p}
                for (a, b), p in g.pesos.items() if a in nos and b in nos]
    grau = Counter()
    for l in ligacoes:
        grau[l["de"]] += l["peso"]
        grau[l["para"]] += l["peso"]
    for k, v in nos.items():
        v["peso"] = grau[k]
    return {"nos": nos, "ligacoes": ligacoes}


def _completo(condominio) -> dict:
    chave = f"rede-predio:{condominio.pk}"
    dados = cache.get(chave)
    if dados is None:
        dados = _montar(condominio)
        cache.set(chave, dados, CACHE_SEGUNDOS)
    return dados


def grafo(condominio, *, foco=None, profundidade=1, tipos=None, nivel=None,
          so_abertos=False) -> dict:
    """{nos:[...], ligacoes:[...], ocultos:N}. Sem foco: locais, equipamentos, obras e abertos."""
    dados = _completo(condominio)
    nos, ligacoes = dados["nos"], dados["ligacoes"]
    vizinhos = defaultdict(set)
    for l in ligacoes:
        vizinhos[l["de"]].add(l["para"])
        vizinhos[l["para"]].add(l["de"])

    if foco and foco in nos:
        escolhidos, fila = {foco}, deque([(foco, 0)])
        while fila:
            atual, d = fila.popleft()
            if d >= profundidade:
                continue
            for v in vizinhos[atual]:
                if v not in escolhidos:
                    escolhidos.add(v)
                    fila.append((v, d + 1))
    else:
        escolhidos = {k for k, v in nos.items()
                      if v["tipo"] in ("nivel", "local", "equipamento", "obra") or v["aberto"]}

    if tipos:
        escolhidos = {k for k in escolhidos if nos[k]["tipo"] in tipos or nos[k]["tipo"] == "nivel" or k == foco}
    if nivel:
        escolhidos = {k for k in escolhidos if nos[k]["nivel"] == nivel or k == foco}
    if so_abertos:
        escolhidos = {k for k in escolhidos if nos[k]["aberto"] or nos[k]["tipo"] == "local" or k == foco}

    ordenados = sorted(escolhidos, key=lambda k: (k != foco, -nos[k]["peso"]))
    ocultos = max(0, len(ordenados) - LIMITE_NOS)
    manter = set(ordenados[:LIMITE_NOS])
    return {
        "nos": [nos[k] for k in ordenados[:LIMITE_NOS]],
        "ligacoes": [l for l in ligacoes if l["de"] in manter and l["para"] in manter],
        "ocultos": ocultos,
        "foco": foco or "",
    }


def procurar(condominio, texto: str) -> list[dict]:
    """Os pontos cujo nome contém o que se digitou. Sem IA, sem embeddings.

    A busca varre o grafo inteiro, e não só o pedaço desenhado: quem procura
    "elevador" encontra o equipamento mesmo que ele esteja fora do recorte da
    tela. Compara nomes — a mesma máscara que os rótulos já sofreram — e devolve
    do mais movimentado para o menos, porque é o que costuma ser procurado.
    Menos de duas letras não busca: a lista sairia com o prédio inteiro.
    """
    agulha = _sem_acento(texto).strip()
    if len(agulha) < 2:
        return []
    dados = _completo(condominio)
    encontrados = [
        no for no in dados["nos"].values() if agulha in _sem_acento(no["rotulo"])
    ]
    encontrados.sort(key=lambda no: (-no["peso"], _sem_acento(no["rotulo"])))
    return [
        {"id": no["id"], "tipo": no["tipo"], "rotulo": no["rotulo"]}
        for no in encontrados[:LIMITE_BUSCA]
    ]


def achados(condominio, no_id: str) -> list[dict]:
    """Achados por regra, sem IA, para o painel do nó."""
    from apps.demandas.models import Demanda
    from apps.manutencoes.casa import casa_do_servico
    from apps.manutencoes.models import Manutencao, PlanoPreventivo

    tipo, _, pk = no_id.partition(":")
    hoje = timezone.localdate()
    saida = []
    if tipo in ("equipamento", "local"):
        filtro = {"equipamento_id": pk} if tipo == "equipamento" else {"local_id": pk}
        n = Demanda.objects.filter(condominio=condominio, criado_em__date__gte=hoje - timedelta(days=90),
                                   **filtro).count()
        if n >= 4:
            saida.append({"texto": f"{n} chamados em 90 dias", "acao": "Criar plano preventivo",
                          "url": reverse("manutencoes:planos") + "?abrir=criar"})
    if tipo == "equipamento":
        if not PlanoPreventivo.objects.filter(condominio=condominio, equipamento_id=pk, ativo=True).exists():
            saida.append({"texto": "Sem plano preventivo", "acao": "Criar plano",
                          "url": reverse("manutencoes:planos") + "?abrir=criar"})
    if tipo == "fornecedor":
        from apps.governanca.models import ContratoFornecedor
        n = Manutencao.objects.filter(condominio=condominio, fornecedor_id=pk).count()
        tem_contrato = ContratoFornecedor.objects.do_condominio(condominio).vigentes(hoje).filter(fornecedor_id=pk).exists()
        if n >= 5 and not tem_contrato:
            saida.append({"texto": f"{n} serviços e nenhum contrato", "acao": "Ver contratos",
                          "url": reverse("governanca:contratos")})
    if tipo == "servico":
        m = Manutencao.objects.filter(pk=pk).first()
        if m and m.status not in ("concluida", "cancelada") and m.atualizado_em.date() < hoje - timedelta(days=15):
            saida.append({"texto": "Parado há mais de 15 dias", "acao": "Abrir serviço",
                          "url": casa_do_servico(m)["url"]})
    return saida


PERGUNTAS_FIXAS = {
    "equipamento": ["Quanto gastamos com {r} nos últimos 12 meses?", "Quando foi o último serviço em {r}?",
                    "O que os documentos dizem sobre {r}?"],
    "local": ["O que está em aberto em {r}?", "Quais documentos mostram {r}?"],
    "fornecedor": ["Quanto pagamos a {r} este ano?", "Que serviços {r} fez?"],
    "documento": ["O que {r} diz?"],
    "obra": ["Em que pé está {r}?", "Quanto já gastamos com {r}?"],
    "demanda": ["Isso já aconteceu antes?"],
    "plano": ["Quando foi a última vez de {r}?"],
    "material": ["Quanto usamos de {r} em 90 dias?"],
    "servico": ["Quanto custou {r}?"],
}


def perguntas_sugeridas(no: dict, vizinhos: list[dict], achados_do_no: list[dict]) -> list[str]:
    """Até 3 perguntas pelo tema. IA LOCAL opcional; senão as fixas por tipo."""
    from django.conf import settings
    from apps.core import llm
    from apps.governanca.importacao import ia_ligada

    fixas = [p.format(r=no["rotulo"]) for p in PERGUNTAS_FIXAS.get(no["tipo"], [])][:3]
    base = str(getattr(settings, "EITHRA_INSPETOR_BASE_URL", "") or "")
    modelo = str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "")
    if not ia_ligada(base, modelo):
        return fixas
    pedido = (f"Ponto: {no['tipo']} '{no['rotulo']}'. Vizinhos: "
              + "; ".join(f"{v['tipo']} '{v['rotulo']}'" for v in vizinhos[:12])
              + ". Achados: " + "; ".join(a["texto"] for a in achados_do_no))
    dados = llm.pedir_json_para(
        sistema=("Sugira até 3 perguntas curtas, em português, que uma síndica faria sobre este ponto do prédio. "
                 "Responda só JSON {\"perguntas\": [\"...\"]}. Sem nomes de pessoas."),
        pedido=pedido, base_url=base, modelo=modelo,
        api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
        timeout=getattr(settings, "EITHRA_INSPETOR_TIMEOUT", None),
    )
    perguntas = [str(p).strip() for p in (dados or {}).get("perguntas", []) if str(p).strip()] if isinstance(dados, dict) else []
    return (perguntas or fixas)[:3]
