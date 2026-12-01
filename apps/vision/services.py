"""O que o Eithra Vision faz: prepara os tipos, descobre canais e checa a imagem.

Nenhuma regra aqui abre a câmera por conta própria: quem fala com a rede é
:mod:`apps.vision.captura`. Este módulo decide sobre o resultado dessa leitura —
o estado, as falhas seguidas, quando incomodar a gestão com uma demanda e quando
silenciar porque a imagem voltou.

A decisão desta fase é só de disponibilidade. Não há IA: a pergunta é "a imagem
está chegando?", e as três maneiras de não (sem imagem, imagem congelada, sem
conexão) pedem ações diferentes de quem olha a tela — por isso o estado guarda
qual delas foi.

O aviso nasce pelo caminho de sempre — ``criar_demanda``, do módulo de demandas
—, assinado pelo ator automático. Nada de demanda paralela: o Vision é um autor
a mais do mesmo fluxo, não um fluxo novo.
"""
import os
from datetime import timedelta

from django.utils import timezone

from apps.cadastros.models import Equipamento, LocalOperacional, TipoEquipamento
from apps.condominios.constants import Papel
from apps.condominios.models import AcessoUsuarioCondominio
from apps.core.automacao import ErroDeAutomacao, resolver_ator_automatico
from apps.demandas.constants import OrigemDemanda, PrioridadeDemanda
from apps.demandas.services import criar_demanda, registrar_observacao

from . import captura, configuracao, deteccao, eventos, fontes
from . import log as vision_log
from .analise import classificar_quadro, quadros_parecidos, resumo_do_quadro, uniforme
from .constants import (
    CHECAGENS_PARA_CONGELADO,
    NOME_TIPO_CAMERA,
    NOME_TIPO_GRAVADOR,
    EstadoCamera,
    EstadoGravador,
)
from .models import ConfiguracaoCamera, ConfiguracaoGravador, EventoDeDisponibilidade
from .seguranca import sem_credencial


class ErroDeVision(Exception):
    """Uma operação do Vision não pôde ser concluída."""


# ---------------------------------------------------------------------------
# Preparação: tipos de equipamento e o cadastro do gravador
# ---------------------------------------------------------------------------


def preparar_tipos(condominio, *, criado_por=None) -> list[TipoEquipamento]:
    """Garante os tipos "Gravador (DVR)" e "Câmera" neste condomínio.

    Os tipos nascem aqui, por comando, e nunca por migração de dados: o nome é
    do condomínio, e criá-lo no banco inteiro seria decidir por quem não pediu.
    Idempotente — rodar de novo não duplica.
    """
    criados = []
    for nome in (NOME_TIPO_GRAVADOR, NOME_TIPO_CAMERA):
        if TipoEquipamento.objects.filter(
            condominio=condominio, nome__iexact=nome
        ).exists():
            continue
        criados.append(
            TipoEquipamento.objects.create(
                condominio=condominio, nome=nome, criado_por=criado_por
            )
        )
    return criados


def _tipo(condominio, nome) -> TipoEquipamento:
    """O tipo pedido, criando-o se ainda não existir. Usado pela descoberta."""
    tipo = TipoEquipamento.objects.filter(
        condominio=condominio, nome__iexact=nome
    ).first()
    if tipo is None:
        tipo = TipoEquipamento.objects.create(condominio=condominio, nome=nome)
    return tipo


