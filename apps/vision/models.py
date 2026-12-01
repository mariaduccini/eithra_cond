"""Configuração do Eithra Vision: o gravador e as câmeras que ele serve.

Nada aqui é cadastro novo de patrimônio. O gravador e cada câmera são
:class:`apps.cadastros.models.Equipamento`, ligados ao condomínio e a um local
operacional — é o que a síndica já conhece e mantém. Estas tabelas guardam
apenas o que é próprio da visão: por qual endereço cada câmera chega e com que
credential o Eithra pergunta por ela.

A credencial nunca mora no banco. O que se guarda é o **nome** da variável de
ambiente (``EITHRA_DVR01_USUARIO``), e o valor só existe no ``.env.local``,
lido em memória na hora da checagem. Assim um backup do banco não carrega a
senha da câmera, e o histórico não a pode vazar por descuido.

Nesta fase o Vision responde a duas perguntas. A primeira é de disponibilidade:
a imagem está chegando? A segunda nasce da análise local da imagem, que roda
sem nuvem nenhuma: há algo digno de atenção ali? As duas guardam só números e
rótulos — a imagem em si nunca é gravada.
"""
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone

from apps.cadastros.models import Equipamento
from apps.condominios.models import Condominio
from apps.demandas.models import Demanda

from .constants import (
    EstadoCamera,
    EstadoDoEvento,
    EstadoGravador,
    FinalidadeCamera,
    NOME_TIPO_CAMERA,
    NOME_TIPO_GRAVADOR,
    ResultadoDaRegra,
    TipoDeEvento,
)

# A cor e o ícone de cada estado. São decisões de leitura da tela — o vermelho
# pede ação, o amarelo pede atenção, o verde diz que está bem —, e ficam no
# modelo para não se espalharem em condições pelo template.
TOM_POR_ESTADO = {
    EstadoGravador.OK: "success",
    EstadoGravador.SEM_CONEXAO: "danger",
    EstadoGravador.CREDENCIAL_RECUSADA: "danger",
    EstadoCamera.OK: "success",
    EstadoCamera.SEM_IMAGEM: "danger",
    EstadoCamera.SUSPEITA_CONGELADO: "warning",
    EstadoCamera.IMAGEM_CONGELADA: "warning",
    EstadoCamera.DEGRADADA: "warning",
    EstadoCamera.SEM_CONEXAO: "danger",
}

ICONE_POR_ESTADO = {
    EstadoGravador.OK: "bx-check-circle",
    EstadoGravador.SEM_CONEXAO: "bx-wifi-off",
    EstadoGravador.CREDENCIAL_RECUSADA: "bx-lock-alt",
    EstadoCamera.OK: "bx-video-recording",
    EstadoCamera.SEM_IMAGEM: "bx-hide",
    EstadoCamera.SUSPEITA_CONGELADO: "bx-time-five",
    EstadoCamera.IMAGEM_CONGELADA: "bx-pause-circle",
    EstadoCamera.DEGRADADA: "bx-low-vision",
    EstadoCamera.SEM_CONEXAO: "bx-wifi-off",
}


