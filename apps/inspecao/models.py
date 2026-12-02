"""O que o Inspetor do prédio encontrou, conferência a conferência.

Duas peças guardam o resultado. ``InspecaoPredio`` é uma passagem do inspetor —
quando começou, quando terminou, o que a IA local escreveu e, quando falhou, por
quê. ``AchadoInspecao`` é cada problema encontrado, com uma **chave estável** que
não muda entre rodadas: é por ela que o sistema sabe que o mesmo achado de ontem
é o de hoje, atualiza a data e, quando ele deixa de acontecer, o marca como
resolvido em vez de criar uma linha nova.

A chave segue o formato ``<ficha>:<regra>:<objeto>:<id>`` e não carrega dado
pessoal nenhum: só o necessário para reconhecer o mesmo problema de novo.
"""
import uuid

from django.db import models
from django.utils import timezone


class Ficha(models.TextChoices):
    """As fichas do prédio — cada uma é um jeito de olhar o mesmo condomínio."""

    INCENDIO = "incendio", "Incêndio"
    PREDIAL = "predial", "Inspeção predial"
    SPDA = "spda", "SPDA"
    GAS = "gas", "Gás"
    FACHADA = "fachada", "Fachada"
    GERAL = "geral", "Geral"


class Gravidade(models.TextChoices):
    """O peso do achado, que decide a ordem em que ele aparece na lista."""

    URGENTE = "urgente", "Urgente"
    ATENCAO = "atencao", "Atenção"
    INFO = "info", "Informativo"


class SituacaoAchado(models.TextChoices):
    """Onde o achado está agora."""

    ABERTO = "aberto", "Aberto"
    RESOLVIDO = "resolvido", "Resolvido"
    NAO_SE_APLICA = "nao_se_aplica", "Não se aplica"


class OrigemInspecao(models.TextChoices):
    """O que disparou a conferência."""

    MANUAL = "manual", "Manual"
    AGENDADA = "agendada", "Agendada"


class InspecaoPredio(models.Model):
    """Uma passagem do Inspetor por um condomínio.

    Guarda a leitura de hoje, inclusive o que a IA local escreveu e o motivo de
    ela ter falhado — quando falhou. A IA nunca decide: se ela não responde, a
    inspeção continua válida com os achados que as regras encontraram.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        "condominios.Condominio",
        on_delete=models.CASCADE,
        related_name="inspecoes_do_predio",
        verbose_name="condomínio",
    )
    iniciada_em = models.DateTimeField("iniciada em", default=timezone.now)
    concluida_em = models.DateTimeField("concluída em", null=True, blank=True)
    origem = models.CharField(
        "origem",
        max_length=20,
        choices=OrigemInspecao.choices,
        default=OrigemInspecao.MANUAL,
    )
    resumo_ia = models.TextField("resumo da IA", blank=True)
    perguntas_ia = models.JSONField("perguntas da IA", default=list, blank=True)
    # A ordem que a IA propôs para os achados. Vale sempre dentro da mesma
    # gravidade: ela nunca põe um "atenção" na frente de um "urgente".
    ordem_ia = models.JSONField("ordem da IA", default=list, blank=True)
    modelo_ia = models.CharField("modelo da IA", max_length=80, blank=True)
    erro_ia = models.TextField("erro da IA", blank=True)

    class Meta:
        ordering = ["-iniciada_em"]
        verbose_name = "inspeção do prédio"
        verbose_name_plural = "inspeções do prédio"

    def __str__(self):
        return f"Inspeção de {self.condominio} em {self.iniciada_em:%d/%m/%Y %H:%M}"


class AchadoInspecao(models.Model):
    """Um problema que o Inspetor encontrou.

    O mesmo problema, visto de novo, é a **mesma linha**: o serviço atualiza
    ``ultima_vez_em`` em vez de criar outra. Quando o problema deixa de
    aparecer, o achado vira ``resolvido``; quando alguém diz que ele não se
    aplica àquele prédio, ele para de reabrir sozinho.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        "condominios.Condominio",
        on_delete=models.CASCADE,
        related_name="achados_do_inspetor",
        verbose_name="condomínio",
    )
    # Estável entre rodadas: "<ficha>:<regra>:<objeto>:<id>".
    chave = models.CharField("chave", max_length=255)
    ficha = models.CharField("ficha", max_length=20, choices=Ficha.choices)
    regra = models.CharField("regra", max_length=60)
    gravidade = models.CharField("gravidade", max_length=20, choices=Gravidade.choices)
    titulo = models.CharField("título", max_length=255)
    motivo = models.CharField("motivo", max_length=255)
    objeto_tipo = models.CharField("tipo do objeto", max_length=40, blank=True)
    objeto_id = models.CharField("identificador do objeto", max_length=64, blank=True)
    primeira_vez_em = models.DateTimeField("primeira vez em", default=timezone.now)
    ultima_vez_em = models.DateTimeField("última vez em", default=timezone.now)
    situacao = models.CharField(
        "situação",
        max_length=20,
        choices=SituacaoAchado.choices,
        default=SituacaoAchado.ABERTO,
    )
    justificativa = models.TextField("justificativa", blank=True)
    resolvido_em = models.DateTimeField("resolvido em", null=True, blank=True)
    demanda = models.ForeignKey(
        "demandas.Demanda",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="achados_do_inspetor",
        verbose_name="demanda",
    )

    class Meta:
        ordering = ["primeira_vez_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["condominio", "chave"],
                name="achado_da_inspecao_unico_por_condominio",
            )
        ]
        verbose_name = "achado da inspeção"
        verbose_name_plural = "achados da inspeção"

    def __str__(self):
        return self.titulo

    @property
    def aberto(self) -> bool:
        return self.situacao == SituacaoAchado.ABERTO
