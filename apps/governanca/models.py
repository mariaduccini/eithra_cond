"""Modelos do domínio de governança.

Governança é o que liga um condomínio às obrigações que ele assumiu: contratos
com fornecedores, garantias do que foi comprado ou instalado, e documentos que
precisam valer. Três perguntas governam tudo o que está aqui — "isto ainda
vale?", "o que isto cobre?" e "quando isto vence?".

Três decisões se repetem em todos os modelos:

- **Nada de situação guardada.** Vencido, vencendo, vigente e vazio são leituras
  do vencimento diante da data de hoje, calculadas no momento da pergunta. Um
  campo de situação precisaria ser reescrito todos os dias por alguém — e
  ficaria errado no primeiro dia em que ninguém reescrevesse.
- **O que é coberto fica em vínculo explícito.** Uma garantia cobre um
  equipamento, a manutenção que o instalou e o item de compra que o originou;
  um documento pode valer para um contrato e para um equipamento ao mesmo
  tempo. São tabelas próprias, com a integridade garantida pelo banco — nunca
  texto livre, nunca referência genérica.
- **Este app olha para os outros, e não o contrário.** Contratos, garantias e
  documentos leem cadastros, manutenções, estoque e rotinas; nenhum desses
  domínios conhece governança. É o que mantém o grafo de apps sem ciclo.

Nada aqui gera despesa, altera balanço ou cria lançamento financeiro: valor de
contrato é informação operacional, diz quanto se paga, não substitui a
contabilidade.
"""
import uuid
from datetime import date, time, timedelta
from decimal import Decimal
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.utils import timezone

from apps.balancos.models import BalancoMensal
from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
from apps.condominios.models import Condominio, somente_digitos
from apps.core.storage import FORMATO_SHA256, erros_de_referencia_de_storage
from apps.demandas.models import Demanda
from apps.estoque.models import ItemCompra
from apps.manutencoes.models import Manutencao
from apps.rotinas.models import RotinaRecorrente

from .constants import (
    MAXIMO_DA_FICHA,
    TIPOS_QUE_NASCEM_CONCLUIDOS,
    TOM_POR_SITUACAO,
    ClasseProjeto,
    DisciplinaTecnica,
    FonteDaAprovacao,
    FonteDoValor,
    GravidadeDaOcorrencia,
    ItemDoRegimento,
    MedidaDaOcorrencia,
    NivelDaVerificacao,
    OrigemDaOcorrencia,
    OrigemDoPrazo,
    PeriodicidadeCobranca,
    RateioItemAta,
    SituacaoAta,
    SituacaoImportacaoAta,
    SituacaoItemAta,
    SituacaoProposta,
    SituacaoVigencia,
    StatusProjeto,
    TipoAta,
    TipoItemAta,
    TipoItemProjeto,
    VotacaoItemAta,
)


def _texto(valor: str | None) -> str:
    """Colapsa espaços repetidos e devolve string vazia quando não há conteúdo."""
    return " ".join((valor or "").split())


def _texto_longo(valor: str | None) -> str:
    """Preserva os parágrafos de um texto livre, sem espaços nas pontas."""
    return (valor or "").strip()


def _hoje(dia: date | None = None) -> date:
    """A data de referência: a informada, ou a de hoje."""
    return dia or timezone.localdate()


# O CPF nunca é guardado: um número de onze dígitos que identifique uma pessoa
# não tem por que ficar num campo de texto livre da ata. A máscara vale para
# qualquer formato — com ou sem pontos e traço.
CPF = re.compile(r"\d{3}\.?\d{3}\.?\d{3}-?\d{2}")


def _sem_cpf(valor: str | None) -> str:
    """Troca qualquer CPF por ``***`` antes de guardar o texto."""
    return CPF.sub("***", valor or "")


def _recusa_outro_condominio(
    erros: dict, campo: str, alvo, condominio_id, recado: str
) -> None:
    """Registra a recusa quando o alvo escolhido não é do mesmo condomínio.

    Toda relação entre dois registros do Eithra atravessa a fronteira do
    condomínio ou não existe: a lista de um prédio nunca classifica, cobre ou
    documenta o prédio do lado.
    """
    if alvo is not None and condominio_id and alvo.condominio_id != condominio_id:
        erros[campo] = recado


def _situacao_por_prazo(
    *,
    ativo: bool,
    data_inicio: date | None,
    data_fim: date | None,
    antecedencia_dias: int | None,
    referencia: date,
    sem_data_final: str = SituacaoVigencia.VIGENTE,
) -> str:
    """Diz em que ponto do prazo o registro está, na data da pergunta.

    Vale para contrato e para garantia, que têm a mesma forma de prazo: começam
    em uma data, terminam em outra (ou não terminam), e pedem atenção antes de
    acabar. O que muda entre os dois é apenas o nome das situações.
    """
    if not ativo:
        return SituacaoVigencia.INATIVO
    if data_inicio is not None and data_inicio > referencia:
        return SituacaoVigencia.FUTURO
    if data_fim is None:
        return sem_data_final
    if data_fim < referencia:
        return SituacaoVigencia.VENCIDO
    if data_fim <= referencia + timedelta(days=antecedencia_dias or 0):
        return SituacaoVigencia.VENCENDO
    return SituacaoVigencia.VIGENTE


def _data_menos_dias(campo_data: str, campo_dias: str):
    """A data do registro menos os dias do próprio registro.

    Serve para comparar prazos que não são iguais entre si: cada contrato avisa
    com a antecedência que definiu, cada garantia tem o seu prazo, e cada tipo
    de documento decide quando lembrar. A conta é feita no banco, para que a
    lista continue sendo um QuerySet — e não uma leitura linha a linha na
    memória, que ficaria mais lenta a cada registro novo.
    """
    return models.ExpressionWrapper(
        F(campo_data) - F(campo_dias),
        output_field=models.DateField(),
    )


# ---------------------------------------------------------------------------
# Tipos: as listas que a gestão mantém para classificar o que cadastra
# ---------------------------------------------------------------------------


class TipoContratoQuerySet(models.QuerySet):
    """Leituras reutilizáveis do tipo de contrato."""

    def ativos(self):
        """Tipos em uso."""
        return self.filter(ativo=True)

    def do_condominio(self, condominio):
        """Tipos deste condomínio. Sem condomínio resolvido, conjunto vazio."""
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)


class TipoContrato(models.Model):
    """Como o condomínio classifica seus contratos: manutenção, seguro, locação.

    A lista é de cada condomínio e não vem pronta: "manutenção preventiva" quer
    dizer uma coisa em um prédio e outra em outro. O que se evita é o rótulo
    reescrito em cada contrato, com a grafia de quem digitou naquele dia.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="tipos_de_contrato",
        verbose_name="Condomínio",
    )
    nome = models.CharField(
        "Nome",
        max_length=120,
        help_text="Como o condomínio chama este tipo de contrato.",
    )
    descricao = models.TextField(
        "Descrição",
        blank=True,
        default="",
        help_text="Detalhe opcional do que entra neste tipo.",
    )
    ativo = models.BooleanField(
        "Ativo",
        default=True,
        help_text="Desativar retira o tipo das opções novas sem apagar o cadastro.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tipos_de_contrato_cadastrados",
        verbose_name="Cadastrado por",
        help_text="Quem cadastrou. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    objects = TipoContratoQuerySet.as_manager()

    class Meta:
        verbose_name = "Tipo de contrato"
        verbose_name_plural = "Tipos de contrato"
        ordering = ["nome"]
        constraints = [
            # "Seguro" e "seguro" são o mesmo tipo.
            models.UniqueConstraint(
                Lower("nome"),
                "condominio",
                name="tipo_contrato_unico_por_condominio",
            ),
        ]
        indexes = [
            models.Index(
                fields=["condominio", "ativo"], name="tipocontrato_cond_ativo_idx"
            ),
        ]

    def __str__(self) -> str:
        return self.nome

    def save(self, *args, **kwargs):
        """Guarda o cadastro já normalizado, venha ele do formulário ou não."""
        self.nome = _texto(self.nome)
        self.descricao = _texto_longo(self.descricao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um cadastro incoerente antes que ele chegue ao banco."""
        erros = {}
        if not _texto(self.nome):
            erros["nome"] = "Dê um nome ao tipo de contrato."
        if erros:
            raise ValidationError(erros)


class TipoDocumentoQuerySet(models.QuerySet):
    """Leituras reutilizáveis do tipo de documento."""

    def ativos(self):
        """Tipos em uso."""
        return self.filter(ativo=True)

    def do_condominio(self, condominio):
        """Tipos deste condomínio. Sem condomínio resolvido, conjunto vazio."""
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)


class TipoDocumento(models.Model):
    """Como o condomínio classifica seus documentos: ata, laudo, certificado.

    O tipo carrega a expectativa do condomínio sobre o documento: se ele vence,
    e com quantos dias de antecedência a gestão quer ser lembrada. É por isso
    que a antecedência mora aqui, e não no documento — ela é decisão do tipo, e
    não de cada exemplar.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="tipos_de_documento",
        verbose_name="Condomínio",
    )
    nome = models.CharField(
        "Nome",
        max_length=120,
        help_text="Como o condomínio chama este tipo de documento.",
    )
    exige_validade = models.BooleanField(
        "Exige validade",
        default=False,
        help_text="Quando marcado, um documento deste tipo precisa ter data de validade.",
    )
    antecedencia_alerta_padrao_dias = models.PositiveIntegerField(
        "Avisar com quantos dias de antecedência",
        default=30,
        help_text="Quantos dias antes do vencimento a gestão quer ser lembrada.",
    )
    descricao = models.TextField(
        "Descrição",
        blank=True,
        default="",
        help_text="Detalhe opcional do que entra neste tipo.",
    )
    ativo = models.BooleanField(
        "Ativo",
        default=True,
        help_text="Desativar retira o tipo das opções novas sem apagar o cadastro.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tipos_de_documento_cadastrados",
        verbose_name="Cadastrado por",
        help_text="Quem cadastrou. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    objects = TipoDocumentoQuerySet.as_manager()

    class Meta:
        verbose_name = "Tipo de documento"
        verbose_name_plural = "Tipos de documento"
        ordering = ["nome"]
        constraints = [
            models.UniqueConstraint(
                Lower("nome"),
                "condominio",
                name="tipo_documento_unico_por_condominio",
            ),
            models.CheckConstraint(
                condition=Q(antecedencia_alerta_padrao_dias__gte=0),
                name="tipodoc_antecedencia_nao_negativa",
            ),
        ]
        indexes = [
            models.Index(
                fields=["condominio", "ativo"], name="tipodoc_cond_ativo_idx"
            ),
        ]

    def __str__(self) -> str:
        return self.nome

    def save(self, *args, **kwargs):
        """Guarda o cadastro já normalizado, venha ele do formulário ou não."""
        self.nome = _texto(self.nome)
        self.descricao = _texto_longo(self.descricao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um cadastro incoerente antes que ele chegue ao banco."""
        erros = {}
        if not _texto(self.nome):
            erros["nome"] = "Dê um nome ao tipo de documento."
        if erros:
            raise ValidationError(erros)


# ---------------------------------------------------------------------------
# Contrato
# ---------------------------------------------------------------------------


class ContratoFornecedorQuerySet(models.QuerySet):
    """Leituras reutilizáveis do contrato.

    São as perguntas que a lista faz: o que está em vigor, o que vence em
    breve, o que já venceu, qual reajuste se aproxima, de qual contrato a
    decisão de renovar já está na hora. Nada disso é guardado: cada pergunta é
    respondida na hora, a partir do prazo e de hoje.
    """

    def ativos(self):
        """Contratos que ainda contam."""
        return self.filter(ativo=True)

    def do_condominio(self, condominio):
        """Contratos deste condomínio. Sem condomínio resolvido, conjunto vazio."""
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def vigentes(self, hoje=None):
        """Ativos que já começaram e ainda não terminaram.

        Prazo indeterminado — sem data final — conta como vigente: um contrato
        sem prazo não vence, e tratá-lo como vencido seria pior.
        """
        referencia = _hoje(hoje)
        return (
            self.ativos()
            .filter(data_inicio__lte=referencia)
            .filter(Q(data_fim__isnull=True) | Q(data_fim__gte=referencia))
        )

    def vencendo(self, hoje=None):
        """Em vigor cujo fim já entrou na antecedência que o próprio contrato pediu.

        A conta usa o número do contrato, e não um prazo único do sistema: quem
        sabe com quantos dias quer ser lembrado é o contrato.
        """
        referencia = _hoje(hoje)
        return (
            self.vigentes(referencia)
            .annotate(
                abertura_do_aviso=_data_menos_dias(
                    "data_fim", "antecedencia_alerta_dias"
                )
            )
            .filter(abertura_do_aviso__lte=referencia)
        )

    def vencidos(self, hoje=None):
        """Ativos cujo prazo terminou."""
        return self.ativos().filter(data_fim__lt=_hoje(hoje))

    def reajustes_proximos(self, hoje=None, dias=30):
        """Ativos com data de reajuste marcada dentro dos próximos dias."""
        referencia = _hoje(hoje)
        return self.ativos().filter(
            data_proximo_reajuste__gte=referencia,
            data_proximo_reajuste__lte=referencia + timedelta(days=dias),
        )

    def prazos_rescisao_proximos(self, hoje=None):
        """Em vigor cuja data de decidir sobre a renovação já chegou.

        Sem prazo de aviso de rescisão informado, não há decisão a tomar — e o
        contrato não entra nesta lista.
        """
        referencia = _hoje(hoje)
        return (
            self.vigentes(referencia)
            .filter(prazo_aviso_rescisao_dias__isnull=False)
            .annotate(
                abertura_do_aviso=_data_menos_dias(
                    "data_fim", "prazo_aviso_rescisao_dias"
                )
            )
            .filter(abertura_do_aviso__lte=referencia)
        )

    def por_fornecedor(self, fornecedor):
        """Contratos deste fornecedor."""
        if fornecedor is None or not getattr(fornecedor, "pk", None):
            return self.none()
        return self.filter(fornecedor_id=fornecedor.pk)

    def buscar(self, termo):
        """Contratos cujo objeto, número, descrição ou fornecedor contém o termo."""
        termo = _texto(termo)
        if not termo:
            return self
        return self.filter(
            Q(objeto__icontains=termo)
            | Q(numero_referencia__icontains=termo)
            | Q(descricao__icontains=termo)
            | Q(indice_reajuste_texto__icontains=termo)
            | Q(fornecedor__nome_razao_social__icontains=termo)
            | Q(fornecedor__nome_fantasia__icontains=termo)
        )

    def na_ordem_de_atencao(self):
        """Do prazo mais próximo ao mais distante; sem prazo, por último.

        É a ordem em que a lista fica útil: o que termina antes aparece antes,
        e o contrato indeterminado não empurra os outros para baixo.
        """
        return self.order_by(F("data_fim").asc(nulls_last=True), "objeto")


