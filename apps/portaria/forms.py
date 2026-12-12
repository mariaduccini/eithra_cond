"""Formulários operacionais da Portaria."""
from datetime import timedelta

from django import forms
from django.utils import timezone

from apps.cadastros.models import LocalOperacional
from apps.comunidade.constants import TipoVinculoPessoaUnidade
from apps.comunidade.models import (
    Pessoa,
    Unidade,
    Veiculo,
    VinculoPessoaUnidade,
)

from .constants import (
    DIAS_DA_LIBERACAO,
    ESCOLHAS_DE_TIPO_EM_USO,
    InstrucaoEntrega,
    MeioAutorizacaoPortaria,
    NaturezaObjetoCorreios,
    StatusAutorizacaoPortaria,
    TipoAcessoPortaria,
)
from .models import AutorizacaoPortaria, LiberacaoPermanente, PreferenciaUnidade

TEXTO = {"class": "form-control"}
SELECAO = {"class": "form-select"}
DATA_HORA = {"class": "form-control", "type": "datetime-local"}
DATA = {"class": "form-control", "type": "date"}
HORA = {"class": "form-control", "type": "time"}

# Os dias da liberação, com segunda no zero — a mesma convenção do modelo.
DIAS_DA_SEMANA = (
    (0, "seg"),
    (1, "ter"),
    (2, "qua"),
    (3, "qui"),
    (4, "sex"),
    (5, "sáb"),
    (6, "dom"),
)

# A empresa do prestador é texto livre — não há cadastro prévio e a portaria não
# bloqueia a passagem de quem não está na base. O campo continua sendo o mesmo;
# o que muda é que ele lembra o que já foi registrado. A lista de sugestões é da
# tela, e o marcador diz de onde ela vem: sem JavaScript, isto segue um campo de
# texto comum, com entrada livre e sem bloquear nada.
EMPRESA = {
    **TEXTO,
    "placeholder": "Buscar ou digitar empresa",
    "autocomplete": "off",
    "data-eithra-empresa": "empresas-conhecidas",
}

# Quem responde por uma unidade pertence ao condomínio; não é recebido como
# visita. Estes papéis ficam de fora da lista de "pessoa conhecida" para que um
# morador não seja registrado como terceiro por engano.
TIPOS_DE_RESIDENTE = (
    TipoVinculoPessoaUnidade.PROPRIETARIO,
    TipoVinculoPessoaUnidade.MORADOR,
    TipoVinculoPessoaUnidade.LOCATARIO,
    TipoVinculoPessoaUnidade.FAMILIAR,
)


def _do_condominio(modelo, condominio):
    if condominio is None or not getattr(condominio, "pk", None):
        return modelo.objects.none()
    return modelo.objects.filter(condominio=condominio)


def _pessoas_ativas(condominio):
    """Pessoas que a portaria pode receber como terceiro.

    Moradores, proprietários, locatários e familiares saem da lista: quem mora
    já está dentro, e a portaria registra a passagem de quem vem de fora.
    """
    residentes = (
        VinculoPessoaUnidade.objects.do_condominio(condominio)
        .vigentes()
        .filter(tipo_vinculo__in=TIPOS_DE_RESIDENTE)
        .values_list("pessoa_id", flat=True)
    )
    return (
        _do_condominio(Pessoa, condominio)
        .filter(ativa=True)
        .exclude(pk__in=residentes)
        .order_by("nome")
    )


def _unidades_ativas(condominio):
    return _do_condominio(Unidade, condominio).filter(ativa=True).order_by(
        "bloco_torre", "identificador"
    )


def _locais_ativos(condominio):
    return (
        _do_condominio(LocalOperacional, condominio)
        .filter(ativo=True)
        .order_by("nome")
    )


def _veiculos_ativos(condominio):
    return _do_condominio(Veiculo, condominio).filter(ativo=True).order_by("placa")


