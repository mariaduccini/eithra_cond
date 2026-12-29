"""Tradução das propostas para a tela.

A tela do projeto e a da demanda mostram a mesma leitura: quem ofereceu, por
quanto, o que a conferência apontou e o toque de escolher. O que muda é o
destino — e, com ele, os endereços. Aqui a lista e a comparação são montadas
uma vez só, para aparecerem iguais nos dois lugares.

Nada aqui decide nada: o que pode e o que não pode já foi decidido no serviço.
Esta camada só escreve, em linguagem de tela, o que a leitura guardou.
"""
from decimal import Decimal, InvalidOperation

from . import propostas as regras
from .constants import (
    CategoriaDoAchado,
    NivelDaVerificacao,
    SituacaoProposta,
    papel_do_achado,
    peso_da_categoria,
)

TOM_POR_NIVEL = {
    NivelDaVerificacao.OK: "success",
    NivelDaVerificacao.ATENCAO: "warning",
    NivelDaVerificacao.FALTA: "danger",
}

ICONE_POR_NIVEL = {
    NivelDaVerificacao.OK: "bx-check-circle",
    NivelDaVerificacao.ATENCAO: "bx-error-circle",
    NivelDaVerificacao.FALTA: "bx-x-circle",
}

# O nome humano de cada natureza. O que não tiver natureza fica sem etiqueta.
ROTULO_DA_CATEGORIA = dict(CategoriaDoAchado.choices)

TOM_POR_SITUACAO = {
    SituacaoProposta.RECEBIDA: "secondary",
    SituacaoProposta.ESCOLHIDA: "success",
    SituacaoProposta.DESCARTADA: "secondary",
}

ROTULO_POR_SITUACAO = dict(SituacaoProposta.choices)

# A ordem em que a lista se lê: a que decide vem primeiro, a referência depois.
# A descartada não é material de decisão — é histórico, e por isso desce.
ORDEM_DA_SITUACAO = {
    SituacaoProposta.ESCOLHIDA: 0,
    SituacaoProposta.RECEBIDA: 1,
    SituacaoProposta.DESCARTADA: 2,
}


def _moeda(valor) -> str:
    """O valor escrito à brasileira, para a tela. Vazio continua vazio."""
    if valor is None:
        return ""
    inteiro, _, centavos = f"{valor:.2f}".partition(".")
    casas = []
    while len(inteiro) > 3:
        casas.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    casas.insert(0, inteiro)
    return f"R$ {'.'.join(casas)},{centavos}"


def _cnpj_texto(cnpj: str) -> str:
    """O CNPJ pontuado, quando tem os 14 dígitos. Fora disso, como veio."""
    digitos = "".join(caractere for caractere in (cnpj or "") if caractere.isdigit())
    if len(digitos) != 14:
        return cnpj or ""
    return f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/{digitos[8:12]}-{digitos[12:]}"


def _verificacao_para_tela(proposta) -> list[dict]:
    """Cada conferência com o ícone, o tom, a natureza e a pergunta que levanta.

    A ordem é a da relevância para a decisão: o que pesa contra a contratação vem
    primeiro, e o que já confere vem por último. É o que impede tratar um cadastro
    pendente com o mesmo peso de um pagamento concentrado antes da entrega.
    """
    linhas = []
    for linha in proposta.conferencias():
        nivel = linha.get("nivel", "")
        categoria = linha.get("categoria", "")
        linhas.append(
            {
                "chave": linha.get("chave", ""),
                "rotulo": linha.get("rotulo", ""),
                "pergunta": linha.get("pergunta", ""),
                "nivel": nivel,
                "categoria": categoria,
                "categoria_rotulo": ROTULO_DA_CATEGORIA.get(categoria, ""),
                "papel": papel_do_achado(nivel, categoria),
                "trecho": linha.get("trecho", ""),
                "secao": linha.get("secao", ""),
                "tom": TOM_POR_NIVEL.get(nivel, "secondary"),
                "icone": ICONE_POR_NIVEL.get(nivel, "bx-circle"),
                "ok": nivel == NivelDaVerificacao.OK,
            }
        )
    linhas.sort(key=lambda item: (item["ok"], peso_da_categoria(item["categoria"])))
    return linhas


def _texto_das_atencoes(quantidade: int) -> str:
    """O rótulo das atenções, com o plural certo.

    O plural de "atenção" é "atenções": o filtro ``pluralize`` do template só
    acrescenta um "s" e escreveria "atençãos".
    """
    if quantidade == 1:
        return "1 atenção"
    return f"{quantidade} atenções"


