"""Endereços dos projetos.

O projeto é a obra tocada aos poucos, e não vive sob o prefixo da governança:
entra pela raiz do sistema, em ``/projetos/``, porque é a obra que a gestão
acompanha, e não um cadastro de obrigação com prazo. As decisões — a entrega
que anda, o valor que se corrige, a demanda que abre — chegam sempre por POST.
"""
from django.urls import path

from apps.governanca import views

app_name = "projetos"

urlpatterns = [
    path("", views.projetos, name="lista"),
    path("criar/", views.criar_projeto, name="criar"),
    path("transcrever/", views.transcrever_audio, name="transcrever"),
    path("<uuid:pk>/", views.projeto, name="detalhe"),
    path("<uuid:pk>/editar/", views.editar_projeto, name="editar"),
    path("<uuid:pk>/concluir/", views.concluir_projeto, name="concluir"),
    path("<uuid:pk>/cancelar/", views.cancelar_projeto, name="cancelar"),
    path("<uuid:pk>/reabrir/", views.reabrir_projeto, name="reabrir"),
    path("<uuid:pk>/juntar/", views.juntar_projetos, name="juntar"),
    path("<uuid:pk>/etapas/", views.criar_etapa, name="criar_etapa"),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/entregas/",
        views.criar_entrega,
        name="criar_entrega",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/nome/",
        views.renomear_item,
        name="renomear_item",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/avancar/",
        views.avancar_item,
        name="avancar_item",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/cancelar/",
        views.cancelar_item,
        name="cancelar_item",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/valores/",
        views.editar_valores_item,
        name="editar_valores_item",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/demanda/",
        views.abrir_demanda,
        name="abrir_demanda",
    ),
    # As propostas da entrega: a leitura, a comparação e a escolha de um toque.
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/propostas/",
        views.propostas_item,
        name="propostas_item",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/propostas/anexar/",
        views.anexar_proposta,
        name="anexar_proposta",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/propostas/comparar/",
        views.comparar_propostas,
        name="comparar_propostas",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/propostas/<uuid:proposta_pk>/escolher/",
        views.escolher_proposta,
        name="escolher_proposta",
    ),
    path(
        "<uuid:pk>/itens/<uuid:item_pk>/propostas/<uuid:proposta_pk>/descartar/",
        views.descartar_proposta,
        name="descartar_proposta",
    ),
]
