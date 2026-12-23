"""Contexto compartilhado por todas as telas.

O menu é declarado em um único lugar. Só entra aqui o que já existe de verdade
no sistema: nada de item que leve a uma página que ainda não existe.

Cada item pode declarar para quem ele existe. Isso mantém a decisão fora dos
templates — nada de condição de papel espalhada pelas telas — e, mais
importante, o menu **não** decide acesso: ele pergunta ao domínio, com a mesma
regra que o backend usa. A proteção continua na view.

Um item pode reunir outros em ``filhos``. O grupo existe enquanto existir ao
menos um filho visível, e o destaque da tela aberta sobe do filho para o grupo.

Cada item de topo pertence a uma ``secao`` — o agrupamento pela pergunta de
quem abre o sistema ("o que fazer hoje", "o prédio", "os materiais"...). Painel
não tem seção: abre o menu. O título da seção é escrito uma vez, antes
do primeiro item visível dela, e uma seção sem ninguém à vista não aparece.

Além do menu, este módulo responde à outra pergunta do shell: **em qual
condomínio a pessoa está operando agora**. É essa a marca do alto do menu — a
logo do condomínio em vista, ou as iniciais dele quando não há logo.
"""
import uuid

from django.conf import settings

from apps.balancos.permissoes import pode_importar_em_algum_condominio
from apps.cadastros.permissoes import pode_ver_cadastros_em_algum
from apps.comunicacao.permissoes import pode_ver_comunicacao_em_algum
from apps.comunidade.permissoes import pode_ver_comunidade_em_algum
from apps.condominios import logo
from apps.core import email_acoes
from apps.core.pergunte import pode_perguntar
from apps.demandas.permissoes import pode_ver_alguma_demanda
from apps.estoque.permissoes import (
    pode_ver_compras_em_algum,
    pode_ver_estoque_em_algum,
)
from apps.governanca.permissoes import (
    pode_ver_acervo_em_algum,
    pode_ver_governanca_em_algum,
)
from apps.inspecao.permissoes import pode_ver_inspecao_em_algum
from apps.portaria.permissoes import (
    condominios_para_ver,
    e_somente_porteiro,
    pode_ver_portaria_em_algum,
)
from apps.rotinas.permissoes import pode_ver_alguma_rotina
from apps.vision.permissoes import pode_ver_vision_em_algum


def _contar_caixa_de_entrada(usuario) -> int:
    """Quantas mensagens do e-mail ainda esperam a decisão da gestão."""
    return email_acoes.aguardando_para(usuario).count()