def _pendencias(proposta) -> list[dict]:
    """As pendências que pedem resposta: só o que não confere.

    Ordenadas por relevância e sem repetir a mesma pergunta — duas conferências
    que levantam a mesma dúvida viram uma pendência só. Cada uma leva o rótulo de
    origem, a pergunta e o trecho de onde saiu.
    """
    linhas = [
        linha
        for linha in proposta.conferencias()
        if linha.get("pergunta")
        and linha.get("nivel") in (NivelDaVerificacao.ATENCAO, NivelDaVerificacao.FALTA)
    ]
    linhas.sort(key=lambda linha: peso_da_categoria(linha.get("categoria", "")))
    vistas: list[str] = []
    pendencias: list[dict] = []
    for linha in linhas:
        pergunta = " ".join(str(linha.get("pergunta", "")).split())
        if not pergunta or pergunta in vistas:
            continue
        vistas.append(pergunta)
        pendencias.append(
            {
                "rotulo": linha.get("rotulo", ""),
                "pergunta": pergunta,
                "trecho": linha.get("trecho", ""),
            }
        )
    return pendencias


def _perguntas(proposta) -> str:
    """As perguntas prontas juntas num texto, para copiar e mandar ao fornecedor.

    A ordem é a da relevância: o que pesa contra a contratação vem primeiro. A
    mesma pergunta não se repete. As perguntas que a IA sugeriu vêm no fim.
    """
    partes = [pendencia["pergunta"] for pendencia in _pendencias(proposta)]
    escopo = proposta.escopo_da_ia() or {}
    for pergunta in escopo.get("perguntas") or []:
        limpa = " ".join(str(pergunta).split())
        if limpa and limpa not in partes:
            partes.append(limpa)
    return "\n".join(partes)


def _mensagem(proposta) -> dict:
    """A mensagem pronta ao fornecedor: o sistema redige a cobrança, não só lista.

    Não é um punhado de perguntas soltas: é a comunicação com começo, meio e fim,
    pronta para copiar e enviar. Usa apenas o que a conferência achou e o que a IA
    sugeriu — nada é inventado. Sem pendência alguma, devolve vazio: não há o que
    cobrar.
    """
    pendencias = _pendencias(proposta)
    escopo = proposta.escopo_da_ia() or {}
    ja_postas = [pendencia["pergunta"] for pendencia in pendencias]
    perguntas_ia = []
    for pergunta in escopo.get("perguntas") or []:
        limpa = " ".join(str(pergunta).split())
        if limpa and limpa not in ja_postas and limpa not in perguntas_ia:
            perguntas_ia.append(limpa)
    if not pendencias and not perguntas_ia:
        return {}
    fornecedor = proposta.fornecedor_nome or "fornecedor"
    assunto = f"Pendências da proposta — {fornecedor}"
    corpo = [
        "Prezados,",
        "",
        "Ao conferir a proposta recebida, ficaram estes pontos a esclarecer:",
    ]
    numero = 1
    for pendencia in pendencias:
        trecho = f" (no documento: {pendencia['trecho']})" if pendencia["trecho"] else ""
        corpo.append(f"{numero}. {pendencia['pergunta']}{trecho}")
        numero += 1
    for pergunta in perguntas_ia:
        corpo.append(f"{numero}. {pergunta}")
        numero += 1
    corpo += ["", "Agradecemos o retorno.", "", "Atenciosamente,", "Administração do condomínio."]
    texto_corpo = "\n".join(corpo)
    return {
        "assunto": assunto,
        "corpo": texto_corpo,
        "texto": f"Assunto: {assunto}\n\n{texto_corpo}",
    }


def _escopo_para_tela(proposta) -> dict:
    """O escopo lido pela IA, pronto para o bloco da tela. Vazio quando não há."""
    escopo = proposta.escopo_da_ia()
    if not escopo:
        return {}
    return {
        "itens": escopo.get("itens", []),
        "cobre": escopo.get("cobre", []),
        "nao_cobre": escopo.get("nao_cobre", []),
        "perguntas": escopo.get("perguntas", []),
        "modelo": escopo.get("modelo", ""),
    }


def url_do_contrato(condominio, proposta, objeto: str = "") -> str:
    """O cadastro de contrato aberto e preenchido, quando a proposta é mensal.

    O atalho só existe para quem já tem fornecedor cadastrado: um contrato sem
    fornecedor não diz com quem o condomínio contratou. O valor é o declarado na
    proposta — informação operacional, não contábil.
    """
    from django.urls import reverse
    from urllib.parse import urlencode

    if proposta.fornecedor_id is None:
        return ""
    if not regras.servico_mensal(proposta.itens):
        return ""
    parametros = {
        "condominio": condominio.pk,
        "abrir": "criar",
        "fornecedor": proposta.fornecedor_id,
    }
    if objeto:
        parametros["objeto"] = objeto[:120]
    if proposta.valor_total_declarado is not None:
        parametros["valor"] = f"{proposta.valor_total_declarado:.2f}"
    return f"{reverse('governanca:contratos')}?{urlencode(parametros)}"