class AutorizacaoPortariaForm(forms.ModelForm):
    """O esperado registrado pela portaria, no mesmo fluxo da chegada.

    Quem avisa a portaria antes já está autorizando: o registro é a própria
    autorização. O formulário pergunta o que a decisão da portaria precisa —
    para onde vai quem é esperado, quem é, e quem autorizou — e o resto (situação
    e janela de validade) continua sendo do domínio.

    A estrutura acompanha o registro de chegada: o destino é escolhido no mapa
    ou na busca e viaja escondido, e os dados administrativos (telefone,
    documento) não viram pergunta. Os campos continuam existindo; o que muda é
    que a tela não os pede.
    """

    passo = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = AutorizacaoPortaria
        fields = (
            "tipo_acesso",
            "status",
            "pessoa",
            "autorizador_pessoa",
            "nome",
            "autorizador_nome",
            "telefone",
            "documento",
            "empresa",
            "unidade",
            "local",
            "veiculo",
            "placa",
            "motivo",
            "natureza_objeto",
            "instrucao_entrega",
            "inicio_previsto",
            "fim_previsto",
            "observacao",
        )
        widgets = {
            "tipo_acesso": forms.RadioSelect(attrs={"class": "form-check-input"}),
            "status": forms.Select(attrs=SELECAO),
            "pessoa": forms.Select(attrs=SELECAO),
            "autorizador_pessoa": forms.HiddenInput,
            "nome": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Nome de quem está esperado"}
            ),
            "autorizador_nome": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Nome de quem autorizou, quando houver"}
            ),
            "telefone": forms.TextInput(attrs={**TEXTO, "placeholder": "Telefone"}),
            "documento": forms.TextInput(attrs={**TEXTO, "placeholder": "Documento"}),
            "empresa": forms.TextInput(attrs=EMPRESA),
            "unidade": forms.HiddenInput,
            "local": forms.Select(attrs=SELECAO),
            "veiculo": forms.Select(attrs=SELECAO),
            "placa": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Placa, quando houver"}
            ),
            "motivo": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Visita, serviço, entrega..."}
            ),
            "natureza_objeto": forms.Select(attrs=SELECAO),
            "instrucao_entrega": forms.Select(attrs=SELECAO),
            "inicio_previsto": forms.DateTimeInput(attrs=DATA_HORA),
            "fim_previsto": forms.DateTimeInput(attrs=DATA_HORA),
            "observacao": forms.Textarea(attrs={**TEXTO, "rows": 2}),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["pessoa"].queryset = _pessoas_ativas(condominio)
        # Quem autorizou é quem responde pela unidade — o cadastro real do
        # condomínio, como no registro de chegada. Sem morador vinculado, o nome
        # é escrito à mão; a tela nunca inventa quem autorizou.
        self.fields["autorizador_pessoa"].queryset = _do_condominio(Pessoa, condominio)
        self.fields["unidade"].queryset = _unidades_ativas(condominio)
        self.fields["local"].queryset = _locais_ativos(condominio)
        self.fields["local"].empty_label = "Escolha o local"
        self.fields["veiculo"].queryset = _veiculos_ativos(condominio)
        self.fields["pessoa"].required = False
        self.fields["autorizador_pessoa"].required = False
        self.fields["autorizador_nome"].required = False
        self.fields["unidade"].required = False
        self.fields["local"].required = False
        self.fields["veiculo"].required = False
        self.fields["tipo_acesso"].choices = ESCOLHAS_DE_TIPO_EM_USO
        # Quem registra um esperado é a própria portaria, e o que ela registra
        # já está liberado: a situação nasce autorizada e não vira pergunta. O
        # valor continua vindo do formulário quando informado; faltando, quem
        # responde é o domínio.
        self.fields["status"].required = False
        self.fields["status"].initial = StatusAutorizacaoPortaria.AUTORIZADO
        # A janela de validade também é do domínio: o esperado vale a partir de
        # agora, por duas horas. Quem tem um horário diferente informa; quem não
        # tem não precisa responder por isso.
        self.fields["inicio_previsto"].required = False
        self.fields["fim_previsto"].required = False
        agora = timezone.localtime().replace(second=0, microsecond=0)
        self.fields["inicio_previsto"].initial = agora.strftime("%Y-%m-%dT%H:%M")
        self.fields["fim_previsto"].initial = (
            agora + timedelta(hours=2)
        ).strftime("%Y-%m-%dT%H:%M")
        if condominio is not None:
            self.instance.condominio = condominio

    def clean(self):
        """Completa o que a portaria não precisa responder.

        Situação e janela de validade não são perguntas da portaria — o
        esperado nasce autorizado, a partir de agora, com duas horas de
        validade. Os campos continuam aceitando o valor informado; faltando,
        quem responde é o domínio.
        """
        dados = super().clean()
        if not dados.get("status"):
            dados["status"] = StatusAutorizacaoPortaria.AUTORIZADO
        agora = timezone.localtime().replace(second=0, microsecond=0)
        if not dados.get("inicio_previsto"):
            dados["inicio_previsto"] = agora
        if not dados.get("fim_previsto"):
            dados["fim_previsto"] = agora + timedelta(hours=2)
        return dados