NAVIGATION = [
    {
        # Sem seção: o Painel abre o sistema para todo mundo, e é a primeira
        # coisa que a pessoa vê. O menu não autoriza — a view decide.
        "label": "Painel",
        "view_name": "core:home",
        "icon": "bx-home",
        "secao": None,
    },
    {
        # A caixa de perguntas ao prédio: pergunta em voz ou texto, resposta das
        # contas, das atas e das manutenções, com as fontes. Só aparece para quem
        # responde pelo condomínio — síndica, administradora e supervisão. O menu
        # não autoriza: a view é que decide.
        "label": "Pergunte ao prédio",
        "view_name": "core:pergunte",
        "icon": "bx-conversation",
        "visivel_para": pode_perguntar,
        "active_prefixes": ("core:pergunte",),
        "secao": None,
    },
    # -- DIA A DIA ------------------------------------------------------------
    # O que se toca todos os dias, na ordem em que a operação procura: as
    # demandas que chegam, o que se repete sem ninguém lembrar, a portaria e as
    # câmeras do prédio. A manutenção não tem item próprio: o serviço mora
    # dentro da demanda que o pediu, e a lista dele continua no endereço.
    {
        # A caixa de entrada do e-mail: o que chegou e ainda espera a decisão da
        # gestão. Só aparece para quem responde pelo condomínio — síndica,
        # administradora e supervisão —, a mesma regra do backend. O contador é
        # quantas mensagens aguardam conferência. O menu não autoriza.
        "label": "Chegou por e-mail",
        "view_name": "core:caixa_entrada",
        "icon": "bx-envelope",
        "visivel_para": email_acoes.pode_ver_caixa_de_entrada,
        "active_prefixes": ("core:caixa_entrada",),
        "secao": "DIA A DIA",
        "contador": _contar_caixa_de_entrada,
    },
    {
        "label": "Demandas",
        "view_name": "demandas:listagem",
        "icon": "bx-list-check",
        # Módulo de acompanhamento operacional: quem vê a demanda em algum
        # condomínio enxerga o item. O menu não autoriza — a view é que decide.
        "visivel_para": pode_ver_alguma_demanda,
        "active_prefixes": ("demandas:",),
        "secao": "DIA A DIA",
    },
    {
        # O que se repete sem depender de alguém lembrar. O rótulo fala de
        # "atividades programadas" porque quem opera não precisa saber a
        # diferença técnica entre rotina e preventiva: as duas chegam aqui como
        # o que está marcado para acontecer. O endereço e o nome interno seguem
        # sendo "rotinas" — o que mudou foi só como a porta se chama.
        "label": "Atividades programadas",
        "view_name": "rotinas:listagem",
        "icon": "bx-repeat",
        # Quem responde, supervisiona ou executa enxerga o item: a operação
        # entra pela lista de ocorrências dela, com o conteúdo filtrado. O menu
        # não autoriza — a view é que decide.
        "visivel_para": pode_ver_alguma_rotina,
        "active_prefixes": ("rotinas:",),
        "secao": "DIA A DIA",
    },
    {
        "label": "Portaria",
        "view_name": "portaria:tela",
        "icon": "bx-door-open",
        "visivel_para": pode_ver_portaria_em_algum,
        # O módulo inteiro acende: o item não some ao abrir uma tela de dentro
        # dele (passagens de turno, por exemplo). O menu não autoriza — a view
        # é que decide.
        "active_prefixes": ("portaria:",),
        "secao": "DIA A DIA",
    },
    {
        # As câmeras do condomínio, com o estado de cada uma. É infraestrutura
        # do prédio, e por isso fica ao lado da portaria: a síndica e a
        # supervisão é que acompanham. O menu não autoriza — a view é que decide.
        "label": "Câmeras",
        "view_name": "vision:cameras",
        "icon": "bx-cctv",
        "visivel_para": pode_ver_vision_em_algum,
        "active_prefixes": ("vision:",),
        "secao": "DIA A DIA",
    },
    # -- PRÉDIO ---------------------------------------------------------------
    # O prédio como um todo: o desenho de onde há pendência, as obras que a
    # gestão acompanha e a conferência pelas fichas.
    {
        # O prédio inteiro num desenho só: onde há pendência e o que há em cada
        # nível. É a leitura de quem responde pelo condomínio — o mesmo recorte
        # dos cadastros, em leitura para a supervisão. O menu não autoriza: a
        # view é que decide.
        "label": "Prédio",
        "view_name": "core:predio",
        "icon": "bx-buildings",
        "visivel_para": pode_ver_cadastros_em_algum,
        "secao": "PRÉDIO",
    },
    {
        # A prancha do prédio: a planta da G2, o PPCI, o desenho da fachada. A
        # planta não é papel administrativo — quem procura o desenho olha no
        # prédio —, e por isso o item fica aqui, e não dentro de Contratos e
        # garantias. É a mesma tela de documentos, aberta na aba do acervo: o
        # item mira esse recorte e só acende nele. O operacional enxerga (abre a
        # prancha ligada ao fato); o morador nunca. O menu não autoriza: a view
        # é que decide.
        "label": "Acervo técnico",
        "view_name": "governanca:documentos",
        "icon": "bx-layer",
        "query": "aba=acervo",
        "visivel_para": pode_ver_acervo_em_algum,
        "secao": "PRÉDIO",
    },
    {
        # A obra tocada aos poucos — o AVCB, a troca de bombas, a reforma do
        # hall. Entra ao lado do dia a dia da operação, porque é o que a gestão
        # acompanha com prazos, valores e entregas. O endereço e o nome interno
        # seguem sendo "projetos" — o que mudou foi só como a porta se chama. O
        # menu não autoriza — a view é que decide.
        "label": "Obras",
        "view_name": "projetos:lista",
        "icon": "bx-briefcase-alt-2",
        "visivel_para": pode_ver_governanca_em_algum,
        # A obra tem uma tela de detalhe por projeto: o item precisa acender
        # nela, e não só na lista.
        "active_prefixes": ("projetos:",),
        "secao": "PRÉDIO",
    },
    {
        # A conferência do prédio pelas fichas: o que está vencido, sem
        # documento, sem preventiva ou parado. É leitura de gestão — quem
        # responde pelo condomínio e quem supervisiona. O menu não autoriza: a
        # view é que decide.
        "label": "Inspetor do prédio",
        "view_name": "inspecao:painel",
        "icon": "bx-search-alt",
        "visivel_para": pode_ver_inspecao_em_algum,
        "active_prefixes": ("inspecao:",),
        "secao": "PRÉDIO",
    },
    # -- MATERIAIS ------------------------------------------------------------
    # O que o prédio guarda e o que ele compra.
    {
        "label": "Estoque",
        "view_name": "estoque:itens",
        "icon": "bx-package",
        # Quem responde pelo condomínio, supervisiona ou executa a manutenção
        # enxerga o estoque — a operação entra para retirar material do serviço
        # que assume. O menu não autoriza: a view é que decide.
        "visivel_para": pode_ver_estoque_em_algum,
        # O item acende em todo o módulo de itens (detalhe, retirada,
        # movimentação) e também na contagem, que agora é uma aba dentro dele.
        "active_prefixes": (
            "estoque:itens",
            "estoque:criar_item",
            "estoque:item",
            "estoque:editar_item",
            "estoque:movimentar_item",
            "estoque:retirar_para_manutencao",
            "estoque:saidas_do_item",
            "estoque:alternar_item",
            "estoque:material_do_trabalho",
            "estoque:historico_do_item",
            "estoque:retirar_rapido",
            "estoque:transcrever",
            "estoque:contagem",
        ),
        "secao": "MATERIAIS",
    },
    {
        "label": "Compras",
        "view_name": "compras:listagem",
        "icon": "bx-cart",
        # Compras são de quem responde pela gestão. A operação não entra nesta
        # fase, e por isso não recebe o item. O menu não autoriza: a view decide.
        "visivel_para": pode_ver_compras_em_algum,
        "active_prefixes": ("compras:",),
        "secao": "MATERIAIS",
    },
    # -- ADMINISTRAÇÃO --------------------------------------------------------
    # O que responde pelo condomínio: as contas, o que ele assumiu por escrito,
    # o que a assembleia decidiu e o que o prédio comunica.
    {
        "label": "Balanços",
        "view_name": "balancos:importacoes",
        "icon": "bx-wallet",
        # Módulo administrativo: só quem responde pelo documento. O morador
        # terá uma experiência própria de balanços publicados, em outra fase —
        # esta rota não é dele e não deve ser oferecida a ele.
        "visivel_para": pode_importar_em_algum_condominio,
        "active_prefixes": ("balancos:",),
        "secao": "ADMINISTRAÇÃO",
    },
    {
        # O que o condomínio assumiu por escrito: os contratos, as garantias, o
        # que vence e os documentos. É um grupo só do que se guarda e se cobra.
        "label": "Contratos e garantias",
        "icon": "bx-file",
        "visivel_para": pode_ver_governanca_em_algum,
        # O grupo acende pelo filho de dentro da tela — o destaque sobe do filho
        # para o grupo em ``_preparar``. Não há prefixo largo aqui: ele acenderia
        # também o grupo das assembleias, já que as duas telas vivem no mesmo
        # namespace.
        "secao": "ADMINISTRAÇÃO",
        "filhos": [
            {
                "label": "Contratos",
                "view_name": "governanca:contratos",
                "visivel_para": pode_ver_governanca_em_algum,
                "active_view_names": {
                    "governanca:contratos",
                    "governanca:criar_contrato",
                    "governanca:editar_contrato",
                    "governanca:alternar_contrato",
                },
            },
            {
                "label": "Garantias",
                "view_name": "governanca:garantias",
                "visivel_para": pode_ver_governanca_em_algum,
                "active_view_names": {
                    "governanca:garantias",
                    "governanca:criar_garantia",
                    "governanca:editar_garantia",
                    "governanca:alternar_garantia",
                },
            },
            {
                # Tudo o que vence — contrato, garantia e documento — numa
                # porta só, antes das listas próprias de cada um: é a pergunta
                # que a gestão faz primeiro, e a resposta não distingue origem.
                "label": "Vencimentos",
                "view_name": "governanca:vencimentos",
                "icon": "bx-calendar-exclamation",
                "visivel_para": pode_ver_governanca_em_algum,
            },
            {
                # O acervo do prédio mora aqui: os documentos e as pranchas
                # técnicas, com a revisão de cada uma e o vínculo ao local, ao
                # equipamento, à demanda ou à obra a que respondem.
                "label": "Documentos",
                "view_name": "governanca:documentos",
                "visivel_para": pode_ver_governanca_em_algum,
                "active_view_names": {
                    "governanca:documentos",
                    "governanca:criar_documento",
                    "governanca:ler_validade_arquivo",
                    "governanca:editar_documento",
                    "governanca:alternar_documento",
                    "governanca:anexar_arquivo",
                    "governanca:criar_prancha",
                    "governanca:editar_prancha",
                    "governanca:abrir_documento_tecnico",
                    "governanca:ligar_documento_tecnico",
                    "governanca:remover_documento_tecnico",
                },
            },
        ],
    },
    {
        # O que a assembleia decide e o que vem dela: a reunião, as atas, as
        # regras do prédio em linguagem simples e a ocorrência que vira
        # advertência. É o que a vida em comum gera.
        "label": "Assembleias e regras",
        "icon": "bx-group",
        "visivel_para": pode_ver_governanca_em_algum,
        # Aqui mora o que a assembleia decide. Além do que os filhos já
        # alcançam, ficam aqui as telas de dentro do próprio ato — registrar uma
        # procuração, importar uma ata, acompanhar uma decisão — para elas não
        # apagarem as duas seções de uma vez.
        "active_view_names": {
            "governanca:levar_para_o_plano",
            "governanca:registrar_procuracao",
            "governanca:importar_ata",
            "governanca:criar_ata",
            "governanca:conferir_importacao",
            "governanca:gravar_importacao",
            "governanca:descartar_importacao",
            "governanca:marcar_ata_conferida",
            "governanca:adicionar_item",
            "governanca:concluir_item",
            "governanca:aguardar_item",
            "governanca:contar_novidade",
            "governanca:criar_demanda_do_item",
            "governanca:ligar_item_a_projeto",
            "governanca:ligar_pagamentos",
            "governanca:propostas_demanda",
            "governanca:anexar_proposta_demanda",
            "governanca:comparar_propostas_demanda",
            "governanca:escolher_proposta_demanda",
            "governanca:descartar_proposta_demanda",
            "governanca:projeto_da_proposta",
        },
        "secao": "ADMINISTRAÇÃO",
        "filhos": [
            {
                # A tela que a síndica mostra na reunião: as contas, o plano e
                # quanto a taxa precisa subir. É leitura de gestão — quem
                # responde pelo condomínio e quem supervisiona. O menu não
                # autoriza: a view é que decide.
                "label": "Assembleia",
                "view_name": "governanca:assembleia",
                "icon": "bx-group",
                "visivel_para": pode_ver_governanca_em_algum,
            },
            {
                # O registro do que a assembleia decidiu, com os itens
                # conferidos e o acompanhamento das pendências. O ícone é o da
                # ata; o acompanhamento fica dentro dela, na aba de decisões.
                "label": "Atas",
                "view_name": "governanca:atas",
                "icon": "bx-book-content",
                "visivel_para": pode_ver_governanca_em_algum,
                "active_view_names": {
                    "governanca:atas",
                    "governanca:conferir_ata",
                    "governanca:decisoes",
                },
            },
            {
                # As regras do prédio em linguagem simples, cada uma com o
                # artigo. É leitura institucional, sem dado de morador.
                "label": "Regras do prédio",
                "view_name": "governanca:regras_do_predio",
                "icon": "bx-book-open",
                "visivel_para": pode_ver_governanca_em_algum,
            },
            {
                # A infração ao regimento que vira advertência ou multa. Só a
                # gestão enxerga: o morador nunca vê a ocorrência de outra
                # unidade. O menu não autoriza: a view é que decide.
                "label": "Ocorrências",
                "view_name": "governanca:ocorrencias",
                "icon": "bx-error-circle",
                "visivel_para": pode_ver_governanca_em_algum,
                "active_view_names": {
                    "governanca:ocorrencias",
                    "governanca:registrar_ocorrencia",
                    "governanca:aplicar_ocorrencia",
                    "governanca:registrar_recurso",
                },
            },
        ],
    },
    {
        "label": "Comunicação",
        "view_name": "comunicacao:listagem",
        # O ícone precisa existir na fonte do tema — a versão vendorizada não
        # traz todos os desenhos — e por isso o item aparecia sem ícone nenhum.
        "icon": "bx-broadcast",
        # Capacidade transversal: o comunicado nasce de uma demanda, de uma
        # manutenção ou de nada. Quem acompanha a comunicação em algum
        # condomínio enxerga o item. O menu não autoriza — a view é que decide.
        "visivel_para": pode_ver_comunicacao_em_algum,
        "active_prefixes": ("comunicacao:",),
        "secao": "ADMINISTRAÇÃO",
    },
    # -- CONFIGURAÇÃO ---------------------------------------------------------
    {
        "label": "Cadastros",
        "icon": "bx-folder",
        # Módulo de quem responde pelo condomínio, em leitura para a supervisão.
        # Quem não enxerga os cadastros em nenhum condomínio não recebe o grupo.
        "visivel_para": pode_ver_cadastros_em_algum,
        # O grupo acompanha as telas de dentro: ao abrir o cadastro de um
        # equipamento ou de um fornecedor, a seção continua acesa. "Pessoas e
        # unidades" é servida pelo namespace ``comunidade:``, e por isso ele
        # também entra aqui.
        "active_prefixes": ("cadastros:", "comunidade:"),
        "secao": "CONFIGURAÇÃO",
        "filhos": [
            {
                "label": "Condomínios",
                "view_name": "cadastros:condominios",
                "active_view_names": {
                    "cadastros:condominios",
                    "cadastros:condominio",
                    "cadastros:criar_condominio",
                    "cadastros:editar_condominio",
                },
            },
            {
                "label": "Pessoas e unidades",
                "view_name": "cadastros:pessoas_e_unidades",
                "visivel_para": pode_ver_comunidade_em_algum,
                "active_prefixes": ("comunidade:", "cadastros:pessoas_e_unidades"),
            },
            {"label": "Usuários e acessos", "view_name": "cadastros:acessos"},
            {"label": "Áreas e locais", "view_name": "cadastros:locais"},
            {"label": "Equipamentos", "view_name": "cadastros:equipamentos"},
            {"label": "Fornecedores", "view_name": "cadastros:fornecedores"},
            {
                "label": "Tipos e categorias",
                "view_name": "cadastros:tipos_e_categorias",
                "active_prefixes": (
                    "cadastros:tipos_e_categorias",
                    "cadastros:tipos_de_local",
                    "cadastros:criar_tipo_local",
                    "cadastros:editar_tipo_local",
                    "cadastros:alternar_tipo_local",
                    "cadastros:tipos_de_equipamento",
                    "cadastros:criar_tipo_equipamento",
                    "cadastros:editar_tipo_equipamento",
                    "cadastros:alternar_tipo_equipamento",
                    "cadastros:especialidades",
                    "cadastros:criar_especialidade",
                    "cadastros:editar_especialidade",
                    "cadastros:alternar_especialidade",
                    "governanca:tipos_de_contrato",
                    "governanca:criar_tipo_contrato",
                    "governanca:editar_tipo_contrato",
                    "governanca:alternar_tipo_contrato",
                    "governanca:tipos_de_documento",
                    "governanca:criar_tipo_documento",
                    "governanca:editar_tipo_documento",
                    "governanca:alternar_tipo_documento",
                ),
            },
        ],
    },
]


