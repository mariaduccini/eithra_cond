"""Modelos da capacidade transversal de comunicação.

O comunicado é o card que a gestão faz para o morador: o que vai ser dito, com
que tom, para quem, e o arquivo que sustenta isso. Ele não copia o estado da
origem — aponta para ela. Demanda e manutenção continuam donas dos próprios
dados; a comunicação guarda apenas os fatos que são dela: o texto do aviso, o
público, o arquivo gerado e quem o gerou.

A referência à origem é explícita — duas chaves estrangeiras opcionais, e não uma
referência genérica: assim o banco sabe exatamente o que a comunicação aponta, o
isolamento por condomínio é uma coluna, e nada depende de um ``content_type`` que
só existe em tempo de execução.
"""
import uuid

from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from apps.condominios.models import Condominio
from apps.core.storage import FORMATO_SHA256, erros_de_referencia_de_storage
from apps.demandas.models import Demanda
from apps.manutencoes.models import Manutencao

from .constants import (
    ICONE_PADRAO,
    ICONES_DE_AVISO,
    EstiloDeFechamento,
    LayoutComunicado,
    LIMITE_DA_MENSAGEM,
    LIMITE_DA_NOTA,
    LIMITE_DAS_AREAS,
    LIMITE_DO_BLOCO_DE_APOIO,
    LIMITE_DO_FECHAMENTO,
    LIMITE_DO_LOCAL,
    LIMITE_DO_PUBLICO,
    LIMITE_DO_QUE_FAZER,
    LIMITE_DO_SELO,
    LIMITE_DO_TITULO,
    LIMITE_DO_TITULO_DA_LISTA,
    MAXIMO_DE_ITENS_NA_LISTA,
    MIMES_DE_COMUNICADO,
    ModeloComunicado,
    OrigemComunicado,
    OrientacaoDoCard,
    PublicoComunicado,
    StatusComunicacao,
    TipoDeAvisoProgramado,
    TipoEventoComunicacao,
    TomDoSelo,
    descrever_periodo,
    glifo_do_icone,
    icone_do_catalogo,
)


def _texto(valor: str | None) -> str:
    """Colapsa espaços e devolve string vazia quando não há conteúdo."""
    return " ".join((valor or "").split())


def _texto_longo(valor: str | None) -> str:
    """Preserva os parágrafos de um texto livre, sem espaços nas pontas."""
    return (valor or "").strip()


def _itens_normalizados(valor) -> list[dict]:
    """Limpa a lista do comunicado: no máximo três itens, sem texto vazio, com
    o ícone dentro do catálogo."""
    itens: list[dict] = []
    for item in list(valor or [])[:MAXIMO_DE_ITENS_NA_LISTA]:
        if not isinstance(item, dict):
            continue
        texto = _texto(item.get("texto"))
        if not texto:
            continue
        itens.append({"icone": icone_do_catalogo(item.get("icone")), "texto": texto})
    return itens


class ComunicacaoQuerySet(models.QuerySet):
    """Leituras reutilizáveis da comunicação.

    São perguntas que mais de uma tela faz: o que existe neste condomínio, o que
    já está pronto para compartilhar e o que partiu de uma origem. Ficam aqui, e
    não nas views, para serem respondidas do mesmo jeito em qualquer lugar.
    """

    def do_condominio(self, condominio):
        """Só o que é deste condomínio — a fronteira de isolamento."""
        if condominio is None or not getattr(condominio, "pk", None):
            return self.none()
        return self.filter(condominio_id=condominio.pk)

    def ativas(self):
        """As que ainda participam da operação."""
        return self.filter(ativo=True)

    def prontas(self):
        """As que já têm card gerado."""
        return self.filter(status=StatusComunicacao.PRONTA)

    def vigentes(self, agora=None):
        """As que ainda participam da lista de ativos.

        O aviso programado sai sozinho depois do fim do evento: a lista calcula
        pela data, e não há tarefa agendada para apagá-lo ou desativá-lo. O
        registro continua acessível pelo detalhe — ele apenas deixa de ocupar a
        lista do que ainda vale.
        """
        agora = agora or timezone.now()
        return self.exclude(
            models.Q(modelo=ModeloComunicado.AVISO_PROGRAMADO)
            & models.Q(evento_fim__isnull=False)
            & models.Q(evento_fim__lt=agora)
        )