class ContratoFornecedor(models.Model):
    """O que o condomínio contratou com um fornecedor, por quanto tempo e por quanto.

    O contrato guarda o objeto — o que foi contratado —, o prazo e o valor
    operacional. O que ele cobre (equipamentos, locais, rotinas preventivas)
    fica nos vínculos, porque o mesmo contrato de manutenção cobre vários
    desses ao mesmo tempo.

    A situação não é guardada: vencido, vencendo e vigente são lidos do prazo
    diante da data de hoje.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="contratos",
        verbose_name="Condomínio",
    )
    fornecedor = models.ForeignKey(
        Fornecedor,
        on_delete=models.PROTECT,
        related_name="contratos",
        verbose_name="Fornecedor",
        help_text="Com quem o condomínio contratou.",
    )
    tipo_contrato = models.ForeignKey(
        TipoContrato,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="contratos",
        verbose_name="Tipo de contrato",
        help_text="Classificação mantida pelo condomínio. Pode ficar sem tipo definido.",
    )
    numero_referencia = models.CharField(
        "Número ou referência",
        max_length=60,
        blank=True,
        default="",
        help_text="Como o contrato é identificado no documento, quando houver número.",
    )
    objeto = models.CharField(
        "Objeto",
        max_length=200,
        help_text="O que o condomínio contratou, em uma linha.",
    )
    descricao = models.TextField(
        "Descrição",
        blank=True,
        default="",
        help_text="O que mais importa saber sobre este contrato.",
    )
    data_inicio = models.DateField("Início", help_text="Quando o contrato começou a valer.")
    data_fim = models.DateField(
        "Fim",
        null=True,
        blank=True,
        help_text="Quando o contrato termina. Em branco, o prazo é indeterminado.",
    )
    valor = models.DecimalField(
        "Valor",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Valor operacional do contrato, quando o condomínio quiser registrar.",
    )
    periodicidade_cobranca = models.CharField(
        "Periodicidade da cobrança",
        max_length=20,
        choices=PeriodicidadeCobranca.choices,
        blank=True,
        default="",
        help_text="De quanto em quanto tempo a cobrança chega.",
    )
    renovacao_automatica = models.BooleanField(
        "Renovação automática",
        default=False,
        help_text="Quando marcado, o contrato se renova sem nova assinatura.",
    )
    antecedencia_alerta_dias = models.PositiveIntegerField(
        "Avisar com quantos dias de antecedência",
        default=60,
        help_text="Quantos dias antes do fim a gestão quer ser lembrada.",
    )
    prazo_aviso_rescisao_dias = models.PositiveIntegerField(
        "Prazo de aviso para rescindir",
        null=True,
        blank=True,
        help_text="Quantos dias antes do fim o condomínio precisa avisar que não renova.",
    )
    # O SLA é a regra contratual de atendimento — o que o contrato promete para
    # responder e resolver. É diferente do fim do contrato e diferente do prazo
    # de uma demanda: é a base formal de onde o prazo de uma demanda pode sair.
    # Sem SLA estruturado, o contrato continua vigente e simplesmente não gera
    # prazo — nada é deduzido do texto do documento.
    sla_dias = models.PositiveSmallIntegerField(
        "SLA (dias)",
        null=True,
        blank=True,
        help_text="Prazo de atendimento previsto em contrato, em dias. Sem este "
        "número, o contrato não origina prazo de demanda.",
    )
    data_proximo_reajuste = models.DateField(
        "Próximo reajuste",
        null=True,
        blank=True,
        help_text="Quando está previsto o próximo reajuste, se houver.",
    )
    indice_reajuste_texto = models.CharField(
        "Índice de reajuste",
        max_length=120,
        blank=True,
        default="",
        help_text="Como o índice é chamado no contrato: IGP-M, IPCA, índice próprio.",
    )
    responsavel_interno = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contratos_sob_responsabilidade",
        verbose_name="Responsável",
        help_text="Quem acompanha este contrato. O contrato permanece se a pessoa sair.",
    )
    observacao = models.TextField(
        "Observação",
        blank=True,
        default="",
        help_text="O que se sabe sobre o contrato e não cabe nos outros campos.",
    )
    ativo = models.BooleanField(
        "Ativo",
        default=True,
        help_text="Desativar encerra o acompanhamento sem apagar o histórico.",
    )
    # A autoria é do cadastro feito no Eithra, e por isso acompanha o usuário
    # que o fez. Um contrato que já existia antes do registro — incorporado do
    # histórico do condomínio — não teve autor aqui: fica vazio, e quem sustenta
    # o registro é a proveniência da carga, não este campo.
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="contratos_cadastrados",
        verbose_name="Cadastrado por",
        help_text=(
            "Quem cadastrou. Preservado para rastreabilidade. Fica sem "
            "preenchimento quando o contrato vem do histórico do condomínio."
        ),
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    objects = ContratoFornecedorQuerySet.as_manager()

    class Meta:
        verbose_name = "Contrato"
        verbose_name_plural = "Contratos"
        ordering = ["-data_inicio", "objeto"]
        constraints = [
            # Um contrato não termina antes de começar. A incoerência é erro, e
            # não um estado válido que alguém possa corrigir depois.
            models.CheckConstraint(
                condition=Q(data_fim__isnull=True) | Q(data_fim__gte=F("data_inicio")),
                name="contrato_fim_apos_inicio",
            ),
            models.CheckConstraint(
                condition=Q(antecedencia_alerta_dias__gte=0),
                name="contrato_antecedencia_nao_negativa",
            ),
            models.CheckConstraint(
                condition=Q(prazo_aviso_rescisao_dias__isnull=True)
                | Q(prazo_aviso_rescisao_dias__gte=0),
                name="contrato_prazo_rescisao_nao_negativo",
            ),
            models.CheckConstraint(
                condition=Q(valor__isnull=True) | Q(valor__gte=0),
                name="contrato_valor_nao_negativo",
            ),
            # O reajuste marcado não pode ser anterior ao próprio início do
            # contrato: seria um reajuste de um prazo que ainda não existia.
            models.CheckConstraint(
                condition=Q(data_proximo_reajuste__isnull=True)
                | Q(data_proximo_reajuste__gte=F("data_inicio")),
                name="contrato_reajuste_apos_inicio",
            ),
        ]
        indexes = [
            models.Index(fields=["condominio", "ativo"], name="contrato_cond_ativo_idx"),
            models.Index(fields=["condominio", "data_fim"], name="contrato_cond_fim_idx"),
            models.Index(fields=["fornecedor", "ativo"], name="contrato_forn_ativo_idx"),
            models.Index(
                fields=["data_proximo_reajuste"], name="contrato_reajuste_idx"
            ),
            models.Index(
                fields=["condominio", "tipo_contrato"], name="contrato_cond_tipo_idx"
            ),
        ]

    def __str__(self) -> str:
        return self.objeto

    def save(self, *args, **kwargs):
        """Guarda o contrato já normalizado, venha ele do formulário ou não."""
        self.objeto = _texto(self.objeto)
        self.numero_referencia = _texto(self.numero_referencia)
        self.indice_reajuste_texto = _texto(self.indice_reajuste_texto)
        self.descricao = _texto_longo(self.descricao)
        self.observacao = _texto_longo(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um contrato incoerente antes que ele chegue ao banco."""
        erros = {}
        if not _texto(self.objeto):
            erros["objeto"] = "Diga o que foi contratado."

        # O fornecedor e o tipo são do mesmo condomínio do contrato.
        _recusa_outro_condominio(
            erros,
            "fornecedor",
            getattr(self, "fornecedor", None),
            self.condominio_id,
            "O fornecedor escolhido não é deste condomínio.",
        )
        _recusa_outro_condominio(
            erros,
            "tipo_contrato",
            getattr(self, "tipo_contrato", None),
            self.condominio_id,
            "O tipo escolhido não é deste condomínio.",
        )

        # A mesma regra do banco, dita em português: a tela recusa antes de
        # gravar, e a gestão lê o motivo em vez de ver um erro de sistema.
        if self.data_fim and self.data_inicio and self.data_fim < self.data_inicio:
            erros["data_fim"] = "O fim do contrato não pode ser anterior ao início."

        if erros:
            raise ValidationError(erros)

    # -- Situação e prazos, sempre lidos do prazo --------------------------
    def situacao_em(self, dia: date | None = None) -> str:
        """A situação do contrato na data informada."""
        return _situacao_por_prazo(
            ativo=self.ativo,
            data_inicio=self.data_inicio,
            data_fim=self.data_fim,
            antecedencia_dias=self.antecedencia_alerta_dias,
            referencia=_hoje(dia),
        )

    @property
    def situacao(self) -> str:
        """A situação do contrato hoje."""
        return self.situacao_em()

    @property
    def tom(self) -> str:
        """A cor com que a situação aparece na tela."""
        return TOM_POR_SITUACAO[self.situacao]

    def prazo_de_decisao_proximo_em(self, dia: date | None = None) -> bool:
        """Diz se a hora de decidir sobre a renovação já chegou.

        Depende do aviso de rescisão: sem prazo de aviso, não há decisão a
        tomar e o contrato não pede nada. Vale apenas para contrato em vigor —
        o que já venceu não é decisão, é fato.
        """
        if not self.ativo or self.data_fim is None or self.prazo_aviso_rescisao_dias is None:
            return False
        referencia = _hoje(dia)
        if self.situacao_em(referencia) not in (
            SituacaoVigencia.VIGENTE,
            SituacaoVigencia.VENCENDO,
        ):
            return False
        return self.data_fim - timedelta(days=self.prazo_aviso_rescisao_dias) <= referencia

    @property
    def prazo_de_decisao_proximo(self) -> bool:
        """A mesma pergunta, para a data de hoje."""
        return self.prazo_de_decisao_proximo_em()