def navigation(request):
    """Disponibiliza apenas os itens de menu que fazem sentido para quem está vendo."""
    usuario = getattr(request, "user", None)
    aberta = getattr(getattr(request, "resolver_match", None), "view_name", None)
    # A consulta da tela decide as abas: um item pode mirar um recorte da rota
    # (a aba do acervo dentro de documentos) e só acender quando o endereço
    # aponta para ele.
    consulta = getattr(request, "GET", None)
    # O mesmo grupo e vários de seus filhos perguntam a mesma coisa ao domínio
    # (por exemplo, "Contratos e garantias" aparece para quem vê governança em
    # algum condomínio). A resposta vale para a requisição inteira: o menu
    # pergunta uma vez por regra, não uma vez por item.
    respondidas = {}
    visiveis = [
        _preparar(item, usuario, aberta, consulta, respondidas)
        for item in NAVIGATION
        if _aparece_para(item, usuario, respondidas)
    ]
    # O celular da guarita abre o sistema direto na tela da portaria: para quem
    # só opera a portaria como PORTEIRO, o menu se reduz a essa tela. O "Sair"
    # não é item de menu — vive no alto, na conta. A pergunta custa consultas e
    # só muda o menu nas telas que a guarita alcança; nas demais o menu fica
    # como está e a página não paga por essa checagem.
    if (aberta or "").startswith("portaria:") and e_somente_porteiro(usuario):
        visiveis = [item for item in visiveis if item["label"] == "Portaria"]
    return {"navigation": _com_secoes(visiveis)}


