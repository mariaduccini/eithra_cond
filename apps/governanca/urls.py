"""Endereços da governança.

Contratos, garantias e documentos são obrigações que o condomínio assumiu. Cada
um tem sua lista, e as decisões — registrar, corrigir, ativar, desativar —
chegam sempre por POST, nunca por link. Os catálogos de tipos continuam
amarrados ao domínio de governança, mas a navegação até eles agora passa pelo
agrupador ``Tipos e categorias``.
"""
from django.urls import path

from apps.governanca import views

app_name = "governanca"

urlpatterns = [
    path("vencimentos/", views.vencimentos, name="vencimentos"),
    path("assembleia/", views.tela_assembleia, name="assembleia"),
    path(
        "assembleia/levar-para-o-plano/",
        views.levar_para_o_plano,
        name="levar_para_o_plano",
    ),
    path(
        "assembleia/procuracoes/registrar/",
        views.registrar_procuracao,
        name="registrar_procuracao",
    ),
    path("assembleia/pauta/incluir/", views.criar_item_de_pauta, name="criar_item_de_pauta"),
    path("assembleia/pauta/<uuid:pk>/editar/", views.editar_item_de_pauta, name="editar_item_de_pauta"),
    path("assembleia/pauta/<uuid:pk>/alternar/", views.alternar_item_de_pauta, name="alternar_item_de_pauta"),
    path("assembleia/pauta/<uuid:pk>/mover/", views.mover_item_de_pauta, name="mover_item_de_pauta"),
    path("assembleia/obra-no-predio/", views.obra_no_predio, name="obra_no_predio"),
    path("ocorrencias/", views.tela_ocorrencias, name="ocorrencias"),
    path(
        "ocorrencias/registrar/",
        views.registrar_ocorrencia,
        name="registrar_ocorrencia",
    ),
    path(
        "ocorrencias/<uuid:pk>/aplicar/",
        views.aplicar_ocorrencia,
        name="aplicar_ocorrencia",
    ),
    path(
        "ocorrencias/<uuid:pk>/recurso/",
        views.registrar_recurso,
        name="registrar_recurso",
    ),
    path("regras/", views.regras_do_predio, name="regras_do_predio"),
    path("atas/", views.tela_atas, name="atas"),
    path("atas/importar/", views.importar_ata, name="importar_ata"),
    path("atas/registrar/", views.criar_ata, name="criar_ata"),
    path(
        "atas/importacoes/<uuid:pk>/",
        views.conferir_importacao,
        name="conferir_importacao",
    ),
    path(
        "atas/importacoes/<uuid:pk>/gravar/",
        views.gravar_importacao,
        name="gravar_importacao",
    ),
    path(
        "atas/importacoes/<uuid:pk>/descartar/",
        views.descartar_importacao,
        name="descartar_importacao",
    ),
    path("atas/<uuid:pk>/", views.conferir_ata, name="conferir_ata"),
    path(
        "atas/<uuid:pk>/conferida/",
        views.marcar_ata_conferida,
        name="marcar_ata_conferida",
    ),
    path("atas/<uuid:pk>/itens/", views.adicionar_item, name="adicionar_item"),
    path("decisoes/", views.decisoes, name="decisoes"),
    path(
        "decisoes/<uuid:pk>/concluir/",
        views.concluir_item,
        name="concluir_item",
    ),
    path(
        "decisoes/<uuid:pk>/aguardar/",
        views.aguardar_item,
        name="aguardar_item",
    ),
    path(
        "decisoes/<uuid:pk>/novidade/",
        views.contar_novidade,
        name="contar_novidade",
    ),
    path(
        "decisoes/<uuid:pk>/demanda/",
        views.criar_demanda_do_item,
        name="criar_demanda_do_item",
    ),
    path(
        "decisoes/<uuid:pk>/projeto/",
        views.ligar_item_a_projeto,
        name="ligar_item_a_projeto",
    ),
    path(
        "decisoes/<uuid:pk>/pagamentos/",
        views.ligar_pagamentos,
        name="ligar_pagamentos",
    ),
    # As propostas de uma demanda: a leitura, a comparação e a escolha de um toque.
    path(
        "propostas/demanda/<uuid:pk>/",
        views.propostas_demanda,
        name="propostas_demanda",
    ),
    path(
        "propostas/demanda/<uuid:pk>/anexar/",
        views.anexar_proposta_demanda,
        name="anexar_proposta_demanda",
    ),
    path(
        "propostas/demanda/<uuid:pk>/comparar/",
        views.comparar_propostas_demanda,
        name="comparar_propostas_demanda",
    ),
    path(
        "propostas/demanda/<uuid:pk>/<uuid:proposta_pk>/escolher/",
        views.escolher_proposta_demanda,
        name="escolher_proposta_demanda",
    ),
    path(
        "propostas/demanda/<uuid:pk>/<uuid:proposta_pk>/descartar/",
        views.descartar_proposta_demanda,
        name="descartar_proposta_demanda",
    ),
    path(
        "propostas/demanda/<uuid:pk>/<uuid:proposta_pk>/projeto/",
        views.projeto_da_proposta,
        name="projeto_da_proposta",
    ),
    path(
        "propostas/demanda/<uuid:pk>/<uuid:proposta_pk>/contratar/",
        views.contratar_proposta_demanda,
        name="contratar_proposta_demanda",
    ),
    path(
        "propostas/demanda/<uuid:pk>/aprovacao/",
        views.registrar_aprovacao_demanda,
        name="registrar_aprovacao_demanda",
    ),
    path(
        "propostas/manutencao/<uuid:pk>/anexar/",
        views.anexar_proposta_manutencao,
        name="anexar_proposta_manutencao",
    ),
    path(
        "propostas/manutencao/<uuid:pk>/comparar/",
        views.comparar_propostas_manutencao,
        name="comparar_propostas_manutencao",
    ),
    path(
        "propostas/manutencao/<uuid:pk>/<uuid:proposta_pk>/escolher/",
        views.escolher_proposta_manutencao,
        name="escolher_proposta_manutencao",
    ),
    path(
        "propostas/manutencao/<uuid:pk>/<uuid:proposta_pk>/descartar/",
        views.descartar_proposta_manutencao,
        name="descartar_proposta_manutencao",
    ),
    # P2 — "Recebi uma proposta": a proposta que chega sem destino e espera decisão.
    path("propostas/recebidas/", views.propostas_recebidas, name="propostas_recebidas"),
    path("propostas/recebidas/receber/", views.receber_proposta, name="receber_proposta"),
    path(
        "propostas/recebidas/<uuid:proposta_pk>/destinar/",
        views.destinar_proposta,
        name="destinar_proposta",
    ),
    path(
        "propostas/recebidas/<uuid:proposta_pk>/descartar/",
        views.descartar_proposta_recebida,
        name="descartar_proposta_recebida",
    ),
    path("contratos/", views.contratos, name="contratos"),
    path("contratos/registrar/", views.criar_contrato, name="criar_contrato"),
    path("contratos/<uuid:pk>/editar/", views.editar_contrato, name="editar_contrato"),
    path(
        "contratos/<uuid:pk>/alternar/",
        views.alternar_contrato,
        name="alternar_contrato",
    ),
    path("contratos/tipos/", views.tipos_de_contrato, name="tipos_de_contrato"),
    path(
        "contratos/tipos/registrar/",
        views.criar_tipo_contrato,
        name="criar_tipo_contrato",
    ),
    path(
        "contratos/tipos/<uuid:pk>/editar/",
        views.editar_tipo_contrato,
        name="editar_tipo_contrato",
    ),
    path(
        "contratos/tipos/<uuid:pk>/alternar/",
        views.alternar_tipo_contrato,
        name="alternar_tipo_contrato",
    ),
    path("garantias/", views.garantias, name="garantias"),
    path("garantias/registrar/", views.criar_garantia, name="criar_garantia"),
    path("garantias/<uuid:pk>/editar/", views.editar_garantia, name="editar_garantia"),
    path(
        "garantias/<uuid:pk>/alternar/",
        views.alternar_garantia,
        name="alternar_garantia",
    ),
    path("documentos/", views.documentos, name="documentos"),
    path("documentos/registrar/", views.criar_documento, name="criar_documento"),
    path(
        "documentos/pranchas/registrar/",
        views.criar_prancha,
        name="criar_prancha",
    ),
    path(
        "documentos/pranchas/<uuid:pk>/editar/",
        views.editar_prancha,
        name="editar_prancha",
    ),
    path(
        "documentos/pranchas/sugerir/",
        views.sugerir_equipamentos_da_prancha,
        name="sugerir_equipamentos_da_prancha",
    ),
    path(
        "documentos/ler-validade/",
        views.ler_validade_arquivo,
        name="ler_validade_arquivo",
    ),
    path(
        "documentos/<uuid:pk>/editar/",
        views.editar_documento,
        name="editar_documento",
    ),
    path(
        "documentos/<uuid:pk>/alternar/",
        views.alternar_documento,
        name="alternar_documento",
    ),
    path(
        "documentos/<uuid:pk>/abrir/",
        views.abrir_documento_tecnico,
        name="abrir_documento_tecnico",
    ),
    path(
        "documentos/<uuid:pk>/ligar/",
        views.ligar_documento_tecnico,
        name="ligar_documento_tecnico",
    ),
    path(
        "documentos/<uuid:pk>/desligar/",
        views.remover_documento_tecnico,
        name="remover_documento_tecnico",
    ),
    path(
        "documentos/<uuid:pk>/arquivos/",
        views.anexar_arquivo,
        name="anexar_arquivo",
    ),
    path("documentos/tipos/", views.tipos_de_documento, name="tipos_de_documento"),
    path(
        "documentos/tipos/registrar/",
        views.criar_tipo_documento,
        name="criar_tipo_documento",
    ),
    path(
        "documentos/tipos/<uuid:pk>/editar/",
        views.editar_tipo_documento,
        name="editar_tipo_documento",
    ),
    path(
        "documentos/tipos/<uuid:pk>/alternar/",
        views.alternar_tipo_documento,
        name="alternar_tipo_documento",
    ),
]
