"""A memória do prédio: trechos dos documentos para o "Pergunte ao prédio".

Busca local, sem IA: pranchas e laudos do acervo (ficha + texto lido), itens de
ata (só o resumo, mascarado) e as regras da convenção. Cada trecho traz a fonte,
o endereço e os locais. A resposta em frase é pedida à IA LOCAL (a mesma do
escolhedor do Pergunte); sem IA local, a tela mostra os melhores trechos.
"""
from __future__ import annotations

import re
import unicodedata

from django.conf import settings
from django.core.cache import cache
from django.urls import reverse

TAMANHO = 600
PASSO = 450
LIMITE = 8

SINONIMOS = {
    "alarme": ["central de alarme", "acionador", "sirene", "botoeira"],
    "para-raios": ["spda", "captor", "aterramento"],
    "spda": ["para-raios", "para raios", "aterramento"],
    "hidrante": ["mangotinho", "abrigo", "recalque"],
    "gas": ["glp", "central de gas", "regulador"],
    "glp": ["gas"],
    "bomba": ["recalque", "motobomba"],
    "extintor": ["extintores", "po quimico", "co2"],
    "elevador": ["casa de maquinas", "atlas"],
    "agua": ["reservatorio", "caixa d'agua", "barrilete", "hidrometro"],
    "energia": ["qgs", "quadro", "subestacao", "gerador"],
}

_PALAVRAS_VAZIAS = {"onde", "fica", "qual", "quais", "como", "quantos", "quantas", "tem",
                    "o", "a", "os", "as", "de", "da", "do", "das", "dos", "no", "na", "nos",
                    "nas", "e", "que", "um", "uma", "para", "por", "com", "diz", "sobre", "ha"}

_RE_CPF = re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b")
_RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_RE_TEL = re.compile(r"\(?\b\d{2}\)?\s?9?\d{4}[-\s]?\d{4}\b")
_RE_UNIDADE_NOME = re.compile(
    r"\b(apto?\.?|apartamento|unidade|ap)\s*\d{1,4}\b(\s*[-–(,]?\s*[A-ZÁÉÍÓÚÂÊÔÃÕ][\wÀ-ú]+(\s+[A-ZÁÉÍÓÚÂÊÔÃÕ][\wÀ-ú]+)*)?",
    re.I)


def norm(texto) -> str:
    s = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.lower()).strip()


def mascarar(texto: str) -> str:
    """Tira CPF, e-mail, telefone e unidade+nome. Valores em R$ ficam."""
    t = _RE_CPF.sub("[dado pessoal]", texto or "")
    t = _RE_EMAIL.sub("[e-mail]", t)
    t = _RE_TEL.sub("[telefone]", t)
    return _RE_UNIDADE_NOME.sub("[unidade]", t)


def termos_da_pergunta(pergunta: str) -> list[str]:
    base = [p for p in re.findall(r"[a-z0-9-]+", norm(pergunta))
            if len(p) >= 3 and p not in _PALAVRAS_VAZIAS]
    termos = list(base)
    for p in base:
        for chave, extras in SINONIMOS.items():
            if p == chave or p.startswith(chave):
                termos += [norm(e) for e in extras]
    return list(dict.fromkeys(termos))


def _janelas(texto: str):
    texto = re.sub(r"\s+", " ", texto or "").strip()
    if len(texto) <= TAMANHO:
        if texto:
            yield texto
        return
    for inicio in range(0, len(texto), PASSO):
        pedaco = texto[inicio:inicio + TAMANHO]
        if len(pedaco) > 80:
            yield pedaco


def _chave_cache(condominio) -> str:
    return f"memoria-predio:{condominio.pk}"


def trechos_do_condominio(condominio) -> list[dict]:
    """Todos os trechos, em cache por 10 minutos (invalidar() limpa)."""
    guardado = cache.get(_chave_cache(condominio))
    if guardado is not None:
        return guardado
    from apps.cadastros.niveis import nivel_do_local
    from apps.governanca.models import DocumentoOperacional, ItemAta

    trechos = []
    docs = (DocumentoOperacional.objects
            .filter(condominio=condominio, substituido_por__isnull=True)
            .exclude(disciplina="").prefetch_related("locais"))
    for d in docs:
        locais = list(d.locais.all())
        niveis = sorted({nivel_do_local(l.nome) for l in locais})
        url = reverse("governanca:abrir_documento_tecnico", args=[d.pk])
        texto = f"{d.ficha}\n{d.texto_extraido}" if d.ficha else d.texto_extraido
        for pedaco in _janelas(texto):
            trechos.append({
                "fonte_tipo": "documento", "fonte_id": str(d.pk),
                "titulo": d.titulo, "trecho": mascarar(pedaco),
                "locais_ids": [str(l.pk) for l in locais], "niveis": niveis,
                "url": url, "vigente": True,
            })
    itens = ItemAta.objects.filter(ata__condominio=condominio).select_related("ata")
    for i in itens:
        trechos.append({
            "fonte_tipo": "ata", "fonte_id": str(i.ata_id),
            "titulo": f"{i.ata.get_tipo_display()} {i.ata.data:%d/%m/%Y}",
            "trecho": mascarar(i.resumo or ""),   # NUNCA o trecho integral da ata
            "locais_ids": [], "niveis": [],
            "url": reverse("governanca:conferir_ata", kwargs={"pk": i.ata_id}),
            "vigente": i.situacao != "substituido",
        })
    from apps.governanca.convencao import REGRAS_DO_PREDITO
    for r in REGRAS_DO_PREDITO:
        trechos.append({
            "fonte_tipo": "regra", "fonte_id": str(r.get("artigo", "")),
            "titulo": f"{r.get('titulo', 'Regra')} ({r.get('artigo', '')})",
            "trecho": f"{r.get('texto', '')} {' '.join(r.get('termos', ()))}",
            "locais_ids": [], "niveis": [],
            "url": reverse("governanca:regras_do_predio") if _tem_rota("governanca:regras_do_predio") else "",
            "vigente": True,
        })
    cache.set(_chave_cache(condominio), trechos, 600)
    return trechos


