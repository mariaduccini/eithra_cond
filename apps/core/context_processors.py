"""Contexto compartilhado por todas as telas.

O menu é declarado em um único lugar. Só entra aqui o que já existe de verdade
no sistema: nada de item que leve a uma página que ainda não existe.

Cada item pode declarar para quem ele existe. Isso mantém a decisão fora dos
templates — nada de condição de papel espalhada pelas telas — e, mais
importante, o menu **não** decide acesso: ele pergunta ao domínio, com a mesma
regra que o backend usa. A proteção continua na view.

Um item pode reunir outros em ``filhos``. O grupo existe enquanto existir ao
menos um filho visível, e o destaque da tela aberta sobe do filho para o grupo.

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
from apps.core.meu_dia import pode_ver_meu_dia
from apps.core.pergunte import pode_perguntar
from apps.demandas.permissoes import pode_ver_alguma_demanda
from apps.estoque.permissoes import (
    pode_gerenciar_estoque_em_algum,
    pode_ver_compras_em_algum,
    pode_ver_estoque_em_algum,
)
from apps.governanca.permissoes import pode_ver_governanca_em_algum
from apps.inspecao.permissoes import pode_ver_inspecao_em_algum
from apps.manutencoes.permissoes import pode_ver_alguma_manutencao
from apps.portaria.permissoes import condominios_para_ver, pode_ver_portaria_em_algum
from apps.rotinas.permissoes import pode_ver_alguma_rotina
from apps.vision.permissoes import pode_ver_vision_em_algum

NAVIGATION = [
    {"label": "Painel", "view_name": "core:home", "icon": "bx-home"},
    {
        # O que a pessoa precisa fazer hoje, antes de tudo: é a pergunta que a
        # operação faz ao abrir o sistema. Só quem conduz o dia a enxerga — a
        # supervisão e quem executa. A gestão continua pelo painel e pela
        # decisão; o morador não entra aqui. O menu não autoriza: a view decide.
        "label": "Meu dia",
        "view_name": "core:meu_dia",
        "icon": "bx-sun",
        "visivel_para": pode_ver_meu_dia,
    },
    {
        # O prédio inteiro num desenho só: onde há pendência e o que há em cada
        # nível. É a leitura de quem responde pelo condomínio — o mesmo recorte
        # dos cadastros, em leitura para a supervisão. O menu não autoriza: a
        # view é que decide.
        "label": "Prédio",
        "view_name": "core:predio",
        "icon": "bx-buildings",
        "visivel_para": pode_ver_cadastros_em_algum,
    },
    {
        "label": "Portaria",
        "view_name": "portaria:painel",
        "icon": "bx-door-open",
        "visivel_para": pode_ver_portaria_em_algum,
        # O módulo inteiro acende: o item não some ao abrir uma tela de dentro
        # dele (passagens de turno, por exemplo). O menu não autoriza — a view
        # é que decide.
        "active_prefixes": ("portaria:",),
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
    },
    {
        "label": "Demandas",
        "view_name": "demandas:listagem",
        "icon": "bx-list-check",
        # Módulo de acompanhamento operacional: quem vê a demanda em algum
        # condomínio enxerga o item. O menu não autoriza — a view é que decide.
        "visivel_para": pode_ver_alguma_demanda,
        "active_prefixes": ("demandas:",),
    },
    {
        "label": "Manutenções",
        "view_name": "manutencoes:listagem",
        "icon": "bx-wrench",
        # Módulo de quem executa e acompanha o serviço: quem vê a manutenção em
        # algum condomínio enxerga o item. O menu não autoriza — a view decide.
        "visivel_para": pode_ver_alguma_manutencao,
        "active_prefixes": ("manutencoes:",),
    },
    {
        # A obra tocada aos poucos — o AVCB, a troca de bombas, a reforma do
        # hall. Entra ao lado do dia a dia da operação, porque é o que a gestão
        # acompanha com prazos, valores e entregas. O menu não autoriza — a view
        # é que decide.
        "label": "Projetos",
        "view_name": "projetos:lista",
        "icon": "bx-briefcase-alt-2",
        "visivel_para": pode_ver_governanca_em_algum,
        # A obra tem uma tela de detalhe por projeto: o item precisa acender
        # nela, e não só na lista.
        "active_prefixes": ("projetos:",),
    },
    {
        # O que a assembleia decide e o que vem dela: a tela da reunião, as
        # atas, e o que vence (contratos, garantias, documentos). Saiu de
        # Cadastros, onde ninguém procurava. O menu não autoriza: a view decide.
        "label": "Governança",
        "icon": "bx-group",
        "visivel_para": pode_ver_governanca_em_algum,
        # O grupo acende enquanto qualquer tela dele está aberta — inclusive as
        # de dentro (editar um contrato, por exemplo), para a seção não apagar
        # ao sair da lista. Quem acende por dentro é o filho; o grupo acompanha.
        "active_prefixes": ("governanca:",),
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
                # Tudo o que vence — contrato, garantia e documento — numa
                # porta só, antes das listas próprias de cada um: é a pergunta
                # que a gestão faz primeiro, e a resposta não distingue origem.
                "label": "Vencimentos",
                "view_name": "governanca:vencimentos",
                "icon": "bx-calendar-exclamation",
                "visivel_para": pode_ver_governanca_em_algum,
            },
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
                },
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
            {
                # As regras do prédio em linguagem simples, cada uma com o
                # artigo. É leitura institucional, sem dado de morador.
                "label": "Regras do prédio",
                "view_name": "governanca:regras_do_predio",
                "icon": "bx-book-open",
                "visivel_para": pode_ver_governanca_em_algum,
            },
        ],
    },
    {
        "label": "Comunicação",
        "view_name": "comunicacao:listagem",
        "icon": "bx-megaphone",
        # Capacidade transversal: o comunicado nasce de uma demanda, de uma
        # manutenção ou de nada. Quem acompanha a comunicação em algum
        # condomínio enxerga o item. O menu não autoriza — a view é que decide.
        "visivel_para": pode_ver_comunicacao_em_algum,
        "active_prefixes": ("comunicacao:",),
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
    },
    {
        "label": "Estoque",
        "view_name": "estoque:itens",
        "icon": "bx-package",
        # Quem responde pelo condomínio, supervisiona ou executa a manutenção
        # enxerga o estoque — a operação entra para retirar material do serviço
        # que assume. O menu não autoriza: a view é que decide.
        "visivel_para": pode_ver_estoque_em_algum,
        # O módulo de itens acende também nas telas de dentro (detalhe, retirada,
        # movimentação). Os nomes são listados um a um porque a Contagem — que
        # também vive no namespace ``estoque:`` — tem item próprio no menu, e um
        # prefixo largo acenderia os dois ao mesmo tempo.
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
        ),
    },
    {
        # A contagem fica ao lado do Estoque: é por ela que o saldo de verdade
        # entra, corrigindo o que o sistema acha que há. Só quem opera o estoque
        # a enxerga — a operação retira material, não ajusta saldo.
        "label": "Contagem do estoque",
        "view_name": "estoque:contagem",
        "icon": "bx-clipboard",
        "visivel_para": pode_gerenciar_estoque_em_algum,
    },
    {
        "label": "Compras",
        "view_name": "compras:listagem",
        "icon": "bx-cart",
        # Compras são de quem responde pela gestão. A operação não entra nesta
        # fase, e por isso não recebe o item. O menu não autoriza: a view decide.
        "visivel_para": pode_ver_compras_em_algum,
        "active_prefixes": ("compras:",),
    },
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
    {
        "label": "Balanços",
        "view_name": "balancos:importacoes",
        "icon": "bx-wallet",
        # Módulo administrativo: só quem responde pelo documento. O morador
        # terá uma experiência própria de balanços publicados, em outra fase —
        # esta rota não é dele e não deve ser oferecida a ele.
        "visivel_para": pode_importar_em_algum_condominio,
        "active_prefixes": ("balancos:",),
    },
    {
        # A conferência do prédio pelas fichas: o que está vencido, sem
        # documento, sem preventiva ou parado. É leitura de gestão — quem
        # responde pelo condomínio e quem supervisiona. O menu não autoriza: a
        # view é que decide.
        "label": "Gestão",
        "icon": "bx-slider-alt",
        "visivel_para": pode_ver_inspecao_em_algum,
        "active_prefixes": ("inspecao:",),
        "filhos": [
            {
                "label": "Inspetor do prédio",
                "view_name": "inspecao:painel",
                "icon": "bx-search-alt",
            },
        ],
    },
]


def navigation(request):
    """Disponibiliza apenas os itens de menu que fazem sentido para quem está vendo."""
    usuario = getattr(request, "user", None)
    aberta = getattr(getattr(request, "resolver_match", None), "view_name", None)
    # O mesmo grupo e vários de seus filhos perguntam a mesma coisa ao domínio
    # (por exemplo, "Governança" aparece para quem vê governança em algum
    # condomínio). A resposta vale para a requisição inteira: o menu pergunta
    # uma vez por regra, não uma vez por item.
    respondidas = {}
    itens = [
        _preparar(item, usuario, aberta, respondidas)
        for item in NAVIGATION
        if _aparece_para(item, usuario, respondidas)
    ]
    return {"navigation": itens}


def _preparar(item, usuario, aberta, respondidas):
    """Copia o item com os filhos visíveis e marca o que corresponde à tela aberta.

    A cópia existe para que o destaque de hoje não fique gravado no menu de
    amanhã: ``NAVIGATION`` é declarado uma vez e compartilhado por todas as
    requisições.
    """
    filhos = [
        {**filho, "ativo": _esta_ativo(filho, aberta)}
        for filho in item.get("filhos", ())
        if _aparece_para(filho, usuario, respondidas)
    ]
    ativo = _esta_ativo(item, aberta) or any(filho["ativo"] for filho in filhos)
    return {**item, "filhos": filhos, "ativo": ativo}


def _aparece_para(item, usuario, respondidas) -> bool:
    """Item sem exigência aparece sempre; com exigência, quem responde é o domínio."""
    exigencia = item.get("visivel_para")
    if exigencia is None:
        return True
    if exigencia not in respondidas:
        respondidas[exigencia] = bool(exigencia(usuario))
    return respondidas[exigencia]


def _esta_ativo(item, aberta) -> bool:
    """Diz se o item corresponde a esta tela aberta.

    Alguns itens de navegação representam um contexto maior que uma única rota.
    A pergunta continua simples: a tela em vista pertence a este contexto?
    """
    if not aberta:
        return False
    if item.get("view_name") == aberta:
        return True
    if aberta in item.get("active_view_names", ()):
        return True
    return any(aberta.startswith(prefixo) for prefixo in item.get("active_prefixes", ()))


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