def _com_secoes(itens):
    """Marca o primeiro item visível de cada seção para carregar o título.

    O título é escrito uma vez, antes do primeiro item que existe para quem está
    vendo. Seção nenhuma aparece vazia: sem item visível, o título não sai.
    """
    mostradas = set()
    marcados = []
    for item in itens:
        secao = item.get("secao")
        mostra = bool(secao) and secao not in mostradas
        if mostra:
            mostradas.add(secao)
        marcados.append({**item, "mostra_secao": mostra})
    return marcados


def _preparar(item, usuario, aberta, consulta, respondidas):
    """Copia o item com os filhos visíveis e marca o que corresponde à tela aberta.

    A cópia existe para que o destaque de hoje não fique gravado no menu de
    amanhã: ``NAVIGATION`` é declarado uma vez e compartilhado por todas as
    requisições.
    """
    filhos = [
        {**filho, "ativo": _esta_ativo(filho, aberta, consulta)}
        for filho in item.get("filhos", ())
        if _aparece_para(filho, usuario, respondidas)
    ]
    ativo = _esta_ativo(item, aberta, consulta) or any(filho["ativo"] for filho in filhos)
    contador = item.get("contador")
    return {
        **item,
        "filhos": filhos,
        "ativo": ativo,
        "contador": contador(usuario) if contador is not None else None,
    }


