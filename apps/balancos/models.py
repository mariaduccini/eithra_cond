"""Modelos do domínio de balanços mensais.

O balanço mensal é o agregado canônico do documento financeiro que a
administração envia todo mês. Ele não é conta bancária, lançamento, boleto,
cobrança, fornecedor, nota fiscal, manutenção ou orçamento: é a leitura
estruturada e validável de um documento mensal.

O Eithra não é um ERP contábil. Ele interpreta o que a administração já produz e
transforma isso em compreensão, acompanhamento e transparência.

O arquivo original não é guardado no sistema de arquivos local: ele fica em
storage externo privado, e aqui se guarda apenas a referência ao objeto.
"""
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.balancos.categorias import CategoriaEithra, SistemaManutencao
from apps.balancos.constants import (
    LayoutBalanco,
    ProcessamentoBalanco,
    StatusBalanco,
    StatusImportacao,
    TipoVinculoEvidencia,
    VersaoDaPrestacao,
)
from apps.condominios.models import Condominio
from apps.core.storage import FORMATO_SHA256, erros_de_referencia_de_storage

# Tipos de imagem aceitos numa evidência visual. A lista é do domínio e vive
# aqui porque é o modelo que recusa o que não é imagem — a borda usa a mesma
# lista, para não existirem duas respostas para a mesma pergunta.
MIMES_DE_EVIDENCIA = ("image/jpeg", "image/png", "image/webp")


