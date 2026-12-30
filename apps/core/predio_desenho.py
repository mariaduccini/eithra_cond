"""O que o desenho e a lateral do prédio precisam além da leitura dos níveis.

A leitura (``predio.niveis_do_predio``) diz o estado de cada nível. Aqui ela
ganha o que a tela nova mostra:

- o **selo** do nível no desenho ("2 urgentes", "1 aberta"): só demandas;
- o **tom por andar** nos níveis de andar, para acender a faixa certa;
- a lista **agora** (as demandas, urgentes primeiro, com onde, há quanto tempo,
  prazo e responsável) e a lista **programado** (preventiva vencida, ronda
  atrasada, preventiva que vem aí);
- por local: o tom da demanda, a quantidade e, se o local alimenta algo, a
  frase do "se parar".

Uma consulta para as demandas e uma para as origens das ligações — nunca uma
por linha. Unidade nunca aparece: o "se parar" fala em faixa de andar.
"""
from datetime import timedelta

from django.utils import timezone

from apps.cadastros import dependencias
from apps.cadastros.models import Dependencia, LocalOperacional
from apps.demandas.models import Demanda

from .predio import BAIXOS, DUPLEX, JANELA_DE_ATENCAO_DIAS, OK, URGENTE, ATENCAO

ABERTA = "aberta"

# A geometria do desenho (viewBox 0 0 380 600): a altura do selo de cada nível
# e a borda direita da coluna dos selos.
Y_DO_NIVEL = {
    "cobertura": 62,
    "duplex": 150,
    "baixos": 326,
    "playground": 414,
    "g1": 448,
    "g2": 489,
    "g3": 531,
    "g4": 573,
}
BORDA_DIREITA = 377
LARGURA_POR_LETRA = 5.8
FOLGA = 16


def y_do_andar(nivel, andar):
    """O centro da faixa do andar no desenho — onde o selo fica, se há andar aceso."""
    if nivel == BAIXOS and 1 <= andar <= 8:
        return 264 + 16 * (8 - andar) + 6
    if nivel == DUPLEX and 10 <= andar <= 16:
        return 92 + 19 * (16 - andar) + 7
    if nivel == DUPLEX and andar == 9:
        return 241
    return None


def selo(urgentes, abertas):
    """O selo do nível: as urgentes à frente e, atrás delas, as demais abertas."""
    if urgentes and abertas:
        texto = f"{urgentes} urgente{'s' if urgentes > 1 else ''} · {abertas}"
        descricao = (
            f"{urgentes} urgente{'s' if urgentes > 1 else ''} e {abertas} em aberto"
        )
        tom = URGENTE
    elif urgentes:
        texto = f"{urgentes} urgente{'s' if urgentes > 1 else ''}"
        descricao = texto
        tom = URGENTE
    elif abertas:
        texto = f"{abertas} aberta{'s' if abertas > 1 else ''}"
        descricao = texto
        tom = ABERTA
    else:
        return None
    largura = round(len(texto) * LARGURA_POR_LETRA + FOLGA)
    return {
        "tom": tom,
        "texto": texto,
        "descricao": descricao,
        "largura": largura,
        "meio": largura // 2,
        "x": BORDA_DIREITA - largura,
        "y": None,
    }


