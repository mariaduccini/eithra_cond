"""Modelos do domínio de demandas operacionais.

Uma demanda é algo com consequência operacional que precisa de acompanhamento:
um vazamento, uma compra, um orçamento a pedir, um equipamento com problema, uma
reclamação que exige ação. Não é conversa, comentário, feed nem mensagem — por
isso não existe thread, curtida, menção nem anexo social. O que existe é a
evidência: a foto ou o vídeo que sustenta o que se sabe sobre a demanda, presa a
ela e, quando houver, ao evento que a trouxe.

O registro guarda o que é preciso para responder por ela: o que é, quem
responde, quando vence, quanto pesa e em que situação está. O que muda ao longo
do tempo não é escrito por cima: cada alteração que importa vira uma linha de
histórico, e o histórico nunca é reescrito.
"""
import re
import unicodedata
import uuid

from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from apps.cadastros.models import Equipamento, LocalOperacional
from apps.comunidade.models import Pessoa
from apps.condominios.models import Condominio
from apps.core.storage import FORMATO_SHA256, erros_de_referencia_de_storage

from .constants import (
    MIMES_DE_EVIDENCIA,
    AguardandoTipo,
    AreaDemanda,
    AvaliacaoMorador,
    EtapaDoRascunho,
    ImpactoDemanda,
    OrigemDemanda,
    PrioridadeDemanda,
    RiscoDemanda,
    SituacaoDaLeitura,
    StatusAlvo,
    StatusDemanda,
    TipoAdministrativo,
    TipoEventoDemanda,
    TipoMidiaEvidencia,
    TipoProblema,
)

# Situações que encerram a demanda: depois delas nada mais depende de uma ação.
SITUACOES_ENCERRADAS = (StatusDemanda.CONCLUIDA, StatusDemanda.CANCELADA)

# Assuntos administrativos que nunca podem ser mostrados ao morador: cobrar uma
# unidade e tratar de pessoa são conversa de escritório, não do prédio. Nem a
# síndica torna isto visível — a ocultação é da natureza do assunto, não uma
# escolha de momento.
TIPOS_ADMINISTRATIVOS_SEMPRE_OCULTOS = frozenset(
    {TipoAdministrativo.FINANCEIRO_COBRANCA, TipoAdministrativo.PESSOAL}
)

# Peso de cada prioridade na ordenação da lista. Quanto menor, mais à frente.
_PESO_DA_PRIORIDADE = {
    PrioridadeDemanda.URGENTE: 0,
    PrioridadeDemanda.ALTA: 1,
    PrioridadeDemanda.NORMAL: 2,
    PrioridadeDemanda.BAIXA: 3,
}

# Os termos que dizem que a demanda pede uma compra, na fala de quem a abriu.
# A leitura é intencionalmente simples e nunca bloqueia nada: só decide se a
# demanda entra na lista "Para comprar".
TERMOS_DE_COMPRA = ("compra", "comprar", "aquisição", "aquisicao")


def parece_compra(titulo: str, natureza: str = "") -> bool:
    """Se o título ou a natureza da demanda falam de compra."""
    alvo = f"{titulo or ''} {natureza or ''}".lower()
    return any(termo in alvo for termo in TERMOS_DE_COMPRA)


# O que se diz quando algo não pode ser usado agora. A leitura é simples e nunca
# bloqueia nada: só decide se a demanda nasce marcada "fora de uso", à espera da
# confirmação da gestão. É diferente de estar parado — parado é situação, e o
# prédio só mostra "fora de uso" o que tem esta marca explícita.
TERMOS_DE_FORA_DE_USO = (
    "parou",
    "parado",
    "parada",
    "nao funciona",
    "quebrou",
    "quebrado",
    "quebrada",
    "interditado",
    "interditada",
    "sem agua",
    "sem luz",
    "vazando muito",
    "travado",
    "travada",
    "travou",
    "desligado",
    "desligada",
)


def _sem_acento_minusculo(texto: str) -> str:
    base = unicodedata.normalize("NFKD", (texto or "").lower())
    return "".join(letra for letra in base if not unicodedata.combining(letra))


# O termo só conta se aparecer como palavra inteira: "parou" não pode bater em
# "separou", nem "parado" em "preparado", "separada" ou "comparado".
_TERMOS_DE_FORA_DE_USO_RE = tuple(
    re.compile(r"\b" + re.escape(termo) + r"\b") for termo in TERMOS_DE_FORA_DE_USO
)

# A negação logo antes do termo desfaz a leitura: "o portão não está travado"
# não é o mesmo que "o portão travou".
_NEGACAO = re.compile(r"\b(nao|nunca|sem estar|deixou de estar)\s+(esta\s+|ficou\s+|fica\s+)?$")


def parece_fora_de_uso(texto: str) -> bool:
    """Se o relato diz que algo não pode ser usado agora.

    Compara por palavra inteira e ignora a negação logo antes do termo, para não
    tomar "separado" por "parado" nem "não está travado" por "travado".
    """
    alvo = _sem_acento_minusculo(texto)
    for padrao in _TERMOS_DE_FORA_DE_USO_RE:
        for achado in padrao.finditer(alvo):
            antes = alvo[max(0, achado.start() - 20):achado.start()]
            if _NEGACAO.search(antes):
                continue
            return True
    return False


# As etapas da compra, calculadas — nunca guardadas. A ordem de leitura é a do
# trabalho: primeiro o que já está orçando, depois o que ainda é só pedido.
ETAPA_ORCANDO = "orcando"
ETAPA_PEDIDO = "pedido"
ETAPA_COMPRADA = "comprada"
ETAPA_CANCELADA = "cancelada"
ETAPA_ENCERRADA_SEM_COMPRA = "encerrada_sem_compra"

PROPOSTA_EM_ETAPA = {ETAPA_ORCANDO: 0, ETAPA_PEDIDO: 1}

ETAPA_DA_COMPRA_NA_TELA = {
    ETAPA_ORCANDO: {"rotulo": "Orçando", "tom": "warning"},
    ETAPA_PEDIDO: {"rotulo": "Pedido", "tom": "info"},
    ETAPA_COMPRADA: {"rotulo": "Comprada", "tom": "success"},
    ETAPA_CANCELADA: {"rotulo": "Cancelada", "tom": "muted"},
    ETAPA_ENCERRADA_SEM_COMPRA: {"rotulo": "Encerrada sem compra", "tom": "muted"},
}


