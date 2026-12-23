"""Modelos da Portaria: quem está esperado e o que de fato aconteceu."""
import hashlib
import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.cadastros.models import LocalOperacional
from apps.comunidade.models import Pessoa, Unidade, Veiculo
from apps.condominios.models import Condominio, somente_digitos

from .constants import (
    HORAS_DE_AVISO_CURTO,
    VALIDADES_CURTAS_DE_AVISO,
    EventoAcessoPortaria,
    InstrucaoChegada,
    InstrucaoEntrega,
    MeioAutorizacaoPortaria,
    NaturezaObjetoCorreios,
    OrigemPortaria,
    PeriodoPedidoEntrada,
    RelacaoLiberado,
    StatusAutorizacaoPortaria,
    StatusPedidoEntrada,
    TIPOS_DE_ENTREGA,
    TipoAcessoPortaria,
    TipoPedidoEntrada,
    ValidadeAvisoPortaria,
)


def _texto(valor: str | None) -> str:
    return " ".join((valor or "").split())


def _texto_longo(valor: str | None) -> str:
    return (valor or "").strip()


def _placa(valor: str | None) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", valor or "").upper()


def _nome_da_pessoa(pessoa) -> str:
    if pessoa is None or not getattr(pessoa, "pk", None):
        return ""
    return str(pessoa)


def _nome_do_veiculo(veiculo, placa="") -> str:
    if veiculo is not None and getattr(veiculo, "pk", None):
        return veiculo.placa
    return _placa(placa)


class AutorizacaoPortariaQuerySet(models.QuerySet):
    def do_condominio(self, condominio):
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def autorizadas(self):
        return self.filter(status=StatusAutorizacaoPortaria.AUTORIZADO)

    def esperadas_agora(self, agora=None):
        """Quem a portaria ainda aguarda receber neste momento.

        Uma autorização é uma visita planejada, e ela se cumpre de uma vez. A
        partir do instante em que gera entrada, já não se espera a chegada dela;
        e depois que essa entrada se encerra, ela é história — não volta a pedir
        passagem enquanto a janela estiver aberta. Visita nova é autorização
        nova, e essa aparece normalmente.

        O que decide isso é o próprio histórico de acessos: existe acesso para
        esta autorização, então a visita já aconteceu.
        """
        referencia = agora or timezone.localtime()
        return (
            self.autorizadas()
            .filter(inicio_previsto__lte=referencia, fim_previsto__gte=referencia)
            .exclude(acessos__id__isnull=False)
        )

    def buscar(self, termo):
        termo = (termo or "").strip()
        if not termo:
            return self
        digitos = somente_digitos(termo)
        consulta = (
            Q(nome__icontains=termo)
            | Q(empresa__icontains=termo)
            | Q(motivo__icontains=termo)
            | Q(observacao__icontains=termo)
            | Q(placa__icontains=termo.upper())
            | Q(pessoa__nome__icontains=termo)
            | Q(pessoa__nome_social__icontains=termo)
            | Q(unidade__identificador__icontains=termo)
            | Q(local__nome__icontains=termo)
            | Q(veiculo__placa__icontains=termo.upper())
        )
        if digitos:
            consulta |= (
                Q(telefone__icontains=digitos)
                | Q(documento__icontains=digitos)
            )
        return self.filter(consulta)