def _servicos_para_tela(proposta) -> list[dict]:
    """P1 — Cada serviço com o valor escrito, ou "incluso no total"."""
    linhas = []
    for servico in proposta.servicos():
        valor = None
        if servico["valor"]:
            try:
                valor = Decimal(str(servico["valor"]))
            except (InvalidOperation, ValueError):
                valor = None
        linhas.append(
            {
                "descricao": servico["descricao"],
                "quantidade": servico["quantidade"],
                "unidade": servico["unidade"],
                "ia": servico["origem"] == "ia",
                "tem_valor": valor is not None,
                "valor_texto": _moeda(valor) if valor is not None else "incluso no total",
            }
        )
    return linhas


def proposta_para_tela(
    proposta, *, escolher_url, descartar_url, contrato_url=None, projeto_url=None
) -> dict:
    """Uma proposta como a lista a mostra, com os toques já resolvidos."""
    url_contrato = ""
    if contrato_url is not None:
        url_contrato = contrato_url(proposta)
    documento = proposta.documento if proposta.documento_id else None
    descartada_em = getattr(proposta, "descartada_em", None)
    return {
        "pk": proposta.pk,
        "fornecedor": proposta.fornecedor_nome or "Fornecedor não identificado",
        "tem_cadastro": proposta.fornecedor_id is not None,
        "cnpj": _cnpj_texto(proposta.cnpj),
        "documento": getattr(documento, "titulo", "") if documento else "",
        "total": _moeda(proposta.valor_total_declarado),
        "situacao": proposta.situacao,
        "situacao_texto": ROTULO_POR_SITUACAO.get(proposta.situacao, ""),
        "situacao_tom": TOM_POR_SITUACAO.get(proposta.situacao, "secondary"),
        "escolhida": proposta.situacao == SituacaoProposta.ESCOLHIDA,
        "descartada": proposta.situacao == SituacaoProposta.DESCARTADA,
        "descartada_em_texto": (
            descartada_em.strftime("%d/%m/%Y") if descartada_em else ""
        ),
        "motivo_descarte": getattr(proposta, "motivo_descarte", ""),
        "atencoes": proposta.atencoes(),
        "atencoes_texto": _texto_das_atencoes(proposta.atencoes()),
        "itens": proposta.resumo_dos_itens(),
        "servicos": _servicos_para_tela(proposta),
        "condicoes": proposta.condicoes_lidas(),
        "verificacao": _verificacao_para_tela(proposta),
        "escopo": _escopo_para_tela(proposta),
        "perguntas": _perguntas(proposta),
        "mensagem": _mensagem(proposta),
        "url_escolher": escolher_url(proposta),
        "url_descartar": descartar_url(proposta),
        "url_contrato": url_contrato,
        "url_projeto": projeto_url(proposta) if projeto_url is not None else "",
    }


def bloco_de_propostas(
    propostas_baixadas,
    *,
    condominio_pk,
    pode_operar,
    anexar_url,
    comparar_url,
    escolher_url,
    descartar_url,
    contrato_url=None,
    projeto_url=None,
    extras=None,
) -> dict:
    """O bloco inteiro — o envio, a lista e a comparação — para um destino.

    A lista sai na ordem da decisão: a escolhida no topo, as recebidas em
    seguida e as descartadas por último. Dentro de cada grupo, a ordem que
    chegou — a mais recente primeiro. A descartada, na tela, é uma linha só.

    ``extras`` acrescenta o que só a tela da demanda tem — o lembrete da
    alçada, o contratar e a aprovação —, sem que este bloco precise conhecê-lo.
    """
    ordenadas = sorted(
        propostas_baixadas, key=lambda proposta: ORDEM_DA_SITUACAO.get(proposta.situacao, 9)
    )
    itens = [
        proposta_para_tela(
            proposta,
            escolher_url=escolher_url,
            descartar_url=descartar_url,
            contrato_url=contrato_url,
            projeto_url=projeto_url,
        )
        for proposta in ordenadas
    ]
    # O menor preço só ajuda quando há o que comparar: com duas ou mais
    # propostas vivas, a mais barata ganha a etiqueta.
    valores = [
        proposta.valor_total_declarado
        for proposta in ordenadas
        if proposta.situacao != SituacaoProposta.DESCARTADA
        and proposta.valor_total_declarado is not None
    ]
    menor = min(valores) if len(valores) >= 2 else None
    for proposta, item in zip(ordenadas, itens):
        item["menor_preco"] = (
            menor is not None and proposta.valor_total_declarado == menor
        )
    return {
        "condominio_pk": condominio_pk,
        "pode_operar": pode_operar,
        "quantidade": len(itens),
        "uma_so": len(itens) == 1,
        "anexar_url": anexar_url,
        "comparar_url": comparar_url,
        "pode_comparar": len(itens) >= 2,
        "itens": itens,
        "tem_escolhida": any(item["escolhida"] for item in itens),
        **(extras or {}),
    }