def peso_da_prioridade():
    """A prioridade como número, do que mais pesa ao que menos pesa.

    Crítica, Alta, Média, Baixa — a ordem do domínio, nunca o alfabeto. Mora
    aqui porque é a mesma leitura em dois lugares: a lista põe o que pesa mais à
    frente, e a coluna "Prioridade" ordena por este peso quando alguém clica no
    cabeçalho. Uma fonte só, para as duas concordarem sempre.
    """
    return models.Case(
        *[
            models.When(prioridade=valor, then=models.Value(peso))
            for valor, peso in _PESO_DA_PRIORIDADE.items()
        ],
        default=models.Value(len(_PESO_DA_PRIORIDADE)),
        output_field=models.IntegerField(),
    )


class DemandaQuerySet(models.QuerySet):
    """Leituras reutilizáveis da demanda.

    São as perguntas que o painel "Hoje" vai fazer mais adiante — o que venceu,
    o que vence agora, o que é urgente, o que é meu. Ficam aqui, e não nas
    views, para serem respondidas do mesmo jeito em qualquer tela.
    """

    def abertas(self):
        """Demandas que ainda dependem de uma ação."""
        return self.exclude(status__in=SITUACOES_ENCERRADAS)

    def encerradas(self):
        """Demandas que já saíram da operação: concluídas e canceladas.

        É o complemento exato de `abertas()`: uma demanda ou ainda pede ação, ou
        já foi fechada. As duas leituras saem da mesma fronteira, e é essa
        fronteira que separa as abas da listagem — nada de listar situações à
        mão na tela.
        """
        return self.filter(status__in=SITUACOES_ENCERRADAS)

    def no_plano(self):
        """Demandas sugeridas para o plano do condomínio.

        A marca não encerra nada: a demanda continua aberta, mas saiu da
        operação do dia a dia e vive na aba "No plano" até voltar às ativas.
        """
        return self.filter(sugestao_para_plano=True)

    def fora_do_plano(self):
        """A operação do dia a dia: o que ainda não foi sugerido ao plano.

        É a leitura da aba "Ativas" e dos chips de atenção — uma demanda no plano
        não atrasa nem espera para a lista ativa, porque quem a conduz agora é a
        assembleia.
        """
        return self.exclude(sugestao_para_plano=True)

    def para_comprar(self):
        """As demandas de compra que ainda pedem ação.

        É o recorte do chip "Para comprar": a demanda marcada como compra que
        ainda não foi concluída nem cancelada. Quem já comprou ou encerrou sai
        da lista — o que resta é o que ainda falta comprar.
        """
        return self.filter(e_compra=True).abertas()

    def vencidas(self, hoje=None):
        """Prazo já passou e a demanda continua em aberto."""
        return self.abertas().filter(prazo__lt=hoje or timezone.localdate())

    def vencendo_hoje(self, hoje=None):
        """O prazo é hoje e a demanda continua em aberto."""
        return self.abertas().filter(prazo=(hoje or timezone.localdate()))

    def proximas(self, hoje=None, dias=7):
        """Vencem nos próximos dias, sem contar hoje nem as já vencidas."""
        referencia = hoje or timezone.localdate()
        return self.abertas().filter(
            prazo__gt=referencia,
            prazo__lte=referencia + timedelta(days=dias),
        )

    def sem_prazo(self):
        """Abertas que ainda não têm data — candidatas a ganhar uma."""
        return self.abertas().filter(prazo__isnull=True)

    def urgentes(self):
        """Prioridade urgente, ainda em aberto."""
        return self.abertas().filter(prioridade=PrioridadeDemanda.URGENTE)

    def minhas(self, usuario):
        """Abertas sob responsabilidade desta pessoa."""
        if not getattr(usuario, "pk", None):
            return self.none()
        return self.abertas().filter(responsavel_id=usuario.pk)

    def na_ordem_de_atencao(self):
        """A ordem em que a lista deve ser lida: o que pesa mais primeiro.

        Urgentes, depois vencidas, depois o resto por prioridade e prazo mais
        próximo. Sem data fica no fim. Nada de algoritmo: só a leitura natural
        de quem abre a lista para decidir o que fazer agora.
        """
        hoje = timezone.localdate()
        peso = peso_da_prioridade()
        return self.annotate(
            _urgente=models.Case(
                models.When(prioridade=PrioridadeDemanda.URGENTE, then=0),
                default=1,
                output_field=models.IntegerField(),
            ),
            _vencida=models.Case(
                models.When(prazo__lt=hoje, then=0),
                default=1,
                output_field=models.IntegerField(),
            ),
            _peso=peso,
        ).order_by(
            "_urgente",
            "_vencida",
            "_peso",
            models.F("prazo").asc(nulls_last=True),
            "-criado_em",
        )