def quando_relativo(momento) -> str:
    """Há quanto tempo foi, em linguagem curta — "agora", "há 12 min".

    É a leitura que a tela pede: quem olha a linha quer saber se a imagem é de
    agora ou de ontem, não o carimbo exato. Sem momento, a resposta é vazia.
    """
    if momento is None:
        return ""
    segundos = (timezone.now() - momento).total_seconds()
    if segundos < 60:
        return "agora"
    minutos = int(segundos // 60)
    if minutos < 60:
        return f"há {minutos} min"
    horas = int(minutos // 60)
    if horas < 24:
        return f"há {horas} h"
    return f"há {int(horas // 24)} d"


class ConfiguracaoGravador(models.Model):
    """O gravador (DVR) de um condomínio e como o Eithra fala com ele.

    O nome do equipamento é o que a gestão usa no dia a dia — "DVR01" —, e é
    por ele que os canais descobertos ganham nome. O endereço é só host e porta:
    o caminho RTSP é o mesmo em todos os canais.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    equipamento = models.OneToOneField(
        Equipamento,
        on_delete=models.PROTECT,
        related_name="configuracao_gravador",
        verbose_name="Equipamento",
        help_text=f"O Equipamento deste gravador, do tipo {NOME_TIPO_GRAVADOR}.",
    )
    host = models.CharField(
        "Endereço",
        max_length=120,
        help_text="Host ou IP do gravador na rede (ex.: 192.168.0.5).",
    )
    porta_rtsp = models.PositiveIntegerField(
        "Porta RTSP",
        default=554,
        help_text="Porta do RTSP. O padrão do DVR é 554.",
    )
    variavel_usuario = models.CharField(
        "Variável do usuário",
        max_length=120,
        blank=True,
        default="",
        help_text=(
            "Nome da variável do .env.local com o usuário (ex.: "
            "EITHRA_DVR01_USUARIO). O valor nunca vai ao banco."
        ),
    )
    variavel_senha = models.CharField(
        "Variável da senha",
        max_length=120,
        blank=True,
        default="",
        help_text=(
            "Nome da variável do .env.local com a senha (ex.: "
            "EITHRA_DVR01_SENHA). O valor nunca vai ao banco."
        ),
    )
    max_canais = models.PositiveSmallIntegerField(
        "Canais",
        default=16,
        help_text="Quantos canais o gravador tem. É até onde a descoberta procura.",
    )
    ativo = models.BooleanField(
        "Ativo",
        default=True,
        help_text="Desativar retira o gravador da checagem sem apagar a configuração.",
    )
    estado = models.CharField(
        "Estado",
        max_length=20,
        choices=EstadoGravador.choices,
        default=EstadoGravador.OK,
    )
    falhas_seguidas = models.PositiveSmallIntegerField(
        "Falhas seguidas",
        default=0,
        help_text="Rodadas seguidas sem resposta. Zera quando o gravador volta.",
    )
    ultima_checagem = models.DateTimeField(
        "Última checagem", null=True, blank=True
    )
    ultima_falha_em = models.DateTimeField(
        "Última falha", null=True, blank=True
    )
    ultima_recuperacao_em = models.DateTimeField(
        "Última recuperação", null=True, blank=True
    )
    proxima_checagem_em = models.DateTimeField(
        "Próxima checagem",
        null=True,
        blank=True,
        help_text="Quando este gravador deve ser checado de novo (reconexão progressiva).",
    )
    demanda_aberta = models.ForeignKey(
        Demanda,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="gravadores_com_aviso",
        verbose_name="Demanda aberta",
        help_text="O aviso criado pelo Vision enquanto o gravador está sem resposta.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        verbose_name = "Configuração de gravador"
        verbose_name_plural = "Configurações de gravador"
        ordering = ["equipamento__nome"]

    def __str__(self) -> str:
        return f"{self.equipamento} ({self.host}:{self.porta_rtsp})"

    @property
    def condominio(self):
        return self.equipamento.condominio

    @property
    def nome(self) -> str:
        return self.equipamento.nome

    @property
    def tom(self) -> str:
        return TOM_POR_ESTADO.get(self.estado, "secondary")

    @property
    def icone(self) -> str:
        return ICONE_POR_ESTADO.get(self.estado, "bx-question-mark")


class ConfiguracaoCamera(models.Model):
    """Uma câmera: em qual canal do gravador ela chega e como o Eithra a vigia.

    O canal e o stream são a identidade técnica dela dentro do gravador. A
    marcação ``critica`` é da operação — portaria, portões e garagens, onde a
    falta de imagem pesa mais e o aviso sobe com prioridade alta.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    equipamento = models.OneToOneField(
        Equipamento,
        on_delete=models.PROTECT,
        related_name="configuracao_camera",
        verbose_name="Equipamento",
        help_text=f"O Equipamento desta câmera, do tipo {NOME_TIPO_CAMERA}.",
    )
    gravador = models.ForeignKey(
        ConfiguracaoGravador,
        on_delete=models.PROTECT,
        related_name="cameras",
        verbose_name="Gravador",
    )
    canal = models.PositiveSmallIntegerField(
        "Canal",
        help_text="O canal do gravador onde esta câmera aparece.",
    )
    subtype = models.PositiveSmallIntegerField(
        "Stream",
        default=1,
        help_text="1 para o stream secundário (mais leve), 0 para o principal.",
    )
    critica = models.BooleanField(
        "Crítica",
        default=False,
        help_text="Portaria, portões e garagens: o aviso sobe com prioridade alta.",
    )
    finalidade = models.CharField(
        "Finalidade",
        max_length=20,
        choices=FinalidadeCamera.choices,
        blank=True,
        default="",
        help_text="Para que esta câmera serve na operação.",
    )
    analise_habilitada = models.BooleanField(
        "Análise habilitada",
        default=False,
        help_text="Ligar permite que a análise local de imagem olhe esta câmera.",
    )
    regiao_de_interesse = models.JSONField(
        "Região de interesse",
        null=True,
        blank=True,
        help_text=(
            "Retângulo em fração do quadro (x, y, largura, altura de 0 a 1). "
            "Só o que entra aqui é analisado; vazio significa o quadro inteiro."
        ),
    )
    monitoramento_ativo = models.BooleanField(
        "Monitorar disponibilidade",
        default=True,
        help_text=(
            "Desligar retira esta câmera da checagem de imagem sem apagar o "
            "cadastro — útil durante manutenção programada."
        ),
    )
    manutencao_ate = models.DateTimeField(
        "Em manutenção até",
        null=True,
        blank=True,
        help_text=(
            "Enquanto o horário não passa, a câmera fica fora da checagem e não "
            "gera aviso — é a manutenção programada com volta automática."
        ),
    )
    timeout_s = models.PositiveSmallIntegerField(
        "Timeout (s)",
        default=0,
        help_text=(
            "Tempo máximo de leitura só desta câmera, em segundos. Zero usa o "
            "padrão do sistema — útil para canal mais lento ou rede pior."
        ),
    )
    ativa = models.BooleanField(
        "Ativa",
        default=True,
        help_text="Desativar retira a câmera da checagem sem apagar o cadastro.",
    )
    estado = models.CharField(
        "Estado",
        max_length=20,
        choices=EstadoCamera.choices,
        default=EstadoCamera.OK,
    )
    falhas_seguidas = models.PositiveSmallIntegerField(
        "Falhas seguidas",
        default=0,
        help_text="Rodadas seguidas com problema. Zera quando a imagem volta.",
    )
    iguais_seguidas = models.PositiveSmallIntegerField(
        "Quadros iguais seguidos",
        default=0,
        help_text="Comparações seguidas com o quadro praticamente igual ao anterior.",
    )
    congelado_desde = models.DateTimeField(
        "Congelado desde",
        null=True,
        blank=True,
        help_text=(
            "Quando a sequência de quadros iguais começou. Serve para exigir "
            "duração mínima antes de afirmar congelamento."
        ),
    )
    degradada_desde = models.DateTimeField(
        "Degradada desde",
        null=True,
        blank=True,
        help_text=(
            "Quando a imagem começou a chegar escura ou clara demais. Serve "
            "para distinguir degradação momentânea de persistente."
        ),
    )
    quadro_anterior = models.JSONField(
        "Resumo do quadro anterior",
        null=True,
        blank=True,
        help_text=(
            "Só números: a média e uma assinatura 8x8 em cinza. Nunca a imagem — "
            "a câmera não é gravada em disco, banco nem log."
        ),
    )
    ultima_checagem = models.DateTimeField("Última checagem", null=True, blank=True)
    ultima_falha_em = models.DateTimeField("Última falha", null=True, blank=True)
    ultima_recuperacao_em = models.DateTimeField(
        "Última recuperação", null=True, blank=True
    )
    proxima_checagem_em = models.DateTimeField(
        "Próxima checagem",
        null=True,
        blank=True,
        help_text="Quando esta câmera deve ser checada de novo (reconexão progressiva).",
    )
    ultima_imagem_ok_em = models.DateTimeField(
        "Última imagem boa",
        null=True,
        blank=True,
        help_text="Quando esta câmera mandou imagem válida pela última vez.",
    )
    demanda_aberta = models.ForeignKey(
        Demanda,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cameras_com_aviso",
        verbose_name="Demanda aberta",
        help_text="O aviso criado pelo Vision enquanto a câmera está sem imagem.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        verbose_name = "Configuração de câmera"
        verbose_name_plural = "Configurações de câmera"
        ordering = ["gravador__equipamento__nome", "canal"]
        constraints = [
            models.UniqueConstraint(
                fields=["gravador", "canal"],
                name="camera_unica_por_gravador_e_canal",
            ),
        ]
        indexes = [
            models.Index(fields=["gravador", "ativa"], name="vision_cam_grav_ativa_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.equipamento} — canal {self.canal}"

    @property
    def condominio(self):
        return self.gravador.equipamento.condominio

    @property
    def nome(self) -> str:
        return self.equipamento.nome

    @property
    def tom(self) -> str:
        return TOM_POR_ESTADO.get(self.estado, "secondary")

    @property
    def icone(self) -> str:
        return ICONE_POR_ESTADO.get(self.estado, "bx-question-mark")

    @property
    def ultima_imagem_ok_texto(self) -> str:
        """Quando esta câmera mandou imagem boa, em linguagem curta."""
        return quando_relativo(self.ultima_imagem_ok_em)


class EventoDeDisponibilidade(models.Model):
    """Uma mudança de estado de disponibilidade, no tempo.

    Cada vez que o gravador ou uma câmera sai de um estado para outro, fica uma
    linha aqui — é o histórico que responde "desde quando está assim?". Só o
    estado muda o suficiente para valer registro: repetir a mesma checagem não
    escreve nada, e é o que impede a tabela de crescer sem informação.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="eventos_de_disponibilidade_vision",
        verbose_name="Condomínio",
    )
    gravador = models.ForeignKey(
        ConfiguracaoGravador,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="historico",
        verbose_name="Gravador",
    )
    camera = models.ForeignKey(
        ConfiguracaoCamera,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="historico",
        verbose_name="Câmera",
    )
    estado_anterior = models.CharField("Estado anterior", max_length=20, blank=True, default="")
    estado = models.CharField("Estado", max_length=20)
    descricao = models.CharField("Descrição", max_length=255, blank=True, default="")
    criado_em = models.DateTimeField("Quando", default=timezone.now)

    class Meta:
        verbose_name = "Evento de disponibilidade"
        verbose_name_plural = "Eventos de disponibilidade"
        ordering = ["-criado_em"]
        indexes = [
            models.Index(fields=["camera", "-criado_em"], name="vision_disp_cam_idx"),
            models.Index(fields=["gravador", "-criado_em"], name="vision_disp_grav_idx"),
        ]

    def __str__(self) -> str:
        alvo = self.camera or self.gravador
        return f"{alvo} — {self.estado}"


class EventoVision(models.Model):
    """O que a análise local viu, na escada do motor de eventos.

    Não é um registro de vídeo: é o rótulo do que foi detectado (por exemplo,
    "pessoa"), quando, onde no quadro, com que confiança e quantas vezes se
    repetiu. A imagem nunca é gravada. O evento só vira uma demanda quando a
    gestão confirma a sugestão — o Vision propõe, a pessoa decide.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="eventos_vision",
        verbose_name="Condomínio",
    )
    gravador = models.ForeignKey(
        ConfiguracaoGravador,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="eventos",
        verbose_name="Gravador",
    )
    camera = models.ForeignKey(
        ConfiguracaoCamera,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="eventos",
        verbose_name="Câmera",
    )
    tipo = models.CharField(
        "Tipo", max_length=20, choices=TipoDeEvento.choices, default=TipoDeEvento.EVENTO
    )
    rotulo = models.CharField(
        "Rótulo", max_length=60, help_text="O que foi detectado (ex.: pessoa)."
    )
    confianca = models.FloatField("Confiança", null=True, blank=True)
    regiao = models.JSONField(
        "Região",
        null=True,
        blank=True,
        help_text="Retângulo da detecção em fração do quadro (x, y, largura, altura).",
    )
    descricao = models.CharField("Descrição", max_length=255, blank=True, default="")
    repeticoes = models.PositiveSmallIntegerField("Repetições", default=1)
    estado = models.CharField(
        "Estado",
        max_length=20,
        choices=EstadoDoEvento.choices,
        default=EstadoDoEvento.ABERTO,
    )
    quando = models.DateTimeField("Quando", default=timezone.now)
    confirmado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="eventos_vision_confirmados",
        verbose_name="Confirmado por",
    )
    confirmado_em = models.DateTimeField("Confirmado em", null=True, blank=True)
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="eventos_vision",
        verbose_name="Demanda",
        help_text="A demanda criada quando a gestão confirmou a sugestão.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        verbose_name = "Evento do Vision"
        verbose_name_plural = "Eventos do Vision"
        ordering = ["-quando"]
        indexes = [
            models.Index(fields=["camera", "-quando"], name="vision_evt_cam_idx"),
            models.Index(fields=["condominio", "estado"], name="vision_evt_cond_est_idx"),
        ]

    def __str__(self) -> str:
        alvo = self.camera or self.gravador or "Vision"
        return f"{self.get_tipo_display()}: {self.rotulo} — {alvo}"

    @property
    def e_sugestao(self) -> bool:
        return self.tipo == TipoDeEvento.SUGESTAO

    @property
    def tom(self) -> str:
        return {
            TipoDeEvento.OBSERVACAO: "secondary",
            TipoDeEvento.EVENTO: "info",
            TipoDeEvento.ALERTA: "warning",
            TipoDeEvento.SUGESTAO: "warning",
        }.get(self.tipo, "secondary")


class RegraOperacional(models.Model):
    """Diz quando o que foi visto vira algo que a gestão precisa olhar.

    A regra é a ponte entre "há uma pessoa no quadro" e "isto é relevante": sem
    uma regra ativa, a detecção fica só como observação — nunca vira alerta nem
    sugestão de demanda. É o que garante o princípio da operação: a simples
    presença de alguém não é motivo de chamado.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="regras_vision",
        verbose_name="Condomínio",
    )
    nome = models.CharField(
        "Nome",
        max_length=80,
        help_text="Como a regra é chamada na operação (ex.: Pessoa na garagem à noite).",
    )
    rotulo = models.CharField(
        "O que procura",
        max_length=60,
        help_text="O rótulo detectado que a regra observa (ex.: pessoa).",
    )
    finalidades = models.JSONField(
        "Finalidades",
        default=list,
        blank=True,
        help_text=(
            "A quais finalidades de câmera a regra se aplica. Vazio vale para "
            "todas as finalidades configuradas."
        ),
    )
    janela_min = models.PositiveSmallIntegerField(
        "Janela (min)",
        default=10,
        help_text="Por quanto tempo detecções iguais contam como a mesma ocorrência.",
    )
    repeticoes = models.PositiveSmallIntegerField(
        "Repetições",
        default=3,
        help_text="Quantas detecções na janela antes de a regra disparar.",
    )
    confianca_min = models.FloatField(
        "Confiança mínima",
        default=0.0,
        help_text=(
            "Só conta a detecção com confiança a partir daqui (0 a 1). Zero aceita "
            "qualquer confiança acima do corte geral da análise."
        ),
    )
    resultado = models.CharField(
        "Resultado",
        max_length=20,
        choices=ResultadoDaRegra.choices,
        default=ResultadoDaRegra.SUGESTAO,
        help_text="O que a regra produz quando dispara.",
    )
    ativa = models.BooleanField(
        "Ativa",
        default=False,
        help_text=(
            "Começa desligada de propósito: uma regra real só vale com a "
            "reprovação da gestão. Regra experimental roda em ambiente simulado."
        ),
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="regras_vision_criadas",
        verbose_name="Criada por",
    )
    atualizado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="regras_vision_atualizadas",
        verbose_name="Atualizada por",
        help_text="Quem fez a última alteração — trilha de auditoria da regra.",
    )
    criado_em = models.DateTimeField("Criada em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizada em", auto_now=True)

    class Meta:
        verbose_name = "Regra operacional do Vision"
        verbose_name_plural = "Regras operacionais do Vision"
        ordering = ["condominio", "nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["condominio", "nome"],
                name="regra_vision_unica_por_condominio",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.nome} ({self.rotulo})"

    def vale_para(self, camera, rotulo) -> bool:
        """Diz se esta regra se aplica a esta detecção nesta câmera.

        Precisa estar ativa, o rótulo tem de bater e — quando a regra lista
        finalidades — a câmera tem de estar entre elas. A câmera também precisa
        ter finalidade cadastrada; isso é conferido antes, na própria análise.
        """
        if not self.ativa or not camera.finalidade:
            return False
        if self.rotulo != rotulo:
            return False
        if self.finalidades and camera.finalidade not in self.finalidades:
            return False
        return True
