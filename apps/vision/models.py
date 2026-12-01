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

Nesta fase o Vision não analisa imagem com IA: ele só responde se a imagem está
chegando. Por isso os estados falam de disponibilidade, e não de conteúdo.
"""
import uuid

from django.db import models
from django.utils import timezone

from apps.cadastros.models import Equipamento
from apps.demandas.models import Demanda

from .constants import (
    EstadoCamera,
    EstadoGravador,
    NOME_TIPO_CAMERA,
    NOME_TIPO_GRAVADOR,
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
    EstadoCamera.IMAGEM_CONGELADA: "warning",
    EstadoCamera.SEM_CONEXAO: "danger",
}

ICONE_POR_ESTADO = {
    EstadoGravador.OK: "bx-check-circle",
    EstadoGravador.SEM_CONEXAO: "bx-wifi-off",
    EstadoGravador.CREDENCIAL_RECUSADA: "bx-lock-alt",
    EstadoCamera.OK: "bx-video-recording",
    EstadoCamera.SEM_IMAGEM: "bx-hide",
    EstadoCamera.IMAGEM_CONGELADA: "bx-pause-circle",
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