class Demanda(models.Model):
    """Uma pendência operacional do condomínio, com responsável e prazo.

    A demanda é curta de propósito. Não há fluxo formal de aprovação, fila nem
    etapas de atendimento: ela nasce aberta, pode andar, esperar, concluir ou ser
    cancelada. O que dá contexto a ela — local, responsável, prazo, prioridade —
    é dado do próprio registro, não uma entidade à parte.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="demandas",
        verbose_name="Condomínio",
    )
    titulo = models.CharField(
        "Título",
        max_length=200,
        help_text="Descrição curta e direta do que precisa de acompanhamento.",
    )
    descricao = models.TextField(
        "Descrição",
        blank=True,
        help_text="Detalhe opcional: o que se sabe até agora sobre a demanda.",
    )
    status = models.CharField(
        "Situação",
        max_length=20,
        choices=StatusDemanda.choices,
        default=StatusDemanda.ABERTA,
    )
    prioridade = models.CharField(
        "Prioridade",
        max_length=20,
        choices=PrioridadeDemanda.choices,
        default=PrioridadeDemanda.NORMAL,
    )
    origem = models.CharField(
        "Origem",
        max_length=20,
        choices=OrigemDemanda.choices,
        default=OrigemDemanda.MANUAL,
        help_text="De onde a demanda veio. Nesta fase, sempre registrada pela gestão.",
    )
    # A que lado da operação a demanda pertence. Operacional é o que acontece
    # com o prédio (um vazamento, um portão travado); administrativa é o que se
    # resolve no escritório (uma cobrança, um contrato, um seguro) e por isso
    # nunca pergunta local nem equipamento. É uma lente, não um ciclo: não muda
    # a situação da demanda.
    area = models.CharField(
        "Área",
        max_length=20,
        choices=AreaDemanda.choices,
        default=AreaDemanda.OPERACIONAL,
        help_text="Operacional é o prédio; administrativa é o escritório.",
    )
    solicitante = models.ForeignKey(
        Pessoa,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="demandas_solicitadas",
        verbose_name="Quem pediu (morador)",
        help_text="O morador que pediu, quando a demanda veio dele. Fica vazio "
        "quando quem registrou não sabe quem foi.",
    )
    responsavel = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="demandas_responsavel",
        verbose_name="Responsável",
        help_text="Quem responde por ela hoje. Pode ficar sem responsável.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="demandas_criadas",
        verbose_name="Criada por",
        help_text="Quem registrou a demanda. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Criada em", default=timezone.now)
    atualizado_em = models.DateTimeField("Atualizada em", auto_now=True)
    prazo = models.DateField(
        "Prazo",
        null=True,
        blank=True,
        help_text="Data em que a demanda deve estar resolvida, quando houver.",
    )
    proximo_passo = models.CharField(
        "Próximo passo",
        max_length=40,
        blank=True,
        help_text="O que a demanda espera agora: retirada, orçamento, aprovação, "
        "peça, entrega. É o nome da espera, não a situação.",
    )
    proximo_passo_ate = models.DateField(
        "Próximo passo até",
        null=True,
        blank=True,
        help_text="Até quando o próximo passo deve acontecer. É esta data que "
        "diz se a demanda está atrasada — não um prazo único de solução.",
    )
    concluido_em = models.DateTimeField("Concluída em", null=True, blank=True)
    cancelado_em = models.DateTimeField("Cancelada em", null=True, blank=True)
    local = models.ForeignKey(
        LocalOperacional,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="demandas",
        verbose_name="Local",
        help_text="Onde a demanda acontece. Pode ficar sem local definido.",
    )
    local_contexto = models.CharField(
        "Local",
        max_length=200,
        blank=True,
        help_text="Onde a demanda acontece: bloco, unidade, área comum, equipamento.",
    )
    # A classificação do que a demanda é. Não substitui o relato: ela existe
    # para agrupar, reconhecer repetição e sugerir o próximo passo. Vazio quer
    # dizer "não identificado" — e "não identificado" é diferente de "outro".
    equipamento = models.ForeignKey(
        Equipamento,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="demandas",
        verbose_name="Equipamento",
        help_text="O equipamento envolvido, quando a demanda é sobre um.",
    )
    tipo_problema = models.CharField(
        "Tipo de problema",
        max_length=20,
        choices=TipoProblema.choices,
        null=True,
        blank=True,
        help_text="A natureza do que está acontecendo, quando identificada.",
    )
    # A natureza da demanda administrativa, num vocabulário próprio: uma
    # cobrança não é "outro" vazamento. Vazio é "não identificado", e só vale
    # para demanda administrativa — o operacional continua usando ``tipo_problema``.
    tipo_administrativo = models.CharField(
        "Tipo administrativo",
        max_length=30,
        choices=TipoAdministrativo.choices,
        null=True,
        blank=True,
        help_text="A natureza do assunto administrativo, quando identificada.",
    )
    # A marca que leva a demanda para a assembleia. Sem ela, a demanda continua
    # sendo o que sempre foi — um registro da operação. Com ela, a assembleia
    # passa a considerar o assunto como candidato a projeto do condomínio, e o
    # faz sem nunca mostrar o texto livre nem quem pediu.
    sugestao_para_plano = models.BooleanField(
        "Sugerida para o plano",
        default=False,
        help_text="Marcada pela gestão quando o assunto pode virar projeto do condomínio.",
    )
    assunto_do_plano = models.CharField(
        "Assunto no plano",
        max_length=80,
        blank=True,
        default="",
        help_text="O assunto curto como aparece na assembleia, sem dado pessoal.",
    )
    # Quando a demanda foi sugerida para o plano. Existe porque a lista "No plano"
    # mostra a data da sugestão — e essa data não é a de atualização, que anda por
    # qualquer edição depois. A assembleia não usa este campo: lá o que vale é o
    # assunto curto.
    sugerida_em = models.DateTimeField(
        "Sugerida em",
        null=True,
        blank=True,
        help_text="Quando a gestão sugeriu a demanda para o plano do condomínio.",
    )
    impacto = models.CharField(
        "Impacto",
        max_length=20,
        choices=ImpactoDemanda.choices,
        null=True,
        blank=True,
        help_text="Até onde a consequência alcança, quando identificado.",
    )
    risco = models.CharField(
        "Risco",
        max_length=20,
        choices=RiscoDemanda.choices,
        null=True,
        blank=True,
        help_text="O risco identificado. Vazio é 'não avaliado', que é diferente de "
        "'sem risco'.",
    )
    classificacao_sugerida = models.JSONField(
        "Classificação sugerida",
        null=True,
        blank=True,
        help_text="O que o EITHRA propôs ao registrar a demanda, com origem e "
        "confiança. Nunca é tratado como oficial: existe para comparar sugestão, "
        "confirmação e correção mais adiante.",
    )
    # O acompanhamento operacional. Não é situação: diz o que a demanda espera
    # agora, o que vem depois, para quando foi prometida e o que está travando.
    # Nada aqui muda o ciclo da demanda — previsão vencida não conclui, espera
    # pelo fornecedor não altera situação, impedimento resolvido não encerra.
    aguardando_tipo = models.CharField(
        "Aguardando",
        max_length=20,
        choices=AguardandoTipo.choices,
        blank=True,
        default=AguardandoTipo.NINGUEM,
        help_text="Por quem — ou pelo quê — a demanda espera agora. Vazio é não "
        "estar aguardando ninguém.",
    )
    aguardando_descricao = models.CharField(
        "O que se espera",
        max_length=200,
        blank=True,
        help_text="Quem ou o que exatamente se espera, quando couber um nome.",
    )
    proxima_acao = models.CharField(
        "Próxima ação",
        max_length=200,
        blank=True,
        help_text="O próximo passo combinado, com as palavras da operação.",
    )
    prazo_proxima_acao = models.DateField(
        "Prazo da próxima ação",
        null=True,
        blank=True,
        help_text="Até quando a próxima ação precisa acontecer. É a urgência da "
        "ação, não o prazo de solução: vencê-la não é o mesmo que descumprir o "
        "prazo formal da demanda.",
    )
    protocolo_fornecedor = models.CharField(
        "Protocolo do fornecedor",
        max_length=60,
        blank=True,
        default="",
        help_text="O número que o fornecedor deu ao chamado, quando houver.",
    )
    previsao = models.DateField(
        "Previsão",
        null=True,
        blank=True,
        help_text="A data prometida por quem está sendo aguardado. É diferente do "
        "prazo: não é compromisso da demanda e vencê-la não muda nada.",
    )
    impedimento = models.CharField(
        "Impedimento",
        max_length=200,
        blank=True,
        help_text="O que está travando a demanda, quando houver. Vazio é não haver "
        "impedimento conhecido.",
    )
    responsavel_acompanhamento = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="demandas_acompanhadas",
        verbose_name="Quem acompanha",
        help_text="Quem segue a demanda de perto. É diferente de quem responde "
        "por ela.",
    )
    ativo = models.BooleanField(
        "Ativa",
        default=True,
        help_text="Desativar retira a demanda da operação sem apagar o histórico.",
    )
    # A demanda administrativa nasce oculta para o morador — cobrança, contrato,
    # pessoal são conversa de escritório. A síndica pode tornar visível o que é
    # de interesse geral (renovar o seguro, por exemplo); o que é sempre oculto
    # continua oculto mesmo assim (ver ``TIPOS_ADMINISTRATIVOS_SEMPRE_OCULTOS``).
    # A demanda operacional não é afetada: continua visível como sempre foi.
    visivel_para_morador = models.BooleanField(
        "Visível para o morador",
        default=True,
        help_text="Só pesa na demanda administrativa; a operacional é visível.",
    )
    # A demanda que pede uma compra. Marcada automaticamente pela linguagem do
    # título e da natureza, e corrigível pela gestão. Não muda o ciclo: é o que
    # a lista "Para comprar" lê para saber o que ainda falta comprar.
    e_compra = models.BooleanField(
        "É compra",
        default=False,
        help_text="Marcada quando a demanda pede uma compra.",
    )
    # O que comprar é opcional: a demanda de compra pode nascer só com o
    # assunto. Quando a gestão sabe, anota quanto e o quê, para o pedido de
    # orçamento sair pronto.
    o_que_comprar = models.CharField(
        "O que comprar",
        max_length=200,
        blank=True,
        default="",
        help_text="O item ou material a comprar, quando já se sabe.",
    )
    quantidade = models.CharField(
        "Quantidade",
        max_length=60,
        blank=True,
        default="",
        help_text="Quanto é preciso comprar, nas palavras da operação.",
    )
    valor_estimado = models.DecimalField(
        "Valor estimado",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Quanto se estima gastar, quando houver uma estimativa.",
    )
    # O equipamento ou o lugar que não pode ser usado agora. É diferente de estar
    # parado: a seção "Fora de uso" da portaria lê só esta marca, nunca a
    # situação. Nasce ligada pela leitura do relato quando ele diz que algo não
    # funciona e há equipamento ou local identificado; a gestão confirma ou
    # desfaz, e o desfecho (concluir ou cancelar) apaga sozinho.
    fora_de_uso = models.BooleanField(
        "Fora de uso",
        default=False,
        help_text="O equipamento ou o lugar não pode ser usado agora.",
    )
    fora_de_uso_desde = models.DateTimeField(
        "Fora de uso desde",
        null=True,
        blank=True,
        help_text="Quando a marca fora de uso foi ligada.",
    )

    objects = DemandaQuerySet.as_manager()

    class Meta:
        verbose_name = "Demanda"
        verbose_name_plural = "Demandas"
        ordering = ["-criado_em"]
        constraints = [
            # A situação diz o que aconteceu; as datas dizem quando. As duas
            # precisam concordar, senão a demanda mente sobre o próprio passado.
            models.CheckConstraint(
                condition=(
                    models.Q(status=StatusDemanda.CONCLUIDA, concluido_em__isnull=False)
                    | (~models.Q(status=StatusDemanda.CONCLUIDA) & models.Q(concluido_em__isnull=True))
                ),
                name="demanda_concluida_registra_quando",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(status=StatusDemanda.CANCELADA, cancelado_em__isnull=False)
                    | (~models.Q(status=StatusDemanda.CANCELADA) & models.Q(cancelado_em__isnull=True))
                ),
                name="demanda_cancelada_registra_quando",
            ),
        ]
        indexes = [
            models.Index(fields=["condominio", "status"], name="demanda_cond_status_idx"),
            models.Index(fields=["condominio", "prazo"], name="demanda_cond_prazo_idx"),
            models.Index(fields=["condominio", "prioridade"], name="demanda_cond_prior_idx"),
            models.Index(fields=["responsavel", "status"], name="demanda_resp_status_idx"),
            # Separar o operacional do administrativo é uma leitura por
            # condomínio: a lista filtra por área e o mapa exclui a
            # administrativa. O índice segue a mesma pergunta.
            models.Index(fields=["condominio", "area"], name="demanda_cond_area_idx"),
            # Reconhecer repetição no mesmo equipamento é uma leitura por
            # condomínio: o índice segue a mesma pergunta que a leitura faz.
            models.Index(fields=["condominio", "equipamento"], name="demanda_cond_equip_idx"),
        ]

    def __str__(self):
        return self.titulo

    def clean(self):
        erros = {}
        if not (self.titulo or "").strip():
            erros["titulo"] = "Escreva o que a demanda precisa resolver."
        if self.local_id and self.local.condominio_id != self.condominio_id:
            erros["local"] = "O local escolhido não é deste condomínio."
        # Regra objetiva: equipamento e demanda são da mesma casa. Sem isso, a
        # classificação apontaria para um aparelho que não existe neste prédio.
        if self.equipamento_id and self.equipamento.condominio_id != self.condominio_id:
            erros["equipamento"] = "O equipamento escolhido não é deste condomínio."
        if self.status == StatusDemanda.CONCLUIDA and self.concluido_em is None:
            erros["concluido_em"] = "Uma demanda concluída precisa registrar quando foi concluída."
        if self.status != StatusDemanda.CONCLUIDA and self.concluido_em is not None:
            erros["concluido_em"] = "Só uma demanda concluída registra a data de conclusão."
        if self.status == StatusDemanda.CANCELADA and self.cancelado_em is None:
            erros["cancelado_em"] = "Uma demanda cancelada precisa registrar quando foi cancelada."
        if self.status != StatusDemanda.CANCELADA and self.cancelado_em is not None:
            erros["cancelado_em"] = "Só uma demanda cancelada registra a data de cancelamento."
        if erros:
            raise ValidationError(erros)

    @property
    def esta_encerrada(self):
        """Concluída ou cancelada: não muda mais de situação."""
        return self.status in (StatusDemanda.CONCLUIDA, StatusDemanda.CANCELADA)

    @property
    def tem_compra_ligada(self) -> bool:
        """Há uma compra registrada para esta demanda."""
        return self.compras.exists()

    @property
    def etapa_da_compra(self) -> str:
        """A etapa da compra, calculada — nunca guardada num campo.

        A etapa sai do ciclo da demanda e dos fatos ligados a ela: a compra
        registrada, a proposta do fornecedor, o documento anexado e a espera
        pelo fornecedor. Não existe etapa de aprovação.
        """
        if self.status == StatusDemanda.CANCELADA:
            return ETAPA_CANCELADA
        if self.tem_compra_ligada:
            return ETAPA_COMPRADA
        if self.status == StatusDemanda.CONCLUIDA:
            return ETAPA_ENCERRADA_SEM_COMPRA
        if (
            self.aguardando_tipo == AguardandoTipo.FORNECEDOR
            or self.propostas_de_fornecedor.exists()
            or self.documentos_tecnicos.exists()
        ):
            return ETAPA_ORCANDO
        return ETAPA_PEDIDO

    @property
    def etapa_da_compra_na_tela(self) -> dict:
        """O rótulo e o tom da etapa da compra, como a lista a mostra."""
        return ETAPA_DA_COMPRA_NA_TELA[self.etapa_da_compra]

    @property
    def e_administrativa(self) -> bool:
        """A demanda é do escritório, não do prédio.

        O que é administrativo não tem lugar no prédio: não aparece no mapa e
        não pergunta local nem equipamento.
        """
        return self.area == AreaDemanda.ADMINISTRATIVA

    @property
    def assunto_curto_do_plano(self) -> str:
        """O assunto que a demanda levaria ao plano, sem dado pessoal.

        Vale o que a gestão escreveu; sem isso, o nome da categoria — o tipo do
        problema ou, na administrativa, o tipo do assunto. Nunca o título nem a
        descrição: a assembleia não mostra o texto livre da demanda.
        """
        if self.assunto_do_plano:
            return self.assunto_do_plano
        if self.e_administrativa:
            return self.get_tipo_administrativo_display() or ""
        return self.get_tipo_problema_display() or ""

    @property
    def pode_aparecer_para_morador(self) -> bool:
        """Se o morador pode tomar conhecimento desta demanda.

        A operacional é visível como sempre foi. A administrativa nasce oculta,
        e a síndica pode revelar o que é de interesse geral — mas cobrança e
        pessoal nunca aparecem, nem com a revelação ligada: o assunto é de
        escritório, e isso não muda com um toque.
        """
        if not self.e_administrativa:
            return True
        if self.tipo_administrativo in TIPOS_ADMINISTRATIVOS_SEMPRE_OCULTOS:
            return False
        return bool(self.visivel_para_morador)

    @property
    def local_para_exibir(self) -> str:
        """O local como deve ser lido: o cadastro atual, ou o texto legado.

        Demandas antigas guardaram o local como texto livre em
        ``local_contexto``. Enquanto não houver um local cadastrado, esse texto
        continua sendo a resposta — nada é apagado nem preenchido sozinho.
        """
        if self.local_id:
            return self.local.nome
        return self.local_contexto or ""

    @property
    def tem_acompanhamento(self) -> bool:
        """Há o que mostrar no bloco de acompanhamento."""
        return bool(
            self.aguardando_tipo
            or self.aguardando_descricao
            or self.proxima_acao
            or self.prazo_proxima_acao
            or self.previsao
            or self.impedimento
            or self.responsavel_acompanhamento_id
        )

    @property
    def aguardando_para_exibir(self) -> str:
        """Por quem se espera, como deve ser lido.

        O nome próprio diz mais que a categoria; sem nome, a categoria
        responde. Sem nenhum dos dois, não se está aguardando ninguém.
        """
        if self.aguardando_descricao:
            return self.aguardando_descricao
        if self.aguardando_tipo:
            return self.get_aguardando_tipo_display()
        return ""

    @property
    def previsao_vencida(self) -> bool:
        """A data prometida passou e a demanda continua de pé.

        É um sinal para quem acompanha, não uma consequência: nada muda de
        situação por causa disso.

        Esta é a previsão externa atrasada — o compromisso de terceiro que não
        chegou. É diferente de um prazo formal vencido e de uma próxima ação
        vencida, e não deve ser lida como descumprimento da operação interna.
        """
        if not self.previsao or self.esta_encerrada:
            return False
        return self.previsao < timezone.localdate()

    @property
    def prazo_formal_vencido(self) -> bool:
        """O compromisso formal de conclusão passou e a demanda segue aberta.

        Só existe quando há prazo preenchido — e prazo só existe com fundamento
        (SLA contratual, obrigação formal ou decisão de quem registrou). Sem
        prazo, a demanda não está vencida: está sem compromisso formal.
        """
        if not self.prazo or self.esta_encerrada:
            return False
        return self.prazo < timezone.localdate()

    @property
    def proxima_acao_vencida(self) -> bool:
        """A data combinada para a próxima ação passou e nada foi feito.

        É a urgência da ação — desempenho interno —, não o prazo de solução da
        demanda. Marcar isto não vence a demanda nem antecipa a conclusão.
        """
        if not self.prazo_proxima_acao or self.esta_encerrada:
            return False
        return self.prazo_proxima_acao < timezone.localdate()

    @property
    def ultima_movimentacao(self):
        """O último evento da demanda, como ele ficou na memória.

        É daqui que sai "quando foi a última movimentação", e não de
        ``atualizado_em``: o carimbo de atualização anda a cada gravação, sem
        dizer se alguma coisa de fato aconteceu. A resposta honesta está no
        histórico, que só guarda o que mudou. Por isso também não existe campo
        para isso — a informação já está lá, derivada.
        """
        return self.historico.order_by("-data_hora").first()


class AlvoDemanda(models.Model):
    """Um lugar que a demanda precisa alcançar, com o andamento dele.

    Uma demanda nem sempre acontece num lugar só: "pintar os andares 1º ao 4º"
    alcança quatro lugares, e cada um anda por conta própria — o 1º pode estar
    feito enquanto o 4º ainda espera. O alvo é esse lugar, com o estado dele, e
    não uma segunda demanda: a lista de alvos é o que a demanda alcança.

    O primeiro alvo continua sendo o local (ou o equipamento) da demanda: o
    campo antigo não é abandonado, e sim preenchido com o primeiro lugar da
    lista. É isso que mantém toda a leitura que já existe — a lista, o mapa do
    prédio, a Governança — funcionando sem precisar saber que os alvos existem.

    Um alvo é um lugar só: um local do cadastro, ou um equipamento. Nunca os
    dois, e nunca nenhum — a restrição do banco diz isso.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.CASCADE,
        related_name="alvos",
        verbose_name="Demanda",
    )
    local = models.ForeignKey(
        LocalOperacional,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="alvos_de_demanda",
        verbose_name="Local",
        help_text="O lugar do cadastro que a demanda alcança, quando é um local.",
    )
    equipamento = models.ForeignKey(
        Equipamento,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="alvos_de_demanda",
        verbose_name="Equipamento",
        help_text="O equipamento que a demanda alcança, quando é um equipamento.",
    )
    status = models.CharField(
        "Situação",
        max_length=20,
        choices=StatusAlvo.choices,
        default=StatusAlvo.PENDENTE,
        help_text="O andamento deste lugar, independente dos demais alvos.",
    )
    posicao = models.PositiveIntegerField(
        "Ordem",
        default=0,
        help_text="A ordem em que o lugar aparece na lista da demanda.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizado em", auto_now=True)

    class Meta:
        verbose_name = "Alvo da demanda"
        verbose_name_plural = "Alvos da demanda"
        ordering = ["posicao", "criado_em"]
        constraints = [
            # Um alvo é um lugar só. Sem esta restrição, um alvo com local e
            # equipamento ao mesmo tempo não teria a que nível pertencer.
            models.CheckConstraint(
                condition=(
                    models.Q(local__isnull=False, equipamento__isnull=True)
                    | models.Q(local__isnull=True, equipamento__isnull=False)
                ),
                name="alvo_um_lugar_apenas",
            ),
        ]
        indexes = [
            # Ler os alvos pendentes de uma demanda — e de um condomínio inteiro,
            # no mapa do prédio — é a pergunta que o índice segue.
            models.Index(fields=["demanda", "status"], name="alvo_demanda_status_idx"),
        ]

    def __str__(self):
        return self.rotulo

    @property
    def lugar(self):
        """O lugar do alvo: o local, o equipamento, ou nada."""
        return self.local or self.equipamento

    @property
    def rotulo(self) -> str:
        """O lugar como a gestão o lê na lista."""
        lugar = self.lugar
        return lugar.nome if lugar is not None else "Sem lugar"

    @property
    def pendente(self) -> bool:
        """Ainda depende de uma ação neste lugar."""
        return self.status == StatusAlvo.PENDENTE

    def clean(self):
        erros = {}
        if self.local_id and self.equipamento_id:
            erros["equipamento"] = "Um alvo é um lugar só: um local ou um equipamento."
        if (
            self.local_id
            and self.demanda_id
            and self.local.condominio_id != self.demanda.condominio_id
        ):
            erros["local"] = "O local escolhido não é deste condomínio."
        if (
            self.equipamento_id
            and self.demanda_id
            and self.equipamento.condominio_id != self.demanda.condominio_id
        ):
            erros["equipamento"] = "O equipamento escolhido não é deste condomínio."
        if erros:
            raise ValidationError(erros)


