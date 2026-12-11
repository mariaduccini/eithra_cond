"""Ligações automáticas: local, equipamento e pranchas sugeridos pelo texto.

São as mesmas regras que arrumaram o legado pelo shell (dez/2026), agora no
sistema. Tudo aqui é SUGESTÃO: quem chama mostra e a pessoa confirma. Nada
troca o que já foi escolhido. Sem IA.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass


def norm(texto) -> str:
    """Minúsculas, sem acento e com espaços únicos."""
    s = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s.lower()).strip()


def andares_no_texto(t: str) -> list[int]:
    t = norm(t)
    nums = re.findall(r"\b(\d{1,2})\s*(?:o|a)?\s*(?:andar|pavimento|pav)\b", t)
    nums += re.findall(r"\b(\d{1,2})\s*o\b", t)
    return sorted({int(n) for n in nums if 1 <= int(n) <= 16})


def garagem_no_texto(t: str) -> list[str]:
    return sorted(set(re.findall(r"\b(?:garagem\s*|g\s?)([1-4])\b", norm(t))))


SINONIMOS = {
    r"bomba(s)? de recalque|recalque": "bomba de recalque",
    r"\bgerador\b": "gerador",
    r"portao (da )?garagem|portao externo": "portao externo da garagem",
    r"elevador social": "elevador social",
    r"elevador de servico|elevador servico": "elevador de servico",
    r"detector(es)? de fumaca|detectores": "detectores de fumaca",
    r"porta(s)? corta.?fogo": "portas corta fogo da escada",
    r"iluminacao de emergencia|bloco(s)? de emergencia|luz(es)? de emergencia": "iluminacao de emergencia",
    r"sinalizacao|placa(s)? de (sinalizacao|extintor|rota)": "sinalizacao de emergencia",
    r"bomba de incendio|bomba de reforco": "bomba de reforco de incendio",
    r"central de alarme": "central de alarme de incendio",
    r"\balarme(s)?\b|sirene": "acionadores e sirenes de alarme",
    r"\bextintor(es)?\b": "extintores",
    r"\bhidrante(s)?\b": "hidrante",
    r"minuteria|sensor(es)? de presenca": "minuteria e sensores de presenca",
    r"para.?raio|spda": "para raios e aterramento",
    r"central de gas|\bglp\b": "central de gas",
    r"caixa(s)? d.?agua|reservatorio superior": "caixa d'agua superior camara",
    r"caixa(s)? de gordura": "caixa de gordura",
    r"\bsauna\b": "sauna",
    r"filtro da piscina": "filtro da piscina",
    r"bomba da piscina": "bomba da piscina",
    r"leitura facial|clausura|reconhecimento facial": "leitura facial e clausura",
    r"pressurizacao": "ventilador de pressurizacao",
}

# Disciplina da prancha -> palavras do equipamento que pertencem a ela.
CHAVES_DA_DISCIPLINA = {
    "eletrica": r"gerador|quadro|qgbt|\bqd|transformador|nobreak|no-break|disjuntor|medidor de energia|medicao de energia|iluminacao(?! de emergencia)|motor do portao|portao eletronico|cabine|minuteria",
    "hidrossanitaria": r"bomba|recalque|reservatorio|caixa d.?agua|cisterna|pressurizador|hidrometro|esgoto|filtro|piscina|registro|valvula|hidraulic|medicao individualizada de agua",
    "incendio": r"incendio|hidrante|extintor|jockey|sprinkler|alarme|detector|iluminacao de emergencia|mangueira|porta corta.?fogo|pressurizacao|botoeira|sinalizacao",
    "spda": r"para.?raio|spda|aterramento",
    "gas": r"\bgas\b|glp",
    "telefonia_dados": r"interfone|cftv|camera|dvr|nvr|antena|rede|telefon|switch|roteador|controle de acesso",
    "elevadores": r"elevador|casa de maquinas",
}
EXCLUI_DA_DISCIPLINA = {
    "hidrossanitaria": r"incendio|hidrante|jockey|sprinkler",
    "eletrica": r"elevador|hidraulic",
    "incendio": r"para.?raio|spda|aterramento",
}
DISCIPLINAS_DE_LAUDO_GERAL = {"gas", "spda", "elevadores"}


def chave_do_equipamento(nome: str) -> str:
    n = norm(nome)
    n = re.sub(r"\(.*?\)", "", n)
    n = re.sub(r"\b\d+\b", "", n)
    n = re.sub(r"[·—-]", " ", n)
    return re.sub(r"\s+", " ", n).strip()


def _eh_torre(local) -> bool:
    return bool(local) and bool(re.search(r"torre|todos os andares", norm(local.nome)))


@dataclass
class Sugestao:
    local: object | None = None
    equipamento: object | None = None
    motivo: str = ""


class _Cadastro:
    """Locais e equipamentos do condomínio, lidos uma vez por chamada."""

    def __init__(self, condominio):
        from apps.cadastros.models import Equipamento, LocalOperacional

        self.locais = list(LocalOperacional.objects.filter(condominio=condominio, ativo=True))
        self.equips = [
            e for e in Equipamento.objects.filter(condominio=condominio).select_related("local")
            if not norm(e.nome).startswith("dvr")
        ]
        self.por_nome = {norm(l.nome): l for l in self.locais}
        self.torre = next((l for l in self.locais if _eh_torre(l)), None)
        self.por_chave = defaultdict(list)
        for e in self.equips:
            k = chave_do_equipamento(e.nome)
            if len(k) >= 5:
                self.por_chave[k].append(e)
        apelidos = []
        for l in self.locais:
            for p in {norm(l.nome), norm(str(l.nome).split("·")[-1])}:
                p = re.sub(r"\(.*?\)", "", p).strip()
                if len(p) >= 5 and not re.fullmatch(r"\d+o? andar", p):
                    apelidos.append((p, l))
        for apelido, trecho in (("guarita", "guarita"), ("salao", "salao de festas"), ("gourmet", "gourmet")):
            l = next((x for x in self.locais if trecho in norm(x.nome)), None)
            if l:
                apelidos.append((apelido, l))
        self.apelidos = sorted(apelidos, key=lambda x: -len(x[0]))

    def andar(self, n):
        return self.por_nome.get(f"{n}o andar") or self.por_nome.get(f"{n} andar")

    def garagem(self, g):
        cand = [l for l in self.locais if re.match(rf"g{g}\b", norm(l.nome))]
        return min(cand, key=lambda l: len(l.nome)) if cand else None


def sugerir_local_equipamento(condominio, texto: str) -> Sugestao:
    """Local e equipamento que o texto sugere. Nada encontrado: tudo vazio."""
    cad = _Cadastro(condominio)
    t = norm(texto)
    andares, garagens = andares_no_texto(t), garagem_no_texto(t)

    equipamento, motivo = None, ""
    chaves = [k for rx, k in SINONIMOS.items() if re.search(rx, t)]
    chaves += [k for k in cad.por_chave if k in t]
    for k in sorted(set(chaves), key=len, reverse=True):
        lista = [e for kk, es in cad.por_chave.items() if kk == k or kk.startswith(k) for e in es]
        if not lista:
            continue
        if len(lista) == 1:
            equipamento, motivo = lista[0], "pelo nome do equipamento"
            break
        alvo = cad.andar(andares[0]) if len(andares) == 1 else (
            cad.garagem(garagens[0]) if len(garagens) == 1 else None)
        if alvo:
            e = next((x for x in lista if x.local_id == alvo.pk), None)
            if e:
                equipamento, motivo = e, "pelo equipamento e o andar citado"
                break
        if len(andares) > 1 or not (andares or garagens):
            e = next((x for x in lista if _eh_torre(x.local)), None)
            if e:
                equipamento, motivo = e, "pelo equipamento (vários andares)"
                break
        if len({x.local_id for x in lista}) == 1:
            return Sugestao(local=lista[0].local, equipamento=None, motivo="todos no mesmo local")

    if equipamento is not None:
        return Sugestao(local=equipamento.local, equipamento=equipamento, motivo=motivo)

    if len(andares) == 1 and cad.andar(andares[0]):
        return Sugestao(local=cad.andar(andares[0]), motivo="pelo andar citado")
    if len(andares) > 1 and cad.torre:
        return Sugestao(local=cad.torre, motivo="vários andares")
    for apelido, l in cad.apelidos:
        if re.search(rf"\b{re.escape(apelido)}\b", t):
            return Sugestao(local=l, motivo="pelo nome do lugar")
    if len(garagens) == 1 and cad.garagem(garagens[0]):
        return Sugestao(local=cad.garagem(garagens[0]), motivo="pela garagem citada")
    if re.search(r"\bgaragens?\b", t):
        l = next((x for x in cad.locais if "garagens" in norm(x.nome)), None)
        if l:
            return Sugestao(local=l, motivo="garagens em geral")
    return Sugestao()


def _casa_disciplina(disciplina: str, equipamento) -> bool:
    regra = CHAVES_DA_DISCIPLINA.get(disciplina)
    if not regra:
        return False
    tipo = getattr(equipamento, "tipo_equipamento", None)
    texto = norm(f"{equipamento.nome} {getattr(equipamento, 'tipo_texto', '')} {tipo or ''}")
    if not re.search(regra, texto):
        return False
    exclui = EXCLUI_DA_DISCIPLINA.get(disciplina)
    return not (exclui and re.search(exclui, texto))


def equipamentos_para_prancha(prancha, locais=None, equipamentos=None) -> list:
    """Equipamentos que a prancha cobre, pela disciplina e pelo local.

    ``locais`` permite sugerir antes de salvar (os locais marcados no form).
    """
    from apps.cadastros.models import Equipamento

    if not prancha.disciplina:
        return []
    locais = list(locais if locais is not None else prancha.locais.all())
    ids = {l.pk for l in locais}
    tem_andar = "esquema vertical" in norm(prancha.titulo) or any(
        re.search(r"andar|pavimento", norm(l.nome)) for l in locais)
    vertical = "esquema vertical" in norm(prancha.titulo)
    equips = list(equipamentos if equipamentos is not None else
                  Equipamento.objects.filter(condominio=prancha.condominio).select_related("local"))
    repetidos = {n for n, c in Counter(norm(e.nome) for e in equips).items() if c > 1}
    conteudo = norm(f"{prancha.titulo} {prancha.ficha} {prancha.texto_extraido}")
    saida = []
    for e in equips:
        if norm(e.nome).startswith("dvr") or not _casa_disciplina(prancha.disciplina, e):
            continue
        do_andar = bool(e.local) and re.search(r"\bandar\b", norm(e.local.nome))
        mesmo_local = (e.local_id in ids or (_eh_torre(e.local) and tem_andar)
                       or (vertical and do_andar))
        n = norm(e.nome)
        citado = n not in repetidos and len(n) >= 8 and n in conteudo
        geral = not locais and prancha.disciplina in DISCIPLINAS_DE_LAUDO_GERAL
        if mesmo_local or citado or geral:
            saida.append(e)
    return saida


def pranchas_para_equipamento(equipamento) -> list:
    """O inverso: pranchas vigentes do acervo que cobrem este equipamento."""
    from apps.governanca.models import DocumentoOperacional

    pranchas = (DocumentoOperacional.objects
                .filter(condominio=equipamento.condominio, substituido_por__isnull=True)
                .exclude(disciplina="").prefetch_related("locais"))
    return [p for p in pranchas
            if equipamento in equipamentos_para_prancha(p, equipamentos=[equipamento])]
