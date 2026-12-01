"""Endereços do Eithra Vision."""
from django.urls import path

from . import views

app_name = "vision"

urlpatterns = [
    path("", views.cameras, name="cameras"),
    path("visao-geral/", views.visao_geral, name="visao_geral"),
    path("indicadores/", views.indicadores, name="indicadores"),
    path("historico/", views.historico, name="historico"),
    path("atencao/", views.atencao, name="atencao"),
    path("cameras/<uuid:pk>/local/", views.definir_local, name="definir_local"),
    path("cameras/<uuid:pk>/critica/", views.alternar_critica, name="alternar_critica"),
    path(
        "cameras/<uuid:pk>/configuracao/",
        views.configurar_camera,
        name="configurar_camera",
    ),
    path("eventos/<uuid:pk>/confirmar/", views.confirmar_evento, name="confirmar_evento"),
    path("eventos/<uuid:pk>/descartar/", views.descartar_evento, name="descartar_evento"),
    path("regras/", views.regras, name="regras"),
    path("regras/salvar/", views.salvar_regra, name="salvar_regra"),
    path("regras/<uuid:pk>/salvar/", views.salvar_regra, name="editar_regra"),
    path("regras/<uuid:pk>/alternar/", views.alternar_regra, name="alternar_regra"),
]
