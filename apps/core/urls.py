"""Endereços do núcleo."""
from django.urls import path

from apps.core import views
from apps.core.saude import saude

app_name = "core"

urlpatterns = [
    path("", views.home, name="home"),
    # O endereço de saúde fica na raiz e sem exigir entrada: quem confere se o
    # Eithra subiu — o túnel, o monitor, a própria Maria — não tem sessão.
    path("saude/", saude, name="saude"),
    path("meu-dia/", views.meu_dia, name="meu_dia"),
    # A prévia, na tela, do resumo que a síndica e a supervisão recebem por
    # e-mail: o mesmo conteúdo, lido pela mesma regra.
    path("meu-dia/resumo/", views.resumo_da_manha, name="resumo_da_manha"),
    path("predio/", views.predio, name="predio"),
    # O estado das tarefas agendadas: a síndica confere se o sistema está
    # rodando. Só a gestão do condomínio entra.
    path("predio/automacoes/", views.automacoes, name="automacoes"),
    # A pergunta em voz ou texto, respondida pelas consultas do próprio sistema —
    # a IA local só escolhe qual consulta roda. A fala é transcrita pela mesma
    # porta de áudio das outras telas.
    path("pergunte/", views.pergunte, name="pergunte"),
    path("pergunte/transcrever/", views.pergunte_transcrever, name="pergunte_transcrever"),
    path("transparencia/<uuid:pk>/", views.transparencia, name="transparencia"),
    # A caixa de entrada do e-mail: a fila do que chegou e espera a decisão da
    # gestão. A decisão em si continua na tela de sempre.
    path("caixa-de-entrada/", views.caixa_de_entrada, name="caixa_entrada"),
    path("decisoes/<uuid:pk>/", views.confirmacao, name="confirmacao"),
    path("decisoes/<uuid:pk>/confirmar/", views.confirmar, name="confirmar"),
    path(
        "acompanhamento/<str:origem>/<uuid:pk>/",
        views.acompanhamento,
        name="acompanhamento",
    ),
    path(
        "acompanhamento/<str:origem>/<uuid:pk>/gesto/",
        views.acompanhar,
        name="acompanhar",
    ),
]