class Comunicacao(models.Model):
    """Um comunicado ao morador, com o card que o representa.

    A comunicação é curta de propósito. Não há fluxo de aprovação nem fila: ela
    nasce como rascunho, é revisada e, quando o card é gerado, fica pronta para
    ser compartilhada. O que a originou é uma referência — a demanda ou a
    manutenção continua sendo a dona daqueles dados.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="comunicacoes",
        verbose_name="Condomínio",
    )
    modelo = models.CharField(
        "Modelo",
        max_length=20,
        choices=ModeloComunicado.choices,
        default=ModeloComunicado.AVISO,
        help_text="O tom e o desenho do card.",
    )
    orientacao = models.CharField(
        "Orientação",
        max_length=12,
        choices=OrientacaoDoCard.choices,
        default=OrientacaoDoCard.VERTICAL,
        help_text="Como o card se apresenta quando aberto no celular.",
    )
    titulo = models.CharField(
        "Título",
        max_length=LIMITE_DO_TITULO,
        help_text="A frase curta que o morador lê primeiro.",
    )
    mensagem = models.TextField(
        "Mensagem",
        blank=True,
        help_text="O texto do comunicado, com as palavras de quem escreve.",
    )
    local = models.CharField(
        "Local",
        max_length=LIMITE_DO_LOCAL,
        blank=True,
        default="",
        help_text="Onde o aviso vale: bloco, torre, área comum, equipamento.",
    )
    periodo = models.DateField(
        "Data ou período",
        null=True,
        blank=True,
        help_text="Quando o comunicado vale, quando houver uma data.",
    )
    publico = models.CharField(
        "Público",
        max_length=20,
        choices=PublicoComunicado.choices,
        default=PublicoComunicado.TODOS,
        help_text="A quem o comunicado se destina.",
    )
    publico_descricao = models.CharField(
        "Detalhe do público",
        max_length=LIMITE_DO_PUBLICO,
        blank=True,
        default="",
        help_text="Quais unidades ou qual bloco, quando o público não é todos.",
    )
    # O aviso programado tem recorte próprio: o que vai acontecer, quando começa
    # e acaba, onde bate e o que o morador deve fazer. Os campos são opcionais
    # porque só valem nesse modelo — nos demais, ficam vazios.
    tipo_do_aviso = models.CharField(
        "Tipo do aviso",
        max_length=20,
        choices=TipoDeAvisoProgramado.choices,
        blank=True,
        default="",
        help_text="O que vai acontecer: falta de água, elevador, dedetização.",
    )
    evento_inicio = models.DateTimeField(
        "Início do evento",
        null=True,
        blank=True,
        help_text="Quando o evento que afeta o prédio começa.",
    )
    evento_fim = models.DateTimeField(
        "Fim do evento",
        null=True,
        blank=True,
        help_text="Quando o evento termina. Depois disso, o aviso sai dos ativos.",
    )
    areas_afetadas = models.CharField(
        "Áreas afetadas",
        max_length=LIMITE_DAS_AREAS,
        blank=True,
        default="",
        help_text="Onde o evento bate: torres, blocos, áreas comuns.",
    )
    o_que_fazer = models.CharField(
        "O que fazer",
        max_length=LIMITE_DO_QUE_FAZER,
        blank=True,
        default="",
        help_text="A orientação curta ao morador, quando houver.",
    )
    # O modelo do prédio: o desenho que a síndica já usa, montado pelo texto.
    # Todos os campos são opcionais — o comunicado mínimo é título e mensagem.
    layout = models.CharField(
        "Modelo do desenho",
        max_length=10,
        choices=LayoutComunicado.choices,
        default=LayoutComunicado.PREDIO,
        help_text="O modelo do prédio é o desenho novo; os comunicados antigos seguem no simples.",
    )
    icone_assunto = models.CharField(
        "Ícone do assunto",
        max_length=40,
        blank=True,
        default=ICONE_PADRAO,
        help_text="Um nome do catálogo de ícones.",
    )
    selo = models.CharField(
        "Selo",
        max_length=LIMITE_DO_SELO,
        blank=True,
        default="",
        help_text="A etiqueta curta ao lado do assunto: FUNCIONANDO, EM OBRAS...",
    )
    tom_do_selo = models.CharField(
        "Tom do selo",
        max_length=12,
        choices=TomDoSelo.choices,
        default=TomDoSelo.PADRAO,
    )
    icone_mensagem = models.CharField(
        "Ícone da mensagem",
        max_length=40,
        blank=True,
        default=ICONE_PADRAO,
        help_text="O ícone ao lado da mensagem, quando não há foto.",
    )
    bloco_apoio = models.CharField(
        "Bloco de apoio",
        max_length=LIMITE_DO_BLOCO_DE_APOIO,
        blank=True,
        default="",
        help_text="Uma frase de contexto que reforça a mensagem.",
    )
    icone_apoio = models.CharField(
        "Ícone do apoio",
        max_length=40,
        blank=True,
        default="info",
    )
    lista_titulo = models.CharField(
        "Título da lista",
        max_length=LIMITE_DO_TITULO_DA_LISTA,
        blank=True,
        default="",
        help_text="Uma pílula curta acima da lista: O QUE MUDA?",
    )
    itens_lista = models.JSONField(
        "Itens da lista",
        default=list,
        blank=True,
        help_text="Até três itens, cada um com ícone e texto curto.",
    )
    nota = models.CharField(
        "Nota",
        max_length=LIMITE_DA_NOTA,
        blank=True,
        default="",
        help_text="Uma ou duas linhas em destaque, no pé do comunicado.",
    )
    fechamento = models.CharField(
        "Fechamento",
        max_length=LIMITE_DO_FECHAMENTO,
        blank=True,
        default="",
        help_text="A frase que fecha o comunicado.",
    )
    estilo_fechamento = models.CharField(
        "Estilo do fechamento",
        max_length=10,
        choices=EstiloDeFechamento.choices,
        default=EstiloDeFechamento.PILULA,
    )
    # A foto é opcional: guardada no mesmo bucket privado do card, aqui fica só
    # a referência do objeto. Quando existe, ela entra no lugar do ícone.
    foto = models.CharField(
        "Foto",
        max_length=500,
        blank=True,
        default="",
        help_text="A referência da foto no armazenamento privado, quando houver.",
    )
    foto_mime_type = models.CharField("Tipo da foto", max_length=120, blank=True, default="")
    valido_ate = models.DateField(
        "Válido até",
        null=True,
        blank=True,
        help_text="Até quando o comunicado vale, quando a validade não vem do evento.",
    )
    # O comunicado que este normaliza. Liga a volta ao normal ao aviso anterior.
    comunicado_anterior = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="normalizacoes",
        verbose_name="Comunicado anterior",
        help_text="O comunicado que este veio substituir, quando houver.",
    )
    # O modelo pronto que originou este comunicado, quando ele nasceu de um. É
    # por ele que a volta ao normal encontra o par — e o par é o texto da
    # normalização, já escrito, em vez de um aviso genérico.
    modelo_pronto = models.ForeignKey(
        "ModeloDeComunicado",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="comunicados",
        verbose_name="Modelo pronto",
        help_text="O comunicado pronto que este usou, quando houver.",
    )
    # A origem é referência, não cópia. Os dois vínculos são opcionais e
    # exclusivos: um comunicado aponta para uma demanda, para uma manutenção, ou
    # para nenhuma das duas — nunca para as duas ao mesmo tempo.
    origem_tipo = models.CharField(
        "Origem",
        max_length=20,
        choices=OrigemComunicado.choices,
        default=OrigemComunicado.AVULSO,
        help_text="De onde o comunicado partiu.",
    )
    origem_demanda = models.ForeignKey(
        Demanda,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="comunicacoes",
        verbose_name="Demanda de origem",
        help_text="A demanda que motivou o comunicado, quando houver.",
    )
    origem_manutencao = models.ForeignKey(
        Manutencao,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="comunicacoes",
        verbose_name="Manutenção de origem",
        help_text="A manutenção que motivou o comunicado, quando houver.",
    )
    # O card gerado vive em bucket privado: aqui fica só a referência do objeto.
    # Nunca uma URL pública ou assinada — o acesso é gerado sob demanda.
    storage_provider = models.CharField(
        "Provedor", max_length=50, blank=True, default=""
    )
    storage_bucket = models.CharField(
        "Local de armazenamento", max_length=150, blank=True, default=""
    )
    storage_key = models.CharField(
        "Referência do objeto", max_length=500, blank=True, default=""
    )
    mime_type = models.CharField("Tipo do arquivo", max_length=120, blank=True, default="")
    tamanho_bytes = models.PositiveBigIntegerField("Tamanho", default=0)
    sha256 = models.CharField(
        "Resumo do conteúdo",
        max_length=64,
        blank=True,
        default="",
        validators=[FORMATO_SHA256],
        help_text="Reconhece o card gerado, para comparar duas gerações.",
    )
    status = models.CharField(
        "Situação",
        max_length=20,
        choices=StatusComunicacao.choices,
        default=StatusComunicacao.RASCUNHO,
    )
    gerado_em = models.DateTimeField(
        "Card gerado em",
        null=True,
        blank=True,
        help_text="Quando o arquivo final passou a existir.",
    )
    criado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="comunicacoes_criadas",
        verbose_name="Criada por",
        help_text="Quem registrou a comunicação. Preservado para rastreabilidade.",
    )
    criado_em = models.DateTimeField("Criada em", auto_now_add=True)
    atualizado_em = models.DateTimeField("Atualizada em", auto_now=True)
    ativo = models.BooleanField(
        "Ativa",
        default=True,
        help_text="Desativar retira a comunicação da operação sem apagar o histórico.",
    )

    objects = ComunicacaoQuerySet.as_manager()

    class Meta:
        verbose_name = "Comunicação"
        verbose_name_plural = "Comunicações"
        ordering = ["-criado_em"]
        constraints = [
            # A origem declarada e os vínculos precisam concordar: um comunicado
            # de demanda aponta para a demanda, um de manutenção para a
            # manutenção, e um avulso não aponta para nenhuma das duas.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        origem_tipo=OrigemComunicado.DEMANDA,
                        origem_demanda__isnull=False,
                        origem_manutencao__isnull=True,
                    )
                    | models.Q(
                        origem_tipo=OrigemComunicado.MANUTENCAO,
                        origem_manutencao__isnull=False,
                        origem_demanda__isnull=True,
                    )
                    | (
                        models.Q(origem_demanda__isnull=True, origem_manutencao__isnull=True)
                        & ~models.Q(
                            origem_tipo__in=[
                                OrigemComunicado.DEMANDA,
                                OrigemComunicado.MANUTENCAO,
                            ]
                        )
                    )
                ),
                name="comunicacao_origem_coerente",
            ),
            # O card sai em PNG. Qualquer outro tipo é recusado no banco, e não
            # apenas na validação da borda. Sem arquivo, o tipo fica vazio.
            models.CheckConstraint(
                condition=models.Q(mime_type="")
                | models.Q(mime_type__in=MIMES_DE_COMUNICADO),
                name="comunicacao_mime_permitido",
            ),
            models.CheckConstraint(
                condition=models.Q(tamanho_bytes__gte=0),
                name="comunicacao_tamanho_nao_negativo",
            ),
            # "Pronta" exige arquivo: a situação não mente sobre o que existe.
            models.CheckConstraint(
                condition=~models.Q(status=StatusComunicacao.PRONTA)
                | ~models.Q(storage_key=""),
                name="comunicacao_pronta_tem_arquivo",
            ),
            # A situação diz o que aconteceu; a data diz quando. As duas precisam
            # concordar, senão a comunicação mente sobre o próprio passado.
            models.CheckConstraint(
                condition=(
                    models.Q(status=StatusComunicacao.PRONTA, gerado_em__isnull=False)
                    | (
                        ~models.Q(status=StatusComunicacao.PRONTA)
                        & models.Q(gerado_em__isnull=True)
                    )
                ),
                name="comunicacao_pronta_registra_quando",
            ),
            # O fim do evento nunca é antes do início: um evento que acaba antes
            # de começar não descreve nada.
            models.CheckConstraint(
                condition=(
                    models.Q(evento_fim__isnull=True)
                    | models.Q(evento_inicio__isnull=True)
                    | models.Q(evento_fim__gte=models.F("evento_inicio"))
                ),
                name="comunicacao_aviso_ordem",
            ),
        ]
        indexes = [
            models.Index(
                fields=["condominio", "status"], name="comunicacao_cond_status_idx"
            ),
            models.Index(
                fields=["condominio", "criado_em"], name="comunicacao_cond_criado_idx"
            ),
        ]

    def __str__(self) -> str:
        return self.titulo

    def clean(self):
        """Recusa uma comunicação incoerente antes que ela chegue ao banco."""
        erros: dict[str, str] = {}
        erros.update(erros_de_referencia_de_storage(self))

        if not (self.titulo or "").strip():
            erros["titulo"] = "Escreva o título do comunicado."

        if len((self.titulo or "").strip()) > LIMITE_DO_TITULO:
            erros["titulo"] = "O título é longo demais para o card."

        if len((self.mensagem or "").strip()) > LIMITE_DA_MENSAGEM:
            erros["mensagem"] = "A mensagem é longa demais para o card."

        # O evento não termina antes de começar — a mesma regra do banco, aqui
        # para a recusa chegar com uma frase de gestão.
        if (
            self.evento_inicio is not None
            and self.evento_fim is not None
            and self.evento_fim < self.evento_inicio
        ):
            erros["evento_fim"] = "O fim do evento não pode ser antes do início."

        # A origem e o vínculo não podem discordar — a mesma regra do banco, aqui
        # para a recusa chegar com uma frase de gestão.
        if self.origem_demanda_id and self.origem_manutencao_id:
            erros["origem_tipo"] = "Escolha uma origem só: demanda ou manutenção."
        if self.origem_tipo == OrigemComunicado.DEMANDA and not self.origem_demanda_id:
            erros["origem_demanda"] = "Um comunicado de demanda precisa da demanda."
        if self.origem_tipo == OrigemComunicado.MANUTENCAO and not self.origem_manutencao_id:
            erros["origem_manutencao"] = (
                "Um comunicado de manutenção precisa da manutenção."
            )
        if self.origem_tipo not in (OrigemComunicado.DEMANDA, OrigemComunicado.MANUTENCAO):
            if self.origem_demanda_id or self.origem_manutencao_id:
                erros["origem_tipo"] = "Esta origem não aponta para demanda nem manutenção."

        # Isolamento: a origem é do mesmo condomínio do comunicado. Sem isso, um
        # aviso de um prédio poderia apontar para a demanda de outro.
        if (
            self.origem_demanda_id
            and self.condominio_id
            and self.origem_demanda.condominio_id != self.condominio_id
        ):
            erros["origem_demanda"] = "A demanda escolhida não é deste condomínio."
        if (
            self.origem_manutencao_id
            and self.condominio_id
            and self.origem_manutencao.condominio_id != self.condominio_id
        ):
            erros["origem_manutencao"] = "A manutenção escolhida não é deste condomínio."

        if erros:
            raise ValidationError(erros)

    def save(self, *args, **kwargs):
        """Guarda o texto já normalizado, venha de onde vier."""
        self.titulo = _texto(self.titulo)
        self.mensagem = _texto_longo(self.mensagem)
        self.local = _texto(self.local)
        self.publico_descricao = _texto(self.publico_descricao)
        self.areas_afetadas = _texto(self.areas_afetadas)
        self.o_que_fazer = _texto(self.o_que_fazer)
        # Os campos do modelo do prédio: texto em uma linha, ícones dentro do
        # catálogo e a lista sem item vazio. Um ícone fora da lista vira o padrão.
        self.selo = _texto(self.selo)
        self.icone_assunto = icone_do_catalogo(self.icone_assunto)
        self.icone_mensagem = icone_do_catalogo(self.icone_mensagem)
        self.icone_apoio = icone_do_catalogo(self.icone_apoio)
        self.bloco_apoio = _texto(self.bloco_apoio)
        self.lista_titulo = _texto(self.lista_titulo)
        self.nota = _texto(self.nota)
        self.fechamento = _texto(self.fechamento)
        self.itens_lista = _itens_normalizados(self.itens_lista)
        super().save(*args, **kwargs)

    @property
    def tem_imagem(self) -> bool:
        """Diz se o card já foi gerado e guardado."""
        return bool((self.storage_key or "").strip())

    @property
    def esta_pronta(self) -> bool:
        """A comunicação já pode ser compartilhada."""
        return self.status == StatusComunicacao.PRONTA and self.tem_imagem

    @property
    def publico_para_exibir(self) -> str:
        """O público como deve ser lido.

        O detalhe — quais unidades, qual bloco — diz mais que a categoria; sem
        ele, vale o rótulo do público escolhido.
        """
        if self.publico_descricao:
            return self.publico_descricao
        return self.get_publico_display()

    @property
    def periodo_por_extenso(self) -> str:
        """A data do comunicado como a gestão a lê, ou a ausência dela."""
        return self.periodo.strftime("%d/%m/%Y") if self.periodo else ""

    @property
    def e_aviso_programado(self) -> bool:
        """Diz se este comunicado é um aviso com data e hora de evento."""
        return self.modelo == ModeloComunicado.AVISO_PROGRAMADO

    @property
    def periodo_do_evento(self) -> str:
        """O quando do aviso na leitura curta: "qui, 05/12, 8h às 12h"."""
        if not self.e_aviso_programado:
            return ""
        return descrever_periodo(self.evento_inicio, self.evento_fim)

    @property
    def selo_do_periodo(self) -> str:
        """O selo do dia: "É hoje" no dia e "É amanhã" na véspera.

        Sem tarefa agendada: a lista calcula pela data, e o selo é só a leitura
        dela. Fora da véspera e do dia, não há selo.
        """
        if not self.e_aviso_programado or self.evento_inicio is None:
            return ""
        hoje = timezone.localdate()
        dia = timezone.localtime(self.evento_inicio).date()
        if dia == hoje:
            return "É hoje"
        if dia == hoje + timedelta(days=1):
            return "É amanhã"
        return ""

    @property
    def ja_passou(self) -> bool:
        """O evento já terminou — o aviso sai da lista de ativos."""
        return self.evento_fim is not None and timezone.now() >= self.evento_fim

    @property
    def icone_do_aviso(self) -> str:
        """O desenho do tipo do aviso, quando ele é um aviso programado."""
        return ICONES_DE_AVISO.get(self.tipo_do_aviso, "") if self.e_aviso_programado else ""

    @property
    def descricao_da_origem(self) -> str:
        """De onde o comunicado veio, com o nome do registro de origem."""
        if self.origem_tipo == OrigemComunicado.DEMANDA and self.origem_demanda_id:
            return f"Demanda · {self.origem_demanda.titulo}"
        if self.origem_tipo == OrigemComunicado.MANUTENCAO and self.origem_manutencao_id:
            return f"Manutenção · {self.origem_manutencao.titulo}"
        return self.get_origem_tipo_display()

    # -- O modelo do prédio ---------------------------------------------------

    @property
    def e_do_predio(self) -> bool:
        """Diz se este comunicado sai pelo desenho novo."""
        return self.layout == LayoutComunicado.PREDIO

    @property
    def tem_foto(self) -> bool:
        """Diz se há uma foto guardada para o lugar do ícone da mensagem."""
        return bool((self.foto or "").strip())

    @property
    def glifo_do_assunto(self) -> str:
        """O glifo do ícone do assunto, para a prévia na tela."""
        return glifo_do_icone(self.icone_assunto)

    @property
    def glifo_da_mensagem(self) -> str:
        """O glifo do ícone da mensagem, para a prévia na tela."""
        return glifo_do_icone(self.icone_mensagem)

    @property
    def glifo_do_apoio(self) -> str:
        """O glifo do ícone do bloco de apoio, para a prévia na tela."""
        return glifo_do_icone(self.icone_apoio)

    @property
    def itens_da_lista_para_tela(self) -> list[dict]:
        """Os itens da lista com o glifo já resolvido, para a prévia na tela."""
        return [
            {"icone": item["icone"], "glifo": glifo_do_icone(item["icone"]), "texto": item["texto"]}
            for item in (self.itens_lista or [])
        ]


class ModeloDeComunicado(models.Model):
    """Um comunicado pronto: o texto já escrito, com lacunas para preencher.

    A síndica repete os mesmos avisos — elevador parado, caixa d'água,
    dedetização. O modelo guarda esse texto uma vez só, com as lacunas marcadas
    entre chaves (``{data}``, ``{hora_inicio}``, ``{local}``), e o ``par`` que
    avisa a volta ao normal. Ele é ponto de partida, não regra: quem escreve
    preenche, revisa e edita à vontade.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.CASCADE,
        related_name="modelos_de_comunicado",
        verbose_name="Condomínio",
    )
    nome = models.CharField(
        "Nome",
        max_length=120,
        help_text="Como o modelo aparece na grade: curto e reconhecível.",
    )
    icone_assunto = models.CharField(
        "Ícone do assunto", max_length=40, blank=True, default=""
    )
    titulo = models.CharField("Título", max_length=LIMITE_DO_TITULO)
    selo = models.CharField("Selo", max_length=LIMITE_DO_SELO, blank=True, default="")
    tom_do_selo = models.CharField(
        "Tom do selo", max_length=12, blank=True, default=""
    )
    mensagem = models.TextField("Mensagem", blank=True, default="")
    bloco_apoio = models.CharField(
        "Bloco de apoio",
        max_length=LIMITE_DO_BLOCO_DE_APOIO,
        blank=True,
        default="",
    )
    itens_lista = models.JSONField(
        "Itens da lista",
        default=list,
        blank=True,
        help_text="Até três itens, cada um com ícone e texto curto.",
    )
    nota = models.CharField("Nota", max_length=LIMITE_DA_NOTA, blank=True, default="")
    fechamento = models.CharField(
        "Fechamento", max_length=LIMITE_DO_FECHAMENTO, blank=True, default=""
    )
    # As lacunas do texto, na ordem em que a tela pergunta:
    # [{"chave": "data", "rotulo": "Data", "tipo": "data"}].
    lacunas = models.JSONField("Lacunas", default=list, blank=True)
    # O par é o aviso do outro lado: "parado" aponta para "funcionando" e
    # vice-versa. É o que a volta ao normal usa para escrever o texto certo.
    par = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="pares",
        verbose_name="Par",
        help_text="O modelo da volta ao normal, quando houver.",
    )
    usos = models.PositiveIntegerField(
        "Usos", default=0, help_text="Quantas vezes o modelo já foi usado."
    )
    ativo = models.BooleanField(
        "Ativo",
        default=True,
        help_text="Desativar retira o modelo da grade sem apagar o registro.",
    )
    criado_em = models.DateTimeField("Criado em", auto_now_add=True)

    class Meta:
        verbose_name = "Modelo de comunicado"
        verbose_name_plural = "Modelos de comunicado"
        ordering = ["-usos", "nome"]
        constraints = [
            models.UniqueConstraint(
                fields=["condominio", "nome"], name="modelo_comunicado_nome_unico"
            ),
        ]

    def __str__(self) -> str:
        return self.nome