class HistoricoDemanda(models.Model):
    """O que aconteceu com a demanda, na ordem em que aconteceu.

    Guarda decisão, não ruído: quem registrou e editou, quando o responsável, a
    prioridade, o prazo ou a situação mudaram, e quando ela foi concluída ou
    cancelada. As linhas são acrescentadas e nunca reescritas — é a memória da
    demanda. Quando útil, o evento guarda o antes e o depois em ``dados_anteriores``
    e ``dados_novos``, para que a mudança possa ser lida sem adivinhação.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.CASCADE,
        related_name="historico",
        verbose_name="Demanda",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="eventos_de_demanda",
        verbose_name="Quem registrou",
        help_text="Quem provocou o evento. Preservado para rastreabilidade. "
        "Fica vazio quando o evento veio de fora da operação — a resposta do "
        "morador, por exemplo —, que não tem conta no Eithra.",
    )
    data_hora = models.DateTimeField("Quando", default=timezone.now)
    tipo_evento = models.CharField(
        "Tipo de evento",
        max_length=20,
        choices=TipoEventoDemanda.choices,
    )
    descricao = models.CharField(
        "Descrição",
        max_length=255,
        help_text="O evento em linguagem humana, do jeito que deve ser lembrado.",
    )
    dados_anteriores = models.JSONField(
        "Antes",
        null=True,
        blank=True,
        help_text="Como estava antes da mudança, quando fizer sentido registrar.",
    )
    dados_novos = models.JSONField(
        "Depois",
        null=True,
        blank=True,
        help_text="Como ficou depois da mudança, quando fizer sentido registrar.",
    )
    texto_para_morador = models.CharField(
        "O que o morador vai ler",
        max_length=500,
        blank=True,
        default="",
        help_text="O texto que o morador lê sobre esta atualização. O relato "
        "interno não é reaproveitado aqui: sem este texto, nada é oferecido ao "
        "morador.",
    )

    class Meta:
        verbose_name = "Evento da demanda"
        verbose_name_plural = "Histórico da demanda"
        ordering = ["-data_hora"]
        indexes = [
            models.Index(fields=["demanda", "data_hora"], name="hist_demanda_data_idx"),
        ]

    def __str__(self):
        return f"{self.get_tipo_evento_display()} · {self.demanda}"

    def save(self, *args, **kwargs):
        """Garante que este evento seja mais recente que os que já existem.

        O relógio do sistema pode devolver o mesmo instante para duas gravações
        seguidas — no Windows, a granularidade passa de dez milissegundos. Dois
        eventos da mesma demanda nasceriam, então, com o mesmo ``data_hora``, e a
        ordem da memória ficaria indefinida. O ajuste é de microssegundos: mantém
        o instante real e apenas desempata, para que a leitura do histórico siga
        a ordem em que os fatos aconteceram.
        """
        if self._state.adding and self.data_hora is not None:
            ultimo = (
                HistoricoDemanda.objects.filter(demanda_id=self.demanda_id)
                .order_by("-data_hora")
                .values_list("data_hora", flat=True)
                .first()
            )
            if ultimo is not None and self.data_hora <= ultimo:
                self.data_hora = ultimo + timedelta(microseconds=1)
        super().save(*args, **kwargs)


class EvidenciaDemanda(models.Model):
    """Uma foto ou um vídeo que sustenta o que se sabe sobre a demanda.

    A evidência não é documento nem anexo social: é a prova do que foi
    relatado. Por isso ela sempre acompanha uma movimentação — o relato que a
    trouxe, a mudança de situação que ela explica ou o próprio ato de anexá-la
    depois —, e nunca aparece solta no histórico. Anexar uma evidência nunca
    conclui, nunca cancela e nunca cria uma demanda: o arquivo confirma o
    relato, não decide por ele.

    A frase que a explica vive no evento, e não aqui: guardar a mesma
    explicação nos dois lugares criaria duas versões da mesma história. O que
    fica nesta linha é só o necessário para reencontrar o arquivo — a
    referência do objeto no bucket privado, o tipo real, o tamanho, o resumo do
    conteúdo e quem anexou, quando. Nunca uma URL pública ou assinada: o acesso
    é gerado sob demanda, como nos demais arquivos privados.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.PROTECT,
        related_name="evidencias",
        verbose_name="Demanda",
    )
    evento = models.ForeignKey(
        HistoricoDemanda,
        on_delete=models.PROTECT,
        related_name="evidencias",
        verbose_name="Movimentação",
        help_text="O evento que a evidência acompanha e explica.",
    )
    tipo_midia = models.CharField(
        "Tipo de mídia",
        max_length=10,
        choices=TipoMidiaEvidencia.choices,
    )
    nome_original = models.CharField(
        "Nome do arquivo enviado",
        max_length=255,
        blank=True,
        default="",
        help_text="Como o arquivo chegou. O nome físico não depende dele.",
    )

    # Referência do objeto no storage privado. Nunca a URL em si.
    storage_provider = models.CharField("Provedor", max_length=50, blank=True, default="")
    storage_bucket = models.CharField(
        "Local de armazenamento", max_length=150, blank=True, default=""
    )
    storage_key = models.CharField("Referência do objeto", max_length=500)
    mime_type = models.CharField("Tipo do arquivo", max_length=120)
    tamanho_bytes = models.PositiveBigIntegerField("Tamanho", default=0)
    sha256 = models.CharField(
        "Resumo do conteúdo",
        max_length=64,
        validators=[FORMATO_SHA256],
        help_text="Reconhece o mesmo arquivo repetido na mesma demanda.",
    )

    # A leitura da foto pela IA local, quando ela roda. Proposta, não decisão:
    # a pessoa confirma a legenda antes de ela valer. Vazio quando a leitura
    # ainda não aconteceu — a evidência continua válida sem ela.
    leitura_ia = models.JSONField(
        "Leitura da foto pela IA",
        null=True,
        blank=True,
        help_text="O que a IA local viu na foto: descrição, etapa e comparação "
        "com a referência. Vazio enquanto a leitura não aconteceu.",
    )
    legenda = models.CharField(
        "Legenda",
        max_length=120,
        blank=True,
        default="",
        help_text="A legenda confirmada pela pessoa, a partir da sugestão da IA.",
    )

    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="evidencias_demanda_criadas",
        verbose_name="Quem anexou",
        help_text="Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Quando", auto_now_add=True)

    class Meta:
        verbose_name = "Evidência da demanda"
        verbose_name_plural = "Evidências da demanda"
        ordering = ["criado_em"]
        constraints = [
            # O mesmo arquivo não entra duas vezes na mesma demanda. Sem isso,
            # um envio repetido encheria o histórico com a mesma prova.
            models.UniqueConstraint(
                fields=["demanda", "sha256"],
                name="demanda_evidencia_unica_por_hash",
            ),
            models.CheckConstraint(
                condition=models.Q(tamanho_bytes__gte=0),
                name="demanda_evidencia_tamanho_nao_negativo",
            ),
            # Só foto e vídeo entram aqui. PDF e executável são recusados no
            # banco, e não apenas na validação da borda.
            models.CheckConstraint(
                condition=models.Q(mime_type__in=MIMES_DE_EVIDENCIA),
                name="demanda_evidencia_mime_permitido",
            ),
        ]
        indexes = [
            # Apoio à listagem das evidências de uma demanda.
            models.Index(
                fields=["demanda", "criado_em"],
                name="demanda_evid_data_idx",
            ),
        ]

    def clean(self):
        super().clean()
        erros: dict[str, str] = {}

        erros.update(erros_de_referencia_de_storage(self))

        if self.tamanho_bytes is not None and self.tamanho_bytes < 0:
            erros["tamanho_bytes"] = "O tamanho da evidência não pode ser negativo."

        # A prova pertence à mesma demanda que o evento que ela sustenta: sem
        # isso, uma foto de um caso apareceria no histórico de outro.
        if self.evento_id and self.evento.demanda_id != self.demanda_id:
            erros["evento"] = "A movimentação escolhida não é desta demanda."

        if erros:
            raise ValidationError(erros)

    def __str__(self) -> str:
        return f"Evidência {self.get_tipo_midia_display()} · {self.demanda}"