class ContratoEquipamento(models.Model):
    """Um equipamento coberto pelo contrato.

    Vínculo explícito: o mesmo contrato cobre a bomba e o portão, e o mesmo
    equipamento pode estar em mais de um contrato ao longo do tempo.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contrato = models.ForeignKey(
        ContratoFornecedor,
        on_delete=models.CASCADE,
        related_name="equipamentos_vinculados",
        verbose_name="Contrato",
    )
    equipamento = models.ForeignKey(
        Equipamento,
        on_delete=models.PROTECT,
        related_name="contratos",
        verbose_name="Equipamento",
    )
    observacao = models.CharField(
        "Observação",
        max_length=120,
        blank=True,
        default="",
        help_text="O que varia neste equipamento dentro deste contrato.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Equipamento do contrato"
        verbose_name_plural = "Equipamentos do contrato"
        ordering = ["equipamento__nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["contrato", "equipamento"],
                name="contrato_equipamento_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.contrato} · {self.equipamento}"

    def save(self, *args, **kwargs):
        """Guarda o vínculo já normalizado, venha ele do formulário ou não."""
        self.observacao = _texto(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um equipamento de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "equipamento",
            getattr(self, "equipamento", None),
            getattr(self, "contrato", None) and self.contrato.condominio_id,
            "O equipamento escolhido não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


class ContratoLocal(models.Model):
    """Um local coberto pelo contrato: a garagem, a casa de máquinas, a torre."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contrato = models.ForeignKey(
        ContratoFornecedor,
        on_delete=models.CASCADE,
        related_name="locais_vinculados",
        verbose_name="Contrato",
    )
    local = models.ForeignKey(
        LocalOperacional,
        on_delete=models.PROTECT,
        related_name="contratos",
        verbose_name="Local",
    )
    observacao = models.CharField(
        "Observação",
        max_length=120,
        blank=True,
        default="",
        help_text="O que varia neste local dentro deste contrato.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Local do contrato"
        verbose_name_plural = "Locais do contrato"
        ordering = ["local__nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["contrato", "local"],
                name="contrato_local_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.contrato} · {self.local}"

    def save(self, *args, **kwargs):
        """Guarda o vínculo já normalizado, venha ele do formulário ou não."""
        self.observacao = _texto(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um local de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "local",
            getattr(self, "local", None),
            getattr(self, "contrato", None) and self.contrato.condominio_id,
            "O local escolhido não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


class ContratoRotina(models.Model):
    """Uma preventiva coberta pelo contrato.

    O vínculo vive aqui, do lado da governança: a rotina não conhece contrato,
    e continua existindo sem nenhum. O que se ganha é poder responder "esta
    preventiva está coberta por qual contrato?" sem que o domínio de rotinas
    precise saber que contratos existem.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    contrato = models.ForeignKey(
        ContratoFornecedor,
        on_delete=models.CASCADE,
        related_name="rotinas_vinculadas",
        verbose_name="Contrato",
    )
    rotina = models.ForeignKey(
        RotinaRecorrente,
        on_delete=models.PROTECT,
        related_name="contratos",
        verbose_name="Rotina",
    )
    observacao = models.CharField(
        "Observação",
        max_length=120,
        blank=True,
        default="",
        help_text="O que varia nesta rotina dentro deste contrato.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Rotina do contrato"
        verbose_name_plural = "Rotinas do contrato"
        ordering = ["rotina__titulo"]
        constraints = [
            models.UniqueConstraint(
                fields=["contrato", "rotina"],
                name="contrato_rotina_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.contrato} · {self.rotina}"

    def save(self, *args, **kwargs):
        """Guarda o vínculo já normalizado, venha ele do formulário ou não."""
        self.observacao = _texto(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa uma rotina de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "rotina",
            getattr(self, "rotina", None),
            getattr(self, "contrato", None) and self.contrato.condominio_id,
            "A rotina escolhida não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


# ---------------------------------------------------------------------------
# Garantia
# ---------------------------------------------------------------------------


class GarantiaQuerySet(models.QuerySet):
    """Leituras reutilizáveis da garantia."""

    def ativos(self):
        """Garantias que ainda contam."""
        return self.filter(ativo=True)

    def do_condominio(self, condominio):
        """Garantias deste condomínio. Sem condomínio resolvido, conjunto vazio."""
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def vigentes(self, hoje=None):
        """Ativas que já começaram e ainda não terminaram."""
        referencia = _hoje(hoje)
        return (
            self.ativos()
            .filter(data_inicio__lte=referencia)
            .filter(Q(data_fim__isnull=True) | Q(data_fim__gte=referencia))
        )

    def vencendo(self, hoje=None):
        """Em vigor cujo fim entrou na antecedência pedida pela própria garantia."""
        referencia = _hoje(hoje)
        return (
            self.vigentes(referencia)
            .annotate(
                abertura_do_aviso=_data_menos_dias(
                    "data_fim", "antecedencia_alerta_dias"
                )
            )
            .filter(abertura_do_aviso__lte=referencia)
        )

    def vencidas(self, hoje=None):
        """Ativas cujo prazo terminou."""
        return self.ativos().filter(data_fim__lt=_hoje(hoje))

    def por_fornecedor(self, fornecedor):
        """Garantias ligadas a este fornecedor."""
        if fornecedor is None or not getattr(fornecedor, "pk", None):
            return self.none()
        return self.filter(fornecedor_id=fornecedor.pk)

    def buscar(self, termo):
        """Garantias cuja descrição, número ou fornecedor contém o termo."""
        termo = _texto(termo)
        if not termo:
            return self
        return self.filter(
            Q(descricao__icontains=termo)
            | Q(numero_referencia__icontains=termo)
            | Q(fornecedor__nome_razao_social__icontains=termo)
            | Q(fornecedor__nome_fantasia__icontains=termo)
        )

    def na_ordem_de_atencao(self):
        """Do prazo mais próximo ao mais distante; sem prazo, por último."""
        return self.order_by(F("data_fim").asc(nulls_last=True), "descricao")


class Garantia(models.Model):
    """O que ainda está garantido, por quanto tempo e por quem.

    A garantia descreve o prazo e o fornecedor. O que ela cobre fica nos
    vínculos — um equipamento, a manutenção que o instalou, o item de compra
    que o trouxe. Uma garantia pode cobrir vários objetos, e mais de um tipo de
    objeto ao mesmo tempo: é assim que o mesmo serviço responde pela bomba nova
    e pela instalação dela.

    Sem vínculo nenhum, a garantia ainda não diz nada — e é o domínio que
    recusa encerrar a operação nesse estado, e não o banco, que não alcança
    outra tabela.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="garantias",
        verbose_name="Condomínio",
    )
    fornecedor = models.ForeignKey(
        Fornecedor,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="garantias",
        verbose_name="Fornecedor",
        help_text="Quem responde pela garantia, quando for um fornecedor cadastrado.",
    )
    descricao = models.CharField(
        "Descrição",
        max_length=200,
        help_text="O que esta garantia assegura, em uma linha.",
    )
    numero_referencia = models.CharField(
        "Número ou referência",
        max_length=80,
        blank=True,
        default="",
        help_text="Como a garantia é identificada no documento, quando houver número.",
    )
    data_inicio = models.DateField("Início", help_text="A partir de quando a garantia vale.")
    data_fim = models.DateField(
        "Fim",
        null=True,
        blank=True,
        help_text="Até quando a garantia vale. Em branco, o prazo é indeterminado.",
    )
    antecedencia_alerta_dias = models.PositiveIntegerField(
        "Avisar com quantos dias de antecedência",
        default=30,
        help_text="Quantos dias antes do fim a gestão quer ser lembrada.",
    )
    observacao = models.TextField(
        "Observação",
        blank=True,
        default="",
        help_text="O que se sabe sobre a garantia e não cabe nos outros campos.",
    )
    ativo = models.BooleanField(
        "Ativa",
        default=True,
        help_text="Desativar retira a garantia do acompanhamento sem apagar o histórico.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="garantias_cadastradas",
        verbose_name="Cadastrado por",
        help_text="Quem cadastrou. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    objects = GarantiaQuerySet.as_manager()

    class Meta:
        verbose_name = "Garantia"
        verbose_name_plural = "Garantias"
        ordering = ["-data_inicio", "descricao"]
        constraints = [
            models.CheckConstraint(
                condition=Q(data_fim__isnull=True) | Q(data_fim__gte=F("data_inicio")),
                name="garantia_fim_apos_inicio",
            ),
            models.CheckConstraint(
                condition=Q(antecedencia_alerta_dias__gte=0),
                name="garantia_antecedencia_nao_negativa",
            ),
        ]
        indexes = [
            models.Index(fields=["condominio", "data_fim"], name="garantia_cond_fim_idx"),
            models.Index(fields=["fornecedor", "ativo"], name="garantia_forn_ativo_idx"),
            models.Index(fields=["condominio", "ativo"], name="garantia_cond_ativo_idx"),
        ]

    def __str__(self) -> str:
        return self.descricao

    def save(self, *args, **kwargs):
        """Guarda a garantia já normalizada, venha ela do formulário ou não."""
        self.descricao = _texto(self.descricao)
        self.numero_referencia = _texto(self.numero_referencia)
        self.observacao = _texto_longo(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa uma garantia incoerente antes que ela chegue ao banco."""
        erros = {}
        if not _texto(self.descricao):
            erros["descricao"] = "Diga o que esta garantia assegura."

        _recusa_outro_condominio(
            erros,
            "fornecedor",
            getattr(self, "fornecedor", None),
            self.condominio_id,
            "O fornecedor escolhido não é deste condomínio.",
        )

        if self.data_fim and self.data_inicio and self.data_fim < self.data_inicio:
            erros["data_fim"] = "O fim da garantia não pode ser anterior ao início."

        if erros:
            raise ValidationError(erros)

    def situacao_em(self, dia: date | None = None) -> str:
        """A situação da garantia na data informada."""
        return _situacao_por_prazo(
            ativo=self.ativo,
            data_inicio=self.data_inicio,
            data_fim=self.data_fim,
            antecedencia_dias=self.antecedencia_alerta_dias,
            referencia=_hoje(dia),
        )

    @property
    def situacao(self) -> str:
        """A situação da garantia hoje."""
        return self.situacao_em()

    @property
    def tom(self) -> str:
        """A cor com que a situação aparece na tela."""
        return TOM_POR_SITUACAO[self.situacao]


class GarantiaEquipamento(models.Model):
    """Um equipamento coberto pela garantia."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    garantia = models.ForeignKey(
        Garantia,
        on_delete=models.CASCADE,
        related_name="equipamentos",
        verbose_name="Garantia",
    )
    equipamento = models.ForeignKey(
        Equipamento,
        on_delete=models.PROTECT,
        related_name="garantias",
        verbose_name="Equipamento",
    )
    observacao = models.CharField(
        "Observação",
        max_length=120,
        blank=True,
        default="",
        help_text="O que varia neste equipamento dentro desta garantia.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Equipamento da garantia"
        verbose_name_plural = "Equipamentos da garantia"
        ordering = ["equipamento__nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["garantia", "equipamento"],
                name="garantia_equipamento_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.garantia} · {self.equipamento}"

    def save(self, *args, **kwargs):
        """Guarda o vínculo já normalizado, venha ele do formulário ou não."""
        self.observacao = _texto(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um equipamento de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "equipamento",
            getattr(self, "equipamento", None),
            getattr(self, "garantia", None) and self.garantia.condominio_id,
            "O equipamento escolhido não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


class GarantiaManutencao(models.Model):
    """Uma manutenção coberta pela garantia — o serviço que instalou a peça.

    É o vínculo que responde pela garantia de serviço: a mesma garantia cobre o
    equipamento trocado e o trabalho de quem o trocou.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    garantia = models.ForeignKey(
        Garantia,
        on_delete=models.CASCADE,
        related_name="manutencoes",
        verbose_name="Garantia",
    )
    manutencao = models.ForeignKey(
        Manutencao,
        on_delete=models.PROTECT,
        related_name="garantias",
        verbose_name="Manutenção",
    )
    observacao = models.CharField(
        "Observação",
        max_length=120,
        blank=True,
        default="",
        help_text="O que varia nesta manutenção dentro desta garantia.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Manutenção da garantia"
        verbose_name_plural = "Manutenções da garantia"
        ordering = ["-criado_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["garantia", "manutencao"],
                name="garantia_manutencao_unica",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.garantia} · {self.manutencao}"

    def save(self, *args, **kwargs):
        """Guarda o vínculo já normalizado, venha ele do formulário ou não."""
        self.observacao = _texto(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa uma manutenção de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "manutencao",
            getattr(self, "manutencao", None),
            getattr(self, "garantia", None) and self.garantia.condominio_id,
            "A manutenção escolhida não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


class GarantiaItemCompra(models.Model):
    """Um item de compra coberto pela garantia — o que foi comprado.

    O item de compra não tem condomínio próprio: ele pertence à compra, e é a
    compra que diz de qual condomínio ele é. Por isso a conferência de fronteira
    aqui passa pela compra.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    garantia = models.ForeignKey(
        Garantia,
        on_delete=models.CASCADE,
        related_name="itens_de_compra",
        verbose_name="Garantia",
    )
    item_compra = models.ForeignKey(
        ItemCompra,
        on_delete=models.PROTECT,
        related_name="garantias",
        verbose_name="Item de compra",
    )
    observacao = models.CharField(
        "Observação",
        max_length=120,
        blank=True,
        default="",
        help_text="O que varia neste item dentro desta garantia.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Item de compra da garantia"
        verbose_name_plural = "Itens de compra da garantia"
        ordering = ["-criado_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["garantia", "item_compra"],
                name="garantia_item_compra_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.garantia} · {self.item_compra}"

    def save(self, *args, **kwargs):
        """Guarda o vínculo já normalizado, venha ele do formulário ou não."""
        self.observacao = _texto(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um item de compra de outro condomínio."""
        erros = {}
        if self.item_compra_id and self.garantia_id:
            item = self.item_compra
            if item is not None and item.compra.condominio_id != self.garantia.condominio_id:
                erros["item_compra"] = "O item escolhido não é deste condomínio."
        if erros:
            raise ValidationError(erros)


# ---------------------------------------------------------------------------
# Documento
# ---------------------------------------------------------------------------


class DocumentoOperacionalQuerySet(models.QuerySet):
    """Leituras reutilizáveis do documento.

    Documento sem data de validade não vence: ata e regimento valem enquanto
    ninguém os substituir. É por isso que "sem validade" é uma resposta, e não
    a falta de uma.
    """

    def ativos(self):
        """Documentos que ainda contam."""
        return self.filter(ativo=True)

    def do_condominio(self, condominio):
        """Documentos deste condomínio. Sem condomínio resolvido, conjunto vazio."""
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def com_validade(self):
        """Ativos que têm data de validade."""
        return self.ativos().filter(data_validade__isnull=False)

    def sem_validade(self):
        """Ativos sem data de validade."""
        return self.ativos().filter(data_validade__isnull=True)

    def vencidos(self, hoje=None):
        """Ativos cuja validade passou."""
        return self.com_validade().filter(data_validade__lt=_hoje(hoje))

    def vencendo(self, hoje=None):
        """Válidos cuja validade entrou na antecedência do próprio tipo.

        A antecedência é do tipo do documento, e não do exemplar: é a mesma
        pergunta para todos os laudos do condomínio.
        """
        referencia = _hoje(hoje)
        return (
            self.com_validade()
            .filter(data_validade__gte=referencia)
            .annotate(
                abertura_do_aviso=_data_menos_dias(
                    "data_validade", "tipo_documento__antecedencia_alerta_padrao_dias"
                )
            )
            .filter(abertura_do_aviso__lte=referencia)
        )

    def do_tipo(self, tipo_documento):
        """Documentos deste tipo."""
        if tipo_documento is None or not getattr(tipo_documento, "pk", None):
            return self.none()
        return self.filter(tipo_documento_id=tipo_documento.pk)

    def buscar(self, termo):
        """Documentos cujo título, número ou emissor contém o termo."""
        termo = _texto(termo)
        if not termo:
            return self
        return self.filter(
            Q(titulo__icontains=termo)
            | Q(numero_referencia__icontains=termo)
            | Q(emissor__icontains=termo)
        )

    def na_ordem_de_atencao(self):
        """Da validade mais próxima à mais distante; sem validade, por último."""
        return self.order_by(F("data_validade").asc(nulls_last=True), "titulo")


class DocumentoOperacional(models.Model):
    """Um documento do condomínio, com validade quando ela existe.

    Ata, laudo, certificado, apólice, regimento: o documento pertence ao
    condomínio e pode não pertencer a mais nada. O que ele documenta fica nos
    vínculos — e o mesmo arquivo pode valer para um contrato e para um
    equipamento ao mesmo tempo, sem ser guardado duas vezes.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="documentos",
        verbose_name="Condomínio",
    )
    tipo_documento = models.ForeignKey(
        TipoDocumento,
        on_delete=models.PROTECT,
        related_name="documentos",
        verbose_name="Tipo de documento",
    )
    titulo = models.CharField(
        "Título",
        max_length=180,
        help_text="Como este documento é conhecido no condomínio.",
    )
    numero_referencia = models.CharField(
        "Número ou referência",
        max_length=80,
        blank=True,
        default="",
        help_text="Como o documento é identificado nele mesmo, quando houver número.",
    )
    data_emissao = models.DateField(
        "Emissão",
        null=True,
        blank=True,
        help_text="Quando o documento foi emitido, se souber.",
    )
    data_validade = models.DateField(
        "Validade",
        null=True,
        blank=True,
        help_text="Até quando o documento vale. Em branco, ele não vence.",
    )
    emissor = models.CharField(
        "Emissor",
        max_length=180,
        blank=True,
        default="",
        help_text="Quem emitiu o documento, quando não for um fornecedor cadastrado.",
    )
    observacao = models.TextField(
        "Observação",
        blank=True,
        default="",
        help_text="O que se sabe sobre o documento e não cabe nos outros campos.",
    )
    # Um comprovante anexo a um balancete é um documento do condomínio como
    # qualquer outro, mas guarda de onde veio: o balanço e a página do PDF.
    # É o que permite voltar ao original ao conferir uma despesa.
    balanco = models.ForeignKey(
        "balancos.BalancoMensal",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="documentos_operacionais",
        verbose_name="Balanço",
        help_text="O balancete de onde este documento veio, quando veio de um.",
    )
    pagina_origem = models.PositiveIntegerField(
        "Página de origem",
        null=True,
        blank=True,
        help_text="A página do balancete onde este documento começa.",
    )
    ativo = models.BooleanField(
        "Ativo",
        default=True,
        help_text="Desativar retira o documento do acompanhamento sem apagar o histórico.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="documentos_cadastrados",
        verbose_name="Cadastrado por",
        help_text="Quem cadastrou. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    # -- Acervo técnico ------------------------------------------------------
    # A prancha do prédio — a planta, o projeto, o laudo de engenharia — é um
    # documento como qualquer outro; o que a torna peça do acervo é a
    # disciplina. Sem disciplina, o documento continua sendo documento comum.
    disciplina = models.CharField(
        "Disciplina",
        max_length=20,
        choices=DisciplinaTecnica.choices,
        blank=True,
        default="",
        db_index=True,
        help_text="A que disciplina do prédio a prancha pertence. Em branco, não é acervo técnico.",
    )
    revisao = models.CharField(
        "Revisão",
        max_length=10,
        blank=True,
        default="",
        help_text="A revisão da prancha, quando houver (ex.: R01).",
    )
    prancha = models.CharField(
        "Prancha",
        max_length=30,
        blank=True,
        default="",
        help_text="A numeração da prancha no jogo, quando houver (ex.: 05/15).",
    )
    ficha = models.TextField(
        "Ficha",
        blank=True,
        default="",
        help_text="O que esta prancha mostra, em poucas linhas. É o que se lê no lugar do desenho.",
    )
    texto_extraido = models.TextField(
        "Texto extraído",
        blank=True,
        default="",
        help_text="O texto lido dos arquivos ligados, quando legível. Guardado para consulta.",
    )
    substituido_por = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="substitui",
        verbose_name="Substituído por",
        help_text="A revisão que tomou o lugar desta. A antiga continua acessível.",
    )
    locais = models.ManyToManyField(
        LocalOperacional,
        related_name="documentos_tecnicos",
        blank=True,
        verbose_name="Locais",
        help_text="Os locais do prédio cobertos por esta prancha.",
    )
    equipamentos = models.ManyToManyField(
        Equipamento,
        related_name="documentos_tecnicos",
        blank=True,
        verbose_name="Equipamentos",
        help_text="Os equipamentos cobertos por esta prancha.",
    )

    objects = DocumentoOperacionalQuerySet.as_manager()

    class Meta:
        verbose_name = "Documento"
        verbose_name_plural = "Documentos"
        ordering = ["-criado_em", "titulo"]
        constraints = [
            # Um número identifica um documento dentro do condomínio. Sem
            # número informado, nada é comparado: duas atas guardadas sem
            # número não são o mesmo documento por isso.
            models.UniqueConstraint(
                fields=["condominio", "tipo_documento", "numero_referencia"],
                condition=~Q(numero_referencia=""),
                name="documento_numero_unico_por_tipo",
            ),
        ]
        indexes = [
            models.Index(
                fields=["condominio", "data_validade"], name="doc_cond_validade_idx"
            ),
            models.Index(fields=["tipo_documento", "ativo"], name="doc_tipo_ativo_idx"),
            models.Index(fields=["condominio", "ativo"], name="doc_cond_ativo_idx"),
        ]

    def __str__(self) -> str:
        return self.titulo

    def save(self, *args, **kwargs):
        """Guarda o documento já normalizado, venha ele do formulário ou não."""
        self.titulo = _texto(self.titulo)
        self.numero_referencia = _texto(self.numero_referencia)
        self.emissor = _texto(self.emissor)
        self.observacao = _texto_longo(self.observacao)
        self.revisao = _texto(self.revisao)
        self.prancha = _texto(self.prancha)
        self.ficha = _texto_longo(self.ficha)
        # O texto lido de um PDF pode trazer CPF; ele sai mascarado como em
        # qualquer texto livre do Eithra.
        self.texto_extraido = _sem_cpf(self.texto_extraido)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um documento incoerente antes que ele chegue ao banco.

        Duas regras moram aqui porque dependem de outra tabela, e o banco não
        as alcança: o tipo é do mesmo condomínio do documento, e um tipo que
        exige validade não aceita documento sem data de validade.
        """
        erros = {}
        if not _texto(self.titulo):
            erros["titulo"] = "Dê um título ao documento."

        _recusa_outro_condominio(
            erros,
            "tipo_documento",
            getattr(self, "tipo_documento", None),
            self.condominio_id,
            "O tipo escolhido não é deste condomínio.",
        )

        tipo = getattr(self, "tipo_documento", None)
        if tipo is not None and tipo.exige_validade and self.data_validade is None:
            erros["data_validade"] = (
                f"Um documento do tipo «{tipo.nome}» precisa ter data de validade."
            )

        if len(_texto_longo(self.ficha)) > MAXIMO_DA_FICHA:
            erros["ficha"] = (
                f"A ficha deve ter no máximo {MAXIMO_DA_FICHA} caracteres."
            )

        if erros:
            raise ValidationError(erros)

    def situacao_em(self, dia: date | None = None) -> str:
        """A situação do documento na data informada.

        Sem data de validade, a resposta é "sem validade" — e não "vencido" nem
        "vigente": o documento simplesmente não foi feito para vencer.
        """
        if not self.ativo:
            return SituacaoVigencia.INATIVO
        if self.data_validade is None:
            return SituacaoVigencia.SEM_VALIDADE

        referencia = _hoje(dia)
        if self.data_validade < referencia:
            return SituacaoVigencia.VENCIDO

        antecedencia = 0
        if self.tipo_documento_id:
            antecedencia = self.tipo_documento.antecedencia_alerta_padrao_dias or 0
        if self.data_validade <= referencia + timedelta(days=antecedencia):
            return SituacaoVigencia.VENCENDO
        return SituacaoVigencia.VIGENTE

    @property
    def situacao(self) -> str:
        """A situação do documento hoje."""
        return self.situacao_em()

    @property
    def tom(self) -> str:
        """A cor com que a situação aparece na tela."""
        return TOM_POR_SITUACAO[self.situacao]

    @property
    def relacionado_a(self) -> str:
        """A que este documento está ligado, na ordem em que a gestão procura.

        Um certificado pode valer para o contrato e para o equipamento; a tela
        mostra o primeiro contexto — contrato, depois equipamento, garantia e
        fornecedor —, e "Condomínio" quando o documento não pertence a mais
        nada, que é o caso de uma ata ou de um regimento.
        """
        vinculo_contrato = self.contratos_vinculados.first()
        if vinculo_contrato is not None:
            return str(vinculo_contrato.contrato)

        vinculo_equipamento = self.equipamentos_vinculados.first()
        if vinculo_equipamento is not None:
            return str(vinculo_equipamento.equipamento)

        vinculo_garantia = self.garantias_vinculadas.first()
        if vinculo_garantia is not None:
            return str(vinculo_garantia.garantia)

        vinculo_fornecedor = self.fornecedores_vinculados.first()
        if vinculo_fornecedor is not None:
            return str(vinculo_fornecedor.fornecedor)

        return "Condomínio"


class ArquivoDocumento(models.Model):
    """O arquivo de um documento, guardado em storage privado.

    Guarda-se a referência do objeto — provedor, bucket e chave —, e nunca o
    arquivo em disco local nem uma URL pública. O acesso é gerado sob demanda,
    para quem tem autorização confirmada, com validade curta.

    Um documento pode ter mais de um arquivo: o original, o aditivo, o
    comprovante de entrega. Todos pertencem ao mesmo documento.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.CASCADE,
        related_name="arquivos",
        verbose_name="Documento",
    )
    nome_original = models.CharField(
        "Nome do arquivo",
        max_length=255,
        help_text="Como o arquivo chegou, para a gestão reconhecê-lo.",
    )
    storage_provider = models.CharField(
        "Provedor", max_length=50, blank=True, default=""
    )
    storage_bucket = models.CharField(
        "Local de armazenamento", max_length=150, blank=True, default=""
    )
    storage_key = models.CharField("Referência do objeto", max_length=500)
    mime_type = models.CharField("Tipo do arquivo", max_length=120)
    tamanho_bytes = models.PositiveBigIntegerField("Tamanho", default=0)
    sha256 = models.CharField(
        "Hash do arquivo",
        max_length=64,
        validators=[FORMATO_SHA256],
        help_text="Reconhece o mesmo arquivo repetido no mesmo documento.",
    )
    enviado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="documentos_enviados",
        verbose_name="Enviado por",
        help_text="Quem enviou. Preservado para rastreabilidade.",
    )
    enviado_em = models.DateTimeField("Enviado em", default=timezone.now)
    ativo = models.BooleanField(
        "Ativo",
        default=True,
        help_text="Desativar retira o arquivo de circulação sem apagar o registro.",
    )

    class Meta:
        verbose_name = "Arquivo do documento"
        verbose_name_plural = "Arquivos do documento"
        ordering = ["-enviado_em"]
        constraints = [
            # O mesmo arquivo não entra duas vezes no mesmo documento. Não se
            # impõe unicidade global do hash: o mesmo PDF pode existir
            # legitimamente em condomínios distintos.
            models.UniqueConstraint(
                fields=["documento", "sha256"],
                name="arquivo_unico_por_documento_e_hash",
            ),
            models.CheckConstraint(
                condition=Q(tamanho_bytes__gte=0),
                name="arquivo_tamanho_nao_negativo",
            ),
        ]
        indexes = [
            models.Index(fields=["sha256"], name="arqdocumento_sha_idx"),
        ]

    def __str__(self) -> str:
        return self.nome_original

    def clean(self):
        """Recusa uma referência que seja, na verdade, um endereço público."""
        super().clean()
        erros = erros_de_referencia_de_storage(self)
        if erros:
            raise ValidationError(erros)


class DocumentoFornecedor(models.Model):
    """Um documento que pertence a um fornecedor: contrato social, certidão."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.CASCADE,
        related_name="fornecedores_vinculados",
        verbose_name="Documento",
    )
    fornecedor = models.ForeignKey(
        Fornecedor,
        on_delete=models.PROTECT,
        related_name="documentos",
        verbose_name="Fornecedor",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Fornecedor do documento"
        verbose_name_plural = "Fornecedores do documento"
        ordering = ["fornecedor__nome_razao_social"]
        constraints = [
            models.UniqueConstraint(
                fields=["documento", "fornecedor"],
                name="documento_fornecedor_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.documento} · {self.fornecedor}"

    def clean(self):
        """Recusa um fornecedor de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "fornecedor",
            getattr(self, "fornecedor", None),
            getattr(self, "documento", None) and self.documento.condominio_id,
            "O fornecedor escolhido não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


class DocumentoContrato(models.Model):
    """Um documento que pertence a um contrato: a minuta assinada, o aditivo."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.CASCADE,
        related_name="contratos_vinculados",
        verbose_name="Documento",
    )
    contrato = models.ForeignKey(
        ContratoFornecedor,
        on_delete=models.PROTECT,
        related_name="documentos",
        verbose_name="Contrato",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Contrato do documento"
        verbose_name_plural = "Contratos do documento"
        ordering = ["-criado_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["documento", "contrato"],
                name="documento_contrato_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.documento} · {self.contrato}"

    def clean(self):
        """Recusa um contrato de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "contrato",
            getattr(self, "contrato", None),
            getattr(self, "documento", None) and self.documento.condominio_id,
            "O contrato escolhido não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


class DocumentoEquipamento(models.Model):
    """Um documento que pertence a um equipamento: o manual, o laudo, o certificado."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.CASCADE,
        related_name="equipamentos_vinculados",
        verbose_name="Documento",
    )
    equipamento = models.ForeignKey(
        Equipamento,
        on_delete=models.PROTECT,
        related_name="documentos",
        verbose_name="Equipamento",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Equipamento do documento"
        verbose_name_plural = "Equipamentos do documento"
        ordering = ["equipamento__nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["documento", "equipamento"],
                name="documento_equipamento_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.documento} · {self.equipamento}"

    def clean(self):
        """Recusa um equipamento de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "equipamento",
            getattr(self, "equipamento", None),
            getattr(self, "documento", None) and self.documento.condominio_id,
            "O equipamento escolhido não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


class DocumentoGarantia(models.Model):
    """Um documento que pertence a uma garantia: o termo, o certificado dela."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.CASCADE,
        related_name="garantias_vinculadas",
        verbose_name="Documento",
    )
    garantia = models.ForeignKey(
        Garantia,
        on_delete=models.PROTECT,
        related_name="documentos",
        verbose_name="Garantia",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Garantia do documento"
        verbose_name_plural = "Garantias do documento"
        ordering = ["-criado_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["documento", "garantia"],
                name="documento_garantia_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.documento} · {self.garantia}"

    def clean(self):
        """Recusa uma garantia de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "garantia",
            getattr(self, "garantia", None),
            getattr(self, "documento", None) and self.documento.condominio_id,
            "A garantia escolhida não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


class VinculoDocumentoTecnico(models.Model):
    """Um documento técnico ligado a uma demanda, manutenção ou projeto.

    A prancha da G2 responde à dúvida de quem abriu a demanda do hidrante: este
    vínculo é a ponte. Cada vínculo vale exatamente um alvo — a mesma prancha
    ligada à demanda e ao projeto são dois vínculos. Diferente das ligações por
    local e equipamento, que são M2M no documento, esta liga o documento a um
    fato operacional concreto.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.CASCADE,
        related_name="vinculos_tecnicos",
        verbose_name="Documento",
    )
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="documentos_tecnicos",
        verbose_name="Demanda",
    )
    manutencao = models.ForeignKey(
        Manutencao,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="documentos_tecnicos",
        verbose_name="Manutenção",
    )
    projeto = models.ForeignKey(
        "Projeto",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="documentos_tecnicos",
        verbose_name="Projeto",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="vinculos_tecnicos_criados",
        verbose_name="Ligado por",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Vínculo de documento técnico"
        verbose_name_plural = "Vínculos de documentos técnicos"
        ordering = ["-criado_em"]
        constraints = [
            # Exatamente um alvo: o vínculo diz a que este documento responde,
            # e responde a uma coisa só.
            models.CheckConstraint(
                name="vinculo_tecnico_um_alvo",
                check=(
                    Q(
                        demanda__isnull=False,
                        manutencao__isnull=True,
                        projeto__isnull=True,
                    )
                    | Q(
                        demanda__isnull=True,
                        manutencao__isnull=False,
                        projeto__isnull=True,
                    )
                    | Q(
                        demanda__isnull=True,
                        manutencao__isnull=True,
                        projeto__isnull=False,
                    )
                ),
            ),
            # O mesmo documento não se liga duas vezes ao mesmo alvo. Cada
            # alvo tem a sua unicidade; o NULL dos outros dois não colide.
            models.UniqueConstraint(
                fields=["documento", "demanda"],
                name="vinculo_tecnico_demanda_unico",
            ),
            models.UniqueConstraint(
                fields=["documento", "manutencao"],
                name="vinculo_tecnico_manutencao_unico",
            ),
            models.UniqueConstraint(
                fields=["documento", "projeto"],
                name="vinculo_tecnico_projeto_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.documento} · {self.alvo}"

    @property
    def alvo(self):
        """A que este vínculo se liga: a demanda, a manutenção ou o projeto."""
        return self.demanda or self.manutencao or self.projeto

    @property
    def tipo_alvo(self) -> str:
        """O nome do tipo de alvo, para a tela e para os rótulos."""
        if self.demanda_id:
            return "demanda"
        if self.manutencao_id:
            return "manutencao"
        if self.projeto_id:
            return "projeto"
        return ""

    def clean(self):
        """Recusa um vínculo com zero, dois ou mais alvos, ou de outra casa."""
        erros = {}
        campos = [
            campo
            for campo in ("demanda", "manutencao", "projeto")
            if getattr(self, f"{campo}_id", None)
        ]
        if len(campos) != 1:
            erros["demanda"] = (
                "Ligue o documento a exatamente uma demanda, manutenção ou projeto."
            )

        condominio_id = (
            getattr(self, "documento", None) and self.documento.condominio_id
        )
        for campo in campos:
            _recusa_outro_condominio(
                erros,
                campo,
                getattr(self, campo),
                condominio_id,
                "O alvo escolhido não é deste condomínio.",
            )
        if erros:
            raise ValidationError(erros)


class ProjetoQuerySet(models.QuerySet):
    """Leituras reutilizáveis do projeto."""

    def ativos(self):
        """Projetos em uso."""
        return self.filter(ativo=True)

    def do_condominio(self, condominio):
        """Projetos deste condomínio. Sem condomínio resolvido, conjunto vazio."""
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)


class Projeto(models.Model):
    """O esforço que o condomínio decidiu tocar, com começo e fim.

    O projeto é o guarda-chuva de um trabalho: a regularização do AVCB, a troca
    de bombas, a reforma do hall. Ele se abre em etapas e entregas — que ficam
    em ``ProjetoItem``, apontando para si mesmas — e se liga às demandas que o
    movem, em ``ProjetoDemanda``.

    O dinheiro não mora aqui: valor de projeto é assunto do balanço mensal, não
    deste cadastro.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="projetos",
        verbose_name="Condomínio",
    )
    nome = models.CharField(
        "Nome",
        max_length=200,
        help_text="O que este projeto é, em uma linha.",
    )
    identificacao = models.CharField(
        "Identificação",
        max_length=60,
        blank=True,
        default="",
        help_text="Como o projeto é referenciado em documento ou planilha, quando houver.",
    )
    descricao = models.TextField(
        "Descrição",
        blank=True,
        default="",
        help_text="O que mais importa saber sobre este projeto.",
    )
    status = models.CharField(
        "Situação",
        max_length=20,
        choices=StatusProjeto.choices,
        default=StatusProjeto.EM_ESTUDO,
        help_text="O ponto do andamento, declarado pela gestão.",
    )
    classe = models.CharField(
        "Classe",
        max_length=20,
        choices=ClasseProjeto.choices,
        blank=True,
        default="",
        help_text="O que este projeto representa: crítica, necessária, melhoria ou pedido. "
        "Vazio é 'ainda sem classe' — a assembleia cobra a escolha em vez de supor melhoria.",
    )
    fonte_do_valor = models.CharField(
        "Fonte do valor",
        max_length=20,
        choices=FonteDoValor.choices,
        default=FonteDoValor.ESTIMATIVA,
        help_text="De onde veio o valor previsto: orçamento recebido ou estimativa.",
    )
    data_inicio = models.DateField(
        "Início",
        null=True,
        blank=True,
        help_text="Quando o projeto começou, se já começou.",
    )
    data_prevista_fim = models.DateField(
        "Previsão de conclusão",
        null=True,
        blank=True,
        help_text="Quando o projeto deve terminar, se houver previsão.",
    )
    responsavel_interno = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="projetos_sob_responsabilidade",
        verbose_name="Responsável",
        help_text="Quem acompanha este projeto. O projeto permanece se a pessoa sair.",
    )
    observacao = models.TextField(
        "Observação",
        blank=True,
        default="",
        help_text="O que se sabe sobre este projeto e não cabe nos outros campos.",
    )
    ativo = models.BooleanField(
        "Ativo",
        default=True,
        help_text="Desativar retira o projeto de circulação sem apagar o histórico.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="projetos_cadastrados",
        verbose_name="Cadastrado por",
        help_text="Quem cadastrou. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    objects = ProjetoQuerySet.as_manager()

    class Meta:
        verbose_name = "Projeto"
        verbose_name_plural = "Projetos"
        ordering = ["nome"]
        indexes = [
            models.Index(fields=["condominio", "ativo"], name="projeto_cond_ativo_idx"),
        ]

    def __str__(self) -> str:
        return self.nome

    def save(self, *args, **kwargs):
        """Guarda o projeto já normalizado, venha ele do formulário ou não."""
        self.nome = _texto(self.nome)
        self.identificacao = _texto(self.identificacao)
        self.descricao = _texto_longo(self.descricao)
        self.observacao = _texto_longo(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um projeto sem nome ou com prazo incoerente."""
        erros = {}
        if not _texto(self.nome):
            erros["nome"] = "Dê um nome ao projeto."
        if (
            self.data_inicio is not None
            and self.data_prevista_fim is not None
            and self.data_prevista_fim < self.data_inicio
        ):
            erros["data_prevista_fim"] = (
                "A previsão de conclusão não pode ser anterior ao início."
            )
        if erros:
            raise ValidationError(erros)

    # -- Leitura do andamento ---------------------------------------------------
    #
    # O progresso e os totais são leituras, nunca campos guardados: mudam a cada
    # entrega que avança ou valor que se corrige, e um campo precisaria ser
    # reescrito por alguém a cada vez. A régua do progresso é simples e dita:
    # quantas entregas já foram concluídas sobre o total de entregas.

    @property
    def entregas(self):
        """As entregas do projeto — as linhas que se concluem uma a uma."""
        return self.itens.filter(tipo=TipoItemProjeto.ENTREGA)

    @property
    def total_de_entregas(self) -> int:
        """Quantas entregas o projeto tem, somadas todas as etapas."""
        return self.entregas.count()

    @property
    def entregas_concluidas(self) -> int:
        """Quantas entregas já foram concluídas."""
        return self.entregas.filter(status=StatusProjeto.CONCLUIDO).count()

    @property
    def progresso(self) -> int:
        """O andamento em porcentagem de entregas concluídas. Sem entregas, zero."""
        total = self.total_de_entregas
        if not total:
            return 0
        return round(self.entregas_concluidas * 100 / total)

    def _soma_de_valores(self, campo: str) -> Decimal:
        """Soma um valor em todos os itens do projeto, ignorando os vazios."""
        total = self.itens.aggregate(soma=models.Sum(campo))["soma"]
        return total or Decimal("0")

    @property
    def previsto_total(self) -> Decimal:
        """Quanto se estima gastar no projeto, somadas as etapas e entregas."""
        return self._soma_de_valores("valor_previsto")

    @property
    def contratado_total(self) -> Decimal:
        """Quanto já foi contratado no projeto, somadas as etapas e entregas."""
        return self._soma_de_valores("valor_contratado")


class ProjetoItem(models.Model):
    """Uma etapa do projeto, ou uma entrega dentro de uma etapa.

    A hierarquia é a mesma tabela apontando para si mesma: uma etapa não tem
    pai, uma entrega tem a etapa como pai. O ``tipo`` diz o nível. Assim os três
    níveis do RVE — projeto, etapa, entrega — cabem em uma tabela só.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    projeto = models.ForeignKey(
        Projeto,
        on_delete=models.CASCADE,
        related_name="itens",
        verbose_name="Projeto",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="filhos",
        verbose_name="Item superior",
        help_text="A etapa à qual esta entrega pertence. Em branco, é uma etapa.",
    )
    tipo = models.CharField(
        "Tipo",
        max_length=20,
        choices=TipoItemProjeto.choices,
        default=TipoItemProjeto.ETAPA,
        help_text="O nível deste item: etapa ou entrega.",
    )
    nome = models.CharField("Nome", max_length=200)
    descricao = models.TextField(
        "Descrição",
        blank=True,
        default="",
        help_text="O que este item compreende.",
    )
    status = models.CharField(
        "Situação",
        max_length=20,
        choices=StatusProjeto.choices,
        default=StatusProjeto.EM_ESTUDO,
        help_text="O ponto do andamento deste item.",
    )
    ordem = models.PositiveIntegerField(
        "Ordem",
        default=0,
        help_text="Posição do item dentro do nível, para ler na sequência certa.",
    )
    observacao = models.TextField(
        "Observação",
        blank=True,
        default="",
        help_text="O que se sabe sobre este item e não cabe nos outros campos.",
    )
    # O dinheiro da obra mora na entrega, não no projeto: é a linha que se
    # contrata e se paga. O que o projeto tem é a soma — do previsto e do
    # contratado —, lida na hora. Vazio não é zero: um valor ausente é uma
    # pergunta ainda sem resposta, e não um gasto de nada.
    valor_previsto = models.DecimalField(
        "Valor previsto",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Quanto se estima gastar nesta entrega.",
    )
    valor_contratado = models.DecimalField(
        "Valor contratado",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Quanto foi de fato contratado para esta entrega.",
    )
    fornecedor = models.ForeignKey(
        Fornecedor,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="itens_de_projeto",
        verbose_name="Fornecedor",
        help_text="Quem executa esta entrega, quando já se sabe.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        verbose_name = "Item de projeto"
        verbose_name_plural = "Itens de projeto"
        ordering = ["projeto", "ordem", "nome"]
        indexes = [
            models.Index(
                fields=["projeto", "tipo"], name="projetoitem_proj_tipo_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.projeto} · {self.nome}"

    def save(self, *args, **kwargs):
        """Guarda o item já normalizado."""
        self.nome = _texto(self.nome)
        self.descricao = _texto_longo(self.descricao)
        self.observacao = _texto_longo(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um item sem nome ou com item superior de outro projeto."""
        erros = {}
        if not _texto(self.nome):
            erros["nome"] = "Dê um nome ao item."
        if self.parent_id is not None and self.parent_id == self.id:
            erros["parent"] = "Um item não pode ser superior de si mesmo."
        elif (
            self.parent is not None
            and self.projeto_id
            and self.parent.projeto_id != self.projeto_id
        ):
            erros["parent"] = "O item superior pertence a outro projeto."
        if erros:
            raise ValidationError(erros)


class ProjetoDemanda(models.Model):
    """Uma demanda que move um projeto.

    Vínculo explícito: a mesma demanda pode servir a mais de um projeto, e um
    projeto costuma reunir várias demandas. A demanda é o que acontece no dia;
    o projeto é o esforço que ela alimenta.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    projeto = models.ForeignKey(
        Projeto,
        on_delete=models.CASCADE,
        related_name="demandas_vinculadas",
        verbose_name="Projeto",
    )
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.PROTECT,
        related_name="projetos_vinculados",
        verbose_name="Demanda",
    )
    observacao = models.CharField(
        "Observação",
        max_length=120,
        blank=True,
        default="",
        help_text="O que varia nesta demanda dentro deste projeto.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Demanda do projeto"
        verbose_name_plural = "Demandas do projeto"
        ordering = ["-criado_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["projeto", "demanda"],
                name="projeto_demanda_unico",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.projeto} · {self.demanda}"

    def save(self, *args, **kwargs):
        """Guarda o vínculo já normalizado."""
        self.observacao = _texto(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa uma demanda de outro condomínio."""
        erros = {}
        _recusa_outro_condominio(
            erros,
            "demanda",
            getattr(self, "demanda", None),
            getattr(self, "projeto", None) and self.projeto.condominio_id,
            "A demanda escolhida não é deste condomínio.",
        )
        if erros:
            raise ValidationError(erros)


# -- Atas -----------------------------------------------------------------------
#
# A ata guarda o que a assembleia decidiu. Nada é interpretado por máquina
# nesta fase: a gestão lê o PDF e registra os itens à mão, com página e trecho.
# O que os modelos abaixo acrescentam é a memória do que ficou decidido e a
# ligação disso com o dinheiro — a demanda, o projeto e o balanço.


class Ata(models.Model):
    """O registro de uma reunião do condomínio.

    A ata se prende ao PDF que a sustenta — um documento operacional, que já
    tem guarda e acesso temporário próprios — e se abre em itens. A situação diz
    apenas se alguém já releu a ata e registrou o que ela decidiu.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="atas",
        verbose_name="Condomínio",
    )
    tipo = models.CharField(
        "Tipo",
        max_length=20,
        choices=TipoAta.choices,
        default=TipoAta.AGO,
    )
    data = models.DateField("Data da reunião")
    assunto = models.CharField(
        "Assunto",
        max_length=200,
        help_text="O que a reunião tratou, em uma linha.",
    )
    pauta = models.TextField(
        "Pauta",
        blank=True,
        default="",
        help_text="Um item da pauta por linha, copiado do edital.",
    )
    presentes = models.PositiveIntegerField(
        "Presentes ou representados",
        null=True,
        blank=True,
        help_text="Quantas pessoas estiveram presentes ou representadas.",
    )
    registrada = models.BooleanField(
        "Registrada em cartório",
        default=False,
    )
    registro_cartorio = models.CharField(
        "Número do registro",
        max_length=80,
        blank=True,
        default="",
    )
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="atas",
        verbose_name="Documento",
        help_text="O PDF da ata, no armazenamento dos documentos.",
    )
    situacao = models.CharField(
        "Situação",
        max_length=20,
        choices=SituacaoAta.choices,
        default=SituacaoAta.RASCUNHO,
    )
    observacao = models.TextField(
        "Observação",
        blank=True,
        default="",
        help_text="O que se sabe sobre a ata e não cabe nos outros campos.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="atas_criadas",
        verbose_name="Cadastrada por",
    )
    criado_em = models.DateTimeField("Criada em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizada em", auto_now=True)

    class Meta:
        verbose_name = "Ata"
        verbose_name_plural = "Atas"
        ordering = ["-data", "-criado_em"]
        indexes = [
            models.Index(fields=["condominio", "data"], name="ata_cond_data_idx"),
            models.Index(fields=["condominio", "situacao"], name="ata_cond_situacao_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.get_tipo_display()} de {self.data:%d/%m/%Y} — {self.assunto}"

    @property
    def linhas_da_pauta(self) -> list[str]:
        """A pauta como a tela a lê: uma linha por item, sem linhas vazias."""
        return [linha.strip() for linha in (self.pauta or "").splitlines() if linha.strip()]

    @property
    def conferida(self) -> bool:
        """Diz se a ata já foi relida pela gestão."""
        return self.situacao == SituacaoAta.CONFERIDA

    def save(self, *args, **kwargs):
        """Guarda a ata com os textos já normalizados."""
        self.assunto = _texto(self.assunto)
        self.pauta = _texto_longo(self.pauta)
        self.registro_cartorio = _texto(self.registro_cartorio)
        self.observacao = _texto_longo(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        """Exige o que dá sentido à ata."""
        erros = {}
        if not _texto(self.assunto):
            erros["assunto"] = "Diga o assunto da reunião."
        if self.registrada and not _texto(self.registro_cartorio):
            erros["registro_cartorio"] = "Informe o número do registro."
        if erros:
            raise ValidationError(erros)


class ItemAta(models.Model):
    """Uma coisa que a ata decidiu, registrou ou apenas discutiu.

    O item é lido da ata pela pessoa, com página e trecho. O tipo diz o que
    fazer com ele: uma decisão pede acompanhamento, uma regra vale sem prazo,
    uma aprovação financeira cruza com o balanço. Nada aqui é adivinhado — o
    campo que a ata não informou fica vazio.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ata = models.ForeignKey(
        Ata,
        on_delete=models.CASCADE,
        related_name="itens",
        verbose_name="Ata",
    )
    numero = models.PositiveIntegerField("Ordem na ata", default=1)
    tipo = models.CharField("Tipo", max_length=20, choices=TipoItemAta.choices)
    resumo = models.CharField(
        "Resumo",
        max_length=300,
        help_text="O que a ata decidiu, em uma frase.",
    )
    trecho = models.TextField(
        "Trecho",
        blank=True,
        default="",
        help_text="Uma citação curta da ata, como ela está escrita.",
    )
    pagina = models.PositiveSmallIntegerField(
        "Página",
        null=True,
        blank=True,
        help_text="Em que página da ata este item está.",
    )
    pauta_numero = models.PositiveSmallIntegerField(
        "Item da pauta",
        null=True,
        blank=True,
        help_text="A que linha da pauta este item responde.",
    )
    votacao = models.CharField(
        "Votação",
        max_length=20,
        choices=VotacaoItemAta.choices,
        default=VotacaoItemAta.NAO_INFORMADO,
    )
    responsavel_ata = models.CharField(
        "Responsável na ata",
        max_length=120,
        blank=True,
        default="",
        help_text="Como a ata nomeia quem ficou responsável.",
    )
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="itens_de_ata",
        verbose_name="Responsável",
        help_text="Quem a gestão definiu para acompanhar.",
    )
    prazo = models.DateField(
        "Prazo",
        null=True,
        blank=True,
        help_text="Até quando isto deve acontecer.",
    )
    prazo_origem = models.CharField(
        "Origem do prazo",
        max_length=10,
        choices=OrigemDoPrazo.choices,
        default=OrigemDoPrazo.GESTAO,
    )
    situacao = models.CharField(
        "Situação",
        max_length=20,
        choices=SituacaoItemAta.choices,
        default=SituacaoItemAta.ABERTO,
    )
    substitui = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="substituido_por",
        verbose_name="Substitui",
        help_text="A decisão anterior que este item altera.",
    )
    ata_citada = models.ForeignKey(
        Ata,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="citada_por",
        verbose_name="Ata citada",
        help_text="A ata que este item cita, quando ela está no sistema.",
    )
    ata_citada_texto = models.CharField(
        "Ata citada (texto)",
        max_length=200,
        blank=True,
        default="",
        help_text="Como o item cita a outra ata, quando ela não foi localizada.",
    )
    projeto = models.ForeignKey(
        Projeto,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="itens_de_ata",
        verbose_name="Projeto",
    )
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="itens_de_ata",
        verbose_name="Demanda",
    )

    # Campos que só valem para uma aprovação financeira.
    valor_aprovado = models.DecimalField(
        "Valor aprovado",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )
    fonte = models.CharField(
        "Fonte",
        max_length=20,
        choices=FonteDaAprovacao.choices,
        blank=True,
        default="",
    )
    parcelas = models.PositiveSmallIntegerField(
        "Parcelas",
        null=True,
        blank=True,
        help_text="Em quantas parcelas o valor entra.",
    )
    primeira_competencia = models.DateField(
        "Primeira competência",
        null=True,
        blank=True,
        help_text="Primeiro dia do mês da primeira parcela.",
    )
    rateio = models.CharField(
        "Rateio",
        max_length=20,
        choices=RateioItemAta.choices,
        blank=True,
        default="",
    )
    chave_receita = models.CharField(
        "Chave da receita",
        max_length=60,
        blank=True,
        default="",
        help_text="Texto que identifica a receita no balancete, ex.: TAXA EXTRA.",
    )

    class Meta:
        verbose_name = "Item da ata"
        verbose_name_plural = "Itens da ata"
        ordering = ["numero", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["ata", "numero"], name="item_ata_numero_unico"
            ),
        ]
        indexes = [
            models.Index(fields=["situacao", "prazo"], name="item_ata_situacao_idx"),
            models.Index(fields=["tipo"], name="item_ata_tipo_idx"),
        ]

    def __str__(self) -> str:
        return self.resumo

    @property
    def eh_financeira(self) -> bool:
        """Diz se este item é uma aprovação de dinheiro."""
        return self.tipo == TipoItemAta.FINANCEIRA

    @property
    def em_acompanhamento(self) -> bool:
        """Diz se este item ainda pede acompanhamento."""
        return self.situacao in (
            SituacaoItemAta.ABERTO,
            SituacaoItemAta.AGUARDANDO,
        )

    def vencido(self, referencia: date | None = None) -> bool:
        """Diz se o item está em aberto e com o prazo já passado."""
        if not self.em_acompanhamento or self.prazo is None:
            return False
        return self.prazo < _hoje(referencia)

    def save(self, *args, **kwargs):
        """Guarda o item com os textos normalizados e as regras de nascimento.

        Três decisões acontecem aqui: o CPF nunca chega ao banco; a regra e o
        assunto discutido nascem concluídos, porque não pedem ação; e, quando o
        item diz que substitui outro, o anterior passa a substituído — a decisão
        velha sai de circulação sem ser apagada.
        """
        self.resumo = _texto(_sem_cpf(self.resumo))
        self.trecho = _texto_longo(_sem_cpf(self.trecho))
        self.responsavel_ata = _texto(_sem_cpf(self.responsavel_ata))
        if self._state.adding and self.tipo in TIPOS_QUE_NASCEM_CONCLUIDOS:
            self.situacao = SituacaoItemAta.CONCLUIDO
        super().save(*args, **kwargs)
        if self.substitui_id:
            ItemAta.objects.filter(pk=self.substitui_id).exclude(
                situacao=SituacaoItemAta.SUBSTITUIDO
            ).update(situacao=SituacaoItemAta.SUBSTITUIDO)

    def clean(self):
        """Recusa um item incoerente antes que ele chegue ao banco.

        Tudo o que o item aponta — a ata citada, o projeto, a demanda, a decisão
        anterior — tem de ser do mesmo condomínio da ata. A fronteira do
        condomínio vale para toda relação.
        """
        erros = {}
        if not _texto(self.resumo):
            erros["resumo"] = "Resuma o que a ata decidiu."
        if self.tipo == TipoItemAta.REFERENCIA and not (
            self.ata_citada_id or _texto(self.ata_citada_texto)
        ):
            erros["ata_citada_texto"] = "Diga qual ata é citada."
        condominio_id = self.ata.condominio_id if self.ata_id else None
        _recusa_outro_condominio(
            erros, "ata_citada", self.ata_citada, condominio_id,
            "A ata citada não é deste condomínio.",
        )
        _recusa_outro_condominio(
            erros, "projeto", self.projeto, condominio_id,
            "O projeto escolhido não é deste condomínio.",
        )
        _recusa_outro_condominio(
            erros, "demanda", self.demanda, condominio_id,
            "A demanda escolhida não é deste condomínio.",
        )
        if self.substitui_id and self.substitui_id == self.pk:
            erros["substitui"] = "Um item não pode substituir a si mesmo."
        if erros:
            raise ValidationError(erros)


class HistoricoItemAta(models.Model):
    """A memória de um item da ata.

    Cada linha conta o que mudou, quando e por quem. Nunca é reescrita: criar o
    item, mudar a situação, o prazo ou o vínculo acrescenta uma linha, e o que
    já foi dito continua dito.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.ForeignKey(
        ItemAta,
        on_delete=models.CASCADE,
        related_name="historico",
        verbose_name="Item",
    )
    data_hora = models.DateTimeField("Data e hora", default=timezone.now, editable=False)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="historicos_de_item_de_ata",
        verbose_name="Registrado por",
    )
    texto = models.TextField(
        "Texto",
        blank=True,
        default="",
        help_text="O que aconteceu, em uma frase.",
    )
    arquivo = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="historicos_de_item_de_ata",
        verbose_name="Arquivo",
    )

    class Meta:
        verbose_name = "Histórico do item da ata"
        verbose_name_plural = "Históricos dos itens da ata"
        ordering = ["data_hora", "id"]

    def __str__(self) -> str:
        return self.texto or "Atualização"

    def save(self, *args, **kwargs):
        """Guarda o histórico com o texto já limpo de CPF."""
        self.texto = _texto_longo(_sem_cpf(self.texto))
        super().save(*args, **kwargs)


class PagamentoItemAta(models.Model):
    """OBSOLETO. Uma linha de despesa do balanço que paga um item da ata.

    Substituído por ``apps.balancos.models.VinculoDePagamento``, que liga a
    linha do balanço a qualquer alvo — manutenção, demanda, entrega de projeto
    ou item de ata. A tabela não é apagada nesta entrega; fica sem uso, mantida
    só para não perder o histórico, e será removida depois da conferência de que
    nada mais depende dela.

    O vínculo era a linha do balanço, identificada pelo seu número estável — a
    mesma linha não paga dois itens, e por isso a chave era (balanço, linha). O
    valor e a competência eram copiados da linha no momento da ligação, para que
    o que foi ligado continuasse legível mesmo que o balanço fosse substituído.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.ForeignKey(
        ItemAta,
        on_delete=models.CASCADE,
        related_name="pagamentos",
        verbose_name="Item da ata",
    )
    balanco = models.ForeignKey(
        BalancoMensal,
        on_delete=models.PROTECT,
        related_name="pagamentos_de_itens_de_ata",
        verbose_name="Balanço",
    )
    linha_id = models.CharField("Linha", max_length=64)
    descricao = models.CharField("Descrição", max_length=255)
    valor = models.DecimalField("Valor", max_digits=12, decimal_places=2)
    competencia = models.DateField("Competência")

    class Meta:
        verbose_name = "Pagamento do item da ata"
        verbose_name_plural = "Pagamentos dos itens da ata"
        ordering = ["competencia", "descricao"]
        constraints = [
            models.UniqueConstraint(
                fields=["balanco", "linha_id"],
                name="pagamento_item_ata_linha_unica",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.descricao} · {self.valor}"


class ImportacaoAta(models.Model):
    """A ata que chegou em arquivo, entre a leitura e a conferência.

    A importação é o rascunho da ata: guarda o texto lido do arquivo e o que a
    leitura propôs (o JSON em ``leitura``), para a síndica conferir antes de
    gravar. Enquanto não é gravada, nada dela existe como ata — e o que a IA
    propôs fica guardado como proposta, nunca como fato.

    O documento é o arquivo original, que sustenta a ata depois de gravada.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="importacoes_de_ata",
        verbose_name="Condomínio",
    )
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="importacoes_de_ata",
        verbose_name="Documento",
        help_text="O arquivo original da ata, no armazenamento dos documentos.",
    )
    nome_do_arquivo = models.CharField(
        "Nome do arquivo",
        max_length=255,
        blank=True,
        default="",
        help_text="O nome que a pessoa deu ao arquivo, só para reconhecê-lo.",
    )
    texto_extraido = models.TextField(
        "Texto extraído",
        blank=True,
        default="",
        help_text="O texto lido do PDF ou reconhecido por OCR na imagem.",
    )
    leitura = models.JSONField(
        "Leitura",
        default=dict,
        blank=True,
        help_text="O que as regras e a IA local propuseram, como rascunho.",
    )
    situacao = models.CharField(
        "Situação",
        max_length=20,
        choices=SituacaoImportacaoAta.choices,
        default=SituacaoImportacaoAta.LENDO,
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="importacoes_de_ata",
        verbose_name="Importada por",
    )
    criado_em = models.DateTimeField("Importada em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizada em", auto_now=True)

    class Meta:
        verbose_name = "Importação de ata"
        verbose_name_plural = "Importações de ata"
        ordering = ["criado_em", "id"]
        indexes = [
            models.Index(
                fields=["condominio", "situacao"], name="importacao_cond_sit_idx"
            ),
        ]

    def __str__(self) -> str:
        return self.nome_do_arquivo or f"Importação de {self.criado_em:%d/%m/%Y}"

    @property
    def em_andamento(self) -> bool:
        """Diz se a importação ainda espera conferência."""
        return self.situacao in (
            SituacaoImportacaoAta.LENDO,
            SituacaoImportacaoAta.PARA_CONFERIR,
        )


class PropostaFornecedor(models.Model):
    """O orçamento que chegou em arquivo para uma entrega ou uma demanda.

    A proposta não é o contrato: é o que se lê, se confere e se compara antes de
    escolher. Por isso ela pertence a uma entrega de projeto **ou** a uma
    demanda — nunca às duas, nunca a nenhuma.

    O que a leitura tirou do arquivo fica em ``itens``; o que ela não conseguiu
    fechar sozinha fica em ``verificacao``, como pergunta pronta. O arquivo
    original é o documento. Nada aqui vira gasto: escolher a proposta escreve o
    valor contratado na entrega, e é o projeto que soma.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="propostas_de_fornecedor",
        verbose_name="Condomínio",
    )
    projeto_item = models.ForeignKey(
        ProjetoItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="propostas",
        verbose_name="Entrega ou etapa",
        help_text="A entrega do projeto a que esta proposta responde.",
    )
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="propostas_de_fornecedor",
        verbose_name="Demanda",
        help_text="A demanda a que esta proposta responde.",
    )
    manutencao = models.ForeignKey(
        "manutencoes.Manutencao",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="propostas",
        verbose_name="Ocorrência de manutenção",
        help_text="A ocorrência do plano preventivo a que esta proposta responde.",
    )
    documento = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="propostas",
        verbose_name="Documento",
        help_text="O arquivo original da proposta.",
    )
    fornecedor = models.ForeignKey(
        Fornecedor,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="propostas",
        verbose_name="Fornecedor",
        help_text="O cadastro casado pelo CNPJ, quando ele existe.",
    )
    fornecedor_nome = models.CharField(
        "Fornecedor (como lido)",
        max_length=180,
        blank=True,
        default="",
        help_text="O nome lido do arquivo, mesmo sem cadastro.",
    )
    cnpj = models.CharField(
        "CNPJ",
        max_length=20,
        blank=True,
        default="",
        help_text="Guardado só com os dígitos, como lido no arquivo.",
    )
    valor_total_declarado = models.DecimalField(
        "Total declarado",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="O total que a proposta declara. Vazio não é zero.",
    )
    itens = models.JSONField(
        "Itens",
        default=list,
        blank=True,
        help_text="O que a leitura reconheceu: descrição, quantidade, unidade, valor.",
    )
    verificacao = models.JSONField(
        "Verificação",
        default=list,
        blank=True,
        help_text="As conferências automáticas, com a pergunta de cada atenção.",
    )
    situacao = models.CharField(
        "Situação",
        max_length=20,
        choices=SituacaoProposta.choices,
        default=SituacaoProposta.RECEBIDA,
    )
    escolhida_em = models.DateTimeField(
        "Escolhida em",
        null=True,
        blank=True,
        help_text="Quando a gestão escolheu esta proposta.",
    )
    descartada_em = models.DateTimeField(
        "Descartada em",
        null=True,
        blank=True,
        help_text="Quando a proposta saiu da comparação.",
    )
    motivo_descarte = models.CharField(
        "Motivo do descarte",
        max_length=200,
        blank=True,
        default="",
        help_text="Por que a proposta saiu da comparação. Vazio quando não se disse.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="propostas_registradas",
        verbose_name="Registrada por",
    )
    criado_em = models.DateTimeField("Recebida em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        verbose_name = "Proposta de fornecedor"
        verbose_name_plural = "Propostas de fornecedor"
        ordering = ["criado_em", "id"]
        constraints = [
            # Uma proposta responde a uma entrega, a uma demanda ou a uma
            # ocorrência de manutenção — exatamente um destino. P2 — ou a
            # nenhum: a proposta que chegou por "Recebi uma proposta" espera a
            # gestão decidir para onde vai.
            models.CheckConstraint(
                condition=(
                    Q(projeto_item__isnull=True, demanda__isnull=True, manutencao__isnull=True)
                    | Q(projeto_item__isnull=False, demanda__isnull=True, manutencao__isnull=True)
                    | Q(projeto_item__isnull=True, demanda__isnull=False, manutencao__isnull=True)
                    | Q(projeto_item__isnull=True, demanda__isnull=True, manutencao__isnull=False)
                ),
                name="proposta_um_destino",
            ),
        ]
        indexes = [
            models.Index(
                fields=["condominio", "situacao"], name="proposta_cond_sit_idx"
            ),
            models.Index(fields=["projeto_item"], name="proposta_item_idx"),
            models.Index(fields=["demanda"], name="proposta_demanda_idx"),
            models.Index(fields=["manutencao"], name="proposta_manut_idx"),
        ]

    def __str__(self) -> str:
        return self.fornecedor_nome or f"Proposta de {self.criado_em:%d/%m/%Y}"

    def save(self, *args, **kwargs):
        """Guarda a proposta já normalizada."""
        self.fornecedor_nome = _texto(self.fornecedor_nome)
        self.cnpj = somente_digitos(self.cnpj)
        self.motivo_descarte = _texto(self.motivo_descarte)
        super().save(*args, **kwargs)

    @property
    def total_para_contrato(self) -> Decimal | None:
        """O valor que a proposta leva ao contrato: o que ela declara."""
        return self.valor_total_declarado

    def resumo_dos_itens(self) -> int:
        """Quantas linhas a leitura reconheceu na proposta."""
        return len(self.itens or [])

    def servicos(self) -> list[dict]:
        """P1 — Os serviços lidos, na ordem da proposta, com ou sem valor."""
        lista = []
        for linha in self.itens or []:
            if not isinstance(linha, dict):
                continue
            descricao = (linha.get("descricao") or "").strip()
            if descricao:
                lista.append(
                    {
                        "descricao": descricao,
                        "valor": linha.get("valor") or "",
                        "quantidade": linha.get("quantidade") or "",
                        "unidade": linha.get("unidade") or "",
                        "origem": linha.get("origem") or "regra",
                    }
                )
        return lista

    def condicoes_lidas(self) -> list[str]:
        """P1 — Pagamento, prazo, validade e garantia: o que não é serviço."""
        dados = self.verificacao
        if isinstance(dados, dict):
            return [c for c in (dados.get("condicoes") or []) if isinstance(c, str)]
        return []

    def conferencias(self) -> list[dict]:
        """As conferências automáticas, no formato antigo (lista) ou no novo.

        A verificação passou a guardar também o escopo lido pela IA, sob a chave
        ``ia``. Propostas gravadas antes disso têm só a lista — e continuam
        sendo lidas aqui, sem migração de dado.
        """
        dados = self.verificacao
        if isinstance(dados, dict):
            return list(dados.get("conferencias") or [])
        return list(dados or [])

    def escopo_da_ia(self) -> dict | None:
        """O escopo lido pela IA, quando houve serviço de leitura configurado."""
        dados = self.verificacao
        if isinstance(dados, dict):
            ia = dados.get("ia")
            return ia if isinstance(ia, dict) else None
        return None

    def atencoes(self) -> int:
        """Quantas conferências pedem atenção ou apontam falta."""
        return sum(
            1
            for linha in self.conferencias()
            if linha.get("nivel") in (NivelDaVerificacao.ATENCAO, NivelDaVerificacao.FALTA)
        )


# ---------------------------------------------------------------------------
# Convenção e regimento
# ---------------------------------------------------------------------------
#
# A convenção define os números que o sistema aplica — o limite de alçada, a
# antecedência da convocação, o quórum, as procurações e os horários do
# regimento. O regimento define o que é infração e quanto pesa. O módulo
# ``convencao`` é quem lê e aplica, sempre citando o artigo de onde veio.


def _hora_entre(hora, inicio, fim) -> bool:
    """Diz se a hora está no intervalo [inicio, fim], que pode virar o dia."""
    if hora is None:
        return False
    if inicio <= fim:
        return inicio <= hora < fim
    return hora >= inicio or hora < fim


class RegrasDaConvencao(models.Model):
    """Os números da convenção, um por condomínio, com o artigo de cada um.

    Cada valor mora aqui, e não no código: a convenção muda de prédio para
    prédio e por emenda. O sistema aplica o que está escrito — o limite da
    alçada, a antecedência e o quórum da assembleia, as procurações e os
    horários do regimento — e sempre diz o artigo de onde veio.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.OneToOneField(
        Condominio,
        on_delete=models.CASCADE,
        related_name="regras_da_convencao",
        verbose_name="Condomínio",
    )
    limite_conselho_percentual = models.DecimalField(
        "Limite do conselho (% da receita mensal)",
        max_digits=5,
        decimal_places=2,
        default=Decimal("20"),
        help_text="Despesas comuns — Art. 6 §1º.",
    )
    antecedencia_convocacao_dias = models.PositiveSmallIntegerField(
        "Antecedência da convocação (dias)",
        default=5,
        help_text="Assembleias — Art. 5 §1º.",
    )
    quorum_primeira_convocacao = models.DecimalField(
        "Quórum da primeira convocação",
        max_digits=5,
        decimal_places=4,
        default=Decimal("0.6667"),
        help_text="Fração das unidades aptas — Art. 5 §4º.",
    )
    procuracoes_por_pessoa = models.PositiveSmallIntegerField(
        "Procurações por pessoa",
        default=3,
        help_text="Assembleias — Art. 7.",
    )
    inadimplente_vota = models.BooleanField(
        "Unidade em atraso vota",
        default=False,
        help_text="Assembleias — Art. 5 §6º.",
    )
    mandato_sindico_anos = models.PositiveSmallIntegerField(
        "Mandato do síndico (anos)",
        default=1,
    )
    recurso_multa_dias = models.PositiveSmallIntegerField(
        "Prazo de recurso da multa (dias)",
        default=10,
    )
    silencio_inicio = models.TimeField(
        "Silêncio a partir de",
        default=time(22, 0),
        help_text="Regimento — item 10.",
    )
    silencio_fim = models.TimeField(
        "Silêncio até",
        default=time(8, 0),
        help_text="Regimento — item 10.",
    )
    mudanca_inicio = models.TimeField(
        "Mudança a partir de",
        default=time(8, 0),
        help_text="Regimento — item 15.",
    )
    mudanca_fim = models.TimeField(
        "Mudança até",
        default=time(18, 0),
        help_text="Regimento — item 15.",
    )
    criado_em = models.DateTimeField("Criada em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizada em", auto_now=True)

    class Meta:
        verbose_name = "Regras da convenção"
        verbose_name_plural = "Regras da convenção"

    def __str__(self) -> str:
        return f"Regras da convenção · {self.condominio}"

    @property
    def limite_em_reais(self) -> Decimal:
        """O limite do conselho em reais: o percentual sobre a arrecadação."""
        base = self.condominio.arrecadacao_ordinaria_mensal or Decimal("0")
        return (base * self.limite_conselho_percentual / Decimal("100")).quantize(
            Decimal("0.01")
        )

    def horario_de_silencio(self, hora) -> bool:
        """Diz se a hora cai no período de silêncio, que vira o dia."""
        return _hora_entre(hora, self.silencio_inicio, self.silencio_fim)

    def horario_de_mudanca(self, hora) -> bool:
        """Diz se a hora está dentro do horário permitido para mudança."""
        return _hora_entre(hora, self.mudanca_inicio, self.mudanca_fim)


class UnidadeEmAtraso(models.Model):
    """Uma unidade marcada em atraso — e por isso sem direito a voto.

    A gestão marca à mão ou importa a relação de inadimplência da administradora.
    O valor devido é dado de cobrança: a assembleia sabe que a unidade não vota,
    mas nunca mostra o número na tela de apresentação.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.CASCADE,
        related_name="unidades_em_atraso",
        verbose_name="Condomínio",
    )
    unidade = models.ForeignKey(
        "comunidade.Unidade",
        on_delete=models.CASCADE,
        related_name="registros_em_atraso",
        verbose_name="Unidade",
    )
    valor = models.DecimalField(
        "Valor devido",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Vazio não é zero — e o valor nunca aparece na apresentação.",
    )
    observacao = models.CharField(
        "Observação", max_length=200, blank=True, default=""
    )
    marcado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="atrasos_marcados",
        verbose_name="Marcado por",
    )
    criado_em = models.DateTimeField("Marcado em", auto_now_add=True)

    class Meta:
        verbose_name = "Unidade em atraso"
        verbose_name_plural = "Unidades em atraso"
        constraints = [
            models.UniqueConstraint(
                fields=["condominio", "unidade"],
                name="unidade_em_atraso_unica",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.unidade} em atraso"


class ProcuracaoAssembleia(models.Model):
    """Uma procuração: alguém vota no lugar de outra pessoa.

    A convenção limita quantas procurações uma pessoa pode receber e impede que
    quem responde pela gestão acumule votos por procuração. A recusa é do
    domínio, no ato de registrar.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.CASCADE,
        related_name="procuracoes_de_assembleia",
        verbose_name="Condomínio",
    )
    outorgante = models.ForeignKey(
        "comunidade.Pessoa",
        on_delete=models.CASCADE,
        related_name="procuracoes_concedidas",
        verbose_name="Outorgante",
    )
    procurador = models.ForeignKey(
        "comunidade.Pessoa",
        on_delete=models.CASCADE,
        related_name="procuracoes_recebidas",
        verbose_name="Procurador",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="procuracoes_registradas",
        verbose_name="Registrada por",
    )
    criado_em = models.DateTimeField("Registrada em", auto_now_add=True)

    class Meta:
        verbose_name = "Procuração de assembleia"
        verbose_name_plural = "Procurações de assembleia"
        ordering = ["criado_em", "id"]

    def __str__(self) -> str:
        return f"{self.outorgante} → {self.procurador}"


class OcorrenciaRegimento(models.Model):
    """Uma infração ao regimento registrada contra uma unidade.

    A ocorrência nasce de um relato — da portaria, de uma demanda ou da própria
    síndica — e vira, depois de confirmada, advertência ou multa. O sistema
    conta as reincidências em doze meses e sugere a medida; quem aplica é a
    síndica, depois de consultar o conselho. Nada é aplicado sozinho.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="ocorrencias_do_regimento",
        verbose_name="Condomínio",
    )
    unidade = models.ForeignKey(
        "comunidade.Unidade",
        on_delete=models.PROTECT,
        related_name="ocorrencias_do_regimento",
        verbose_name="Unidade",
    )
    data = models.DateField("Data da ocorrência")
    item = models.CharField(
        "Item do regimento",
        max_length=40,
        choices=ItemDoRegimento.choices,
    )
    gravidade = models.CharField(
        "Gravidade",
        max_length=10,
        choices=GravidadeDaOcorrencia.choices,
        default=GravidadeDaOcorrencia.LEVE,
    )
    descricao = models.TextField("Descrição", blank=True, default="")
    evidencia = models.ForeignKey(
        DocumentoOperacional,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ocorrencias_do_regimento",
        verbose_name="Evidência",
        help_text="Opcional: a foto ou o documento que sustenta a ocorrência.",
    )
    origem = models.CharField(
        "Origem",
        max_length=20,
        choices=OrigemDaOcorrencia.choices,
        default=OrigemDaOcorrencia.SINDICA,
    )
    medida = models.CharField(
        "Medida",
        max_length=20,
        choices=MedidaDaOcorrencia.choices,
        blank=True,
        default="",
        help_text="Vazia enquanto a síndica não aplica.",
    )
    conselho_consultado = models.BooleanField(
        "Conselho consultado",
        default=False,
        help_text="A multa só se aplica depois de o conselho ser consultado.",
    )
    aplicada_em = models.DateTimeField("Aplicada em", null=True, blank=True)
    texto = models.TextField(
        "Texto da notificação",
        blank=True,
        default="",
        help_text="Gerado ao aplicar: cita o artigo, a data e o prazo de recurso.",
    )
    recurso_decisao = models.TextField("Decisão do recurso", blank=True, default="")
    registrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="ocorrencias_registradas",
        verbose_name="Registrada por",
    )
    criado_em = models.DateTimeField("Registrada em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizada em", auto_now=True)

    class Meta:
        verbose_name = "Ocorrência do regimento"
        verbose_name_plural = "Ocorrências do regimento"
        ordering = ["-data", "-criado_em"]
        indexes = [
            models.Index(
                fields=["condominio", "unidade", "item"],
                name="ocorr_cond_unid_item_idx",
            ),
            models.Index(fields=["condominio", "data"], name="ocorr_cond_data_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.get_item_display()} · {self.unidade} · {self.data:%d/%m/%Y}"

    def save(self, *args, **kwargs):
        """Guarda a ocorrência com os textos já normalizados."""
        self.descricao = _texto_longo(self.descricao)
        self.texto = _texto_longo(self.texto)
        self.recurso_decisao = _texto_longo(self.recurso_decisao)
        super().save(*args, **kwargs)

    @property
    def aplicada(self) -> bool:
        """Diz se a ocorrência já virou advertência ou multa."""
        return self.aplicada_em is not None


class TipoItemDePauta(models.TextChoices):
    INFORME = "informe", "Informe (sem votação)"
    VOTACAO = "votacao", "Para votar"


class QuorumDaPauta(models.TextChoices):
    SIMPLES = "simples", "Maioria simples dos presentes"
    DOIS_TERCOS = "dois_tercos", "2/3 dos condôminos"
    UNANIMIDADE = "unanimidade", "Unanimidade"


class ItemDePauta(models.Model):
    """Um assunto que a síndica põe na pauta da assembleia — com ou sem dinheiro.

    Entra e sai quando ela quiser: remover só desliga (``ativo``), nada se apaga.
    O texto aparece no telão da assembleia: nunca nome de morador nem unidade.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio, on_delete=models.PROTECT, related_name="itens_de_pauta", verbose_name="Condomínio"
    )
    titulo = models.CharField("Assunto", max_length=160)
    proposta = models.TextField("O que se propõe", blank=True, default="")
    tipo = models.CharField("Tipo", max_length=12, choices=TipoItemDePauta.choices, default=TipoItemDePauta.VOTACAO)
    quorum = models.CharField("Quórum", max_length=12, choices=QuorumDaPauta.choices, default=QuorumDaPauta.SIMPLES)
    ordem = models.PositiveIntegerField("Ordem", default=0)
    ativo = models.BooleanField("Na pauta", default=True)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="itens_de_pauta_criados",
        verbose_name="Criado por",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        verbose_name = "Item de pauta"
        verbose_name_plural = "Itens de pauta"
        ordering = ["ordem", "criado_em"]

    def __str__(self) -> str:
        return self.titulo

    @property
    def partes(self) -> dict:
        """74 — o texto livre e as etapas ("- [x] …" / "- [ ] …") da proposta."""
        from .assembleia_tela import partes_da_proposta

        return partes_da_proposta(self.proposta)