class HistoricoComunicacao(models.Model):
    """O que aconteceu com a comunicação, na ordem em que aconteceu.

    Guarda decisão, não ruído: quando o comunicado foi criado, quando o texto foi
    revisado e quando o card passou a existir. As linhas são acrescentadas e nunca
    reescritas — é a memória da comunicação. Quando útil, o evento guarda o antes e
    o depois em ``dados_anteriores`` e ``dados_novos``.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    comunicacao = models.ForeignKey(
        Comunicacao,
        on_delete=models.CASCADE,
        related_name="historico",
        verbose_name="Comunicação",
    )
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="eventos_de_comunicacao",
        verbose_name="Quem registrou",
        help_text="Quem provocou o evento. Preservado para rastreabilidade.",
    )
    data_hora = models.DateTimeField("Quando", default=timezone.now)
    tipo_evento = models.CharField(
        "Tipo de evento",
        max_length=20,
        choices=TipoEventoComunicacao.choices,
    )
    descricao = models.CharField(
        "Descrição",
        max_length=255,
        help_text="O evento em linguagem humana, do jeito que deve ser lembrado.",
    )
    dados_anteriores = models.JSONField("Antes", null=True, blank=True)
    dados_novos = models.JSONField("Depois", null=True, blank=True)

    class Meta:
        verbose_name = "Evento da comunicação"
        verbose_name_plural = "Histórico da comunicação"
        ordering = ["-data_hora"]
        indexes = [
            models.Index(
                fields=["comunicacao", "data_hora"], name="hist_comunic_data_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_tipo_evento_display()} · {self.comunicacao}"