class ChegadaNaoPrevistaForm(forms.Form):
    """Registro curto de chegada, com o resultado da autorização.

    A portaria pergunta o mínimo: quem chegou, para onde vai e qual foi o
    resultado do contato. Autorização não é entrada; por isso o resultado fica
    explícito no formulário, e só o resultado "Autorizado" abre presença.

    Visita comum nasce pelo contexto da unidade. Prestador, fornecedor e
    técnico podem apontar para a unidade ou para uma área comum, com empresa
    cadastrada ou digitada livremente. O formulário guarda a escolha, mas não
    obriga um cadastro prévio para deixar a operação andar.
    """

    unidade = forms.ModelChoiceField(
        label="Unidade",
        queryset=Unidade.objects.none(),
        required=False,
        widget=forms.HiddenInput,
        error_messages={"invalid_choice": "Escolha a unidade de destino."},
    )
    autorizador_pessoa = forms.ModelChoiceField(
        label="Autorizador",
        queryset=Pessoa.objects.none(),
        required=False,
        widget=forms.HiddenInput,
    )
    nome = forms.CharField(
        label="Quem chegou?",
        error_messages={"required": "Informe quem chegou."},
        widget=forms.TextInput(
            attrs={**TEXTO, "placeholder": "Nome do visitante ou prestador"}
        ),
    )
    tipo_acesso = forms.ChoiceField(
        label="Tipo",
        choices=ESCOLHAS_DE_TIPO_EM_USO,
        initial=ESCOLHAS_DE_TIPO_EM_USO[0][0],
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
    )
    autorizador_nome = forms.CharField(
        label="Quem autorizou",
        required=False,
        widget=forms.TextInput(
            attrs={**TEXTO, "placeholder": "Nome de quem autorizou, quando houver"}
        ),
    )
    status = forms.ChoiceField(
        label="Resultado da autorização",
        choices=(
            (
                StatusAutorizacaoPortaria.AUTORIZADO,
                StatusAutorizacaoPortaria.AUTORIZADO.label,
            ),
            (
                StatusAutorizacaoPortaria.NAO_AUTORIZADO,
                StatusAutorizacaoPortaria.NAO_AUTORIZADO.label,
            ),
            (
                StatusAutorizacaoPortaria.SEM_RESPOSTA,
                StatusAutorizacaoPortaria.SEM_RESPOSTA.label,
            ),
            (
                StatusAutorizacaoPortaria.AGUARDANDO,
                StatusAutorizacaoPortaria.AGUARDANDO.label,
            ),
        ),
        initial=StatusAutorizacaoPortaria.AUTORIZADO,
        required=False,
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
    )
    meio_autorizacao = forms.ChoiceField(
        label="Meio de autorização",
        required=False,
        choices=(("", "Escolha"), *MeioAutorizacaoPortaria.choices),
        # A autorização do condomínio acontece no interfone, e é isso que a
        # tela já traz escolhido: o porteiro confirma, em vez de responder mais
        # uma pergunta. Trocar o meio continua sendo um toque.
        initial=MeioAutorizacaoPortaria.INTERFONE,
        widget=forms.Select(attrs=SELECAO),
    )
    empresa = forms.CharField(
        label="Empresa ou fornecedor",
        required=False,
        widget=forms.TextInput(attrs=EMPRESA),
    )
    local = forms.ModelChoiceField(
        label="Local",
        queryset=LocalOperacional.objects.none(),
        required=False,
        empty_label="Escolha o local",
        widget=forms.Select(attrs=SELECAO),
    )
    placa = forms.CharField(
        label="Placa",
        required=False,
        widget=forms.TextInput(attrs={**TEXTO, "placeholder": "Placa, quando houver"}),
    )
    telefone = forms.CharField(
        label="Telefone",
        required=False,
        widget=forms.TextInput(attrs={**TEXTO, "placeholder": "Telefone"}),
    )
    documento = forms.CharField(
        label="Documento",
        required=False,
        widget=forms.TextInput(attrs={**TEXTO, "placeholder": "Documento"}),
    )
    motivo = forms.CharField(
        label="Motivo",
        required=False,
        widget=forms.TextInput(
            attrs={**TEXTO, "placeholder": "Visita, serviço, entrega..."}
        ),
    )
    natureza_objeto = forms.ChoiceField(
        label="Natureza do objeto",
        required=False,
        choices=(("", "Escolha"), *NaturezaObjetoCorreios.choices),
        widget=forms.Select(attrs=SELECAO),
    )
    instrucao_entrega = forms.ChoiceField(
        label="Instrução de entrega",
        required=False,
        choices=(("", "Escolha"), *InstrucaoEntrega.choices),
        widget=forms.Select(attrs=SELECAO),
    )
    observacao = forms.CharField(
        label="Observação",
        required=False,
        widget=forms.Textarea(attrs={**TEXTO, "rows": 2}),
    )
    passo = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["unidade"].queryset = _unidades_ativas(condominio)
        self.fields["autorizador_pessoa"].queryset = _do_condominio(Pessoa, condominio)
        self.fields["local"].queryset = _locais_ativos(condominio)

    def clean(self):
        dados = super().clean()
        tipo = dados.get("tipo_acesso")
        unidade = dados.get("unidade")
        local = dados.get("local")
        status = dados.get("status") or StatusAutorizacaoPortaria.AGUARDANDO
        meio = dados.get("meio_autorizacao") or ""
        dados["status"] = status

        if tipo == TipoAcessoPortaria.VISITANTE and not unidade and not local:
            self.add_error(
                "unidade", "Escolha a unidade ou a área comum que recebe esta visita."
            )
        elif tipo != TipoAcessoPortaria.VISITANTE and not unidade and not local:
            self.add_error(
                None, "Escolha a unidade de destino ou a área comum desta chegada."
            )

        if status in (
            StatusAutorizacaoPortaria.AUTORIZADO,
            StatusAutorizacaoPortaria.NAO_AUTORIZADO,
        ) and not meio:
            self.add_error(
                "meio_autorizacao",
                "Informe por qual meio esse resultado foi registrado.",
            )

        if tipo == TipoAcessoPortaria.VISITANTE:
            dados["empresa"] = ""
            dados["motivo"] = ""

        # Natureza do objeto é assunto dos Correios e instrução de entrega é
        # assunto do Delivery. Fora do seu tipo, o valor não faz sentido e não
        # entra no registro — melhor vazio do que guardado errado.
        if tipo != TipoAcessoPortaria.CORREIOS:
            dados["natureza_objeto"] = ""
        if tipo != TipoAcessoPortaria.DELIVERY:
            dados["instrucao_entrega"] = ""

        if status in (
            StatusAutorizacaoPortaria.SEM_RESPOSTA,
            StatusAutorizacaoPortaria.AGUARDANDO,
        ) and not dados.get("autorizador_pessoa"):
            dados["autorizador_nome"] = ""

        return dados


