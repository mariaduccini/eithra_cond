"""Endereços do Eithra Vision."""
from django.urls import path

from . import views

app_name = "vision"

urlpatterns = [
    path("", views.cameras, name="cameras"),
    path("cameras/<uuid:pk>/local/", views.definir_local, name="definir_local"),
    path("cameras/<uuid:pk>/critica/", views.alternar_critica, name="alternar_critica"),
]