class BalancoMensal(models.Model):
    """Balanço de um mês de um condomínio, em uma versão.

    O registro representa o balanço já confirmado pela gestão: o resultado da
    leitura é apresentado, a gestão confirma a importação e só então o mês
    passa a valer. Não existe etapa formal de revisão.

    O mesmo mês pode ter mais de uma versão. Quando a administradora envia um
    documento corrigido, cria-se uma nova versão que substitui a anterior — e a
    anterior permanece, marcada como substituída. Nada é sobrescrito em
    silêncio.

    A competência é sempre o primeiro dia do mês de referência: ela representa
    o mês, não um dia financeiro específico.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="balancos",
        verbose_name="condomínio",
    )
    competencia = models.DateField(
        "competência",
        help_text="Primeiro dia do mês de referência.",
    )
    versao = models.PositiveIntegerField("versão", default=1)
    substitui = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="versoes_corrigidas",
        verbose_name="substitui",
        help_text="Versão anterior deste mesmo mês, quando esta a corrige.",
    )
    status = models.CharField(
        "situação",
        max_length=20,
        choices=StatusBalanco.choices,
        default=StatusBalanco.VALIDADO,
    )
    status_processamento = models.CharField(
        "processamento",
        max_length=20,
        choices=ProcessamentoBalanco.choices,
        default=ProcessamentoBalanco.PENDENTE,
    )
    layout_detectado = models.CharField(
        "layout detectado",
        max_length=20,
        choices=LayoutBalanco.choices,
        default=LayoutBalanco.DESCONHECIDO,
    )
    schema_versao = models.PositiveIntegerField("versão do schema", default=1)

    # O que o sistema entendeu do documento, antes de qualquer confirmação
    # humana. Nunca é tratado como oficial.
    dados_extraidos = models.JSONField("dados extraídos", default=dict, blank=True)
    # O que a gestão confirmou ou corrigiu. É o estado oficial do mês.
    dados_validados = models.JSONField("dados validados", default=dict, blank=True)
    inconsistencias = models.JSONField("inconsistências", default=list, blank=True)
    # Apenas agregados úteis para listagem e comparação entre meses.
    resumo = models.JSONField("resumo", default=dict, blank=True)
    # O saldo final que a administradora informou na prestação de contas, quando
    # a gestão o registra. Serve só para conferir contra o saldo calculado do
    # mês — a diferença aparece na transparência, em âmbar, para a gestão.
    saldo_administradora = models.DecimalField(
        "saldo informado pela administradora",
        max_digits=14,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Saldo final informado pela administradora, para conferência.",
    )

    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="balancos_criados",
        verbose_name="criado por",
    )
    criado_em = models.DateTimeField("criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("atualizado em", auto_now=True)
    validado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="balancos_validados",
        verbose_name="validado por",
    )
    validado_em = models.DateTimeField("validado em", null=True, blank=True)

    class Meta:
        verbose_name = "balanço mensal"
        verbose_name_plural = "balanços mensais"
        ordering = ["-competencia", "-versao"]
        constraints = [
            # A mesma versão não existe duas vezes para o mesmo mês.
            models.UniqueConstraint(
                fields=["condominio", "competencia", "versao"],
                name="balanco_unico_por_competencia_e_versao",
            ),
            # Uma competência tem uma única versão em vigor: validada ou
            # publicada. As versões anteriores continuam guardadas, marcadas
            # como substituídas — por isso a unicidade vale apenas fora desse
            # estado. É assim que se sabe qual versão é a atual, sem precisar
            # de campo redundante.
            models.UniqueConstraint(
                fields=["condominio", "competencia"],
                condition=~Q(status=StatusBalanco.SUBSTITUIDO),
                name="balanco_em_vigor_unico_por_competencia",
            ),
            models.CheckConstraint(
                condition=Q(versao__gte=1),
                name="balanco_versao_minima",
            ),
            # A competência representa o mês inteiro, nunca um dia avulso.
            models.CheckConstraint(
                condition=Q(competencia__day=1),
                name="balanco_competencia_no_primeiro_dia",
            ),
        ]
        indexes = [
            models.Index(
                fields=["condominio", "status"],
                name="balanco_condominio_status_idx",
            ),
        ]

    def clean(self):
        super().clean()
        erros: dict[str, str] = {}

        if self.competencia and self.competencia.day != 1:
            erros["competencia"] = (
                "A competência representa o mês: use sempre o primeiro dia."
            )
        if self.versao is not None and self.versao < 1:
            erros["versao"] = "A versão começa em 1."

        if self.substitui_id:
            erros.update(self._erros_de_substituicao())

        if self.status in (StatusBalanco.VALIDADO, StatusBalanco.PUBLICADO):
            if not self.validado_em:
                erros["validado_em"] = (
                    "Um balanço validado registra quando foi validado."
                )
            if not self.validado_por_id:
                erros["validado_por"] = "Um balanço validado registra quem validou."

        if erros:
            raise ValidationError(erros)

    def _erros_de_substituicao(self) -> dict:
        """A substituição só vale dentro do mesmo mês do mesmo condomínio."""
        if self.pk and self.substitui_id == self.pk:
            return {"substitui": "Um balanço não substitui a si mesmo."}

        anterior = self.substitui
        erros: dict[str, str] = {}

        if self.condominio_id and anterior.condominio_id != self.condominio_id:
            erros["substitui"] = "A versão substituída pertence a outro condomínio."
        if self.competencia and anterior.competencia != self.competencia:
            erros["substitui"] = "A versão substituída é de outra competência."
        if (
            self.versao is not None
            and anterior.versao is not None
            and self.versao <= anterior.versao
        ):
            erros["versao"] = "A versão nova precisa ser maior que a substituída."

        return erros

    def __str__(self) -> str:
        if not self.competencia:
            return "Balanço sem competência"
        return f"Balanço {self.competencia:%m/%Y} v{self.versao} · {self.get_status_display()}"


class OrigemRegra(models.TextChoices):
    """De onde veio uma regra de classificação."""

    CORRECAO = "correcao", "Correção da gestão"
    IA_CONFIRMADA = "ia_confirmada", "Sugestão da IA confirmada"


class RegraClassificacao(models.Model):
    """O que o condomínio ensinou sobre como classificar um lançamento.

    Toda correção manual de categoria vira uma regra: no mês seguinte, a mesma
    despesa — o mesmo fornecedor, ou a mesma descrição sem números nem datas —
    já nasce classificada, sem repetir a pergunta. A regra nunca decide valor
    nem total: ela responde só à pergunta "a que categoria isto pertence", e é
    por isso que ela pode ser aplicada a um mês inteiro sem tocar no que o
    documento declarou.

    A chave é normalizada sem números nem datas para que "Taxa 01/2026" e
    "Taxa 02/2026" sejam a mesma regra. Quando a linha traz um fornecedor, é
    ele que vira a chave: é a pista mais estável entre meses.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.CASCADE,
        related_name="regras_classificacao",
        verbose_name="condomínio",
    )
    chave = models.CharField(
        "chave",
        max_length=255,
        help_text="Fornecedor ou descrição sem números nem datas.",
    )
    categoria = models.CharField(
        "categoria", max_length=30, choices=CategoriaEithra.choices
    )
    sistema = models.CharField(
        "sistema",
        max_length=30,
        choices=SistemaManutencao.choices,
        blank=True,
        default="",
    )
    origem = models.CharField(
        "origem",
        max_length=20,
        choices=OrigemRegra.choices,
        default=OrigemRegra.CORRECAO,
    )
    criada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="regras_classificacao_criadas",
        verbose_name="criada por",
    )
    criada_em = models.DateTimeField("criada em", auto_now_add=True)
    atualizada_em = models.DateTimeField("atualizada em", auto_now=True)

    class Meta:
        verbose_name = "regra de classificação"
        verbose_name_plural = "regras de classificação"
        ordering = ["-atualizada_em"]
        constraints = [
            # Uma regra por chave, por condomínio: aprender de novo atualiza a
            # mesma regra, em vez de criar uma segunda resposta para a mesma
            # pergunta.
            models.UniqueConstraint(
                fields=["condominio", "chave"],
                name="regra_unica_por_condominio_e_chave",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.chave} → {self.get_categoria_display()}"


class DocumentoBalanco(models.Model):
    """Metadados do arquivo original de um balanço.

    O arquivo em si vive em storage externo privado. Aqui ficam a referência do
    objeto e o que ajuda a reconhecê-lo: nome, tipo, tamanho e hash.

    Nunca se guarda URL pública, URL assinada, token ou senha. A URL temporária
    é gerada sob demanda, quando alguém autorizado precisa do arquivo — nunca
    fica persistida.

    O versionamento é do balanço, não do documento: uma versão corrigida é um
    novo balanço, com o seu próprio documento.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    balanco = models.ForeignKey(
        BalancoMensal,
        on_delete=models.PROTECT,
        related_name="documentos",
        verbose_name="balanço",
    )
    nome_original = models.CharField("nome original", max_length=255)
    storage_provider = models.CharField(
        "provedor", max_length=50, blank=True, default=""
    )
    storage_bucket = models.CharField(
        "local de armazenamento", max_length=150, blank=True, default=""
    )
    storage_key = models.CharField("referência do objeto", max_length=500)
    mime_type = models.CharField(
        "tipo do arquivo", max_length=120, blank=True, default=""
    )
    tamanho_bytes = models.PositiveBigIntegerField("tamanho", default=0)
    sha256 = models.CharField(
        "hash do arquivo",
        max_length=64,
        validators=[FORMATO_SHA256],
        help_text="Necessário para reconhecer o mesmo arquivo mais tarde.",
    )
    enviado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="documentos_balanco_enviados",
        verbose_name="enviado por",
    )
    enviado_em = models.DateTimeField("enviado em", default=timezone.now)
    ativo = models.BooleanField("ativo", default=True)

    class Meta:
        verbose_name = "documento de balanço"
        verbose_name_plural = "documentos de balanço"
        ordering = ["-enviado_em"]
        constraints = [
            # O mesmo arquivo não entra duas vezes no mesmo balanço. Não se
            # impõe unicidade global do hash: o mesmo PDF pode existir
            # legitimamente em condomínios distintos.
            models.UniqueConstraint(
                fields=["balanco", "sha256"],
                name="documento_unico_por_balanco_e_hash",
            ),
            models.CheckConstraint(
                condition=Q(tamanho_bytes__gte=0),
                name="documento_tamanho_nao_negativo",
            ),
        ]
        indexes = [
            # Apenas apoio à procura por arquivo repetido. A decisão de tratar
            # como duplicidade é da gestão, não do banco.
            models.Index(fields=["sha256"], name="documento_sha256_idx"),
        ]

    def clean(self):
        super().clean()
        erros: dict[str, str] = {}

        erros.update(erros_de_referencia_de_storage(self))

        if self.tamanho_bytes is not None and self.tamanho_bytes < 0:
            erros["tamanho_bytes"] = "O tamanho do arquivo não pode ser negativo."

        if erros:
            raise ValidationError(erros)

    def __str__(self) -> str:
        return self.nome_original or str(self.pk)


class EvidenciaVisualBalanco(models.Model):
    """Uma foto que explica algo do mês, presa a um contexto do balanço.

    A evidência é complementar e nunca substitui lançamento, documento, nota
    fiscal ou justificativa: ela existe para mostrar, não para provar. Por isso
    o vínculo é obrigatório — uma foto solta não explica despesa nenhuma — e por
    isso a legenda é curta: é uma frase sobre a imagem, não um relatório.

    O arquivo vive no mesmo bucket privado dos documentos, e aqui fica apenas a
    referência do objeto. Nunca se guarda URL pública nem assinada: o acesso é
    gerado sob demanda, como no documento original.

    ``exibir_aos_moradores`` não publica nada. Ele apenas marca que a gestão
    assume a imagem como elegível para uma transparência futura — a publicação
    para o morador será uma fase própria, com decisão própria.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    balanco = models.ForeignKey(
        BalancoMensal,
        on_delete=models.PROTECT,
        related_name="evidencias",
        verbose_name="balanço",
    )
    tipo_vinculo = models.CharField(
        "vínculo",
        max_length=20,
        choices=TipoVinculoEvidencia.choices,
    )
    referencia = models.CharField(
        "referência do vínculo",
        max_length=64,
        blank=True,
        default="",
        help_text=(
            "Identificador do lançamento, código da categoria, ou vazio no "
            "destaque do mês."
        ),
    )

    # Referência do objeto no storage privado. Nunca a URL em si.
    storage_provider = models.CharField("provedor", max_length=50, blank=True, default="")
    storage_bucket = models.CharField(
        "local de armazenamento", max_length=150, blank=True, default=""
    )
    storage_key = models.CharField("referência do objeto", max_length=500)
    mime_type = models.CharField("tipo da imagem", max_length=120)
    tamanho_bytes = models.PositiveBigIntegerField("tamanho", default=0)
    sha256 = models.CharField(
        "hash do arquivo",
        max_length=64,
        validators=[FORMATO_SHA256],
        help_text="Reconhece a mesma imagem repetida no mesmo vínculo.",
    )

    legenda = models.CharField("legenda", max_length=200, blank=True, default="")
    exibir_aos_moradores = models.BooleanField(
        "elegível para os moradores", default=False
    )

    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="evidencias_balanco_criadas",
        verbose_name="criado por",
    )
    criado_em = models.DateTimeField("criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("atualizado em", auto_now=True)

    # Remover uma evidência é desativá-la, não apagá-la: o registro permanece
    # para que o histórico do mês não perca a explicação que já existiu.
    ativo = models.BooleanField("ativo", default=True)
    removido_em = models.DateTimeField("removido em", null=True, blank=True)

    class Meta:
        verbose_name = "evidência visual de balanço"
        verbose_name_plural = "evidências visuais de balanço"
        ordering = ["criado_em"]
        constraints = [
            # A mesma imagem não entra duas vezes no mesmo vínculo. A unicidade
            # vale apenas entre as ativas: uma evidência removida não impede
            # que a gestão anexe de novo a mesma foto e mude de ideia.
            models.UniqueConstraint(
                fields=["balanco", "tipo_vinculo", "referencia", "sha256"],
                condition=Q(ativo=True),
                name="evidencia_unica_por_vinculo_e_hash",
            ),
            models.CheckConstraint(
                condition=Q(tamanho_bytes__gte=0),
                name="evidencia_tamanho_nao_negativo",
            ),
            # Só imagem entra aqui. PDF, vídeo e executável são recusados no
            # banco, e não apenas na validação da borda.
            models.CheckConstraint(
                condition=Q(mime_type__in=MIMES_DE_EVIDENCIA),
                name="evidencia_mime_permitido",
            ),
            # Uma evidência inativa é uma evidência removida: sem a data, não
            # se saberia quando ela saiu do mês.
            models.CheckConstraint(
                condition=~Q(ativo=False, removido_em__isnull=True),
                name="evidencia_removida_registra_quando",
            ),
        ]
        indexes = [
            # Apoio à listagem de um vínculo — e à contagem do limite de fotos.
            models.Index(
                fields=["balanco", "tipo_vinculo", "referencia"],
                name="evidencia_vinculo_idx",
            ),
            # Apoio à futura consulta de transparência: só ativas e elegíveis.
            models.Index(
                fields=["balanco", "ativo", "exibir_aos_moradores"],
                name="evidencia_visivel_idx",
            ),
        ]

    def clean(self):
        super().clean()
        erros: dict[str, str] = {}

        erros.update(erros_de_referencia_de_storage(self))

        if self.tamanho_bytes is not None and self.tamanho_bytes < 0:
            erros["tamanho_bytes"] = "O tamanho da imagem não pode ser negativo."

        if self.tipo_vinculo == TipoVinculoEvidencia.DESTAQUE and self.referencia:
            erros["referencia"] = (
                "O destaque do mês não é um lançamento: não há referência a guardar."
            )
        if self.tipo_vinculo != TipoVinculoEvidencia.DESTAQUE and not self.referencia:
            erros["referencia"] = "Escolha a que esta foto está ligada."

        if erros:
            raise ValidationError(erros)

    def __str__(self) -> str:
        return self.legenda or f"Evidência {self.get_tipo_vinculo_display()} · {self.pk}"


# Tom visual de cada estado na listagem. O texto é que informa o que aconteceu;
# a cor apenas ajuda a ler a lista de longe.
TOM_POR_STATUS_DE_IMPORTACAO = {
    StatusImportacao.RECEBIDO: "info",
    StatusImportacao.PROCESSANDO: "info",
    StatusImportacao.PRONTO: "primary",
    StatusImportacao.ERRO: "danger",
    StatusImportacao.CONFIRMADO: "success",
    StatusImportacao.DESCARTADO: "secondary",
}


class ImportacaoBalanco(models.Model):
    """Tentativa de importação de um balanço, ainda não confirmada.

    Este registro representa um arquivo recebido — não um balanço. Enquanto
    existe só aqui, nada do mês mudou: nenhum valor passa a valer, nenhuma
    competência é criada. O ``BalancoMensal`` só nasce quando a gestão confirma
    a importação.

    É por isso que upload, processamento e resultado preliminar não são
    balanço. Confundir os dois faria o sistema aceitar como oficial um arquivo
    que ninguém conferiu.

    A importação é transitória: pode expirar ou ser recusada. Recusada, ela é
    excluída — enquanto não virou balanço, nada do mês dependia dela. O que já
    foi confirmado não se exclui: o mês existe, e o recebimento é o seu
    comprovante.

    O arquivo vive em storage externo privado. Aqui ficam apenas a referência
    do objeto e os metadados que ajudam a reconhecê-lo — nunca URL pública,
    URL assinada, token ou segredo.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="importacoes_balanco",
        verbose_name="condomínio",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="importacoes_balanco_criadas",
        verbose_name="recebido por",
    )
    criado_em = models.DateTimeField("recebido em", auto_now_add=True)
    atualizado_em = models.DateTimeField("atualizado em", auto_now=True)

    status = models.CharField(
        "situação da importação",
        max_length=20,
        choices=StatusImportacao.choices,
        default=StatusImportacao.RECEBIDO,
    )

    # Identificação do arquivo, como ele chegou.
    nome_original = models.CharField("nome do arquivo", max_length=255)
    mime_type = models.CharField(
        "tipo do arquivo", max_length=120, blank=True, default=""
    )
    tamanho_bytes = models.PositiveBigIntegerField("tamanho", default=0)
    sha256 = models.CharField(
        "hash do arquivo",
        max_length=64,
        validators=[FORMATO_SHA256],
        help_text="Reconhece o mesmo arquivo para o mesmo condomínio.",
    )

    # Referência do objeto no storage privado. Nunca a URL em si.
    storage_provider = models.CharField(
        "provedor", max_length=50, blank=True, default=""
    )
    storage_bucket = models.CharField(
        "local de armazenamento", max_length=150, blank=True, default=""
    )
    storage_key = models.CharField(
        "referência do objeto", max_length=500, blank=True, default=""
    )

    # O layout já pode ser detectado na entrada. Mesmo assim, não se antecipa
    # leitura financeira: resultado continua vazio e sem inconsistências.
    schema_versao = models.PositiveIntegerField("versão do schema", default=1)
    layout_detectado = models.CharField(
        "layout detectado",
        max_length=20,
        choices=LayoutBalanco.choices,
        default=LayoutBalanco.DESCONHECIDO,
    )
    resultado_extraido = models.JSONField("resultado da leitura", default=dict, blank=True)
    inconsistencias = models.JSONField("inconsistências", default=list, blank=True)

    # Texto humano e curto sobre a falha de recebimento. Nunca guarda segredo,
    # URL assinada ou resposta bruta do provedor.
    erro_processamento = models.TextField("erro no recebimento", blank=True, default="")

    expira_em = models.DateTimeField("expira em", null=True, blank=True)
    confirmado_em = models.DateTimeField("confirmado em", null=True, blank=True)
    descartado_em = models.DateTimeField("descartado em", null=True, blank=True)

    class Meta:
        verbose_name = "importação de balanço"
        verbose_name_plural = "importações de balanço"
        ordering = ["-criado_em"]
        constraints = [
            models.CheckConstraint(
                condition=Q(tamanho_bytes__gte=0),
                name="importacao_tamanho_nao_negativo",
            ),
            # O descarte e a confirmação são exclusivos: uma importação não tem
            # os dois desfechos ao mesmo tempo.
            models.CheckConstraint(
                condition=~Q(confirmado_em__isnull=False, descartado_em__isnull=False),
                name="importacao_um_unico_desfecho",
            ),
        ]
        indexes = [
            # Apoio à detecção de duplicidade por condomínio e arquivo. Não há
            # unicidade: o mesmo PDF pode voltar legitimamente, e a decisão de
            # tratar como repetição é da gestão, não do banco.
            models.Index(
                fields=["condominio", "sha256"],
                name="importacao_condominio_sha_idx",
            ),
            models.Index(
                fields=["condominio", "status"],
                name="importacao_cond_status_idx",
            ),
        ]

    def clean(self):
        super().clean()
        erros: dict[str, str] = {}

        erros.update(erros_de_referencia_de_storage(self))

        if self.tamanho_bytes is not None and self.tamanho_bytes < 0:
            erros["tamanho_bytes"] = "O tamanho do arquivo não pode ser negativo."

        if self.confirmado_em and self.descartado_em:
            erros["descartado_em"] = (
                "Uma importação não é confirmada e descartada ao mesmo tempo."
            )

        if erros:
            raise ValidationError(erros)

    @property
    def descartada(self) -> bool:
        return self.status == StatusImportacao.DESCARTADO

    @property
    def tom_do_estado(self) -> str:
        """Tom visual do estado, para a listagem. Nunca a única informação."""
        return TOM_POR_STATUS_DE_IMPORTACAO.get(self.status, "secondary")

    def _situacao_e_tom(self) -> tuple[str, str]:
        """O que aconteceu com a importação, dito a quem está lendo a lista.

        O estado técnico responde "em que passo o arquivo está"; a gestão
        precisa saber outra coisa: se já existe leitura para conferir, se ainda
        não há o que ler, ou se o mês já passou a valer. Por isso a frase vem do
        que a importação tem — não só do passo em que ela parou.
        """
        if self.confirmado_em:
            return "Balanço confirmado", "success"
        if self.descartada:
            return self.get_status_display(), "secondary"
        if self.status in (StatusImportacao.RECEBIDO, StatusImportacao.PROCESSANDO):
            return self.get_status_display(), self.tom_do_estado
        if self.status == StatusImportacao.ERRO:
            return self.get_status_display(), "danger"
        if (
            self.status == StatusImportacao.PRONTO
            and self.layout_detectado
            in (LayoutBalanco.ATUAL_CANONICO, LayoutBalanco.LEGADO)
            and self.resultado_extraido
        ):
            return "Aguardando confirmação", "primary"
        if self.resultado_extraido:
            return self.get_status_display(), self.tom_do_estado
        return "Dados ainda não lidos", "secondary"

    @property
    def situacao_para_a_gestao(self) -> str:
        """A situação da importação em linguagem de gestão, não de pipeline."""
        return self._situacao_e_tom()[0]

    @property
    def tom_da_situacao(self) -> str:
        """Tom visual da situação. O texto é que informa; a cor só ajuda."""
        return self._situacao_e_tom()[1]

    @property
    def pode_reler(self) -> bool:
        """Se a leitura pode ser repetida sobre o arquivo já guardado.

        Vale para a importação que ficou sem leitura — status pronto ou erro,
        sem resultado e sem desfecho. O balanço confirmado não é relido, e uma
        importação já lida não precisa disso: repetir não muda o que já existe.
        """
        if self.confirmado_em or self.descartado_em or self.resultado_extraido:
            return False
        return self.status in (StatusImportacao.PRONTO, StatusImportacao.ERRO)

    def __str__(self) -> str:
        return f"{self.nome_original} · {self.get_status_display()}"


class OrigemVinculo(models.TextChoices):
    """De onde nasceu a ligação entre a linha do balanço e o que ela pagou."""

    SUGESTAO_ACEITA = "sugestao_aceita", "Sugestão aceita"
    MANUAL = "manual", "Manual"


# O alvo de um vínculo é exatamente um: manutenção, demanda, entrega de projeto,
# item de ata ou compra. As cinco condições dizem, uma a uma, qual dos cinco
# está preenchido — e nenhuma aceita dois ao mesmo tempo nem nenhum.
def _um_unico_alvo() -> Q:
    campos = ("manutencao", "demanda", "projeto_item", "item_ata", "compra")
    condicao = None
    for escolhido in campos:
        parte = Q(**{f"{escolhido}__isnull": False})
        for outro in campos:
            if outro != escolhido:
                parte &= Q(**{f"{outro}__isnull": True})
        condicao = parte if condicao is None else (condicao | parte)
    return condicao


class VinculoDePagamento(models.Model):
    """Uma linha de despesa do balanço ligada ao que ela pagou.

    O vínculo é a ponte que faltava entre o balancete e o serviço: sem ele, o
    custo real da manutenção, o "pago" do projeto e o "pago" do item de ata
    dependiam de digitação. Agora a linha do balanço — identificada pelo seu
    número estável — é ligada a exatamente um alvo: uma manutenção, uma demanda,
    uma entrega (ou etapa) de projeto, ou um item de ata.

    A descrição e o valor são copiados da linha no momento da ligação, para que
    o que foi ligado continue legível mesmo que o balanço ganhe uma versão nova.
    A ``descricao_normalizada`` e o ``valor`` são o critério que leva o vínculo
    para a versão nova: a mesma linha, reescrita, é reconhecida por eles.

    Uma linha pode ser dividida entre alvos: o ``valor_atribuido`` diz quanto
    dela cabe a este vínculo, e a soma dos atribuídos nunca passa do valor da
    linha. O vínculo nunca liga sozinho: quando nasce de uma sugestão, a origem
    é ``sugestao_aceita``; quando a gestão escolhe à mão, é ``manual``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    balanco = models.ForeignKey(
        BalancoMensal,
        on_delete=models.PROTECT,
        related_name="vinculos_de_pagamento",
        verbose_name="balanço",
    )
    linha_id = models.CharField("linha", max_length=64)
    competencia = models.DateField("competência")
    descricao = models.CharField("descrição", max_length=255)
    descricao_normalizada = models.CharField(
        "descrição normalizada", max_length=255, blank=True, default=""
    )
    valor = models.DecimalField("valor da linha", max_digits=12, decimal_places=2)
    valor_atribuido = models.DecimalField(
        "valor atribuído",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Quanto desta linha cabe a este vínculo. Vazio vale o valor da linha.",
    )

    manutencao = models.ForeignKey(
        "manutencoes.Manutencao",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vinculos_de_pagamento",
        verbose_name="manutenção",
    )
    demanda = models.ForeignKey(
        "demandas.Demanda",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vinculos_de_pagamento",
        verbose_name="demanda",
    )
    projeto_item = models.ForeignKey(
        "governanca.ProjetoItem",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vinculos_de_pagamento",
        verbose_name="entrega de projeto",
    )
    item_ata = models.ForeignKey(
        "governanca.ItemAta",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vinculos_de_pagamento",
        verbose_name="item de ata",
    )
    # A linha do balancete que virou uma compra: o comprovante anexo trouxe a
    # nota e os itens, e a compra confirmada é o destino daquela linha.
    compra = models.ForeignKey(
        "estoque.Compra",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vinculos_de_pagamento",
        verbose_name="compra",
    )

    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="vinculos_de_pagamento_criados",
        verbose_name="criado por",
    )
    criado_em = models.DateTimeField("criado em", auto_now_add=True)
    origem = models.CharField(
        "origem",
        max_length=20,
        choices=OrigemVinculo.choices,
        default=OrigemVinculo.MANUAL,
    )
    # Quando a releitura não encontra a linha na versão nova, o vínculo não se
    # perde: ele permanece, com o aviso do que não foi encontrado, para a
    # conferência apontar. Vazio é o caso normal.
    aviso = models.CharField("aviso", max_length=255, blank=True, default="")

    class Meta:
        verbose_name = "vínculo de pagamento"
        verbose_name_plural = "vínculos de pagamento"
        ordering = ["competencia", "descricao"]
        constraints = [
            models.CheckConstraint(
                condition=_um_unico_alvo(),
                name="vinculo_um_unico_alvo",
            ),
            models.CheckConstraint(
                condition=Q(valor_atribuido__isnull=True)
                | Q(valor_atribuido__gte=0),
                name="vinculo_valor_atribuido_nao_negativo",
            ),
            # A mesma linha do mesmo balanço não liga duas vezes ao mesmo alvo.
            # Como o alvo mora em uma de quatro colunas, a unicidade é uma por
            # coluna, cada uma valendo só quando aquela coluna é a preenchida.
            models.UniqueConstraint(
                fields=["balanco", "linha_id", "manutencao"],
                condition=Q(manutencao__isnull=False),
                name="vinculo_linha_manutencao_unica",
            ),
            models.UniqueConstraint(
                fields=["balanco", "linha_id", "demanda"],
                condition=Q(demanda__isnull=False),
                name="vinculo_linha_demanda_unica",
            ),
            models.UniqueConstraint(
                fields=["balanco", "linha_id", "projeto_item"],
                condition=Q(projeto_item__isnull=False),
                name="vinculo_linha_projeto_item_unica",
            ),
            models.UniqueConstraint(
                fields=["balanco", "linha_id", "item_ata"],
                condition=Q(item_ata__isnull=False),
                name="vinculo_linha_item_ata_unica",
            ),
            models.UniqueConstraint(
                fields=["balanco", "linha_id", "compra"],
                condition=Q(compra__isnull=False),
                name="vinculo_linha_compra_unica",
            ),
        ]
        indexes = [
            models.Index(
                fields=["balanco", "linha_id"], name="vinculo_balanco_linha_idx"
            ),
        ]

    def clean(self):
        super().clean()
        erros: dict[str, str] = {}

        preenchidos = [
            campo
            for campo in ("manutencao", "demanda", "projeto_item", "item_ata", "compra")
            if getattr(self, f"{campo}_id", None)
        ]
        if len(preenchidos) != 1:
            erros["manutencao"] = (
                "Ligue a linha a exatamente um destino: manutenção, demanda, "
                "entrega de projeto, item de ata ou compra."
            )

        atribuido = self.valor_atribuido
        if atribuido is None:
            atribuido = self.valor
        if atribuido is not None and atribuido < 0:
            erros["valor_atribuido"] = "O valor atribuído não pode ser negativo."
        if atribuido is not None and self.valor is not None and atribuido > self.valor:
            erros["valor_atribuido"] = "O valor atribuído não passa do valor da linha."

        if atribuido is not None and self.balanco_id and self.linha_id:
            erros.update(self._erros_de_soma(atribuido))

        if erros:
            raise ValidationError(erros)

    def _erros_de_soma(self, atribuido) -> dict:
        """A soma atribuída de uma linha não passa do valor da linha.

        O vínculo que já existe é substituído pelo seu novo valor: editar um
        vínculo não o conta duas vezes.
        """
        from django.db.models import Sum

        outros = VinculoDePagamento.objects.filter(
            balanco_id=self.balanco_id, linha_id=self.linha_id
        )
        if self.pk:
            outros = outros.exclude(pk=self.pk)
        somado = outros.aggregate(total=Sum("valor_atribuido"))["total"] or Decimal("0.00")
        # O vínculo sem valor atribuído vale o valor da linha — conta por ele.
        for vinculo in outros.filter(valor_atribuido__isnull=True):
            somado += vinculo.valor
        if self.valor is not None and somado + atribuido > self.valor:
            return {
                "valor_atribuido": (
                    "A soma dos valores atribuídos desta linha passa do valor da linha."
                )
            }
        return {}

    def save(self, *args, **kwargs):
        if self.valor_atribuido is None:
            self.valor_atribuido = self.valor
        if not self.descricao_normalizada and self.descricao:
            from apps.balancos.normalizadores import chave_de_comparacao

            self.descricao_normalizada = chave_de_comparacao(self.descricao)
        super().save(*args, **kwargs)

    @property
    def definido(self):
        """O valor que este vínculo representa: o atribuído, ou o da linha."""
        return self.valor_atribuido if self.valor_atribuido is not None else self.valor

    @property
    def alvo(self):
        """O destino da linha — o único dos cinco que está preenchido."""
        return (
            self.manutencao
            or self.demanda
            or self.projeto_item
            or self.item_ata
            or self.compra
        )

    @property
    def tipo_alvo(self) -> str:
        if self.manutencao_id:
            return "manutencao"
        if self.demanda_id:
            return "demanda"
        if self.projeto_item_id:
            return "projeto_item"
        if self.item_ata_id:
            return "item_ata"
        if self.compra_id:
            return "compra"
        return ""

    def __str__(self) -> str:
        return f"{self.descricao} · {self.valor}"