def _aparece_para(item, usuario, respondidas) -> bool:
    """Item sem exigência aparece sempre; com exigência, quem responde é o domínio."""
    exigencia = item.get("visivel_para")
    if exigencia is None:
        return True
    if exigencia not in respondidas:
        respondidas[exigencia] = bool(exigencia(usuario))
    return respondidas[exigencia]


def _esta_ativo(item, aberta, consulta=None) -> bool:
    """Diz se o item corresponde a esta tela aberta.

    Alguns itens de navegação representam um contexto maior que uma única rota.
    A pergunta continua simples: a tela em vista pertence a este contexto? Um
    item pode também mirar um recorte da tela — a aba do acervo dentro de
    documentos —, e aí a consulta da requisição decide. Quando ela aponta para o
    recorte, o item que representa a tela inteira fica apagado, para as duas
    seções não acenderem juntas.
    """
    if not aberta or not _alcanca_a_tela(item, aberta):
        return False
    exigida = item.get("query")
    if exigida:
        return _consulta_casa(exigida, consulta)
    return not _aba_reivindica_a_tela(item, aberta, consulta)


def _alcanca_a_tela(item, aberta) -> bool:
    """Diz se o item declara cobrir esta tela, sem olhar a consulta."""
    if item.get("view_name") == aberta:
        return True
    if aberta in item.get("active_view_names", ()):
        return True
    return any(aberta.startswith(prefixo) for prefixo in item.get("active_prefixes", ()))


