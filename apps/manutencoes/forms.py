"""Formulários do domínio de manutenções operacionais.

Pede-se apenas o necessário: título e condomínio são o mínimo para a manutenção
existir, e o resto aparece em progressive disclosure — tipo, problema, local,
equipamento, fornecedor, responsável, previsão e custo. Nada de campo técnico na
tela.

A prioridade não é campo: ela é o que o problema relatado sustenta, lida pela
mesma regra que o resto do sistema usa. Quem registra corrige o fato, e o peso
se recalcula.

As listas de escolha são fechadas e vêm do condomínio da manutenção: local,
equipamento, fornecedor e responsável são os dele, e de mais nenhum. Como a
lista é a mesma que o domínio aceita, um registro de outro condomínio é recusado
pelo próprio formulário, e não por uma checagem solta na tela.
"""
from django import forms
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import User
from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
from apps.condominios.models import Condominio
from apps.core.constants import Prioridade
from apps.demandas.derivacao import prioridade_do_relato

from .constants import (
    ACAO_DE_REABERTURA,
    ACOES_DE_STATUS,
    FrequenciaUnidade,
    ResultadoCriterio,
    StatusManutencao,
    TipoManutencao,
)
from .evidencias import ACEITE_DE_EVIDENCIA, limite_de_evidencias, limites_legiveis
from .models import ModeloConferenciaPreventiva
from .permissoes import usuarios_elegiveis_como_responsavel

# A ordem em que as situações aparecem para escolha, do começo ao fim do ciclo.
ORDEM_DOS_STATUS = (
    StatusManutencao.ABERTA,
    StatusManutencao.PROGRAMADA,
    StatusManutencao.EM_ANDAMENTO,
    StatusManutencao.AGUARDANDO,
    StatusManutencao.CONCLUIDA,
    StatusManutencao.CANCELADA,
)

# Recortes de previsão que a lista oferece. Não é filtro de calendário: é a
# leitura que decide o que fazer primeiro.
FILTROS_DE_PREVISAO = (
    ("", "Qualquer previsão"),
    ("atrasadas", "Atrasadas"),
    ("hoje", "Previstas para hoje"),
    ("proximas", "Próximos 7 dias"),
    ("sem_previsao", "Sem previsão"),
)


class _VariosArquivosInput(forms.FileInput):
    """Deixa o seletor aceitar mais de um arquivo de uma vez."""

    allow_multiple_selected = True


class _VariosArquivos(forms.FileField):
    """Campo de arquivo que limpa cada item da lista enviada."""

    widget = _VariosArquivosInput

    def clean(self, data, initial=None):
        limpar_um = super().clean
        if isinstance(data, (list, tuple)):
            return [limpar_um(arquivo, initial) for arquivo in data]
        return limpar_um(data, initial)