def garantir_gravador(
    condominio,
    *,
    nome: str,
    host: str,
    porta_rtsp: int = 554,
    variavel_usuario: str = "",
    variavel_senha: str = "",
    max_canais: int = 16,
    criado_por=None,
) -> ConfiguracaoGravador:
    """Garante o Equipamento do gravador e a configuração de acesso a ele.

    Idempotente: rodar de novo atualiza o endereço e as variáveis, sem criar um
    segundo gravador nem um segundo Equipamento. A senha em si nunca entra aqui
    — só o nome da variável que a guarda.
    """
    tipo = _tipo(condominio, NOME_TIPO_GRAVADOR)
    equipamento, _ = Equipamento.objects.get_or_create(
        condominio=condominio,
        nome=nome,
        local=None,
        defaults={"tipo_equipamento": tipo, "criado_por": criado_por},
    )
    gravador, _ = ConfiguracaoGravador.objects.update_or_create(
        equipamento=equipamento,
        defaults={
            "host": host,
            "porta_rtsp": porta_rtsp,
            "variavel_usuario": variavel_usuario,
            "variavel_senha": variavel_senha,
            "max_canais": max_canais,
        },
    )
    return gravador


# ---------------------------------------------------------------------------
# Credenciais: só o nome no banco, só o valor em memória
# ---------------------------------------------------------------------------


def credenciais(gravador) -> tuple[str, str]:
    """Lê usuário e senha do ambiente pelos nomes guardados na configuração.

    O banco guarda o **nome** da variável (``EITHRA_DVR01_SENHA``); o valor mora
    só no ``.env.local`` e nunca é persistido. É o que mantém a senha fora de
    backup, consulta e histórico.
    """
    return _valor_da_variavel(gravador.variavel_usuario), _valor_da_variavel(
        gravador.variavel_senha
    )


def _valor_da_variavel(nome: str) -> str:
    return os.environ.get(nome, "") if nome else ""


# ---------------------------------------------------------------------------
# Descoberta de canais
# ---------------------------------------------------------------------------


def descobrir_canais(gravador, *, ate: int | None = None) -> list[dict]:
    """Procura câmeras nos canais do gravador, um de cada vez.

    Confere a porta antes de qualquer RTSP: sem resposta na 554, nem se tenta
    abrir canal. Cada canal é aberto, lido (um quadro) e fechado — nunca dois ao
    mesmo tempo, para não sobrecarregar o gravador. O canal que entrega imagem
    ganha Equipamento e configuração; rodar de novo não duplica.

    Devolve uma linha por canal: ``{"canal", "tem_imagem", "resolucao"}``.
    """
    limite = gravador.max_canais if ate is None else min(ate, gravador.max_canais)
    if not captura.porta_aberta(gravador.host, gravador.porta_rtsp, configuracao.timeout_tcp()):
        raise ErroDeVision(
            f"O gravador {gravador.nome} não respondeu em "
            f"{gravador.host}:{gravador.porta_rtsp}."
        )

    linhas = []
    for canal in range(1, limite + 1):
        with fontes.abrir_fonte(gravador, canal, 1) as fonte:
            leitura = fonte.ler_quadro()
        if leitura.recusada:
            gravador.estado = EstadoGravador.CREDENCIAL_RECUSADA
            gravador.ultima_checagem = timezone.now()
            gravador.save(update_fields=["estado", "ultima_checagem", "atualizado_em"])
            raise ErroDeVision(
                f"O gravador {gravador.nome} recusou a credencial. Confira as "
                "variáveis de usuário e senha no .env.local."
            )

        tem_imagem = leitura.tem_imagem and not uniforme(leitura.quadro)
        resolucao = ""
        if leitura.tem_imagem:
            altura, largura = leitura.quadro.shape[0], leitura.quadro.shape[1]
            resolucao = f"{largura}x{altura}"
        if tem_imagem:
            _garantir_camera(gravador, canal)
        linhas.append(
            {"canal": canal, "tem_imagem": tem_imagem, "resolucao": resolucao}
        )
    return linhas


def _garantir_camera(gravador, canal) -> tuple[ConfiguracaoCamera, bool]:
    """Garante a câmera do canal. Devolve a configuração e se acabou de nascer."""
    existente = ConfiguracaoCamera.objects.filter(
        gravador=gravador, canal=canal
    ).first()
    if existente is not None:
        return existente, False

    tipo = _tipo(gravador.condominio, NOME_TIPO_CAMERA)
    equipamento = Equipamento.objects.create(
        condominio=gravador.condominio,
        nome=f"{gravador.nome} · canal {canal}",
        tipo_equipamento=tipo,
        local=None,
    )
    return (
        ConfiguracaoCamera.objects.create(
            equipamento=equipamento, gravador=gravador, canal=canal
        ),
        True,
    )