def _consulta_casa(exigida, consulta) -> bool:
    """Diz se a consulta da tela satisfaz o recorte que o item pede.

    O item declara o recorte como aparece na barra de endereços
    (``"aba=acervo"``); cada par precisa bater com o valor pedido. Sem a
    consulta na requisição, o recorte não casa — e o item fica apagado.
    """
    if consulta is None:
        return False
    for par in exigida.split("&"):
        chave, _, valor = par.partition("=")
        if (consulta.get(chave) or "") != valor:
            return False
    return True


def _aba_reivindica_a_tela(item, aberta, consulta) -> bool:
    """Diz se uma aba aberta (item com ``query``) é dona desta tela agora.

    Quando a consulta aponta para a aba do acervo, é ela que acende: o item que
    representa a tela inteira — Documentos — fica apagado, e as duas seções de
    administração não aparecem acesas ao mesmo tempo.
    """
    for outro in NAVIGATION:
        exigida = outro.get("query")
        if not exigida or outro is item:
            continue
        if _alcanca_a_tela(outro, aberta) and _consulta_casa(exigida, consulta):
            return True
    return False


# -- A marca do condomínio no alto do menu --------------------------------------
#
# O alto do menu diz em qual condomínio a pessoa está operando: a logo dele
# quando existe, as iniciais do nome quando não. É a mesma identidade que as
# telas mostram, resolvida pela mesma pergunta, para o shell nunca exibir a
# marca de um condomínio diferente do que está aberto.
#
# Duas coisas não acontecem aqui: não se monta endereço nem se fala com o
# armazenamento — quem guarda e assina a logo é ``apps.condominios.logo`` — e
# nada derruba a página. Sem condomínio, sem logo ou com o armazenamento fora do
# ar, a resposta é simplesmente menos: nenhuma marca, ou as iniciais, ou nada.