class VerificarAutorizacaoForm(forms.Form):
    """Conclui uma chegada que ficou aguardando confirmação."""

    autorizador_pessoa = forms.ModelChoiceField(
        label="Autorizador",
        queryset=Pessoa.objects.none(),
        required=False,
        widget=forms.HiddenInput,
    )
    autorizador_nome = forms.CharField(
        label="Quem autorizou",
        required=False,
        widget=forms.TextInput(
            attrs={**TEXTO, "placeholder": "Nome de quem autorizou, quando houver"}
        ),
    )
    status = forms.ChoiceField(
        label="Resultado da autorização",
        choices=(
            (
                StatusAutorizacaoPortaria.AUTORIZADO,
                StatusAutorizacaoPortaria.AUTORIZADO.label,
            ),
            (
                StatusAutorizacaoPortaria.NAO_AUTORIZADO,
                StatusAutorizacaoPortaria.NAO_AUTORIZADO.label,
            ),
            (
                StatusAutorizacaoPortaria.SEM_RESPOSTA,
                StatusAutorizacaoPortaria.SEM_RESPOSTA.label,
            ),
            (
                StatusAutorizacaoPortaria.AGUARDANDO,
                StatusAutorizacaoPortaria.AGUARDANDO.label,
            ),
        ),
        widget=forms.RadioSelect(attrs={"class": "form-check-input"}),
    )
    meio_autorizacao = forms.ChoiceField(
        label="Meio de autorização",
        required=False,
        choices=(("", "Escolha"), *MeioAutorizacaoPortaria.choices),
        widget=forms.Select(attrs=SELECAO),
    )
    observacao = forms.CharField(
        label="Observação",
        required=False,
        widget=forms.Textarea(attrs={**TEXTO, "rows": 2}),
    )
    passo = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["autorizador_pessoa"].queryset = _do_condominio(Pessoa, condominio)

    def clean(self):
        dados = super().clean()
        status = dados.get("status")
        meio = dados.get("meio_autorizacao") or ""
        if status in (
            StatusAutorizacaoPortaria.AUTORIZADO,
            StatusAutorizacaoPortaria.NAO_AUTORIZADO,
        ) and not meio:
            self.add_error(
                "meio_autorizacao",
                "Informe por qual meio esse resultado foi registrado.",
            )
        if status in (
            StatusAutorizacaoPortaria.SEM_RESPOSTA,
            StatusAutorizacaoPortaria.AGUARDANDO,
        ) and not dados.get("autorizador_pessoa"):
            dados["autorizador_nome"] = ""
        return dados