# ---------------------------------------------------------------------------
# Checagem de disponibilidade
# ---------------------------------------------------------------------------


def preparar_resumo_do_quadro(quadro) -> dict:
    """Resumo numérico do quadro — o que sobrevive, no lugar da imagem."""
    return resumo_do_quadro(quadro)


def checar_todos(*, prazo=None) -> list[ConfiguracaoGravador]:
    """Checa os gravadores ativos, um de cada vez, respeitando a próxima vez.

    Um gravador que falhou é reexaminado com intervalo maior — não faz sentido
    bater na mesma porta a cada dez minutos se ela está fechada. Quem está bem
    volta no ritmo normal.

    A rodada inteira respeita um teto de duração (``limite_rodada_segundos``):
    vencido o prazo, o que faltou fica para a próxima. Sem esse teto, muitos
    gravadores lentos fariam a rodada encostar na seguinte e a trava recusaria
    a segunda — perdendo a checagem. Melhor uma rodada parcial que nenhuma.
    """
    agora = timezone.now()
    if prazo is None:
        prazo = agora + timedelta(seconds=configuracao.limite_rodada_segundos())
    gravadores = list(
        ConfiguracaoGravador.objects.filter(ativo=True)
        .select_related("equipamento")
        .order_by("equipamento__nome")
    )
    for gravador in gravadores:
        if gravador.proxima_checagem_em and gravador.proxima_checagem_em > agora:
            continue
        if _prazo_vencido(prazo):
            vision_log.registrar("rodada_interrompida", motivo="limite_de_duracao")
            break
        checar_gravador(gravador, prazo=prazo)
    return gravadores


def _prazo_vencido(prazo) -> bool:
    """Se a rodada já passou do tempo máximo que pode durar."""
    return prazo is not None and timezone.now() >= prazo


def checar_gravador(gravador, *, prazo=None) -> None:
    """Checa um gravador e suas câmeras, uma de cada vez.

    Primeiro a porta: sem resposta, o gravador fica sem conexão e **todas** as
    câmeras também, sem abrir um único RTSP — não faz sentido tentar imagem de
    quem não está na rede. Com resposta, cada câmera ativa é aberta, lida e
    fechada, uma por vez. A rodada para se o prazo vencer no meio.
    """
    agora = timezone.now()
    anterior = gravador.estado
    gravador.ultima_checagem = agora

    if not captura.porta_aberta(
        gravador.host, gravador.porta_rtsp, configuracao.timeout_tcp()
    ):
        _marcar_gravador_sem_conexao(gravador, agora, anterior)
        for camera in _cameras_ativas(gravador):
            _marcar_camera_sem_conexao(camera, agora)
        _reagendar(gravador, agora)
        return

    _retomar_gravador(gravador, agora, anterior)

    for camera in _cameras_ativas(gravador):
        if _prazo_vencido(prazo):
            vision_log.registrar("rodada_interrompida", motivo="limite_de_duracao")
            break
        recusou = _checar_camera(camera, gravador, agora)
        if recusou:
            # Sem credencial válida não se insiste nesse gravador nesta rodada:
            # tentar de novo só repetiria a senha que já foi recusada.
            _reagendar(gravador, agora)
            return
    _reagendar(gravador, agora)