def bloco_do_item(request, projeto, item) -> dict:
    """O bloco de propostas de uma entrega ou etapa do projeto."""
    from django.urls import reverse

    from .models import PropostaFornecedor
    from .permissoes import pode_operar

    propostas = list(
        PropostaFornecedor.objects.filter(projeto_item=item)
        .select_related("fornecedor")
        .order_by("-criado_em")
    )
    return bloco_de_propostas(
        propostas,
        condominio_pk=projeto.condominio_id,
        pode_operar=pode_operar(request.user, projeto.condominio),
        anexar_url=reverse("projetos:anexar_proposta", args=[projeto.pk, item.pk]),
        comparar_url=reverse("projetos:comparar_propostas", args=[projeto.pk, item.pk]),
        escolher_url=lambda proposta: reverse(
            "projetos:escolher_proposta", args=[projeto.pk, item.pk, proposta.pk]
        ),
        descartar_url=lambda proposta: reverse(
            "projetos:descartar_proposta", args=[projeto.pk, item.pk, proposta.pk]
        ),
        contrato_url=lambda proposta: url_do_contrato(
            projeto.condominio, proposta, item.nome
        ),
    )


def bloco_da_demanda(request, demanda) -> dict:
    """O bloco de propostas de uma demanda."""
    from urllib.parse import quote

    from django.urls import reverse

    from .convencao import despesa_necessaria, lembrete_de_alcada
    from .models import PropostaFornecedor
    from .permissoes import pode_contratar, pode_operar
    from .services import texto_pedido_ao_conselho

    propostas = list(
        PropostaFornecedor.objects.filter(demanda=demanda)
        .select_related("fornecedor")
        .order_by("-criado_em")
    )
    # A proposta escolhida na demanda pode virar projeto — mas só enquanto a
    # demanda não tem um. Depois disso, o toque não apareceria para lugar nenhum.
    ja_tem_projeto = demanda.projetos_vinculados.exists()

    # O lembrete da alçada mira a proposta que já decide: a escolhida ou, quando
    # só há uma, ela mesma. O texto pedido ao conselho compara todas.
    escolhida = next(
        (p for p in propostas if p.situacao == SituacaoProposta.ESCOLHIDA), None
    )
    alvo = escolhida or (propostas[0] if len(propostas) == 1 else None)
    # O chip necessário/melhoria é trocável: o que vier na URL manda, e sem ele
    # vale a leitura do texto da demanda.
    if "necessario" in request.GET:
        necessario = request.GET.get("necessario") == "1"
    else:
        necessario = despesa_necessaria(demanda)
    lembrete = (
        lembrete_de_alcada(
            demanda.condominio, alvo.valor_total_declarado, necessario=necessario
        )
        if alvo
        else None
    )
    extras = {
        "alvo_pk": alvo.pk if alvo else None,
        "demanda_pk": demanda.pk,
        "necessario": necessario,
        "lembrete": lembrete,
        "so_um_orcamento": bool(
            alvo
            and len(propostas) == 1
            and lembrete
            and alvo.valor_total_declarado
            and alvo.valor_total_declarado > lembrete.limite
        ),
        "whatsapp_conselho": "https://wa.me/?text="
        + quote(texto_pedido_ao_conselho(demanda, propostas)),
        "contratar_url": (
            reverse("governanca:contratar_proposta_demanda", args=[demanda.pk, alvo.pk])
            if alvo
            else ""
        ),
        "aprovacao_url": reverse("governanca:registrar_aprovacao_demanda", args=[demanda.pk]),
        "pode_contratar": pode_contratar(request.user, demanda.condominio),
        "ja_contratado": demanda.manutencoes_geradas.exists(),
    }
    return bloco_de_propostas(
        propostas,
        condominio_pk=demanda.condominio_id,
        pode_operar=pode_operar(request.user, demanda.condominio),
        anexar_url=reverse("governanca:anexar_proposta_demanda", args=[demanda.pk]),
        comparar_url=reverse(
            "governanca:comparar_propostas_demanda", args=[demanda.pk]
        ),
        escolher_url=lambda proposta: reverse(
            "governanca:escolher_proposta_demanda", args=[demanda.pk, proposta.pk]
        ),
        descartar_url=lambda proposta: reverse(
            "governanca:descartar_proposta_demanda", args=[demanda.pk, proposta.pk]
        ),
        contrato_url=lambda proposta: url_do_contrato(
            demanda.condominio, proposta, demanda.titulo
        ),
        projeto_url=(
            None
            if ja_tem_projeto
            else lambda proposta: reverse(
                "governanca:projeto_da_proposta", args=[demanda.pk, proposta.pk]
            )
        ),
        extras=extras,
    )