class LiberacaoPermanenteForm(forms.ModelForm):
    """A liberação permanente que a gestão cadastra a pedido do morador.

    Não é uma autorização de janela: é o cadastro do combinado — quem é, em
    quais dias e horas pode chegar, até quando vale e o que a portaria deve
    fazer quando a pessoa aparecer. A unidade e o condomínio vêm da tela e não
    viram pergunta; o prazo nasce em seis meses e pode ser trocado.
    """

    passo = forms.CharField(required=False, widget=forms.HiddenInput)
    dias_semana = forms.MultipleChoiceField(
        label="Dias da semana",
        required=False,
        choices=DIAS_DA_SEMANA,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "form-check-input"}),
        help_text="Sem escolha, a liberação vale todos os dias.",
    )

    class Meta:
        model = LiberacaoPermanente
        fields = (
            "nome",
            "relacao",
            "documento_final",
            "telefone",
            "dias_semana",
            "hora_inicio",
            "hora_fim",
            "valido_ate",
            "instrucao_chegada",
            "autorizado_por_nome",
            "meio",
            "observacao",
        )
        widgets = {
            "nome": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Nome de quem está liberado"}
            ),
            "relacao": forms.Select(attrs=SELECAO),
            "documento_final": forms.TextInput(
                attrs={**TEXTO, "placeholder": "4 últimos dígitos", "maxlength": "4"}
            ),
            "telefone": forms.TextInput(attrs={**TEXTO, "placeholder": "Telefone"}),
            "hora_inicio": forms.TimeInput(attrs=HORA),
            "hora_fim": forms.TimeInput(attrs=HORA),
            "valido_ate": forms.DateInput(attrs=DATA),
            "instrucao_chegada": forms.Select(attrs=SELECAO),
            "autorizado_por_nome": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Nome de quem pediu a liberação"}
            ),
            "meio": forms.Select(attrs=SELECAO),
            "observacao": forms.Textarea(attrs={**TEXTO, "rows": 2}),
        }

    def __init__(self, *args, condominio=None, unidade=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["valido_ate"].required = False
        if not self.instance.pk:
            self.fields["valido_ate"].initial = _daqui_a(DIAS_DA_LIBERACAO).isoformat()
        if condominio is not None:
            self.instance.condominio = condominio
        if unidade is not None:
            self.instance.unidade = unidade

    def clean_valido_ate(self):
        """O prazo padrão é de seis meses; quem informar outro, vale o informado."""
        return self.cleaned_data.get("valido_ate") or _daqui_a(DIAS_DA_LIBERACAO)

    def clean_dias_semana(self):
        return sorted({int(dia) for dia in (self.cleaned_data.get("dias_semana") or [])})


class PreferenciaUnidadeForm(forms.ModelForm):
    """O que a unidade combinou com a portaria sobre entrega e interfone."""

    class Meta:
        model = PreferenciaUnidade
        fields = (
            "entrega_padrao",
            "nao_interfonar_de",
            "nao_interfonar_ate",
            "recado_fixo",
        )
        widgets = {
            "entrega_padrao": forms.Select(attrs=SELECAO),
            "nao_interfonar_de": forms.TimeInput(attrs=HORA),
            "nao_interfonar_ate": forms.TimeInput(attrs=HORA),
            "recado_fixo": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Recado fixo para a portaria"}
            ),
        }


def _daqui_a(dias: int):
    """A data de hoje somada a um número de dias, no fuso local."""
    hoje = timezone.localdate()
    return hoje + timedelta(days=dias)