def _cameras_ativas(gravador, *, agora=None):
    """As câmeras que a checagem deve olhar agora.

    Ficam de fora a câmera desativada, a que teve o monitoramento desligado e a
    que está dentro da janela de manutenção programada — some da rodada sem
    apagar o cadastro, e volta sozinha quando o horário passa.
    """
    agora = agora or timezone.now()
    cameras = gravador.cameras.filter(ativa=True, monitoramento_ativo=True)
    return [
        camera
        for camera in cameras.order_by("canal")
        if camera.manutencao_ate is None or camera.manutencao_ate <= agora
    ]


def _marcar_gravador_sem_conexao(gravador, agora, anterior) -> None:
    gravador.estado = EstadoGravador.SEM_CONEXAO
    gravador.falhas_seguidas += 1
    gravador.ultima_falha_em = agora
    gravador.save(
        update_fields=[
            "estado",
            "falhas_seguidas",
            "ultima_falha_em",
            "ultima_checagem",
            "atualizado_em",
        ]
    )
    _registrar_disponibilidade(
        condominio=gravador.condominio,
        gravador=gravador,
        anterior=anterior,
        novo=gravador.estado,
        descricao="O gravador parou de responder.",
    )
    vision_log.registrar(
        "gravador_sem_conexao",
        gravador=gravador.nome,
        host=gravador.host,
        falhas=gravador.falhas_seguidas,
    )
    if gravador.falhas_seguidas >= configuracao.falhas_para_aviso():
        _avisar_em_seguranca(_avisar_gravador, gravador)


def _retomar_gravador(gravador, agora, anterior) -> None:
    """O gravador respondeu: volta a ok e, se havia aviso, registra que voltou."""
    tinha_aviso = gravador.demanda_aberta_id is not None
    gravador.estado = EstadoGravador.OK
    gravador.falhas_seguidas = 0
    if anterior != EstadoGravador.OK:
        gravador.ultima_recuperacao_em = agora
    gravador.save(
        update_fields=[
            "estado",
            "falhas_seguidas",
            "ultima_recuperacao_em",
            "ultima_checagem",
            "atualizado_em",
        ]
    )
    _registrar_disponibilidade(
        condominio=gravador.condominio,
        gravador=gravador,
        anterior=anterior,
        novo=gravador.estado,
        descricao="O gravador voltou a responder.",
    )
    if tinha_aviso:
        _encerrar_aviso(
            gravador, "DVR voltou a responder em {quando}", campo="demanda_aberta"
        )


def _marcar_camera_sem_conexao(camera, agora) -> None:
    """Marca a câmera sem conexão quando o gravador inteiro está fora.

    Não abre aviso próprio: o gravador já responde por esta queda, e uma
    demanda por câmera encheria a gestão de avisos da mesma causa.
    """
    anterior = camera.estado
    camera.estado = EstadoCamera.SEM_CONEXAO
    camera.falhas_seguidas += 1
    camera.ultima_falha_em = agora
    camera.iguais_seguidas = 0
    camera.congelado_desde = None
    camera.degradada_desde = None
    camera.quadro_anterior = None
    camera.ultima_checagem = agora
    _agendar_proxima(camera, agora)
    camera.save(
        update_fields=[
            "estado",
            "falhas_seguidas",
            "ultima_falha_em",
            "iguais_seguidas",
            "congelado_desde",
            "degradada_desde",
            "quadro_anterior",
            "ultima_checagem",
            "proxima_checagem_em",
            "atualizado_em",
        ]
    )
    _registrar_disponibilidade(
        condominio=camera.condominio,
        camera=camera,
        anterior=anterior,
        novo=camera.estado,
        descricao="O gravador do canal está fora; a câmera ficou sem conexão.",
    )