def preparar_para_o_desenho(leitura, condominio, hoje=None) -> int:
    """Completa a leitura para a tela nova. Devolve o total de vencidas do prédio."""
    hoje = hoje or timezone.localdate()
    limite = hoje + timedelta(days=JANELA_DE_ATENCAO_DIAS)

    pks = {item["pk"] for nivel in leitura.lista for item in nivel["demandas"]}
    extras = {}
    if pks:
        for linha in Demanda.objects.filter(pk__in=pks).values(
            "pk", "criado_em", "prazo", "local__nome"
        ):
            extras[linha["pk"]] = linha

    origens = set()
    if condominio is not None:
        origens = set(
            Dependencia.objects.do_condominio(condominio)
            .valendo()
            .exclude(origem_local__isnull=True)
            .values_list("origem_local_id", flat=True)
        )

    total_vencidas = 0
    for nivel in leitura.lista:
        agora, compras, vistos = [], [], set()
        for item in nivel["demandas"]:
            if item["pk"] in vistos:
                continue
            vistos.add(item["pk"])
            extra = extras.get(item["pk"], {})
            criado = extra.get("criado_em")
            prazo = extra.get("prazo")
            linha = {
                **item,
                "tom": URGENTE if item["urgente"] else ABERTA,
                "onde": extra.get("local__nome") or "",
                "dias": (hoje - timezone.localtime(criado).date()).days if criado else None,
                "prazo": prazo,
                "prazo_vencido": bool(prazo and prazo < hoje),
            }
            # A compra não é pendência do prédio: sai da lista "Agora" e do
            # selo, e vai para a seção "Para comprar" do painel.
            (compras if item["compra"] else agora).append(linha)
        agora.sort(key=lambda d: (d["tom"] != URGENTE, not d["prazo_vencido"], -(d["dias"] or 0)))
        compras.sort(key=lambda d: -(d["dias"] or 0))
        nivel["agora"] = agora
        nivel["para_comprar"] = compras

        urgentes = sum(1 for d in agora if d["tom"] == URGENTE)
        nivel["selo"] = selo(urgentes, len(agora) - urgentes)

        andares, programado = {}, []
        for registro in nivel["locais"]:
            ids = {d["pk"] for d in registro["demandas"]}
            sem_compra = [d for d in registro["demandas"] if not d.get("compra")]
            tom = ""
            if sem_compra:
                tom = URGENTE if any(d["urgente"] for d in sem_compra) else ABERTA
            registro["tom_demanda"] = tom
            registro["qtd_demandas"] = len(ids)
            registro["pendente"] = bool(tom) or registro["status"] != OK
            andar = registro.get("andar")
            if andar and tom and andares.get(str(andar)) != URGENTE:
                andares[str(andar)] = tom

            nome_local = registro["nome"]
            if registro.get("preventiva_vencida"):
                programado.append({"tom": URGENTE, "texto": f"{nome_local}: preventiva vencida em {registro['preventiva_vencida']:%d/%m}"})
            elif registro.get("proxima_preventiva") and hoje <= registro["proxima_preventiva"] <= limite:
                programado.append({"tom": ATENCAO, "texto": f"{nome_local}: preventiva em {registro['proxima_preventiva']:%d/%m}"})
            if registro.get("ronda_atrasada"):
                programado.append({"tom": URGENTE, "texto": f"{nome_local}: ronda atrasada desde {registro['ronda_atrasada']:%d/%m}"})

            registro["se_parar"] = ""
            if registro.get("pk") in origens:
                registro["se_parar"] = dependencias.frase(
                    condominio,
                    dependencias.afetados(condominio, local=LocalOperacional(pk=registro["pk"])),
                )

        nivel["andares_tom"] = andares
        programado.sort(key=lambda p: p["tom"] != URGENTE)
        nivel["programado"] = programado
        nivel["vencidas"] = sum(1 for p in programado if p["tom"] == URGENTE)
        total_vencidas += nivel["vencidas"]

        # Pendentes primeiro; dentro de cada grupo, a ordem que já vinha (andar).
        nivel["locais"].sort(key=lambda r: (not r["pendente"],))
        nivel["sem_pendencia"] = sum(1 for r in nivel["locais"] if not r["pendente"])

        if nivel["selo"]:
            y = Y_DO_NIVEL.get(nivel["chave"])
            if nivel["chave"] in (BAIXOS, DUPLEX) and andares:
                prioridade = sorted(andares.items(), key=lambda kv: (kv[1] != URGENTE, -int(kv[0])))
                y = y_do_andar(nivel["chave"], int(prioridade[0][0])) or y
            nivel["selo"]["y"] = y
    return total_vencidas