def _escolhas_do_condominio(modelo, condominio, atual=None):
    """Os registros do condomínio oferecidos numa escolha.

    Só os que estão em uso — mais aquele que a manutenção já aponta, para que um
    cadastro desativado depois continue legível sem voltar a ser oferecido.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return modelo.objects.none()

    queryset = modelo.objects.do_condominio(condominio)
    if atual is not None and getattr(atual, "pk", None):
        return queryset.filter(Q(ativo=True) | Q(pk=atual.pk))
    return queryset.ativos()


class ManutencaoForm(forms.Form):
    """Cria ou edita o conteúdo de uma manutenção.

    O conjunto de condomínios possíveis vem do vínculo ativo da pessoa, e nunca
    do navegador. Ao editar, o condomínio é fixo: manutenção não muda de casa.
    """

    condominio = forms.ModelChoiceField(
        label="Condomínio",
        queryset=Condominio.objects.none(),
        empty_label=None,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    tipo = forms.ChoiceField(
        label="Tipo",
        choices=TipoManutencao.choices,
        initial=TipoManutencao.CORRETIVA,
        # A escolha é curta e decide o sentido da manutenção: aparece como
        # botões, não como lista suspensa. O tema estiliza o rótulo; o `btn-check`
        # esconde o rádio de verdade sem tirá-lo do formulário.
        widget=forms.RadioSelect(attrs={"class": "btn-check"}),
    )
    titulo = forms.CharField(
        label="Título",
        max_length=200,
        error_messages={"required": "Escreva o que precisa ser feito."},
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Ex.: Troca da bomba do reservatório",
                "autocomplete": "off",
            }
        ),
    )
    descricao_problema = forms.CharField(
        label="Problema",
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "O que está acontecendo e motivou a manutenção",
            }
        ),
    )
    local = forms.ModelChoiceField(
        label="Local",
        queryset=LocalOperacional.objects.none(),
        required=False,
        empty_label="Sem local",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    equipamento = forms.ModelChoiceField(
        label="Equipamento",
        queryset=Equipamento.objects.none(),
        required=False,
        empty_label="Sem equipamento",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    fornecedor = forms.ModelChoiceField(
        label="Fornecedor",
        queryset=Fornecedor.objects.none(),
        required=False,
        empty_label="Sem fornecedor",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    responsavel = forms.ModelChoiceField(
        label="Responsável",
        queryset=User.objects.none(),
        required=False,
        empty_label="Sem responsável",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    data_prevista = forms.DateField(
        label="Até quando",
        required=False,
        input_formats=["%Y-%m-%d", "%d/%m/%Y"],
        widget=forms.DateInput(
            attrs={"class": "form-control", "type": "date"},
            format="%Y-%m-%d",
        ),
        help_text="A data do próximo passo. É ela que diz se a manutenção está "
        "atrasada.",
    )
    # O que a manutenção espera agora e até quando — o par que substitui a ideia
    # de prazo único. O nome é curto: "Retirada", "Orçamento", "Peça".
    proximo_passo = forms.CharField(
        label="Esperando",
        max_length=40,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "id": "id_manutencao_proximo_passo",
                "placeholder": "Retirada, orçamento, peça…",
                "autocomplete": "off",
            }
        ),
        help_text="O que a manutenção espera agora. É o nome da espera, não a "
        "situação.",
    )
    custo_previsto = forms.DecimalField(
        label="Custo previsto",
        required=False,
        min_value=0,
        max_digits=12,
        decimal_places=2,
        error_messages={"min_value": "O custo previsto não pode ser negativo."},
        widget=forms.NumberInput(
            attrs={"class": "form-control", "step": "0.01", "min": "0"}
        ),
    )
    custo_real = forms.DecimalField(
        label="Custo real",
        required=False,
        min_value=0,
        max_digits=12,
        decimal_places=2,
        error_messages={"min_value": "O custo real não pode ser negativo."},
        widget=forms.NumberInput(
            attrs={"class": "form-control", "step": "0.01", "min": "0"}
        ),
    )

    def __init__(
        self,
        *args,
        condominios=None,
        condominio=None,
        manutencao=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        permitidos = condominios if condominios is not None else Condominio.objects.none()
        campo_condominio = self.fields["condominio"]

        if condominio is not None:
            # Edição ou criação dentro de um condomínio já resolvido: não muda de casa.
            campo_condominio.queryset = Condominio.objects.filter(pk=condominio.pk)
            campo_condominio.initial = condominio.pk
            campo_condominio.widget = forms.HiddenInput()
            self.condominio_efetivo = condominio
        else:
            campo_condominio.queryset = permitidos
            elegiveis = list(permitidos)
            if len(elegiveis) == 1:
                campo_condominio.initial = elegiveis[0].pk
                campo_condominio.widget = forms.HiddenInput()
            self.condominio_efetivo = self._condominio_escolhido(permitidos)

        atual = self.condominio_efetivo
        escolhido = getattr(manutencao, "pk", None) and manutencao or None

        self.fields["local"].queryset = _escolhas_do_condominio(
            LocalOperacional, atual, getattr(escolhido, "local", None)
        )
        self.fields["equipamento"].queryset = _escolhas_do_condominio(
            Equipamento, atual, getattr(escolhido, "equipamento", None)
        )
        self.fields["fornecedor"].queryset = _escolhas_do_condominio(
            Fornecedor, atual, getattr(escolhido, "fornecedor", None)
        )
        elegiveis = usuarios_elegiveis_como_responsavel(atual)
        # Quem já responde pela manutenção continua na lista, mesmo que hoje não
        # seja elegível: sem isso, o campo abriria vazio e salvar apagaria o
        # responsável sem ninguém pedir.
        atual_responsavel = getattr(escolhido, "responsavel_id", None)
        if atual_responsavel:
            elegiveis = User.objects.filter(
                pk__in=list(elegiveis.values_list("pk", flat=True)) + [atual_responsavel]
            )
        self.fields["responsavel"].queryset = elegiveis

    def _condominio_escolhido(self, permitidos):
        """Qual condomínio vale para montar as listas de escolha.

        Vale o que a pessoa enviou, desde que esteja entre os permitidos; senão,
        o único elegível, quando houver só um. Serve apenas para montar as
        opções — a validação continua sendo a do campo, contra a mesma lista.
        """
        enviado = self.data.get("condominio") if self.is_bound else None
        if enviado:
            escolhido = permitidos.filter(pk=enviado).first()
            if escolhido is not None:
                return escolhido

        elegiveis = list(permitidos)
        return elegiveis[0] if len(elegiveis) == 1 else None

    def clean_titulo(self):
        titulo = " ".join(self.cleaned_data["titulo"].split())
        if not titulo:
            raise forms.ValidationError("Escreva o que precisa ser feito.")
        return titulo

    def clean_descricao_problema(self):
        return (self.cleaned_data["descricao_problema"] or "").strip()

    def clean(self):
        """Recusa incoerências que só aparecem juntando dois campos.

        O equipamento e o local precisam concordar: um equipamento que fica em
        um lugar não é atendido em outro sem que alguém diga isso. Divergência
        aqui é recusada com o nome do lugar certo — nunca corrigida em silêncio.
        """
        dados = super().clean()

        # O peso não se escolhe: ele é o que o problema relatado sustenta, lido
        # pela mesma regra que o resto do sistema usa. Corrigir o texto é o que
        # muda a prioridade — por isso ela nunca vem do navegador.
        dados["prioridade"], _ = prioridade_do_relato(
            dados.get("descricao_problema") or dados.get("titulo")
        )

        equipamento = dados.get("equipamento")
        local = dados.get("local")

        if equipamento is None or local is None:
            return dados

        local_do_equipamento = equipamento.local
        if local_do_equipamento is not None and local_do_equipamento.pk != local.pk:
            self.add_error(
                "local",
                f"O equipamento escolhido fica em {local_do_equipamento.nome}. "
                "Escolha o mesmo local ou troque o equipamento.",
            )
        return dados


def acoes_de_status(permitidos, manutencao=None):
    """As ações que esta manutenção alcança agora, com o verbo que a tela mostra.

    O valor de cada ação é a situação que ela produz — e é por isso que a tela
    oferece o verbo, e não o nome do estado. Concluir e cancelar não entram: cada
    uma tem ação própria, porque pedem, respectivamente, o que foi feito e por
    quê. A manutenção encerrada não anda por movimento comum: a única ação é
    devolvê-la à operação. Nas demais, não se oferece a ação que levaria a
    manutenção aonde ela já está.
    """
    alcancaveis = set(permitidos)
    if manutencao is not None and getattr(manutencao, "esta_encerrada", False):
        return tuple(acao for acao in (ACAO_DE_REABERTURA,) if acao[0] in alcancaveis)
    return tuple(
        (situacao, verbo)
        for situacao, verbo in ACOES_DE_STATUS
        if situacao in alcancaveis and situacao != getattr(manutencao, "status", None)
    )


class AcaoDeStatusForm(forms.Form):
    """Registra a ação que move a manutenção — nunca a situação escolhida.

    Cada verbo leva a uma situação: "Iniciar" põe a manutenção em andamento,
    "Aguardar" a deixa dependendo de terceiro, "Programar" marca o serviço com
    data. Concluir e cancelar ficam de fora: têm ação própria. Quem registra diz
    o que aconteceu; a situação é consequência. O backend só aceita uma ação que
    a pessoa alcança — qualquer outra é recusada, venha de onde vier.
    """

    acao = forms.ChoiceField(
        label="O que aconteceu?",
        choices=(),
        required=False,
        widget=forms.Select(attrs={"class": "form-select"}),
    )

    def __init__(self, *args, permitidos=(), manutencao=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["acao"].choices = acoes_de_status(permitidos, manutencao)


class ConclusaoDeManutencaoForm(forms.Form):
    """Conclui a manutenção dizendo o que foi feito e quando.

    Concluir não é só trocar de situação: exige a descrição do serviço. A data
    vem preenchida com hoje, mas pode recuar até o dia em que o serviço de fato
    aconteceu; em branco, vale o momento do registro. O custo real pode
    continuar vazio — nem todo serviço fecha valor ao terminar.

    A data é a do serviço, não a do registro: uma preventiva feita em setembro
    pode ser lançada agora, e o que fica guardado é o dia em que ela aconteceu.
    O futuro é recusado porque ainda não aconteceu.
    """

    data_conclusao = forms.DateField(
        label="Data da conclusão",
        required=False,
        input_formats=["%Y-%m-%d", "%d/%m/%Y"],
        initial=timezone.localdate,
        error_messages={
            "invalid": "Informe uma data válida, no formato dd/mm/aaaa.",
        },
        widget=forms.DateInput(
            attrs={"class": "form-control", "type": "date"}, format="%Y-%m-%d"
        ),
    )
    descricao_servico = forms.CharField(
        label="Serviço realizado",
        error_messages={
            "required": "Descreva o serviço realizado antes de concluir a manutenção."
        },
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "O que foi feito nesta manutenção",
            }
        ),
    )
    custo_real = forms.DecimalField(
        label="Custo real",
        required=False,
        min_value=0,
        max_digits=12,
        decimal_places=2,
        error_messages={"min_value": "O custo real não pode ser negativo."},
        widget=forms.NumberInput(
            attrs={"class": "form-control", "step": "0.01", "min": "0"}
        ),
    )
    evidencias = _VariosArquivos(
        label="Foto (opcional)",
        required=False,
        widget=_VariosArquivosInput(
            attrs={
                "class": "eithra-clipe-entrada",
                "accept": ACEITE_DE_EVIDENCIA,
                "multiple": True,
            }
        ),
    )

    def clean_data_conclusao(self):
        data = self.cleaned_data["data_conclusao"]
        if data is not None and data > timezone.localdate():
            raise forms.ValidationError(
                "A data da conclusão não pode estar no futuro."
            )
        return data

    def clean_descricao_servico(self):
        servico = (self.cleaned_data["descricao_servico"] or "").strip()
        if not servico:
            raise forms.ValidationError(
                "Descreva o serviço realizado antes de concluir a manutenção."
            )
        return servico

    def clean_evidencias(self):
        return [
            arquivo
            for arquivo in (self.cleaned_data.get("evidencias") or [])
            if arquivo
        ]

    def arquivos_enviados(self) -> list:
        """Os arquivos realmente escolhidos, sem os vazios do seletor."""
        return list(self.cleaned_data.get("evidencias") or [])


# As situações que "contar novidade" alcança, na linguagem de quem acompanha.
# Duas esperas diferentes viram o mesmo estado: a manutenção não guarda por que
# espera — só que depende de terceiro. O que as distingue é o texto da novidade.
SITUACOES_DA_NOVIDADE = (
    ("andando", "Andando"),
    ("fornecedor", "Esperando fornecedor"),
    ("peca", "Esperando peça"),
)


class NovidadeDeManutencaoForm(forms.Form):
    """Registra o andamento da manutenção: a situação de agora e o que mudou.

    Contar novidade é o mesmo ato de acompanhar: a pessoa diz onde a manutenção
    está (andando ou esperando) e escreve o que aconteceu. A situação é
    consequência da fala, nunca uma escolha solta; e o texto é obrigatório
    porque uma novidade em branco não conta nada.
    """

    situacao = forms.ChoiceField(
        label="Situação agora",
        choices=SITUACOES_DA_NOVIDADE,
        initial="andando",
        # A escolha aparece como botões: o tema estiliza o rótulo e o `btn-check`
        # esconde o rádio de verdade sem tirá-lo do formulário.
        widget=forms.RadioSelect(attrs={"class": "btn-check"}),
    )
    texto = forms.CharField(
        label="O que mudou",
        error_messages={"required": "Escreva a novidade antes de registrar."},
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "Ex.: O técnico começou a vistoria hoje de manhã.",
            }
        ),
    )
    # O próximo passo e a data dele andam em par: o nome da espera e até quando
    # ela vale. É a mesma data da "Até quando" da edição — uma data só, dois
    # nomes —, e é ela que diz se a manutenção está atrasada.
    proximo_passo = forms.CharField(
        label="Esperando",
        max_length=40,
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "id": "id_novidade_proximo_passo",
                "placeholder": "Retirada, orçamento, peça…",
                "autocomplete": "off",
            }
        ),
    )
    proximo_passo_ate = forms.DateField(
        label="Até quando",
        required=False,
        input_formats=["%Y-%m-%d", "%d/%m/%Y"],
        widget=forms.DateInput(
            attrs={
                "class": "form-control",
                "id": "id_novidade_proximo_passo_ate",
                "type": "date",
            },
            format="%Y-%m-%d",
        ),
    )

    def clean_texto(self):
        texto = (self.cleaned_data["texto"] or "").strip()
        if not texto:
            raise forms.ValidationError("Escreva a novidade antes de registrar.")
        return texto


class CancelamentoDeManutencaoForm(forms.Form):
    """Encerra a manutenção sem que o serviço aconteça.

    O motivo é opcional: cancelar continua sendo uma decisão válida mesmo quando
    não há o que explicar. Quando houver, fica guardado no histórico.
    """

    motivo = forms.CharField(
        label="Motivo",
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Por que esta manutenção não vai acontecer",
                "autocomplete": "off",
            }
        ),
    )

    def clean_motivo(self):
        return " ".join((self.cleaned_data["motivo"] or "").split())


class FiltroDeManutencoesForm(forms.Form):
    """Filtros essenciais da lista. Nunca obrigatórios: filtrar é opcional."""

    condominio = forms.ModelChoiceField(
        label="Condomínio",
        queryset=Condominio.objects.none(),
        required=False,
        empty_label="Todos os condomínios",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    status = forms.ChoiceField(
        label="Situação",
        choices=(),
        required=False,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    tipo = forms.ChoiceField(
        label="Tipo",
        choices=(),
        required=False,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    prioridade = forms.ChoiceField(
        label="Prioridade",
        choices=(),
        required=False,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    responsavel = forms.ModelChoiceField(
        label="Responsável",
        queryset=User.objects.none(),
        required=False,
        empty_label="Todos os responsáveis",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    local = forms.ModelChoiceField(
        label="Local",
        queryset=LocalOperacional.objects.none(),
        required=False,
        empty_label="Todos os locais",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    equipamento = forms.ModelChoiceField(
        label="Equipamento",
        queryset=Equipamento.objects.none(),
        required=False,
        empty_label="Todos os equipamentos",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    fornecedor = forms.ModelChoiceField(
        label="Fornecedor",
        queryset=Fornecedor.objects.none(),
        required=False,
        empty_label="Todos os fornecedores",
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    previsao = forms.ChoiceField(
        label="Previsão",
        choices=FILTROS_DE_PREVISAO,
        required=False,
        widget=forms.Select(attrs={"class": "form-select form-select-sm"}),
    )
    busca = forms.CharField(
        label="Buscar",
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "form-control form-control-sm",
                "placeholder": "Título, problema ou serviço",
                "autocomplete": "off",
            }
        ),
    )
    minhas = forms.BooleanField(
        label="Só as minhas",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(
        self,
        *args,
        condominios=None,
        responsaveis=None,
        locais=None,
        equipamentos=None,
        fornecedores=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        self.fields["condominio"].queryset = (
            condominios if condominios is not None else Condominio.objects.none()
        )
        self.fields["status"].choices = [("", "Todas as situações")] + [
            (situacao, StatusManutencao(situacao).label) for situacao in ORDEM_DOS_STATUS
        ]
        self.fields["tipo"].choices = [("", "Todos os tipos")] + list(
            TipoManutencao.choices
        )
        self.fields["prioridade"].choices = [("", "Todas as prioridades")] + list(
            Prioridade.choices
        )
        self.fields["responsavel"].queryset = (
            responsaveis if responsaveis is not None else User.objects.none()
        )
        self.fields["local"].queryset = (
            locais if locais is not None else LocalOperacional.objects.none()
        )
        self.fields["equipamento"].queryset = (
            equipamentos if equipamentos is not None else Equipamento.objects.none()
        )
        self.fields["fornecedor"].queryset = (
            fornecedores if fornecedores is not None else Fornecedor.objects.none()
        )


# ---------------------------------------------------------------------------
# Planos preventivos
# ---------------------------------------------------------------------------
#
# A preventiva que volta sempre é uma regra, e a tela pergunta a regra na
# linguagem de quem cuida do condomínio: "de quanto em quanto tempo isso
# acontece?". As respostas prontas — toda semana, todo mês, todo ano — cobrem o
# que se repete. O que não couber nelas vira "Personalizar", e aí a pessoa diz
# o número e a unidade. As duas formas guardam nos mesmos campos do plano.

# Cada resposta pronta é um par (unidade, intervalo) dos campos que o plano já
# tem. Não há campo novo: a linguagem humana é só a leitura de entrada.
FREQUENCIAS_POR_ESCOLHA = {
    "toda_semana": (FrequenciaUnidade.DIAS, 7),
    "a_cada_15_dias": (FrequenciaUnidade.DIAS, 15),
    "todo_mes": (FrequenciaUnidade.MESES, 1),
    "a_cada_2_meses": (FrequenciaUnidade.MESES, 2),
    "todo_ano": (FrequenciaUnidade.ANOS, 1),
}

ESCOLHA_DE_FREQUENCIA = (
    ("toda_semana", "Toda semana"),
    ("a_cada_15_dias", "A cada 15 dias"),
    ("todo_mes", "Todo mês"),
    ("a_cada_2_meses", "A cada 2 meses"),
    ("todo_ano", "Todo ano"),
    ("personalizar", "Personalizar"),
)


def escolha_de_frequencia(unidade, intervalo) -> str:
    """A resposta pronta que corresponde a uma regra já guardada, ou "personalizar".

    Serve à edição: um plano mensal volta à tela como "Todo mês", e um intervalo
    que não tem resposta pronta — três meses, por exemplo — volta como
    "Personalizar" com o número e a unidade já preenchidos.
    """
    for escolha, par in FREQUENCIAS_POR_ESCOLHA.items():
        if par == (unidade, intervalo):
            return escolha
    return "personalizar"


def criterios_do_modelo_no_envio(data) -> list[dict]:
    """Lê os critérios que a tela do modelo enviou, na ordem em que aparecem.

    A lista chega como dois campos paralelos — ``criterio_descricao`` e
    ``criterio_obrigatorio`` —, um par por item, na ordem da tela. Linhas em
    branco são descartadas: um item sem descrição não se confere e não deve
    impedir quem só deixou uma linha sobrando. A ordem devolvida é a da tela,
    renumerada a partir de zero.
    """
    descricoes = data.getlist("criterio_descricao")
    obrigatorios = data.getlist("criterio_obrigatorio")

    criterios = []
    for posicao, descricao in enumerate(descricoes):
        texto = " ".join((descricao or "").split())
        if not texto:
            continue
        marcado = obrigatorios[posicao] if posicao < len(obrigatorios) else "sim"
        criterios.append(
            {
                "descricao": texto,
                "ordem": len(criterios),
                "obrigatorio": marcado != "nao",
            }
        )
    return criterios


def _condominio_do_envio(data, is_bound, permitidos):
    """Qual condomínio vale para montar as listas, dado o que a tela enviou.

    Vale o que a pessoa enviou, desde que esteja entre os permitidos; senão, o
    único elegível, quando houver só um. Serve apenas para montar as opções — a
    validação continua sendo a do campo, contra a mesma lista.
    """
    enviado = data.get("condominio") if is_bound else None
    if enviado:
        escolhido = permitidos.filter(pk=enviado).first()
        if escolhido is not None:
            return escolhido

    elegiveis = list(permitidos)
    return elegiveis[0] if len(elegiveis) == 1 else None


class ModeloDeConferenciaForm(forms.Form):
    """Cadastra ou edita um modelo reutilizável de conferência.

    O modelo é o roteiro de um tipo de serviço, e quem o registra responde pela
    configuração do condomínio. A tela pergunta o nome, a descrição e a lista do
    que deve ser conferido — a lista chega em campos paralelos e é lida por
    ``criterios_do_modelo_no_envio``. Nenhum conhecimento técnico mora aqui: os
    itens são dados cadastráveis.

    O condomínio vem do vínculo ativo de quem usa a tela, nunca de um
    identificador trazido pelo navegador.
    """

    condominio = forms.ModelChoiceField(
        label="Condomínio",
        queryset=Condominio.objects.none(),
        empty_label=None,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    nome = forms.CharField(
        label="Nome",
        max_length=200,
        error_messages={"required": "Dê um nome ao modelo de conferência."},
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Ex.: Limpeza de piscina",
                "autocomplete": "off",
            }
        ),
    )
    descricao = forms.CharField(
        label="Descrição",
        required=False,
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 2,
                "placeholder": "Opcional. O que este roteiro cobre.",
            }
        ),
    )

    def __init__(self, *args, condominios=None, condominio=None, modelo=None, **kwargs):
        super().__init__(*args, **kwargs)

        permitidos = (
            condominios if condominios is not None else Condominio.objects.none()
        )
        campo_condominio = self.fields["condominio"]

        if condominio is not None:
            # Edição: o modelo não muda de casa.
            campo_condominio.queryset = Condominio.objects.filter(pk=condominio.pk)
            campo_condominio.initial = condominio.pk
            campo_condominio.widget = forms.HiddenInput()
        else:
            campo_condominio.queryset = permitidos
            elegiveis = list(permitidos)
            if len(elegiveis) == 1:
                campo_condominio.initial = elegiveis[0].pk
                campo_condominio.widget = forms.HiddenInput()

    def clean_nome(self):
        nome = " ".join(self.cleaned_data["nome"].split())
        if not nome:
            raise forms.ValidationError("Dê um nome ao modelo de conferência.")
        return nome


class PlanoPreventivoForm(forms.Form):
    """Cadastra ou edita a regra de uma preventiva que volta sempre.

    A tela pergunta o que fazer, onde, com quem, de quanto em quanto e quando
    volta. Quem acompanha e a conferência não são perguntas daqui: vêm do
    vínculo de administração do condomínio, e o domínio as fixa ao guardar. Não
    há campo para nenhuma das duas — quem cadastra não escolhe outra pessoa nem
    desliga a conferência, porque a tela não oferece a escolha.

    O condomínio segue a mesma regra da manutenção: vem do vínculo ativo de quem
    usa a tela, nunca de um identificador trazido pelo navegador.
    """

    condominio = forms.ModelChoiceField(
        label="Condomínio",
        queryset=Condominio.objects.none(),
        empty_label=None,
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    titulo = forms.CharField(
        label="O que precisa ser feito?",
        max_length=200,
        error_messages={"required": "Escreva o que precisa ser feito."},
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Ex.: Revisão anual do gerador",
                "autocomplete": "off",
            }
        ),
    )
    local = forms.ModelChoiceField(
        label="Onde?",
        queryset=LocalOperacional.objects.none(),
        required=False,
        empty_label="Sem local",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    equipamento = forms.ModelChoiceField(
        label="Em qual equipamento, se houver?",
        queryset=Equipamento.objects.none(),
        required=False,
        empty_label="Sem equipamento",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    fornecedor = forms.ModelChoiceField(
        label="Quem presta o serviço?",
        queryset=Fornecedor.objects.none(),
        required=False,
        empty_label="Sem fornecedor",
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    frequencia = forms.ChoiceField(
        label="Com que frequência?",
        choices=ESCOLHA_DE_FREQUENCIA,
        initial="todo_mes",
        error_messages={"required": "Diga de quanto em quanto tempo isso acontece."},
        widget=forms.Select(
            attrs={"class": "form-select", "data-eithra-frequencia": "escolha"}
        ),
    )
    frequencia_intervalo_personalizado = forms.IntegerField(
        label="A cada",
        required=False,
        error_messages={"invalid": "Informe um número inteiro de dias, meses ou anos."},
        widget=forms.NumberInput(
            attrs={
                "class": "form-control",
                "min": "1",
                "data-eithra-frequencia": "intervalo",
            }
        ),
    )
    frequencia_unidade_personalizada = forms.ChoiceField(
        label="Unidade",
        choices=FrequenciaUnidade.choices,
        required=False,
        initial=FrequenciaUnidade.MESES,
        widget=forms.Select(
            attrs={"class": "form-select", "data-eithra-frequencia": "unidade"}
        ),
    )
    proxima_data_prevista = forms.DateField(
        label="Quando deve acontecer novamente?",
        input_formats=["%Y-%m-%d", "%d/%m/%Y"],
        error_messages={
            "required": "Diga quando isso deve acontecer novamente.",
            "invalid": "Informe uma data válida, no formato dd/mm/aaaa.",
        },
        widget=forms.DateInput(
            attrs={"class": "form-control", "type": "date"}, format="%Y-%m-%d"
        ),
    )
    modelo_de_conferencia = forms.ModelChoiceField(
        label="Modelo de conferência",
        queryset=ModeloConferenciaPreventiva.objects.none(),
        required=False,
        empty_label="Sem modelo de conferência",
        widget=forms.Select(
            attrs={"class": "form-select", "data-eithra-modelo-conferencia": "escolha"}
        ),
    )
    usar_modelo_de_conferencia = forms.BooleanField(
        label="Usar este modelo",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )
    substituir_conferencia = forms.BooleanField(
        label="Substituir os itens de conferência deste plano",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def __init__(
        self,
        *args,
        condominios=None,
        condominio=None,
        plano=None,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)

        permitidos = (
            condominios if condominios is not None else Condominio.objects.none()
        )
        campo_condominio = self.fields["condominio"]

        if condominio is not None:
            # Edição: o plano não muda de casa.
            campo_condominio.queryset = Condominio.objects.filter(pk=condominio.pk)
            campo_condominio.initial = condominio.pk
            campo_condominio.widget = forms.HiddenInput()
            self.condominio_efetivo = condominio
        else:
            campo_condominio.queryset = permitidos
            elegiveis = list(permitidos)
            if len(elegiveis) == 1:
                campo_condominio.initial = elegiveis[0].pk
                campo_condominio.widget = forms.HiddenInput()
            self.condominio_efetivo = _condominio_do_envio(
                self.data, self.is_bound, permitidos
            )

        atual = self.condominio_efetivo
        escolhido = plano if getattr(plano, "pk", None) else None

        self.fields["local"].queryset = _escolhas_do_condominio(
            LocalOperacional, atual, getattr(escolhido, "local", None)
        )
        self.fields["equipamento"].queryset = _escolhas_do_condominio(
            Equipamento, atual, getattr(escolhido, "equipamento", None)
        )
        self.fields["fornecedor"].queryset = _escolhas_do_condominio(
            Fornecedor, atual, getattr(escolhido, "fornecedor", None)
        )

        # Só modelos ativos do mesmo condomínio do plano podem ser escolhidos.
        # Não há vínculo vivo: o modelo é a referência de onde os critérios são
        # copiados ao aplicar, e não uma ligação que o plano carregue depois.
        self.fields["modelo_de_conferencia"].queryset = (
            ModeloConferenciaPreventiva.objects.ativos().do_condominio(atual)
            if atual is not None
            else ModeloConferenciaPreventiva.objects.none()
        )

    def clean_titulo(self):
        titulo = " ".join(self.cleaned_data["titulo"].split())
        if not titulo:
            raise forms.ValidationError("Escreva o que precisa ser feito.")
        return titulo

    def clean(self):
        """Traduz a frequência escolhida para os campos que o plano guarda.

        A tela fala em "todo mês" e "a cada 15 dias"; o plano guarda número e
        unidade. A tradução mora aqui, num lugar só, e a validação recusa o
        intervalo que não se sabe contar — zero unidade, ou nada informado no
        "Personalizar".
        """
        dados = super().clean()
        escolha = dados.get("frequencia")

        if escolha == "personalizar":
            unidade = dados.get("frequencia_unidade_personalizada")
            intervalo = dados.get("frequencia_intervalo_personalizado")

            if not unidade:
                self.add_error(
                    "frequencia_unidade_personalizada", "Escolha a unidade do intervalo."
                )
            if intervalo is None:
                self.add_error(
                    "frequencia_intervalo_personalizado",
                    "Diga de quanto em quanto tempo isso acontece.",
                )
            elif intervalo < 1:
                self.add_error(
                    "frequencia_intervalo_personalizado",
                    "O intervalo precisa ser de pelo menos 1.",
                )

            if unidade and intervalo is not None and intervalo >= 1:
                dados["frequencia_unidade"] = unidade
                dados["frequencia_intervalo"] = intervalo
        elif escolha in FREQUENCIAS_POR_ESCOLHA:
            (
                dados["frequencia_unidade"],
                dados["frequencia_intervalo"],
            ) = FREQUENCIAS_POR_ESCOLHA[escolha]

        return dados


# ---------------------------------------------------------------------------
# O ciclo da ocorrência: execução, evidências e conferência
# ---------------------------------------------------------------------------
#
# Executar, anexar e conferir são passos separados do mesmo serviço. Nenhum
# deles conclui a manutenção: a conclusão é decisão à parte, e o domínio a
# cobra. Os formulários daqui só organizam o que a pessoa respondeu — quem
# grava, decide e recusa é o serviço oficial de cada passo.


class ExecucaoDeManutencaoForm(forms.Form):
    """Registra que o serviço foi executado, sem concluir a manutenção.

    A data vem preenchida com hoje, mas pode recuar até o dia em que o serviço
    de fato aconteceu; em branco, vale o momento do registro. O futuro é
    recusado porque ainda não aconteceu. Dizer o que foi executado é
    obrigatório: registrar execução sem o que foi feito não ajuda quem confere.
    """

    data_execucao = forms.DateField(
        label="Data da execução",
        required=False,
        input_formats=["%Y-%m-%d", "%d/%m/%Y"],
        initial=timezone.localdate,
        error_messages={
            "invalid": "Informe uma data válida, no formato dd/mm/aaaa.",
        },
        widget=forms.DateInput(
            attrs={"class": "form-control", "type": "date"}, format="%Y-%m-%d"
        ),
    )
    descricao_servico = forms.CharField(
        label="O que foi executado",
        error_messages={"required": "Descreva o serviço executado."},
        widget=forms.Textarea(
            attrs={
                "class": "form-control",
                "rows": 3,
                "placeholder": "O que foi feito nesta execução",
            }
        ),
    )

    def clean_data_execucao(self):
        data = self.cleaned_data["data_execucao"]
        if data is not None and data > timezone.localdate():
            raise forms.ValidationError("A data da execução não pode estar no futuro.")
        return data

    def clean_descricao_servico(self):
        servico = (self.cleaned_data["descricao_servico"] or "").strip()
        if not servico:
            raise forms.ValidationError("Descreva o serviço executado.")
        return servico


class EvidenciaDaExecucaoForm(forms.Form):
    """Anexa provas ao que foi entregue, sem decidir nada.

    Foto, vídeo ou PDF: o arquivo sustenta a decisão de quem confere, e não
    decide por ela. Anexar não muda situação nem conferência — o que entra é a
    prova, presa à mesma ocorrência. Os formatos e os limites vêm do domínio,
    para a tela não oferecer o que a borda vai recusar.
    """

    evidencias = _VariosArquivos(
        label="Fotos, vídeos ou PDF",
        error_messages={"required": "Escolha ao menos um arquivo para anexar."},
        widget=_VariosArquivosInput(attrs={"class": "form-control", "multiple": True}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        limites = limites_legiveis()
        self.fields["evidencias"].widget.attrs["accept"] = ACEITE_DE_EVIDENCIA
        self.fields["evidencias"].help_text = (
            f"{limites['formatos']}. Até {limites['foto']} por foto, "
            f"{limites['video']} por vídeo e {limites['documento']} por documento."
        )

    def clean_evidencias(self):
        arquivos = [
            arquivo
            for arquivo in (self.cleaned_data.get("evidencias") or [])
            if arquivo
        ]
        limite = limite_de_evidencias()
        if limite and len(arquivos) > limite:
            raise forms.ValidationError(
                f"Envie até {limite} arquivos por vez. Os demais em outra vez."
            )
        return arquivos

    def arquivos_enviados(self) -> list:
        """Os arquivos realmente escolhidos, sem os vazios do seletor."""
        return list(self.cleaned_data.get("evidencias") or [])


# O que a conferência decide. Cada verbo leva a um caminho do serviço oficial:
# aprovar, reprovar ou registrar que ainda não foi possível avaliar.
DECISOES_DE_CONFERENCIA = (
    ("aprovar", "Aprovar a conferência"),
    ("reprovar", "Reprovar a conferência"),
    ("nao_avaliar", "Não foi possível avaliar"),
)

# O que se responde sobre cada item observável da ocorrência. São as leituras do
# domínio, sem inventar nenhuma: o que não foi olhado continua sem resposta.
RESULTADOS_DA_CONFERENCIA = (
    (ResultadoCriterio.CONFORME, "Conforme"),
    (ResultadoCriterio.NAO_CONFORME, "Não conforme"),
    (ResultadoCriterio.NAO_AVALIADO, "Não foi possível avaliar"),
)


class ConferenciaDeManutencaoForm(forms.Form):
    """Decide a conferência de uma execução, item a item.

    A lista de itens é a da própria ocorrência — o retrato copiado do plano —, e
    chega em campos paralelos, lidos por ``avaliacoes_da_conferencia_no_envio``.
    Daqui saem apenas a decisão e o que a explica: reprovar exige dizer o motivo,
    porque reprovar sem o que falta não ajuda quem vai corrigir.

    O formulário não decide nada sozinho. Ele organiza a resposta, e o serviço
    oficial aplica — inclusive recusando aprovar enquanto um item obrigatório
    não estiver conforme.
    """

    decisao = forms.ChoiceField(
        label="O que a conferência decidiu?",
        choices=DECISOES_DE_CONFERENCIA,
        error_messages={"required": "Diga o que a conferência decidiu."},
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    motivo = forms.CharField(
        label="Motivo da reprovação",
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "O que precisa ser corrigido",
                "autocomplete": "off",
            }
        ),
    )
    observacao = forms.CharField(
        label="Observação",
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "Opcional. O que convém registrar sobre esta conferência.",
                "autocomplete": "off",
            }
        ),
    )

    def clean_motivo(self):
        return " ".join((self.cleaned_data["motivo"] or "").split())

    def clean_observacao(self):
        return " ".join((self.cleaned_data["observacao"] or "").split())

    def clean(self):
        dados = super().clean()
        if dados.get("decisao") == "reprovar" and not dados.get("motivo"):
            self.add_error("motivo", "Escreva o motivo da reprovação.")
        return dados


def avaliacoes_da_conferencia_no_envio(data) -> list[dict]:
    """Lê a resposta de cada item conferido, na ordem em que a tela enviou.

    Chega como três campos paralelos — ``criterio_id``, ``criterio_resultado`` e
    ``criterio_observacao`` —, um trio por item, na ordem da tela. Resultado que
    o domínio não reconhece é descartado em vez de adivinhado, e o item que
    ninguém olhou simplesmente não vai: quem não respondeu não afirmou nada.

    Nada aqui procura critérios no plano. Os itens são os da ocorrência, e o
    serviço oficial confere que cada um pertence mesmo a esta manutenção.
    """
    ids = data.getlist("criterio_id")
    resultados = data.getlist("criterio_resultado")
    observacoes = data.getlist("criterio_observacao")

    avaliacoes = []
    for posicao, identificador in enumerate(ids):
        resultado = resultados[posicao] if posicao < len(resultados) else ""
        if resultado not in ResultadoCriterio.values:
            continue
        observacao = observacoes[posicao] if posicao < len(observacoes) else ""
        avaliacoes.append(
            {
                "criterio": identificador,
                "resultado": resultado,
                "observacao": " ".join((observacao or "").split()),
            }
        )
    return avaliacoes