def _checar_camera(camera, gravador, agora) -> bool:
    """Checa uma câmera. Devolve True quando a credencial foi recusada."""
    with fontes.abrir_fonte(
        gravador,
        camera.canal,
        camera.subtype,
        timeout_ms=configuracao.timeout_da_camera(camera),
    ) as fonte:
        leitura = fonte.ler_quadro()
    camera.ultima_checagem = agora

    if leitura.recusada:
        gravador.estado = EstadoGravador.CREDENCIAL_RECUSADA
        gravador.ultima_checagem = agora
        gravador.save(
            update_fields=["estado", "ultima_checagem", "atualizado_em"]
        )
        vision_log.registrar("credencial_recusada", gravador=gravador.nome)
        _registrar_problema(camera, EstadoCamera.SEM_CONEXAO, agora)
        return True

    perfil = classificar_quadro(leitura.quadro)
    if not leitura.tem_imagem or perfil["uniforme"]:
        _registrar_problema(camera, EstadoCamera.SEM_IMAGEM, agora)
        return False

    resumo = preparar_resumo_do_quadro(leitura.quadro)
    _registrar_imagem(camera, resumo, agora, perfil)
    _analisar(camera, leitura.quadro, agora)
    return False


def _analisar(camera, quadro, agora) -> None:
    """Roda a análise local, se a câmera permitir. Nunca derruba a rodada.

    A análise é uma fronteira com biblioteca externa: se ela falhar, a leitura
    de disponibilidade — que é o essencial — já aconteceu e não se perde.
    """
    if not camera.analise_habilitada or not camera.finalidade:
        # Sem finalidade cadastrada a câmera não participa da análise: o Vision
        # só olha conteúdo onde a operação disse para que a câmera serve.
        return
    try:
        vistas = deteccao.analisar_quadro(quadro, regiao=camera.regiao_de_interesse)
        eventos.avaliar_deteccoes(camera, vistas, agora=agora)
    except Exception as erro:  # noqa: BLE001 - fronteira com o detector
        vision_log.registrar(
            "analise_falhou", camera=str(camera.pk), erro=type(erro).__name__
        )


def _registrar_problema(camera, estado, agora) -> None:
    """A câmera não entregou imagem utilizável: conta a falha e avisa no limite."""
    anterior = camera.estado
    camera.estado = estado
    camera.falhas_seguidas += 1
    camera.ultima_falha_em = agora
    camera.iguais_seguidas = 0
    camera.congelado_desde = None
    camera.degradada_desde = None
    camera.quadro_anterior = None
    _agendar_proxima(camera, agora)
    camera.save(
        update_fields=[
            "estado",
            "falhas_seguidas",
            "ultima_falha_em",
            "iguais_seguidas",
            "congelado_desde",
            "degradada_desde",
            "quadro_anterior",
            "ultima_checagem",
            "proxima_checagem_em",
            "atualizado_em",
        ]
    )
    _registrar_disponibilidade(
        condominio=camera.condominio,
        camera=camera,
        anterior=anterior,
        novo=camera.estado,
        descricao="A câmera não entregou imagem utilizável.",
    )
    if camera.falhas_seguidas >= configuracao.falhas_para_aviso():
        _avisar_em_seguranca(_avisar_camera, camera)