class AutorizacaoPortaria(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="autorizacoes_portaria",
        verbose_name="Condomínio",
    )
    tipo_acesso = models.CharField(
        "Tipo",
        max_length=30,
        choices=TipoAcessoPortaria.choices,
        default=TipoAcessoPortaria.VISITANTE,
    )
    status = models.CharField(
        "Situação",
        max_length=24,
        choices=StatusAutorizacaoPortaria.choices,
        default=StatusAutorizacaoPortaria.AUTORIZADO,
    )
    origem = models.CharField(
        "Origem",
        max_length=30,
        choices=OrigemPortaria.choices,
        default=OrigemPortaria.PORTARIA_MANUAL,
    )
    pessoa = models.ForeignKey(
        Pessoa,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="autorizacoes_portaria",
        verbose_name="Pessoa conhecida",
    )
    unidade = models.ForeignKey(
        Unidade,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="autorizacoes_portaria",
        verbose_name="Unidade",
    )
    local = models.ForeignKey(
        LocalOperacional,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="autorizacoes_portaria",
        verbose_name="Local",
    )
    veiculo = models.ForeignKey(
        Veiculo,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="autorizacoes_portaria",
        verbose_name="Veículo conhecido",
    )
    autorizador_pessoa = models.ForeignKey(
        Pessoa,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="autorizacoes_que_autorizou_na_portaria",
        verbose_name="Autorizado por",
    )
    nome = models.CharField("Nome", max_length=180, blank=True, default="")
    autorizador_nome = models.CharField(
        "Nome de quem autorizou", max_length=180, blank=True, default=""
    )
    meio_autorizacao = models.CharField(
        "Meio de autorização",
        max_length=20,
        choices=MeioAutorizacaoPortaria.choices,
        blank=True,
        default="",
    )
    telefone = models.CharField("Telefone", max_length=20, blank=True, default="")
    documento = models.CharField("Documento", max_length=30, blank=True, default="")
    empresa = models.CharField("Empresa", max_length=180, blank=True, default="")
    placa = models.CharField("Placa", max_length=10, blank=True, default="")
    motivo = models.CharField("Motivo", max_length=180, blank=True, default="")
    observacao = models.TextField("Observação", blank=True, default="")
    natureza_objeto = models.CharField(
        "Natureza do objeto",
        max_length=20,
        choices=NaturezaObjetoCorreios.choices,
        blank=True,
        default="",
        help_text="Usado nas entregas dos Correios, quando souber.",
    )
    instrucao_entrega = models.CharField(
        "Instrução de entrega",
        max_length=24,
        choices=InstrucaoEntrega.choices,
        blank=True,
        default="",
        help_text="Como a entrega deve ser tratada no destino.",
    )
    inicio_previsto = models.DateTimeField("Previsto para")
    fim_previsto = models.DateTimeField("Até quando")
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="autorizacoes_registradas_na_portaria",
        verbose_name="Registrado por",
        null=True,
        blank=True,
        help_text=(
            "Quem registrou a autorização. Fica vazio quando ela nasceu "
            "automaticamente de um e-mail do morador — a origem diz de onde veio."
        ),
    )
    resultado_registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="resultados_registrados_na_portaria",
        verbose_name="Resultado registrado por",
        null=True,
        blank=True,
    )
    resultado_registrado_em = models.DateTimeField(
        "Resultado registrado em", null=True, blank=True
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    objects = AutorizacaoPortariaQuerySet.as_manager()

    class Meta:
        verbose_name = "Autorização de portaria"
        verbose_name_plural = "Autorizações de portaria"
        ordering = ["inicio_previsto", "nome"]
        indexes = [
            models.Index(
                fields=["condominio", "status", "inicio_previsto", "fim_previsto"],
                name="portaria_autoriza_janela_idx",
            )
        ]

    def __str__(self):
        return f"{self.nome_para_exibir} · {self.destino_para_exibir}"

    def save(self, *args, **kwargs):
        self.nome = _texto(self.nome)
        self.autorizador_nome = _texto(self.autorizador_nome)
        self.telefone = somente_digitos(self.telefone)
        self.documento = _texto(self.documento).upper()
        self.empresa = _texto(self.empresa)
        self.placa = _placa(self.placa)
        self.motivo = _texto(self.motivo)
        self.observacao = _texto_longo(self.observacao)
        super().save(*args, **kwargs)

    def clean(self):
        erros = {}
        if not self.pessoa_id and not _texto(self.nome):
            erros["nome"] = "Informe quem está chegando."
        if not self.unidade_id and not self.local_id:
            erros["unidade"] = "Informe a unidade ou o local de destino."
        if self.inicio_previsto and self.fim_previsto and self.fim_previsto < self.inicio_previsto:
            erros["fim_previsto"] = "O fim previsto não pode ser antes do início."
        for campo in ("pessoa", "unidade", "local", "veiculo", "autorizador_pessoa"):
            alvo = getattr(self, campo, None)
            if alvo is not None and getattr(alvo, "condominio_id", None) != self.condominio_id:
                erros[campo] = "O registro escolhido não é deste condomínio."
        if erros:
            raise ValidationError(erros)

    @property
    def nome_para_exibir(self) -> str:
        return _nome_da_pessoa(self.pessoa) or self.nome or "Sem identificação"

    @property
    def placa_para_exibir(self) -> str:
        return _nome_do_veiculo(self.veiculo, self.placa)

    @property
    def destino_para_exibir(self) -> str:
        if self.unidade_id:
            return self.unidade.rotulo
        if self.local_id:
            return self.local.nome
        return "Destino não informado"

    @property
    def esta_expirada(self) -> bool:
        return self.fim_previsto < timezone.localtime()

    @property
    def situacao_para_exibir(self) -> str:
        if self.status == StatusAutorizacaoPortaria.AGUARDANDO:
            return "Aguardando confirmação"
        if self.status == StatusAutorizacaoPortaria.NAO_AUTORIZADO:
            return "Não autorizado"
        if self.status == StatusAutorizacaoPortaria.SEM_RESPOSTA:
            return "Sem resposta"
        return "Autorizado"

    @property
    def autorizador_para_exibir(self) -> str:
        return _nome_da_pessoa(self.autorizador_pessoa) or self.autorizador_nome


class PedidoDeEntradaPorEmailQuerySet(models.QuerySet):
    def do_condominio(self, condominio):
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def para_confirmar(self):
        """Os pedidos que ainda dependem do porteiro conferir com o morador."""
        return self.filter(status=StatusPedidoEntrada.AGUARDANDO)

    def do_dia(self, dia=None):
        return self.filter(criado_em__date=dia or timezone.localdate())


class PedidoDeEntradaPorEmail(models.Model):
    """Um pedido de entrada que chegou por e-mail — lido, verificado e anotado.

    Aqui vive a memória da leitura: quem escreveu, o que a mensagem dizia, o
    veredito de autenticação do Gmail (dkim/spf/dmarc) e o que as regras
    conseguiram ler. O status diz em qual fila da portaria ele aparece — e a
    mensagem nunca aparece em duas.

    O texto original fica guardado: sem ele, o porteiro que recebe um pedido
    "para confirmar" não teria o que ler para interfonar ao morador. Não é o
    corpo do e-mail do condomínio — é o recado do morador sobre a própria
    visita, e é por isso que ele pode ser mostrado à portaria.

    A autorização de verdade, quando o pedido é aceito, nasce em
    ``AutorizacaoPortaria`` (``autorizacao``) — este registro é o rastro da
    leitura, não a autorização.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="pedidos_de_entrada_por_email",
        verbose_name="Condomínio",
    )
    message_id = models.CharField("Identificador da mensagem", max_length=200, db_index=True)
    thread_id = models.CharField("Fio da conversa", max_length=200, blank=True, default="")
    remetente = models.EmailField("Remetente", blank=True, default="")
    pessoa = models.ForeignKey(
        Pessoa,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos_de_entrada_por_email",
        verbose_name="Morador",
    )
    unidade = models.ForeignKey(
        Unidade,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos_de_entrada_por_email",
        verbose_name="Unidade",
    )
    assunto = models.CharField("Assunto", max_length=255, blank=True, default="")
    texto = models.TextField("Texto lido", blank=True, default="")
    # O veredito de autenticação do Gmail, guardado como veio: dkim, spf e
    # dmarc, cada um com o seu resultado, e a decisão que os regras tiraram.
    autenticado = models.BooleanField("Autenticado", default=False)
    dkim = models.CharField("DKIM", max_length=16, blank=True, default="")
    spf = models.CharField("SPF", max_length=16, blank=True, default="")
    dmarc = models.CharField("DMARC", max_length=16, blank=True, default="")
    # O que as regras leram do pedido. Vazio quando não deu para ler.
    nome = models.CharField("Visitante", max_length=180, blank=True, default="")
    data_pedida = models.DateField("Data pedida", null=True, blank=True)
    periodo = models.CharField(
        "Período",
        max_length=16,
        choices=PeriodoPedidoEntrada.choices,
        blank=True,
        default="",
    )
    tipo_acesso = models.CharField(
        "Tipo",
        max_length=30,
        choices=TipoAcessoPortaria.choices,
        default=TipoAcessoPortaria.VISITANTE,
    )
    placa = models.CharField("Placa", max_length=10, blank=True, default="")
    tipo = models.CharField(
        "O que o morador quis",
        max_length=20,
        choices=TipoPedidoEntrada.choices,
        default=TipoPedidoEntrada.OUTRO,
    )
    status = models.CharField(
        "Situação",
        max_length=24,
        choices=StatusPedidoEntrada.choices,
        default=StatusPedidoEntrada.AGUARDANDO,
    )
    motivo = models.CharField(
        "Por que precisa confirmar", max_length=255, blank=True, default=""
    )
    autorizacao = models.ForeignKey(
        AutorizacaoPortaria,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos_de_entrada",
        verbose_name="Autorização criada",
    )
    confirmado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pedidos_de_entrada_confirmados",
        verbose_name="Confirmado por",
    )
    confirmado_em = models.DateTimeField("Confirmado em", null=True, blank=True)
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    objects = PedidoDeEntradaPorEmailQuerySet.as_manager()

    class Meta:
        verbose_name = "Pedido de entrada por e-mail"
        verbose_name_plural = "Pedidos de entrada por e-mail"
        ordering = ["-criado_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["condominio", "message_id"],
                name="portaria_pedido_email_unico",
            )
        ]
        indexes = [
            models.Index(
                fields=["condominio", "status", "criado_em"],
                name="portaria_pedido_email_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.nome or self.remetente} · {self.get_status_display()}"

    def save(self, *args, **kwargs):
        self.remetente = (self.remetente or "").strip().lower()
        self.assunto = _texto(self.assunto)
        self.nome = _texto(self.nome)
        self.placa = _placa(self.placa)
        self.motivo = _texto(self.motivo)
        super().save(*args, **kwargs)

    @property
    def autenticacao_para_exibir(self) -> str:
        """O veredito de autenticação em uma linha, para quem confere."""
        partes = [
            f"{nome}={valor or 'ausente'}"
            for nome, valor in (("dkim", self.dkim), ("spf", self.spf), ("dmarc", self.dmarc))
        ]
        return "; ".join(partes)

    @property
    def periodo_para_exibir(self) -> str:
        return self.get_periodo_display() if self.periodo else ""

    @property
    def data_para_exibir(self) -> str:
        if self.data_pedida is None:
            return ""
        return self.data_pedida.strftime("%d/%m/%Y")

    @property
    def precisa_confirmacao(self) -> bool:
        return self.status == StatusPedidoEntrada.AGUARDANDO


class LiberacaoPermanente(models.Model):
    """Alguém que a gestão liberou para entrar na unidade sem ser esperado.

    A liberação não é um acesso nem uma autorização de janela: é o cadastro do
    que foi combinado com o morador — quem é, em quais dias e horas pode
    chegar, até quando vale e o que a portaria deve fazer quando a pessoa
    aparecer. Quem cadastra é a gestão; a portaria segue a instrução.

    O documento é guardado só com os quatro últimos dígitos, para a portaria
    conferir sem nunca ver o documento inteiro.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="liberacoes_permanentes",
        verbose_name="Condomínio",
    )
    unidade = models.ForeignKey(
        Unidade,
        on_delete=models.PROTECT,
        related_name="liberacoes_permanentes",
        verbose_name="Unidade",
    )
    pessoa = models.ForeignKey(
        Pessoa,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="liberacoes_permanentes",
        verbose_name="Pessoa conhecida",
    )
    nome = models.CharField("Nome", max_length=180)
    relacao = models.CharField(
        "Relação",
        max_length=20,
        choices=RelacaoLiberado.choices,
        default=RelacaoLiberado.OUTRO,
    )
    documento_final = models.CharField(
        "Final do documento",
        max_length=4,
        blank=True,
        default="",
        help_text="Só os quatro últimos dígitos; a portaria nunca vê o documento inteiro.",
    )
    telefone = models.CharField("Telefone", max_length=20, blank=True, default="")
    dias_semana = models.JSONField(
        "Dias da semana",
        default=list,
        blank=True,
        help_text="0 a 6, com segunda no 0. Vazio significa todos os dias.",
    )
    hora_inicio = models.TimeField("A partir de", null=True, blank=True)
    hora_fim = models.TimeField("Até", null=True, blank=True)
    valido_ate = models.DateField("Válida até")
    instrucao_chegada = models.CharField(
        "Quando chegar",
        max_length=12,
        choices=InstrucaoChegada.choices,
        default=InstrucaoChegada.INTERFONAR_ANTES,
    )
    autorizado_por_nome = models.CharField(
        "Autorizado por", max_length=180, blank=True, default=""
    )
    meio = models.CharField(
        "Como foi pedido",
        max_length=20,
        choices=[
            ("email", "E-mail"),
            ("whatsapp", "WhatsApp"),
            ("presencial", "Presencial"),
            ("interfone", "Interfone"),
            ("telefone", "Telefone"),
        ],
        default="email",
    )
    observacao = models.CharField("Observação", max_length=300, blank=True, default="")
    ativa = models.BooleanField("Ativa", default=True)
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        verbose_name="Cadastrada por",
    )
    criado_em = models.DateTimeField("Cadastrada em", auto_now_add=True)
    revogada_em = models.DateTimeField("Revogada em", null=True, blank=True)

    class Meta:
        verbose_name = "Liberação permanente"
        verbose_name_plural = "Liberações permanentes"
        ordering = ("nome",)
        indexes = [
            models.Index(
                fields=["unidade", "ativa"], name="portaria_liberacao_unid_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.nome} ({self.get_relacao_display()})"

    def save(self, *args, **kwargs):
        self.nome = _texto(self.nome)
        self.documento_final = somente_digitos(self.documento_final)[:4]
        self.telefone = somente_digitos(self.telefone)
        self.dias_semana = sorted(
            {int(d) for d in (self.dias_semana or []) if 0 <= int(d) <= 6}
        )
        super().save(*args, **kwargs)

    def clean(self):
        erros = {}
        if not _texto(self.nome):
            erros["nome"] = "Informe quem está liberado."
        if self.hora_inicio and self.hora_fim and self.hora_fim < self.hora_inicio:
            erros["hora_fim"] = "O fim não pode ser antes do início."
        if self.unidade_id and self.unidade.condominio_id != self.condominio_id:
            erros["unidade"] = "A unidade escolhida não é deste condomínio."
        if erros:
            raise ValidationError(erros)

    def vale_agora(self, agora=None) -> str:
        """'verde' dentro do dia/horário e da validade; 'amarelo' fora do dia/horário; 'cinza' vencida/inativa."""
        agora = timezone.localtime(agora)
        if not self.ativa or self.valido_ate < agora.date():
            return "cinza"
        if self.dias_semana and agora.weekday() not in self.dias_semana:
            return "amarelo"
        if (
            self.hora_inicio
            and self.hora_fim
            and not (self.hora_inicio <= agora.time() <= self.hora_fim)
        ):
            return "amarelo"
        return "verde"


class PreferenciaUnidade(models.Model):
    """Como a unidade quer que a portaria trate as entregas e os interfones.

    É a preferência que a gestão mantém a pedido do morador: a instrução padrão
    da entrega, a janela em que não se deve interfonar e o recado fixo para quem
    chega.
    """

    unidade = models.OneToOneField(
        Unidade,
        on_delete=models.CASCADE,
        related_name="preferencia_portaria",
        verbose_name="Unidade",
    )
    entrega_padrao = models.CharField(
        "Instrução padrão da entrega",
        max_length=24,
        choices=InstrucaoEntrega.choices,
        blank=True,
        default="",
    )
    nao_interfonar_de = models.TimeField("Não interfonar a partir de", null=True, blank=True)
    nao_interfonar_ate = models.TimeField("Não interfonar até", null=True, blank=True)
    recado_fixo = models.CharField("Recado fixo", max_length=200, blank=True, default="")

    class Meta:
        verbose_name = "Preferência da unidade"
        verbose_name_plural = "Preferências das unidades"

    def __str__(self) -> str:
        return f"Preferências de {self.unidade}"


class AcessoPortariaQuerySet(models.QuerySet):
    def do_condominio(self, condominio):
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def abertas(self):
        return self.filter(saida_em__isnull=True)

    def entradas_recentes(self):
        return self.order_by("-entrada_em")

    def saidas_recentes(self):
        return self.exclude(saida_em__isnull=True).order_by("-saida_em")

    def buscar(self, termo):
        termo = (termo or "").strip()
        if not termo:
            return self
        digitos = somente_digitos(termo)
        consulta = (
            Q(nome__icontains=termo)
            | Q(empresa__icontains=termo)
            | Q(motivo__icontains=termo)
            | Q(observacao__icontains=termo)
            | Q(placa__icontains=termo.upper())
            | Q(pessoa__nome__icontains=termo)
            | Q(pessoa__nome_social__icontains=termo)
            | Q(unidade__identificador__icontains=termo)
            | Q(local__nome__icontains=termo)
            | Q(veiculo__placa__icontains=termo.upper())
            | Q(autorizacao__nome__icontains=termo)
        )
        if digitos:
            consulta |= (
                Q(telefone__icontains=digitos)
                | Q(documento__icontains=digitos)
            )
        return self.filter(consulta)


class AcessoPortaria(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="acessos_portaria",
        verbose_name="Condomínio",
    )
    autorizacao = models.ForeignKey(
        AutorizacaoPortaria,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="acessos",
        verbose_name="Autorização",
    )
    tipo_acesso = models.CharField(
        "Tipo",
        max_length=30,
        choices=TipoAcessoPortaria.choices,
        default=TipoAcessoPortaria.VISITANTE,
    )
    origem = models.CharField(
        "Origem",
        max_length=30,
        choices=OrigemPortaria.choices,
        default=OrigemPortaria.PORTARIA_MANUAL,
    )
    pessoa = models.ForeignKey(
        Pessoa,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="acessos_portaria",
        verbose_name="Pessoa conhecida",
    )
    unidade = models.ForeignKey(
        Unidade,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="acessos_portaria",
        verbose_name="Unidade",
    )
    local = models.ForeignKey(
        LocalOperacional,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="acessos_portaria",
        verbose_name="Local",
    )
    veiculo = models.ForeignKey(
        Veiculo,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="acessos_portaria",
        verbose_name="Veículo conhecido",
    )
    nome = models.CharField("Nome", max_length=180, blank=True, default="")
    telefone = models.CharField("Telefone", max_length=20, blank=True, default="")
    documento = models.CharField("Documento", max_length=30, blank=True, default="")
    empresa = models.CharField("Empresa", max_length=180, blank=True, default="")
    placa = models.CharField("Placa", max_length=10, blank=True, default="")
    motivo = models.CharField("Motivo", max_length=180, blank=True, default="")
    observacao = models.TextField("Observação", blank=True, default="")
    natureza_objeto = models.CharField(
        "Natureza do objeto",
        max_length=20,
        choices=NaturezaObjetoCorreios.choices,
        blank=True,
        default="",
        help_text="Usado nas entregas dos Correios, quando souber.",
    )
    instrucao_entrega = models.CharField(
        "Instrução de entrega",
        max_length=24,
        choices=InstrucaoEntrega.choices,
        blank=True,
        default="",
        help_text="Como a entrega deve ser tratada no destino.",
    )
    # Referência da foto da chegada no armazenamento privado. É evidência
    # opcional: sem foto, todos estes campos ficam vazios. Guarda-se a
    # referência do objeto — nunca URL pública nem o arquivo em disco local.
    foto_storage_provider = models.CharField(
        "Provedor da foto", max_length=50, blank=True, default=""
    )
    foto_storage_bucket = models.CharField(
        "Local da foto", max_length=150, blank=True, default=""
    )
    foto_storage_key = models.CharField(
        "Referência da foto", max_length=500, blank=True, default=""
    )
    foto_mime_type = models.CharField(
        "Tipo da foto", max_length=120, blank=True, default=""
    )
    foto_tamanho_bytes = models.PositiveBigIntegerField("Tamanho da foto", default=0)
    chave_presenca = models.CharField(
        "Chave da presença",
        max_length=64,
        editable=False,
        db_index=True,
    )
    entrada_em = models.DateTimeField("Entrada em", default=timezone.now)
    saida_em = models.DateTimeField("Saída em", null=True, blank=True)
    entrada_registrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="entradas_registradas_na_portaria",
        verbose_name="Entrada registrada por",
    )
    saida_registrada_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="saidas_registradas_na_portaria",
        verbose_name="Saída registrada por",
        null=True,
        blank=True,
    )
    # Quem retirou a encomenda não é "a saída": a encomenda não andou sozinha,
    # alguém a levou. Por isso a retirada guarda os dois lados — quem levou
    # (pessoa conhecida ou nome escrito à mão) e quem entregou (o usuário do
    # turno, em ``saida_registrada_por``). Vale só para entrega; presença de
    # gente continua sendo só entrada e saída.
    retirada_por_pessoa = models.ForeignKey(
        Pessoa,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="retiradas_de_encomenda",
        verbose_name="Quem retirou",
    )
    retirada_por_nome = models.CharField(
        "Nome de quem retirou", max_length=180, blank=True, default=""
    )
    # Foto opcional da retirada, no mesmo armazenamento privado da foto da
    # chegada. Referência do objeto — nunca URL pública nem arquivo local.
    retirada_foto_storage_provider = models.CharField(
        "Provedor da foto da retirada", max_length=50, blank=True, default=""
    )
    retirada_foto_storage_bucket = models.CharField(
        "Local da foto da retirada", max_length=150, blank=True, default=""
    )
    retirada_foto_storage_key = models.CharField(
        "Referência da foto da retirada", max_length=500, blank=True, default=""
    )
    retirada_foto_mime_type = models.CharField(
        "Tipo da foto da retirada", max_length=120, blank=True, default=""
    )
    retirada_foto_tamanho_bytes = models.PositiveBigIntegerField(
        "Tamanho da foto da retirada", default=0
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    objects = AcessoPortariaQuerySet.as_manager()

    class Meta:
        verbose_name = "Acesso de portaria"
        verbose_name_plural = "Acessos de portaria"
        ordering = ["-entrada_em"]
        constraints = [
            models.UniqueConstraint(
                fields=["condominio", "chave_presenca"],
                condition=Q(saida_em__isnull=True),
                name="portaria_presenca_aberta_sem_duplicidade",
            )
        ]
        indexes = [
            models.Index(
                fields=["condominio", "entrada_em"], name="portaria_entrada_idx"
            ),
            models.Index(fields=["condominio", "saida_em"], name="portaria_saida_idx"),
        ]

    def __str__(self):
        return f"{self.nome_para_exibir} · {self.destino_para_exibir}"

    def save(self, *args, **kwargs):
        self.nome = _texto(self.nome)
        self.telefone = somente_digitos(self.telefone)
        self.documento = _texto(self.documento).upper()
        self.empresa = _texto(self.empresa)
        self.placa = _placa(self.placa)
        self.motivo = _texto(self.motivo)
        self.observacao = _texto_longo(self.observacao)
        self.chave_presenca = self._gerar_chave_presenca()
        super().save(*args, **kwargs)

    def clean(self):
        erros = {}
        if not self.pessoa_id and not _texto(self.nome):
            erros["nome"] = "Informe quem chegou."
        if not self.unidade_id and not self.local_id:
            erros["unidade"] = "Informe a unidade ou o local de destino."
        if self.saida_em and self.saida_em < self.entrada_em:
            erros["saida_em"] = "A saída não pode ser antes da entrada."
        for campo in ("pessoa", "unidade", "local", "veiculo"):
            alvo = getattr(self, campo, None)
            if alvo is not None and getattr(alvo, "condominio_id", None) != self.condominio_id:
                erros[campo] = "O registro escolhido não é deste condomínio."
        if self.autorizacao_id and self.autorizacao.condominio_id != self.condominio_id:
            erros["autorizacao"] = "A autorização escolhida não é deste condomínio."
        if erros:
            raise ValidationError(erros)

    def _gerar_chave_presenca(self) -> str:
        base = "|".join(
            [
                str(self.condominio_id or ""),
                str(self.tipo_acesso or ""),
                str(self.pessoa_id or ""),
                str(self.unidade_id or ""),
                str(self.local_id or ""),
                str(self.veiculo_id or ""),
                _texto(self.nome).upper(),
                _texto(self.documento).upper(),
                _placa(self.placa),
            ]
        )
        return hashlib.sha256(base.encode("utf-8")).hexdigest()

    @property
    def nome_para_exibir(self) -> str:
        return _nome_da_pessoa(self.pessoa) or self.nome or "Sem identificação"

    @property
    def placa_para_exibir(self) -> str:
        return _nome_do_veiculo(self.veiculo, self.placa)

    @property
    def destino_para_exibir(self) -> str:
        if self.unidade_id:
            return self.unidade.rotulo
        if self.local_id:
            return self.local.nome
        return "Destino não informado"

    @property
    def esta_dentro(self) -> bool:
        return self.saida_em is None

    @property
    def e_encomenda(self) -> bool:
        """A encomenda é a entrega que espera na portaria — não uma pessoa."""
        return self.tipo_acesso in TIPOS_DE_ENTREGA

    @property
    def quem_retirou_para_exibir(self) -> str:
        """Quem levou a encomenda: a pessoa conhecida ou o nome escrito."""
        return _nome_da_pessoa(self.retirada_por_pessoa) or self.retirada_por_nome


class HistoricoAcessoPortaria(models.Model):
    """O que aconteceu com um acesso depois de registrado — e quem registrou.

    Linha acrescentada, nunca reescrita: a aplicação não atualiza nem apaga o
    que já foi anotado. Guarda os avisos abertos por WhatsApp — o de encomenda
    e os de chegada e saída de um serviço agendado —, para que "o morador foi
    avisado?" tenha resposta sem depender da memória de quem estava no turno.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    acesso = models.ForeignKey(
        AcessoPortaria,
        on_delete=models.PROTECT,
        related_name="historico",
        verbose_name="Acesso",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="eventos_de_portaria",
        verbose_name="Registrado por",
        help_text="Quem provocou o evento. Preservado para rastreabilidade.",
    )
    evento = models.CharField(
        "Evento", max_length=24, choices=EventoAcessoPortaria.choices
    )
    descricao = models.CharField(
        "Descrição",
        max_length=255,
        help_text="O evento em linguagem humana, do jeito que deve ser lembrado.",
    )
    data_hora = models.DateTimeField("Quando", default=timezone.now)

    class Meta:
        verbose_name = "Evento do acesso"
        verbose_name_plural = "Histórico dos acessos"
        ordering = ["-data_hora"]
        indexes = [
            models.Index(fields=["acesso", "data_hora"], name="portaria_hist_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.get_evento_display()} · {self.acesso}"


class PassagemDeTurnoQuerySet(models.QuerySet):
    def do_condominio(self, condominio):
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def pendente(self):
        """A passagem que ainda não foi lida por quem entrou."""
        return self.filter(recebido_em__isnull=True)


class PassagemDeTurno(models.Model):
    """O turno que se encerra e o que o próximo precisa saber.

    Quem sai deixa um resumo automático do que aconteceu no turno e, se quiser,
    um recado falado. Quem entra vê o recado no topo até marcar "Li" — e a
    marcação fica guardada, com quem leu e quando. Nada aqui avalia portaria:
    não há tempo médio nem ranking, só o registro de que o turno passou de uma
    pessoa para a outra.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="passagens_de_turno",
        verbose_name="Condomínio",
    )
    entregue_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="passagens_de_turno_entregues",
        verbose_name="Entregue por",
        help_text="Quem encerrou o turno. Preservado para rastreabilidade.",
    )
    entregue_em = models.DateTimeField("Entregue em", default=timezone.now)
    recebido_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="passagens_de_turno_recebidas",
        verbose_name="Recebido por",
        help_text="Quem confirmou a leitura ao entrar no turno.",
    )
    recebido_em = models.DateTimeField("Recebido em", null=True, blank=True)
    resumo = models.JSONField(
        "Resumo",
        default=dict,
        blank=True,
        help_text="O retrato do turno no momento da entrega, lido e nunca reescrito.",
    )
    recado = models.TextField(
        "Recado para o próximo turno",
        blank=True,
        default="",
        help_text="O que o turno anterior quer dizer a quem chega. Interno.",
    )
    pendencias_confirmadas = models.BooleanField(
        "Pendências confirmadas",
        default=False,
        help_text="Quem entregou assumiu que leu as pendências do resumo.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    objects = PassagemDeTurnoQuerySet.as_manager()

    class Meta:
        verbose_name = "Passagem de turno"
        verbose_name_plural = "Passagens de turno"
        ordering = ["-entregue_em"]
        indexes = [
            models.Index(
                fields=["condominio", "entregue_em"],
                name="portaria_passagem_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Turno de {self.entregue_por} em {self.entregue_em:%d/%m %H:%M}"

    def save(self, *args, **kwargs):
        self.recado = _texto_longo(self.recado)
        super().save(*args, **kwargs)

    @property
    def lida(self) -> bool:
        """Diz se quem entrou já confirmou a leitura desta passagem."""
        return self.recebido_em is not None


class AvisoDaPortariaQuerySet(models.QuerySet):
    def do_condominio(self, condominio):
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def no_ar(self, agora=None):
        """Os avisos que a portaria deve ver neste momento.

        Um aviso curto vive as últimas 48 horas; o "Até resolver" vive até que a
        demanda ou a manutenção que o gerou seja concluída. Quando alguém resolve
        a origem, o aviso sai — e não volta.
        """
        referencia = agora or timezone.now()
        limite = referencia - timedelta(hours=HORAS_DE_AVISO_CURTO)
        return self.filter(resolvido_em__isnull=True).filter(
            Q(validade__in=VALIDADES_CURTAS_DE_AVISO, criado_em__gte=limite)
            | Q(validade=ValidadeAvisoPortaria.ATE_RESOLVER)
        )


class AvisoDaPortaria(models.Model):
    """Um recado da gestão para a guarita, no topo da tela da portaria.

    Não é um comunicado ao morador nem uma tarefa: é o que a síndica precisa que
    a portaria saiba agora — o elevador parado, a água da garagem, a obra de
    amanhã. Nasce de uma demanda, de uma manutenção ou de nada, e sai sozinho
    pelo prazo ou quando a origem é concluída.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="avisos_da_portaria",
        verbose_name="Condomínio",
    )
    titulo = models.CharField("Título", max_length=180)
    texto = models.TextField("Aviso", blank=True, default="")
    validade = models.CharField(
        "Validade",
        max_length=16,
        choices=ValidadeAvisoPortaria.choices,
        default=ValidadeAvisoPortaria.HOJE,
    )
    demanda = models.ForeignKey(
        "demandas.Demanda",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="avisos_da_portaria",
        verbose_name="Demanda",
    )
    manutencao = models.ForeignKey(
        "manutencoes.Manutencao",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="avisos_da_portaria",
        verbose_name="Manutenção",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="avisos_de_portaria_criados",
        verbose_name="Criado por",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    resolvido_em = models.DateTimeField("Resolvido em", null=True, blank=True)

    objects = AvisoDaPortariaQuerySet.as_manager()

    class Meta:
        verbose_name = "Aviso à portaria"
        verbose_name_plural = "Avisos à portaria"
        ordering = ["-criado_em"]
        indexes = [
            models.Index(
                fields=["condominio", "resolvido_em", "criado_em"],
                name="portaria_aviso_idx",
            ),
        ]

    def __str__(self) -> str:
        return self.titulo

    def save(self, *args, **kwargs):
        self.titulo = _texto(self.titulo)
        self.texto = _texto_longo(self.texto)
        super().save(*args, **kwargs)

    @property
    def texto_para_exibir(self) -> str:
        return self.texto or self.titulo


class ConsultaDaPortariaQuerySet(models.QuerySet):
    def do_condominio(self, condominio):
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def dos_ultimos_dias(self, dias: int = 90, agora=None):
        referencia = agora or timezone.now()
        return self.filter(criado_em__gte=referencia - timedelta(days=dias))


class ConsultaDaPortaria(models.Model):
    """O rastro de cada busca feita na tela da portaria.

    Guarda quem procurou o quê e quantos resultados voltaram — visível apenas à
    síndica. Não guarda o conteúdo mostrado: é registro de uso, não a cópia dos
    dados dos moradores. Vence em 90 dias.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="consultas_da_portaria",
        verbose_name="Condomínio",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="consultas_de_portaria",
        verbose_name="Quem consultou",
    )
    termo = models.CharField("Texto buscado", max_length=180, blank=True, default="")
    resultados = models.PositiveIntegerField("Resultados", default=0)
    criado_em = models.DateTimeField("Consultado em", auto_now_add=True)

    objects = ConsultaDaPortariaQuerySet.as_manager()

    class Meta:
        verbose_name = "Consulta da portaria"
        verbose_name_plural = "Consultas da portaria"
        ordering = ["-criado_em"]
        indexes = [
            models.Index(
                fields=["condominio", "criado_em"], name="portaria_consulta_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.termo or '—'} · {self.resultados} resultado(s)"
