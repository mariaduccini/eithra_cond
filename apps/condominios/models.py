"""Modelos do app de condomínios."""
import re
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from apps.condominios import cores as cores_do_condominio
from apps.condominios.constants import EventoAcesso, Papel


def somente_digitos(valor: str | None) -> str:
    """O valor sem máscara: só os dígitos, que é como ele fica guardado.

    CNPJ, CEP e telefone são guardados normalizados. Guardar o que a pessoa
    digitou parece mais simples, mas faz o mesmo dado aparecer de várias formas
    e inviabiliza comparar dois cadastros.
    """
    return re.sub(r"\D", "", valor or "")


class Condominio(models.Model):
    """Condomínio atendido pelo Eithra.

    É o limite de isolamento do sistema: toda informação de negócio pertencerá
    a um condomínio, e nada de um condomínio deve aparecer em outro.

    Os dados administrativos — CNPJ, endereço, contato e quantidade de unidades
    — são opcionais de propósito: um condomínio que já existe continua válido
    sem eles, e a gestão completa o cadastro aos poucos. Só o nome é obrigatório.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    nome = models.CharField("nome", max_length=150)
    cnpj = models.CharField(
        "CNPJ",
        max_length=20,
        blank=True,
        default="",
        help_text="Guardado só com os dígitos. Aceita ser digitado com máscara.",
    )
    logradouro = models.CharField("logradouro", max_length=180, blank=True, default="")
    numero = models.CharField("número", max_length=20, blank=True, default="")
    complemento = models.CharField("complemento", max_length=120, blank=True, default="")
    bairro = models.CharField("bairro", max_length=120, blank=True, default="")
    cidade = models.CharField("cidade", max_length=120, blank=True, default="")
    uf = models.CharField("UF", max_length=2, blank=True, default="")
    cep = models.CharField(
        "CEP",
        max_length=10,
        blank=True,
        default="",
        help_text="Guardado só com os dígitos. Aceita ser digitado com máscara.",
    )
    telefone_administrativo = models.CharField(
        "telefone administrativo",
        max_length=20,
        blank=True,
        default="",
        help_text="Guardado só com os dígitos. Aceita ser digitado com máscara.",
    )
    email_administrativo = models.EmailField(
        "e-mail administrativo", blank=True, default=""
    )
    whatsapp_sindica = models.CharField(
        "WhatsApp da síndica (avisos da portaria)",
        max_length=20,
        blank=True,
        default="",
        help_text=(
            "Guardado só com os dígitos. Usado nos avisos de chegada e saída "
            "de um serviço agendado."
        ),
    )
    quantidade_unidades = models.PositiveIntegerField(
        "quantidade de unidades",
        null=True,
        blank=True,
        help_text="Quantas unidades o condomínio tem, quando se souber.",
    )
    # A arrecadação ordinária é o total que a taxa cobra de todas as unidades
    # juntas por mês. É o denominador do percentual de aumento: sem ela, a
    # assembleia não diz "quanto a taxa sobe", só "quanto falta".
    arrecadacao_ordinaria_mensal = models.DecimalField(
        "Arrecadação mensal da taxa ordinária (total do condomínio)",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Quanto a taxa ordinária arrecada por mês, somadas todas as unidades.",
    )
    # A isenção da síndica não é um privilégio escondido: é a convenção do
    # prédio, e a assembleia precisa considerá-la para o percentual não mentir.
    isencao_sindica = models.BooleanField(
        "Síndica isenta",
        default=False,
        help_text="Desconto igual à menor taxa ordinária entre as unidades.",
    )
    # Quando a taxa extra atual termina, o boleto muda: a assembleia usa a data
    # para comparar o de hoje com o de depois.
    taxa_extra_termina_em = models.DateField(
        "A taxa extra atual termina em",
        null=True,
        blank=True,
        help_text="Mês de término da taxa extra em vigor, se houver uma.",
    )
    observacao_administrativa = models.TextField(
        "observação administrativa", blank=True, default=""
    )
    # A logo do condomínio, como a foto da pessoa, vive em bucket privado: aqui
    # fica só a referência do objeto. O acesso é temporário e gerado na hora —
    # nunca uma URL pública guardada. Sem logo, a identificação cai nas iniciais
    # do nome, e a gestão segue sem imagem nenhuma.
    logo_storage_provider = models.CharField(
        "provedor da logo", max_length=40, blank=True, default=""
    )
    logo_storage_bucket = models.CharField(
        "bucket da logo", max_length=120, blank=True, default=""
    )
    logo_storage_key = models.CharField(
        "chave da logo", max_length=255, blank=True, default=""
    )
    # A cor principal é a identidade do condomínio na comunicação. É opcional:
    # sem ela, a faixa do card usa a paleta do próprio modelo do comunicado, e
    # nada muda para quem nunca configurou uma cor. A cor secundária não é um
    # segundo cadastro — ela nasce desta.
    cor_principal = models.CharField(
        "cor principal",
        max_length=7,
        blank=True,
        default="",
        help_text="Opcional. Em #RRGGBB, como #1B2431. Cor da faixa do card.",
    )
    ativo = models.BooleanField("ativo", default=True)
    criado_em = models.DateTimeField("criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("atualizado em", auto_now=True)

    class Meta:
        verbose_name = "condomínio"
        verbose_name_plural = "condomínios"
        ordering = ["nome"]

    def __str__(self) -> str:
        return self.nome

    def save(self, *args, **kwargs):
        """Guarda o cadastro já normalizado.

        A normalização vive aqui, e não só no formulário, para que o dado fique
        coerente também quando vier de outro caminho — carga, admin ou serviço.
        """
        self.nome = " ".join((self.nome or "").split())
        self.cnpj = somente_digitos(self.cnpj)
        self.cep = somente_digitos(self.cep)
        self.uf = (self.uf or "").strip().upper()
        self.telefone_administrativo = somente_digitos(self.telefone_administrativo)
        self.whatsapp_sindica = somente_digitos(self.whatsapp_sindica)
        self.email_administrativo = (self.email_administrativo or "").strip().lower()
        self.cor_principal = cores_do_condominio.cor_normalizada(self.cor_principal)
        for campo in ("logradouro", "numero", "complemento", "bairro", "cidade"):
            setattr(self, campo, " ".join((getattr(self, campo) or "").split()))
        self.observacao_administrativa = (self.observacao_administrativa or "").strip()
        super().save(*args, **kwargs)

    def clean(self):
        """Recusa um cadastro incoerente antes que ele chegue ao banco."""
        erros = {}

        if not (self.nome or "").strip():
            erros["nome"] = "Dê um nome ao condomínio."

        cnpj = somente_digitos(self.cnpj)
        if cnpj and len(cnpj) != 14:
            erros["cnpj"] = "O CNPJ deve ter 14 dígitos."

        cep = somente_digitos(self.cep)
        if cep and len(cep) != 8:
            erros["cep"] = "O CEP deve ter 8 dígitos."

        uf = (self.uf or "").strip().upper()
        if uf and (len(uf) != 2 or not uf.isalpha()):
            erros["uf"] = "A UF deve ter duas letras."

        if self.quantidade_unidades is not None and self.quantidade_unidades < 0:
            erros["quantidade_unidades"] = (
                "A quantidade de unidades não pode ser negativa."
            )

        # A cor digitada sem o ``#`` é aceita — é a forma que o cadastro
        # normaliza ao guardar. A recusa é sobre o que não vira ``#RRGGBB``
        # depois de normalizado, e não sobre a cor crua.
        if (self.cor_principal or "").strip() and not cores_do_condominio.cor_valida(
            cores_do_condominio.cor_normalizada(self.cor_principal)
        ):
            erros["cor_principal"] = "Informe a cor no formato #RRGGBB, como #1B2431."

        if erros:
            raise ValidationError(erros)

    @property
    def tem_logo(self) -> bool:
        """Diz se o condomínio tem uma logo guardada.

        Sem logo, quem identifica o condomínio são as iniciais do nome — e a
        interface não deve tentar buscar uma imagem que não existe.
        """
        return bool((self.logo_storage_key or "").strip())

    @property
    def tem_cor(self) -> bool:
        """Diz se o condomínio tem uma cor principal configurada.

        Sem cor, a comunicação usa a paleta do próprio modelo do comunicado — a
        identidade do condomínio entra pela logo e pelo nome, e nada quebra.
        """
        return cores_do_condominio.cor_valida(self.cor_principal)

    @property
    def cor_secundaria(self) -> str:
        """A cor secundária, derivada da principal — ou vazio.

        Não é um segundo cadastro: nasce da cor principal, para que a identidade
        do condomínio não dependa de duas escolhas que podem divergir.
        """
        return cores_do_condominio.cor_secundaria(self.cor_principal)

    @property
    def iniciais(self) -> str:
        """As iniciais do nome, para quando não houver logo.

        Até três letras, tiradas das primeiras palavras: "Rio Vermelho
        Exclusive" vira "RVE". Um nome só dá as duas primeiras letras.
        """
        palavras = [palavra for palavra in (self.nome or "").split() if palavra]
        if not palavras:
            return "?"
        if len(palavras) == 1:
            return palavras[0][:2].upper()
        return "".join(palavra[0] for palavra in palavras[:3]).upper()

    @property
    def cnpj_formatado(self) -> str:
        """O CNPJ como a gestão o lê. Sem os 14 dígitos, mostra o que houver."""
        digitos = self.cnpj or ""
        if len(digitos) != 14:
            return digitos
        return (
            f"{digitos[:2]}.{digitos[2:5]}.{digitos[5:8]}/"
            f"{digitos[8:12]}-{digitos[12:]}"
        )

    @property
    def cep_formatado(self) -> str:
        """O CEP como a gestão o lê."""
        digitos = self.cep or ""
        if len(digitos) != 8:
            return digitos
        return f"{digitos[:5]}-{digitos[5:]}"

    @property
    def telefone_formatado(self) -> str:
        """O telefone como a gestão o lê, sem adivinhar o que não foi informado."""
        digitos = self.telefone_administrativo or ""
        if len(digitos) == 11:
            return f"({digitos[:2]}) {digitos[2:7]}-{digitos[7:]}"
        if len(digitos) == 10:
            return f"({digitos[:2]}) {digitos[2:6]}-{digitos[6:]}"
        return digitos

    @property
    def endereco_resumido(self) -> str:
        """O endereço em uma linha, para a listagem. Vazio quando não há nada."""
        partes = [
            " ".join(parte for parte in (self.logradouro, self.numero) if parte),
            self.complemento,
            self.bairro,
            " ".join(parte for parte in (self.cidade, self.uf) if parte),
        ]
        return " · ".join(parte for parte in partes if parte)


class AcessoUsuarioCondominio(models.Model):
    """Vínculo entre uma pessoa e um condomínio, com o papel exercido lá.

    Uma pessoa pode ter vínculo com vários condomínios; um condomínio pode ter
    várias pessoas. O papel fica aqui, no vínculo, e não na pessoa.

    A exclusão é protegida em ambas as pontas: apagar uma pessoa ou um
    condomínio não deve levar junto, em silêncio, o histórico de quem tinha
    acesso a quê. Primeiro se desativa o vínculo, ou se remove explicitamente.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="acessos_condominio",
        verbose_name="usuário",
    )
    condominio = models.ForeignKey(
        Condominio,
        on_delete=models.PROTECT,
        related_name="acessos",
        verbose_name="condomínio",
    )
    papel = models.CharField("papel", max_length=20, choices=Papel.choices)
    ativo = models.BooleanField("ativo", default=True)
    criado_em = models.DateTimeField("criado em", auto_now_add=True)
    atualizado_em = models.DateTimeField("atualizado em", auto_now=True)

    class Meta:
        verbose_name = "acesso a condomínio"
        verbose_name_plural = "acessos a condomínios"
        ordering = ["condominio__nome", "usuario__full_name"]
        constraints = [
            # Uma pessoa tem no máximo um vínculo por condomínio. Reativar
            # acesso é mudar este vínculo, e não criar um segundo — do
            # contrário haveria históricos paralelos para o mesmo par.
            models.UniqueConstraint(
                fields=["usuario", "condominio"],
                name="acesso_unico_por_usuario_e_condominio",
            )
        ]

    def __str__(self) -> str:
        return f"{self.usuario} · {self.condominio}"