def _registrar_imagem(camera, resumo, agora, perfil=None) -> None:
    """A câmera entregou imagem: decide entre ok, suspeita, congelada e degradada.

    O congelamento tem **dois degraus**. Repetir o mesmo quadro por alguns
    minutos é só **suspeita** — uma cena parada (garagem vazia, elevador) se
    parece com isso, e não dá para afirmar falha sem evidência. Só quando a
    repetição dura o mínimo configurado o Vision **afirma** congelamento. Nunca
    se declara diagnóstico que a evidência não sustenta.

    "Degradada" é a imagem muito escura ou muito clara: chegou, mas não está
    boa. Por padrão não vira demanda — pode ser a cena (madrugada, farol) e não
    o equipamento —; a política para escalar isso é configurável e nasce
    desligada. O que se guarda é só o resumo numérico — a comparação nunca
    precisa da imagem.
    """
    perfil = perfil or {"uniforme": False, "escuro": False, "claro": False}
    anterior = camera.estado
    parecido = quadros_parecidos(camera.quadro_anterior, resumo)
    if parecido:
        camera.iguais_seguidas += 1
        if camera.congelado_desde is None:
            camera.congelado_desde = agora
    else:
        camera.iguais_seguidas = 0
        camera.congelado_desde = None
    camera.quadro_anterior = resumo
    camera.ultima_imagem_ok_em = agora

    parado_ha = 0.0
    if camera.congelado_desde is not None:
        parado_ha = (agora - camera.congelado_desde).total_seconds()

    campos = [
        "estado",
        "falhas_seguidas",
        "ultima_falha_em",
        "ultima_recuperacao_em",
        "iguais_seguidas",
        "congelado_desde",
        "degradada_desde",
        "quadro_anterior",
        "ultima_imagem_ok_em",
        "ultima_checagem",
        "proxima_checagem_em",
        "atualizado_em",
    ]

    repetiu = camera.iguais_seguidas >= CHECAGENS_PARA_CONGELADO
    congelado_ha_tempo = parado_ha >= configuracao.congelado_minimo_min() * 60
    suspeita_ha_tempo = parado_ha >= configuracao.suspeita_congelado_min() * 60

    if repetiu and congelado_ha_tempo:
        camera.estado = EstadoCamera.IMAGEM_CONGELADA
        camera.falhas_seguidas += 1
        camera.ultima_falha_em = agora
        camera.degradada_desde = None
        _agendar_proxima(camera, agora)
        camera.save(update_fields=campos)
        _registrar_disponibilidade(
            condominio=camera.condominio,
            camera=camera,
            anterior=anterior,
            novo=camera.estado,
            descricao=(
                f"A imagem não muda há cerca de {configuracao.congelado_minimo_min()} "
                "minutos. Causa provável: fluxo do canal travado — a confirmar."
            ),
        )
        if camera.falhas_seguidas >= configuracao.falhas_para_aviso():
            _avisar_em_seguranca(_avisar_camera, camera)
        return

    if repetiu and suspeita_ha_tempo:
        # Repetição dentro da janela, mas ainda sem duração que confirme: declara
        # suspeita. Não conta falha nem incomoda a gestão.
        camera.estado = EstadoCamera.SUSPEITA_CONGELADO
        camera.falhas_seguidas = 0
        camera.degradada_desde = None
        _agendar_proxima(camera, agora)
        camera.save(update_fields=campos)
        _registrar_disponibilidade(
            condominio=camera.condominio,
            camera=camera,
            anterior=anterior,
            novo=camera.estado,
            descricao=(
                "A imagem parou de mudar; pode ser a cena, não a câmera. "
                "Causa provável: congelamento de imagem — a confirmar."
            ),
        )
        return

    if perfil["escuro"] or perfil["claro"]:
        # Imagem chegou, mas está degradada. Por padrão não conta falha nem gera
        # demanda: pode ser a cena, não o equipamento.
        camera.estado = EstadoCamera.DEGRADADA
        if camera.degradada_desde is None:
            camera.degradada_desde = agora
        tem_aviso = camera.demanda_aberta_id is not None
        camera.falhas_seguidas = 0
        _agendar_proxima(camera, agora)
        camera.save(update_fields=campos)
        _registrar_disponibilidade(
            condominio=camera.condominio,
            camera=camera,
            anterior=anterior,
            novo=camera.estado,
            descricao=(
                "A imagem chegou escura ou clara demais para uso. Causa "
                "provável: iluminação da cena ou ganho do canal — a confirmar."
            ),
        )
        if tem_aviso:
            _encerrar_aviso(
                camera, "Câmera voltou a mandar imagem em {quando}", campo="demanda_aberta"
            )
        _politica_de_degradacao(camera, agora)
        return

    tinha_aviso = camera.demanda_aberta_id is not None
    camera.estado = EstadoCamera.OK
    camera.falhas_seguidas = 0
    camera.degradada_desde = None
    if anterior != EstadoCamera.OK:
        camera.ultima_recuperacao_em = agora
    _agendar_proxima(camera, agora)
    camera.save(update_fields=campos)
    _registrar_disponibilidade(
        condominio=camera.condominio,
        camera=camera,
        anterior=anterior,
        novo=camera.estado,
        descricao="A imagem voltou a chegar.",
    )
    if tinha_aviso:
        _encerrar_aviso(
            camera, "Câmera voltou a mandar imagem em {quando}", campo="demanda_aberta"
        )


