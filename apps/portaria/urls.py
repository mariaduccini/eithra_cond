from django.urls import path

from . import views

app_name = "portaria"

urlpatterns = [
    # A tela da portaria: a consulta da guarita, no celular. O PORTEIRO entra
    # aqui direto; a gestão abre a mesma tela para avisar e imprimir.
    path("", views.tela, name="tela"),
    # A tela operacional (registrar chegada, Aqui agora), como sempre foi —
    # agora alcançada pelos ícones do alto da tela da portaria.
    path("painel/", views.painel, name="painel"),
    path("consultas/", views.consultas, name="consultas"),
    path("avisar/", views.avisar_a_portaria, name="avisar"),
    path("imprimir/", views.imprimir_lista, name="imprimir"),
    path("resumo/", views.resumo, name="resumo"),
    path("offline/", views.copia_para_offline, name="copia_offline"),
    path("celular/busca/", views.buscar_no_celular, name="buscar_celular"),
    path("predio-agora/", views.predio_agora, name="predio_agora"),
    path("interpretar/", views.interpretar_relato, name="interpretar"),
    path("transcrever/", views.transcrever_audio, name="transcrever"),
    path("confirmar/", views.confirmar_relato, name="confirmar"),
    path(
        "manutencao/",
        views.registrar_manutencao_do_relato,
        name="registrar_manutencao",
    ),
    path("autorizadores/", views.buscar_autorizador, name="buscar_autorizador"),
    path("busca/", views.buscar_portaria, name="buscar_portaria"),
    path(
        "unidades/<uuid:pk>/ficha/",
        views.ficha_unidade,
        name="ficha_unidade",
    ),
    path(
        "encomenda/codigo/",
        views.guardar_codigo_entrega,
        name="guardar_codigo_entrega",
    ),
    path("esperados/registrar/", views.criar_esperado, name="criar_esperado"),
    path(
        "esperados/destinatario/",
        views.destinatario_do_esperado,
        name="destinatario_do_esperado",
    ),
    path(
        "chegadas/nao-prevista/",
        views.criar_chegada_nao_prevista,
        name="criar_chegada_nao_prevista",
    ),
    path("encomenda/", views.chegou_encomenda, name="chegou_encomenda"),
    path(
        "autorizacoes/<uuid:pk>/verificar/",
        views.verificar,
        name="verificar",
    ),
    path("esperados/<uuid:pk>/chegou/", views.chegou, name="chegou"),
    path("acessos/<uuid:pk>/saiu/", views.saiu, name="saiu"),
    path("acessos/entregar/", views.entregar, name="entregar"),
    path("acessos/<uuid:pk>/avisado/", views.registrar_aviso, name="registrar_aviso"),
    path(
        "acessos/aviso/",
        views.registrar_aviso_do_servico,
        name="registrar_aviso_do_servico",
    ),
    path("etiqueta/ler/", views.ler_etiqueta, name="ler_etiqueta"),
    path("print/ler/", views.ler_print_portaria, name="ler_print_portaria"),
    path(
        "print/confirmar/",
        views.confirmar_print_portaria,
        name="confirmar_print_portaria",
    ),
    path("turno/encerrar/", views.encerrar_turno, name="encerrar_turno"),
    path("turno/ler/", views.ler_recado_do_turno, name="ler_turno"),
    path("passagens/", views.passagens_de_turno, name="passagens"),
    path(
        "pedidos-email/<uuid:pk>/confirmar/",
        views.confirmar_pedido_email,
        name="confirmar_pedido_email",
    ),
    path(
        "pedidos-email/<uuid:pk>/recusar/",
        views.recusar_pedido_email,
        name="recusar_pedido_email",
    ),
    path(
        "pedidos-email/historico/",
        views.historico_pedidos_email,
        name="historico_pedidos_email",
    ),
]