class HistoricoAcessoCondominio(models.Model):
    """O que mudou no acesso de alguém a um condomínio — e quem mudou.

    Linha acrescentada, nunca reescrita: a aplicação não atualiza nem apaga o
    que já foi registrado. Guarda o retrato do antes e do depois para que a
    pergunta "quando esta pessoa passou a ser supervisora?" tenha resposta.

    A exclusão é protegida nas duas pontas: apagar o vínculo não pode levar
    junto, em silêncio, o registro de quem tinha acesso a quê. Na operação
    normal o vínculo é desativado, nunca excluído.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    acesso = models.ForeignKey(
        AcessoUsuarioCondominio,
        on_delete=models.PROTECT,
        related_name="historico",
        verbose_name="acesso",
    )
    usuario_executor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="eventos_de_acesso",
        verbose_name="registrado por",
        help_text="Quem fez a alteração. Nunca é apagado em silêncio.",
    )
    evento = models.CharField("evento", max_length=20, choices=EventoAcesso.choices)
    dados_anteriores = models.JSONField("antes", null=True, blank=True)
    dados_novos = models.JSONField("depois", null=True, blank=True)
    data_hora = models.DateTimeField("data e hora", default=timezone.now)

    class Meta:
        verbose_name = "histórico de acesso"
        verbose_name_plural = "históricos de acesso"
        ordering = ["-data_hora"]
        indexes = [
            models.Index(
                fields=["acesso", "data_hora"], name="hist_acesso_data_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_evento_display()} · {self.acesso}"