def _politica_de_degradacao(camera, agora) -> None:
    """Aplica a política de degradação — que nasce desligada.

    Distingue a degradação momentânea da persistente pelo tempo desde o primeiro
    quadro escuro/claro. Só quando a gestão **ligou** a política
    (``degradada_gera_aviso``) e o limite de persistência foi vencido é que um
    aviso nasce; do contrário o estado apenas é marcado. Nada de demanda
    automática por padrão.
    """
    if not configuracao.degradada_gera_aviso():
        return
    if camera.degradada_desde is None:
        return
    persistente_ha = (agora - camera.degradada_desde).total_seconds()
    if persistente_ha < configuracao.degradada_limite_min() * 60:
        return
    if camera.demanda_aberta_id is not None:
        return
    _avisar_em_seguranca(_avisar_camera, camera)


def _registrar_disponibilidade(*, condominio, anterior, novo, descricao="", gravador=None, camera=None):
    """Guarda a mudança de estado no tempo — só quando o estado muda de fato.

    Repetir a mesma checagem não escreve nada: o histórico é feito de mudanças,
    não de batidas. É o que responde "desde quando está assim?".
    """
    if anterior == novo:
        return None
    return EventoDeDisponibilidade.objects.create(
        condominio=condominio,
        gravador=gravador,
        camera=camera,
        estado_anterior=anterior or "",
        estado=novo,
        descricao=descricao,
    )


def _agendar_proxima(alvo, agora):
    """Marca quando checar de novo: ritmo normal quando bem, mais devagar ao falhar.

    A reconexão é progressiva: cada falha dobra o intervalo, até um teto. Assim
    um aparelho fora do ar não é martelado, mas volta a ser visto dentro de uma
    hora. O objeto é gravado por quem chamou, junto com o resto do estado.
    """
    falhas = alvo.falhas_seguidas
    base = configuracao.intervalo_base_min()
    if falhas <= 0:
        minutos = base
    else:
        minutos = min(base * (2 ** (falhas - 1)), configuracao.intervalo_max_min())
    alvo.proxima_checagem_em = agora + timedelta(minutes=minutos)
    return alvo.proxima_checagem_em


def _reagendar(gravador, agora) -> None:
    """Grava a próxima checagem do gravador, depois de já ter salvado o estado."""
    _agendar_proxima(gravador, agora)
    gravador.save(update_fields=["proxima_checagem_em", "atualizado_em"])


# ---------------------------------------------------------------------------
# Aviso: uma demanda para a gestão, sem duplicar
# ---------------------------------------------------------------------------


def _avisar_em_seguranca(avisar, alvo) -> None:
    """Cria o aviso sem deixar uma falha de automação interromper a rodada.

    Sem ator automático configurado, a demanda não pode ser assinada — mas a
    checagem das demais câmeras precisa continuar. O que se perde é o aviso, não
    a leitura; a pendência de configuração está dita no agendador.
    """
    try:
        avisar(alvo)
    except ErroDeAutomacao:
        pass