def _tem_rota(nome) -> bool:
    try:
        reverse(nome)
        return True
    except Exception:
        return False


def invalidar(condominio) -> None:
    cache.delete(_chave_cache(condominio))


_NIVEIS_NA_PERGUNTA = [
    (r"\bg\s?1\b|terreo", "g1"), (r"\bg\s?2\b", "g2"), (r"\bg\s?3\b", "g3"), (r"\bg\s?4\b", "g4"),
    (r"\bplay(ground)?\b|piscina|salao|academia|gourmet", "playground"),
    (r"cobertura|telhado", "cobertura"),
]


def buscar(condominio, pergunta: str, limite: int = LIMITE) -> list[dict]:
    termos = termos_da_pergunta(pergunta)
    if not termos:
        return []
    p = norm(pergunta)
    niveis_pedidos = {n for rx, n in _NIVEIS_NA_PERGUNTA if re.search(rx, p)}
    andar = re.search(r"\b(\d{1,2})\s*o?\s*andar", p)
    if andar:
        niveis_pedidos.add("duplex" if int(andar.group(1)) >= 9 else "baixos")
    pontuados = []
    for t in trechos_do_condominio(condominio):
        texto = norm(f"{t['titulo']} {t['trecho']}")
        pontos = sum(texto.count(termo) * (2 if " " in termo else 1) for termo in termos)
        if not pontos:
            continue
        if niveis_pedidos and niveis_pedidos & set(t["niveis"]):
            pontos += 3
        if not t["vigente"]:
            pontos -= 1
        pontuados.append((pontos, t))
    pontuados.sort(key=lambda x: -x[0])
    escolhidos, vistos = [], set()
    for _, t in pontuados:
        chave = (t["fonte_id"], t["trecho"][:60])
        if chave in vistos:
            continue
        vistos.add(chave)
        escolhidos.append(t)
        if len(escolhidos) >= limite:
            break
    return escolhidos


SISTEMA_RESPOSTA = (
    "Você responde à síndica de um condomínio usando SÓ os trechos numerados dos documentos do prédio. "
    "Responda em até 4 frases, em português, citando as fontes como [1], [2]. "
    "Se um trecho estiver marcado como substituído, diga que foi substituído. "
    "Se os trechos não responderem, diga exatamente: Não encontrei isso nos documentos do prédio. "
    "Devolva SÓ JSON: {\"resposta\": \"...\", \"usados\": [números dos trechos usados]}."
)

NAO_ENCONTREI = "Não encontrei isso nos documentos do prédio."


def responder(condominio, pergunta: str) -> dict:
    """Frase + fontes + locais. Usa a IA LOCAL; sem ela, devolve os trechos."""
    from apps.core import llm
    from apps.governanca.importacao import ia_ligada

    trechos = buscar(condominio, pergunta)
    if not trechos:
        return {"resposta": NAO_ENCONTREI + " Anexe o laudo ou a prancha que trata disso no Acervo técnico.",
                "fontes": [], "locais_ids": [], "niveis": [], "trechos": []}
    fontes = [{"numero": n, "texto": t["titulo"], "url": t["url"]} for n, t in enumerate(trechos, 1)]
    base = str(getattr(settings, "EITHRA_INSPETOR_BASE_URL", "") or "")
    modelo = str(getattr(settings, "EITHRA_INSPETOR_MODEL", "") or "")
    usados = list(range(1, len(trechos) + 1))
    resposta = ""
    if ia_ligada(base, modelo):
        pedido = f"Pergunta: {pergunta}\n\n" + "\n\n".join(
            f"[{n}] {t['titulo']}{' (substituído)' if not t['vigente'] else ''}: {t['trecho']}"
            for n, t in enumerate(trechos, 1))
        dados = llm.pedir_json_para(
            sistema=SISTEMA_RESPOSTA, pedido=pedido, base_url=base, modelo=modelo,
            api_key=getattr(settings, "EITHRA_INSPETOR_API_KEY", ""),
            timeout=getattr(settings, "EITHRA_INSPETOR_TIMEOUT_DOCUMENTO", None) or 60,
        )
        if isinstance(dados, dict):
            resposta = str(dados.get("resposta") or "").strip()
            pedidos = [n for n in (dados.get("usados") or []) if isinstance(n, int) and 1 <= n <= len(trechos)]
            usados = pedidos or usados
    if not resposta:
        resposta = "Encontrei isto nos documentos: " + " · ".join(
            f"[{n}] {trechos[n - 1]['titulo']}" for n in usados[:3])
    locais, niveis = [], []
    for n in usados:
        t = trechos[n - 1]
        locais += t["locais_ids"]
        niveis += t["niveis"]
    return {
        "resposta": resposta,
        "fontes": [f for f in fontes if f["numero"] in usados],
        "locais_ids": list(dict.fromkeys(locais)),
        "niveis": list(dict.fromkeys(niveis)),
        "trechos": [trechos[n - 1] for n in usados[:3]],
    }