class PagamentoSemDestino(models.Model):
    """Uma linha de despesa que a gestão decidiu que não paga nada.

    Marcar "não é de nada" tira a linha da lista de pagamentos sem destino. A
    decisão é reversível: apagar o registro faz a linha voltar a aparecer. Nada
    do balanço muda — é apenas a memória de que a pergunta já foi respondida.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    balanco = models.ForeignKey(
        BalancoMensal,
        on_delete=models.CASCADE,
        related_name="linhas_sem_destino",
        verbose_name="balanço",
    )
    linha_id = models.CharField("linha", max_length=64)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pagamentos_sem_destino",
        verbose_name="criado por",
    )
    criado_em = models.DateTimeField("criado em", auto_now_add=True)

    class Meta:
        verbose_name = "pagamento sem destino"
        verbose_name_plural = "pagamentos sem destino"
        constraints = [
            models.UniqueConstraint(
                fields=["balanco", "linha_id"],
                name="sem_destino_unico_por_linha",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.balanco} · {self.linha_id}"


class PrestacaoDeContas(models.Model):
    """Um relatório de prestação de contas gerado para um mês, em uma versão.

    O relatório não recalcula nada: os números são lidos do balanço na hora, e o
    que se guarda é o texto de abertura já escrito — o único trabalho que vale
    não repetir —, junto de quem o gerou e quando. Como nas outras leituras do
    domínio, o resto é derivado na hora, e por isso nunca fica velho.

    A validade do relatório guardado é a versão do balanço. Se o mês ganhar uma
    versão nova, o registro antigo continua no histórico, mas deixa de ser
    reaproveitado: a leitura confere a versão antes de usar o texto.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    balanco = models.ForeignKey(
        BalancoMensal,
        on_delete=models.CASCADE,
        related_name="prestacoes_de_contas",
        verbose_name="balanço",
    )
    versao_do_balanco = models.PositiveIntegerField("versão do balanço", default=1)
    versao = models.CharField(
        "versão",
        max_length=20,
        choices=VersaoDaPrestacao.choices,
        help_text="A quem o relatório se destina: conselho ou moradores.",
    )
    texto_abertura = models.TextField("texto de abertura", blank=True, default="")
    gerado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="prestacoes_geradas",
        verbose_name="gerado por",
    )
    gerado_em = models.DateTimeField("gerado em", auto_now_add=True)

    class Meta:
        verbose_name = "prestação de contas"
        verbose_name_plural = "prestações de contas"
        ordering = ["-gerado_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["balanco", "versao_do_balanco", "versao"],
                name="prestacao_unica_por_versao",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"Prestação {self.balanco.competencia:%m/%Y} "
            f"v{self.versao_do_balanco} · {self.get_versao_display()}"
        )