def marca_do_condominio(request):
    """A marca do condomínio em vista, para o alto do menu."""
    atual = _condominio_em_vista(request)
    return {
        "condominio_da_marca": atual,
        "logo_da_marca": logo.endereco(atual) if atual else "",
    }


def _condominio_em_vista(request):
    """Qual condomínio o shell mostra agora.

    Mesma regra das telas: com vários, vale o escolhido no endereço — sempre
    conferido contra a lista autorizada, nunca aceito pelo que diz —; sem
    escolha, o primeiro. Diferente das telas, nada é recusado aqui: um
    identificador estranho, ou de um condomínio sem acesso, não interrompe a
    página — apenas devolve o primeiro.
    """
    condominios = condominios_para_ver(getattr(request, "user", None))
    escolhido = request.POST.get("condominio") or request.GET.get("condominio")
    if escolhido and _eh_uuid(escolhido):
        return condominios.filter(pk=escolhido).first() or condominios.first()
    return condominios.first()


def _eh_uuid(valor) -> bool:
    """Diz se o valor recebido pode ser uma chave de registro."""
    try:
        uuid.UUID(str(valor))
    except (ValueError, TypeError, AttributeError):
        return False
    return True


# -- O limite da gravação de voz ------------------------------------------------
#
# Um recado operacional é curto. O limite que encerra a gravação sozinha chega à
# tela pelo template — o mesmo número que o servidor conhece —, para que o
# JavaScript não carregue um valor fixo que ninguém ajusta.


def configuracao_da_voz(request):
    """O limite de gravação da voz, para o controlador ler da própria tela."""
    return {
        "eithra_audio_max_segundos": getattr(
            settings, "EITHRA_AUDIO_MAX_SEGUNDOS", 90
        )
    }


# -- A caixa de perguntas ao prédio ---------------------------------------------
#
# O ícone de perguntar mora no alto do shell, em todas as telas. Ele só se
# oferece a quem responde pelo condomínio — a mesma regra do backend, perguntada
# ao domínio. O ícone não autoriza: a view é que decide.


def acesso_ao_pergunte(request):
    """Diz se o ícone de perguntar ao prédio aparece nesta sessão."""
    return {"pode_perguntar": pode_perguntar(getattr(request, "user", None))}
