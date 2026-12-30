"""Endereços das demandas operacionais.

A lista é a porta de entrada; cada demanda tem sua própria página. As ações —
registrar, editar, mudar situação, observar, anexar evidência — são decisões da
gestão e chegam sempre por POST, nunca por link. Só a leitura do arquivo de uma
evidência é um GET: ela não muda nada, apenas entrega o que já está guardado a
quem pode ver a demanda.
"""
from django.urls import path

from apps.demandas import views

app_name = "demandas"

urlpatterns = [
    path("", views.listagem, name="listagem"),
    path("registrar/", views.criar, name="criar"),
    path("transcrever/", views.transcrever_audio, name="transcrever"),
    path("concluir-em-lote/", views.concluir_em_lote, name="concluir_em_lote"),
    # O acompanhamento do morador vive fora do login: o token no endereço é a
    # credencial. A leitura é um GET livre; a resposta à avaliação chega por
    # POST e também não pede conta — é o morador quem responde.
    path(
        "acompanhar/<uuid:token>/",
        views.acompanhar_publico,
        name="acompanhar_publico",
    ),
    path("acompanhar/<uuid:token>/avaliar/", views.avaliar, name="avaliar"),
    path("<uuid:pk>/", views.detalhe, name="detalhe"),
    path("<uuid:pk>/editar/", views.editar, name="editar"),
    # A ponte com a assembleia: marcar o assunto desta demanda como sugestão
    # para o plano do condomínio. Escreve, e por isso chega por POST.
    path("<uuid:pk>/sugerir-plano/", views.sugerir_para_plano, name="sugerir_plano"),
    # Desfaz a sugestão: a demanda volta do plano à lista ativa, com registro
    # no histórico. Escreve, e por isso chega por POST.
    path(
        "<uuid:pk>/voltar-para-ativas/",
        views.voltar_para_ativas,
        name="voltar_para_ativas",
    ),
    # Ligar ou desligar a marca "fora de uso" da demanda. Escreve, e por isso
    # chega por POST.
    path(
        "<uuid:pk>/fora-de-uso/",
        views.definir_fora_de_uso,
        name="definir_fora_de_uso",
    ),
    path("<uuid:pk>/atualizar/", views.atualizar, name="atualizar"),
    path("<uuid:pk>/concluir/", views.concluir, name="concluir"),
    # Registrar, da própria demanda, a compra que ela pediu: a nota é a entrada.
    # Escreve, e por isso chega por POST.
    path(
        "<uuid:pk>/registrar-compra/",
        views.registrar_compra,
        name="registrar_compra",
    ),
    path("<uuid:pk>/situacao/", views.mudar_status, name="mudar_status"),
    # O andamento de um lugar da demanda: o ícone que percorre pendente, feito
    # e não precisou. É um POST porque move o estado de um alvo.
    path(
        "<uuid:pk>/alvo/<uuid:alvo_id>/situacao/",
        views.mudar_status_alvo,
        name="mudar_status_alvo",
    ),
    path("<uuid:pk>/responsavel/", views.mudar_responsavel, name="mudar_responsavel"),
    path("<uuid:pk>/observar/", views.observar, name="observar"),
    # O acionamento do fornecedor: o sistema prepara o link, mas só é um ato
    # quando alguém toca. O canal escolhido chega junto; o histórico é escrito
    # na mesma chamada, e o navegador só abre o link depois da confirmação.
    path("<uuid:pk>/acionar/", views.acionar, name="acionar"),
    path("<uuid:pk>/acompanhamento/", views.acompanhar, name="acompanhar"),
    # A pré-visualização da gestão: cria o acompanhamento do morador quando ele
    # ainda não existe e leva à página pública, para a gestão ver o que o morador
    # vê. É um ato da gestão, e por isso chega por POST.
    path(
        "<uuid:pk>/acompanhamento/previa/",
        views.pre_visualizar_acompanhamento,
        name="pre_visualizar_acompanhamento",
    ),
    path("<uuid:pk>/evidencia/adicionar/", views.adicionar_evidencia, name="adicionar_evidencia"),
    # O aviso ao morador ou ao grupo. Abrir o WhatsApp registra o ato na
    # demanda; gerar o card cria o comunicado rascunho e abre a tela dele. São
    # POST porque dizem que a gestão decidiu avisar — nunca que o morador leu.
    path("<uuid:pk>/avisar/morador/", views.avisar_morador, name="avisar_morador"),
    path("<uuid:pk>/avisar/grupo/", views.avisar_grupo, name="avisar_grupo"),
    path("<uuid:pk>/avisar/card/", views.gerar_card_do_aviso, name="gerar_card_do_aviso"),
    path(
        "<uuid:pk>/evidencia/<uuid:evidencia_id>/arquivo/",
        views.evidencia_arquivo,
        name="evidencia_arquivo",
    ),
    # O arquivo escolhido na etapa 1 da atualização antes de confirmar. É só
    # leitura, e só para quem o escolheu: o rascunho é trabalho em andamento.
    path(
        "<uuid:pk>/rascunho/<uuid:rascunho_id>/arquivo/",
        views.rascunho_arquivo,
        name="rascunho_arquivo",
    ),
]