def bloco_da_manutencao(request, manutencao) -> dict:
    """O bloco de propostas de uma ocorrência de plano preventivo.

    O orçamento é da vez, não do plano: a ocorrência é o destino. A linha do
    topo lembra o prestador da última vez, e o lembrete da alçada trata o gasto
    como necessário — é a manutenção de algo que já existe.
    """
    from django.urls import reverse

    from .convencao import lembrete_de_alcada
    from .models import PropostaFornecedor
    from .permissoes import pode_operar

    propostas = list(
        PropostaFornecedor.objects.filter(manutencao=manutencao)
        .select_related("fornecedor")
        .order_by("-criado_em")
    )
    escolhida = next(
        (p for p in propostas if p.situacao == SituacaoProposta.ESCOLHIDA), None
    )
    alvo = escolhida or (propostas[0] if len(propostas) == 1 else None)
    # A escolha da última vez nesta mesma série — outra ocorrência do plano — é
    # a referência que ajuda a decidir agora.
    anterior = None
    if manutencao.plano_preventivo_id:
        anterior = (
            PropostaFornecedor.objects.filter(
                manutencao__plano_preventivo_id=manutencao.plano_preventivo_id,
                situacao=SituacaoProposta.ESCOLHIDA,
            )
            .exclude(manutencao=manutencao)
            .select_related("manutencao")
            .order_by("-escolhida_em")
            .first()
        )
    if anterior is not None and anterior.escolhida_em:
        da_ultima_vez = (
            f"Da última vez: {anterior.fornecedor_nome or 'fornecedor'} · "
            f"{_moeda(anterior.valor_total_declarado)} · "
            f"{anterior.escolhida_em:%d/%m/%Y}"
        )
    else:
        da_ultima_vez = ""
    return bloco_de_propostas(
        propostas,
        condominio_pk=manutencao.condominio_id,
        pode_operar=pode_operar(request.user, manutencao.condominio),
        anexar_url=reverse(
            "governanca:anexar_proposta_manutencao", args=[manutencao.pk]
        ),
        comparar_url=reverse(
            "governanca:comparar_propostas_manutencao", args=[manutencao.pk]
        ),
        escolher_url=lambda proposta: reverse(
            "governanca:escolher_proposta_manutencao",
            args=[manutencao.pk, proposta.pk],
        ),
        descartar_url=lambda proposta: reverse(
            "governanca:descartar_proposta_manutencao",
            args=[manutencao.pk, proposta.pk],
        ),
        contrato_url=lambda proposta: url_do_contrato(
            manutencao.condominio, proposta, manutencao.titulo
        ),
        extras={
            "da_ultima_vez": da_ultima_vez,
            "lembrete": (
                lembrete_de_alcada(
                    manutencao.condominio,
                    alvo.valor_total_declarado,
                    necessario=True,
                )
                if alvo
                else None
            ),
            "mostra_usar_nas_proximas": True,
        },
    )


def comparacao_para_tela(propostas_baixadas) -> dict:
    """As propostas lado a lado, em colunas, com os itens alinhados.

    Cada célula diz também se o item aparece só naquela proposta — o que uma
    tem e a outra não é parte da resposta da comparação.
    """
    comparacao = regras.comparar(propostas_baixadas)
    for coluna in comparacao["colunas"]:
        coluna["situacao_texto"] = ROTULO_POR_SITUACAO.get(coluna["situacao"], "")
        coluna["situacao_tom"] = TOM_POR_SITUACAO.get(coluna["situacao"], "secondary")
    for linha in comparacao["linhas"]:
        so_em = linha.get("so_em") or []
        for indice, celula in enumerate(linha["celulas"]):
            celula["so_nesta"] = len(so_em) == 1 and indice == so_em[0]
    return comparacao
