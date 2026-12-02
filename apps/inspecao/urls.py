"""Endereços do Inspetor do prédio.

A tela é uma só — a conferência do condomínio em vista — e as decisões chegam
sempre por POST: rodar a inspeção, marcar um achado como "não se aplica" e abrir
a demanda de um achado. Nenhuma delas passa por link, para que um clique
acidental não decida nada.
"""
from django.urls import path

from . import views

app_name = "inspecao"

urlpatterns = [
    path("", views.painel, name="painel"),
    path("inspecionar/", views.inspecionar_agora, name="inspecionar"),
    path(
        "<uuid:pk>/nao-se-aplica/",
        views.nao_se_aplica,
        name="nao_se_aplica",
    ),
    path("<uuid:pk>/demanda/", views.abrir_demanda, name="abrir_demanda"),
]