def _avisar_camera(camera) -> None:
    """Cria a demanda de câmera sem imagem, se ainda não houver uma aberta."""
    if camera.demanda_aberta_id is not None:
        return
    local = camera.equipamento.local
    titulo = f"Câmera sem imagem: {camera.nome}"
    if local is not None:
        titulo = f"{titulo} ({local.nome})"
    demanda = _criar_aviso(
        condominio=camera.condominio,
        titulo=titulo,
        descricao=(
            f"A câmera {camera.nome} foi checada {camera.falhas_seguidas} vezes "
            "seguidas sem entregar imagem. O Eithra Vision detectou pelo "
            "endereço configurado; a imagem pode ser conferida no gravador."
        ),
        prioridade=(
            PrioridadeDemanda.ALTA if camera.critica else PrioridadeDemanda.NORMAL
        ),
        local=local,
        equipamento=camera.equipamento,
    )
    if demanda is not None:
        camera.demanda_aberta = demanda
        camera.save(update_fields=["demanda_aberta", "atualizado_em"])


def _avisar_gravador(gravador) -> None:
    """Cria a demanda de gravador sem conexão, se ainda não houver uma aberta."""
    if gravador.demanda_aberta_id is not None:
        return
    demanda = _criar_aviso(
        condominio=gravador.condominio,
        titulo=f"DVR sem conexão: {gravador.nome}",
        descricao=(
            f"O gravador {gravador.nome} não respondeu em "
            f"{gravador.host}:{gravador.porta_rtsp} por "
            f"{gravador.falhas_seguidas} checagens seguidas."
        ),
        prioridade=PrioridadeDemanda.NORMAL,
        local=gravador.equipamento.local,
        equipamento=gravador.equipamento,
    )
    if demanda is not None:
        gravador.demanda_aberta = demanda
        gravador.save(update_fields=["demanda_aberta", "atualizado_em"])


def _criar_aviso(
    *, condominio, titulo, descricao, prioridade, local, equipamento
):
    """Cria a demanda assinada pelo ator automático, com o responsável do condomínio."""
    ator = resolver_ator_automatico()
    return criar_demanda(
        condominio=condominio,
        criado_por=ator,
        titulo=titulo,
        descricao=descricao,
        origem=OrigemDemanda.SISTEMA,
        prioridade=prioridade,
        responsavel=responsavel_do_condominio(condominio),
        local=local,
        equipamento=equipamento,
    )


def _encerrar_aviso(alvo, frase: str, *, campo: str) -> None:
    """Registra no histórico que voltou e limpa o aviso — sem concluir a demanda.

    Concluir é decisão da gestão: quem acompanha decide se a volta da imagem
    encerra o caso. O Vision só conta o fato e libera o campo, para que uma nova
    queda possa abrir uma nova demanda.
    """
    demanda = getattr(alvo, campo, None)
    if demanda is None:
        return
    try:
        ator = resolver_ator_automatico()
        registrar_observacao(
            demanda=demanda,
            usuario=ator,
            texto=frase.format(quando=_quando_por_extenso()),
        )
    except ErroDeAutomacao:
        pass
    setattr(alvo, campo, None)
    alvo.save(update_fields=[campo, "atualizado_em"])


def _quando_por_extenso() -> str:
    return timezone.localtime(timezone.now()).strftime("%d/%m %H:%M")


def responsavel_do_condominio(condominio):
    """Quem deve responder pelo aviso: a supervisão; sem ela, a síndica.

    A ordem é a da operação: o Vision é do dia a dia, e é a supervisão quem o
    acompanha. Só quando não há supervisão ativa o aviso sobe para a síndica.
    Sem ninguém, a demanda nasce sem responsável — e continua visível.
    """
    for papel in (Papel.SUPERVISORA, Papel.SINDICA):
        vinculo = (
            AcessoUsuarioCondominio.objects.filter(
                condominio=condominio,
                ativo=True,
                papel=papel,
                usuario__is_active=True,
            )
            .select_related("usuario")
            .order_by("criado_em")
            .first()
        )
        if vinculo is not None:
            return vinculo.usuario
    return None


__all__ = [
    "ErroDeVision",
    "checar_gravador",
    "checar_todos",
    "credenciais",
    "descobrir_canais",
    "garantir_gravador",
    "preparar_tipos",
    "responsavel_do_condominio",
    "sem_credencial",
]