class RascunhoDeEvidencia(models.Model):
    """O arquivo escolhido na primeira etapa da atualização, antes de confirmar.

    A atualização tem duas etapas, e o arquivo entra logo na primeira, no mesmo
    lugar em que a pessoa conta o que aconteceu. Só que a movimentação ainda não
    existe — nada é aplicado antes do Confirmar —, e a evidência precisa de uma
    movimentação. Este rascunho é a ponte: guarda o que foi escolhido, preso à
    demanda e a quem escolheu, sem virar prova de nada ainda.

    Ele não é uma evidência: a evidência se prende a um evento, e o evento só
    nasce na confirmação. O que fica aqui é só o necessário para reencontrar o
    arquivo no bucket privado e, no Confirmar, virar a evidência verdadeira no
    mesmo envio — ou nada disso.

    Como o rascunho é de quem começou a atualização, só quem o criou o vê e o
    confirma: duas pessoas mexendo na mesma demanda ao mesmo tempo não misturam
    os arquivos uma da outra. O que ficar para trás é apagado depois de um dia
    parado.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.CASCADE,
        related_name="rascunhos_de_evidencia",
        verbose_name="Demanda",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="rascunhos_de_evidencia",
        verbose_name="Quem escolheu",
        help_text="Só quem começou a atualização vê e confirma este rascunho.",
    )
    etapa = models.CharField(
        "Etapa em andamento",
        max_length=20,
        choices=EtapaDoRascunho.choices,
        default=EtapaDoRascunho.INFORMACOES,
    )
    tipo_midia = models.CharField(
        "Tipo de mídia",
        max_length=10,
        choices=TipoMidiaEvidencia.choices,
    )
    nome_original = models.CharField(
        "Nome do arquivo enviado",
        max_length=255,
        blank=True,
        default="",
        help_text="Como o arquivo chegou. O nome físico não depende dele.",
    )

    # Referência do objeto no storage privado, como na evidência. Nunca a URL.
    storage_provider = models.CharField("Provedor", max_length=50, blank=True, default="")
    storage_bucket = models.CharField(
        "Local de armazenamento", max_length=150, blank=True, default=""
    )
    storage_key = models.CharField("Referência do objeto", max_length=500)
    mime_type = models.CharField("Tipo do arquivo", max_length=120)
    tamanho_bytes = models.PositiveBigIntegerField("Tamanho", default=0)
    sha256 = models.CharField(
        "Resumo do conteúdo",
        max_length=64,
        validators=[FORMATO_SHA256],
        help_text="Reconhece o mesmo arquivo repetido.",
    )
    situacao_da_leitura = models.CharField(
        "Leitura da imagem",
        max_length=20,
        choices=SituacaoDaLeitura.choices,
        default=SituacaoDaLeitura.PENDENTE,
        help_text="A leitura local da imagem grava o que descobriu aqui adiante.",
    )
    criado_em = models.DateTimeField("Quando", auto_now_add=True)

    class Meta:
        verbose_name = "Rascunho de evidência"
        verbose_name_plural = "Rascunhos de evidência"
        ordering = ["criado_em"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(tamanho_bytes__gte=0),
                name="demanda_rascunho_tamanho_nao_negativo",
            ),
            models.CheckConstraint(
                condition=models.Q(mime_type__in=MIMES_DE_EVIDENCIA),
                name="demanda_rascunho_mime_permitido",
            ),
        ]
        indexes = [
            models.Index(
                fields=["demanda", "criado_por"],
                name="demanda_rasc_idx",
            ),
        ]

    def clean(self):
        super().clean()
        erros: dict[str, str] = {}

        erros.update(erros_de_referencia_de_storage(self))

        if self.tamanho_bytes is not None and self.tamanho_bytes < 0:
            erros["tamanho_bytes"] = "O tamanho do rascunho não pode ser negativo."

        if erros:
            raise ValidationError(erros)

    def __str__(self) -> str:
        return f"Rascunho {self.get_tipo_midia_display()} · {self.demanda}"


class AcompanhamentoMorador(models.Model):
    """O link pelo qual o morador acompanha a própria demanda.

    Quem pediu algo não entra no sistema: recebe um link com um token e, por
    ele, vê o que aconteceu com o pedido — sem nome de funcionário, sem custo,
    sem observação interna. Quando a demanda é concluída, é por este mesmo link
    que ele responde "Ficou resolvido?".

    Um link por demanda e por morador. O token existe antes de qualquer envio,
    para que o mesmo endereço sirva ao aviso de abertura e ao pedido de
    avaliação. A resposta é dada uma vez e fica guardada aqui: o que o morador
    achou não muda a situação da demanda, e "Não resolvido" não reabre nada.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.CASCADE,
        related_name="acompanhamentos",
        verbose_name="Demanda",
    )
    pessoa = models.ForeignKey(
        Pessoa,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="acompanhamentos_de_demanda",
        verbose_name="Morador",
        help_text="O morador que acompanha. Fica vazio quando a demanda não tem "
        "morador identificado — a pré-visualização da gestão é um destes casos.",
    )
    token = models.UUIDField(
        "Token",
        default=uuid.uuid4,
        unique=True,
        editable=False,
        help_text="O endereço do acompanhamento. Ninguém adivinha um UUID: "
        "quem tem o link vê, quem não tem não vê.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="acompanhamentos_criados",
        verbose_name="Criado por",
        help_text="Quem gerou o link. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)
    avaliacao = models.CharField(
        "Avaliação",
        max_length=20,
        choices=AvaliacaoMorador.choices,
        blank=True,
        help_text="O que o morador respondeu a 'Ficou resolvido?'. Vazio é ainda "
        "não respondido.",
    )
    comentario = models.TextField(
        "Comentário",
        blank=True,
        help_text="O que o morador quis acrescentar à resposta, quando quis.",
    )
    avaliado_em = models.DateTimeField("Avaliado em", null=True, blank=True)

    class Meta:
        verbose_name = "Acompanhamento do morador"
        verbose_name_plural = "Acompanhamentos dos moradores"
        ordering = ["-criado_em"]
        constraints = [
            # Uma resposta por morador e por demanda: o mesmo link não pergunta
            # duas vezes, e uma segunda resposta não sobrescreveria a primeira.
            models.UniqueConstraint(
                fields=["demanda", "pessoa"],
                name="demanda_um_acompanhamento_por_morador",
            ),
        ]
        indexes = [
            models.Index(
                fields=["demanda", "pessoa"],
                name="acomp_demanda_pessoa_idx",
            ),
        ]

    def __str__(self) -> str:
        morador = self.pessoa if self.pessoa_id else "sem morador identificado"
        return f"Acompanhamento de {morador} · {self.demanda}"

    @property
    def respondido(self) -> bool:
        """O morador já disse o que achou."""
        return bool(self.avaliacao)


class PedidoAgrupado(models.Model):
    """O relato de outro morador juntado a uma demanda que já está aberta.

    Quando alguém reclama do mesmo problema que a demanda já acompanha — o mesmo
    lugar, a mesma natureza —, não nasce uma demanda repetida: o relato vira um
    pedido desta demanda. A demanda continua sendo uma só, e os pedidos dizem
    quantos moradores a pediram e o que cada um escreveu.

    O pedido não move nada: não muda a situação, o prazo nem o responsável da
    demanda. Ele só acrescenta quem mais pediu, para que ninguém fique sem
    retorno — e a lista de quem pediu é leitura da gestão, nunca do morador.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    demanda = models.ForeignKey(
        Demanda,
        on_delete=models.CASCADE,
        related_name="pedidos_agrupados",
        verbose_name="Demanda",
    )
    solicitante = models.ForeignKey(
        Pessoa,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="pedidos_agrupados",
        verbose_name="Quem pediu (morador)",
        help_text="O morador que relatou o mesmo problema. Fica vazio quando "
        "quem registrou não sabe quem foi.",
    )
    relato = models.TextField(
        "Relato",
        blank=True,
        help_text="O que o morador escreveu ao ser juntado a esta demanda.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="pedidos_agrupados_criados",
        verbose_name="Registrado por",
        help_text="Quem juntou o pedido à demanda. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Registrado em", default=timezone.now)

    class Meta:
        verbose_name = "Pedido agrupado"
        verbose_name_plural = "Pedidos agrupados"
        ordering = ["criado_em"]
        indexes = [
            models.Index(fields=["demanda", "criado_em"], name="pedido_agrup_dem_idx"),
        ]

    def __str__(self) -> str:
        morador = (
            self.solicitante if self.solicitante_id else "sem morador identificado"
        )
        return f"Pedido de {morador} · {self.demanda}"
