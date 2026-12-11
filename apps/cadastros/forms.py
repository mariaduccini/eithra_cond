"""Formulários dos cadastros básicos operacionais.

Cada formulário pede apenas o que o cadastro precisa: nome e tipo no local,
nome no equipamento, nome no fornecedor. O resto é opcional e pode ser
completado aos poucos.

Os campos são os do próprio cadastro. Assim a validação é a mesma do domínio —
o modelo recusa o que não faz sentido — e não existe uma segunda lista de
regras no formulário para divergir com o tempo.
"""
from decimal import Decimal, InvalidOperation

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.accounts.avatar import ErroDeFoto, validar_foto
from apps.condominios.constants import Papel
from apps.condominios.logo import ErroDeLogo, validar_logo
from apps.condominios.models import Condominio
from apps.demandas.derivacao import locais_do_relato

from .constants import TipoPessoa
from .models import (
    Equipamento,
    EspecialidadeFornecedor,
    Fornecedor,
    LocalOperacional,
    TipoEquipamento,
    TipoLocalOperacional,
)

# Recorte de entrada de texto, repetido em quase todo campo. Aparência é
# assunto do tema Sneat: aqui só se diz qual classe de campo usar.
TEXTO = {"class": "form-control"}
SELECAO = {"class": "form-select"}
MULTIPLA = {"class": "form-select", "size": 6}
DATA = {"class": "form-control", "type": "date"}

# Escolher a foto é escolher um arquivo de imagem. O tipo informado aqui é só
# um filtro de janela: quem decide é o conteúdo real, conferido no domínio. A
# marcação de baixo é o gancho do retrato na tela — é ela que diz ao script
# qual campo alimenta a prévia ao lado.
ARQUIVO_DE_IMAGEM = {
    "class": "form-control",
    "accept": "image/jpeg,image/png,image/webp",
    "data-eithra-foto": "true",
}

# Escolher a logo do condomínio é a mesma coisa: um arquivo de imagem, com o
# tipo informado servindo só de filtro de janela. A marca de baixo é o gancho da
# prévia na tela — e é própria da logo, para não se confundir com o retrato de
# quem usa o sistema.
ARQUIVO_DE_LOGO = {
    "class": "form-control",
    "accept": "image/jpeg,image/png,image/webp",
    "data-eithra-logo": "true",
}


def _numero_em_texto(valor) -> str:
    """Escreve um número da convenção como a gestão o digita: com vírgula."""
    texto = format(Decimal(valor).normalize(), "f")
    return texto.replace(".", ",")


def _texto_em_decimal(texto):
    """Lê um número digitado com vírgula. Vazio vira None; lixo, recusa."""
    texto = (texto or "").strip().replace("%", "").replace("R$", "").strip()
    if not texto:
        return None
    numero = texto.replace(".", "").replace(",", ".") if "," in texto else texto
    try:
        return Decimal(numero)
    except (InvalidOperation, ValueError):
        raise forms.ValidationError("Escreva o valor como 20 ou 20,00.") from None


# Os dois caminhos da senha inicial. A escolha é explícita e aparece na tela:
# não existe senha escondida nem provisória.
SENHA_DA_PROPRIA_PESSOA = "pessoa"
SENHA_DA_GESTAO = "gestao"


def _do_condominio(modelo, condominio):
    """Todos os registros deste condomínio. Sem condomínio, conjunto vazio."""
    if condominio is None or not getattr(condominio, "pk", None):
        return modelo.objects.none()
    return modelo.objects.filter(condominio=condominio)


def _escolhiveis(modelo, condominio, ids_escolhidos=()):
    """O que pode ser escolhido agora, mais o que já estava escolhido.

    Desativar um cadastro o retira das opções novas — mas não pode fazer
    desaparecer um vínculo que já existia no registro que a gestão está
    corrigindo.
    """
    escolhidos = [chave for chave in ids_escolhidos if chave]
    return _do_condominio(modelo, condominio).filter(Q(ativo=True) | Q(pk__in=escolhidos))


def _logo_conferida(arquivo):
    """A logo escolhida, já conferida pelo conteúdo real.

    O que não é imagem aceita é recusado antes de qualquer gravação — pelo
    conteúdo, e não pela extensão nem pelo tipo que o navegador informou.
    """
    if not arquivo:
        return None
    try:
        validar_logo(arquivo)
    except ErroDeLogo as erro:
        raise forms.ValidationError(str(erro)) from None
    return arquivo


class CondominioForm(forms.ModelForm):
    """O cadastro do condomínio: dados gerais, endereço e administração.

    Todos os campos administrativos são opcionais de propósito. Um condomínio
    que já existe continua válido sem eles, e a gestão completa o cadastro aos
    poucos — só o nome é obrigatório.

    Em modo de leitura (``somente_leitura``) os campos aparecem desabilitados:
    a supervisão vê o mesmo cadastro que a gestão, sem poder alterá-lo.

    A logo fica aqui, no cadastro que já existe, e não em uma tela à parte: é
    identificação do condomínio, não um acervo de imagens. Ela tem três
    respostas possíveis, e todas explícitas — manter a atual, substituí-la por
    outra, ou tirá-la. Tirar é uma escolha declarada, nunca a ausência de
    arquivo; senão salvar o cadastro sem escolher nada apagaria a logo de quem
    não pediu para apagá-la. O arquivo em si não é um dado do cadastro: ele
    segue para o armazenamento, e quem cuida disso é ``apps.condominios.logo``.
    """

    logo = forms.FileField(
        label="Logo do condomínio",
        required=False,
        widget=forms.ClearableFileInput(attrs=ARQUIVO_DE_LOGO),
        help_text="Opcional. JPG, PNG ou WEBP. Aparece pequena, ao lado do nome.",
    )
    remover_logo = forms.BooleanField(
        label="Tirar a logo atual",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    # A arrecadação mensal é digitada como texto porque a convenção do prédio a
    # escreve em real com vírgula ("53.234,10"), e o campo numérico do navegador
    # insistiria no ponto. Guardar em DecimalField evitaria esse diálogo; por
    # isso o campo aceita o formato daqui e converte.
    arrecadacao_ordinaria_mensal = forms.CharField(
        label="Arrecadação mensal da taxa ordinária (total do condomínio)",
        required=False,
        widget=forms.TextInput(
            attrs={
                **TEXTO,
                "placeholder": "Ex.: 53.234,10",
                "inputmode": "decimal",
                "autocomplete": "off",
            }
        ),
        help_text="Quanto a taxa ordinária arrecada por mês, somadas todas as unidades.",
    )

    # -- Regras da convenção --
    #
    # Os números da convenção moram no modelo RegrasDaConvencao, um por
    # condomínio, mas aparecem na mesma ficha: a gestão corrige o prédio num
    # lugar só. O quórum é digitado em por cento ("66,67") e guardado como
    # fração. Cada valor diz o artigo de onde veio.
    limite_conselho_percentual = forms.CharField(
        label="Limite do conselho (% da receita mensal)",
        required=False,
        widget=forms.TextInput(
            attrs={
                **TEXTO,
                "inputmode": "decimal",
                "placeholder": "Ex.: 20",
                "autocomplete": "off",
            }
        ),
        help_text="Despesas comuns — Art. 6 §1º.",
    )
    antecedencia_convocacao_dias = forms.IntegerField(
        label="Antecedência da convocação (dias)",
        required=False,
        min_value=0,
        widget=forms.NumberInput(
            attrs={**TEXTO, "min": 0, "step": 1, "inputmode": "numeric"}
        ),
        help_text="Assembleias — Art. 5 §1º.",
    )
    quorum_primeira_convocacao_percentual = forms.CharField(
        label="Quórum da primeira convocação (%)",
        required=False,
        widget=forms.TextInput(
            attrs={
                **TEXTO,
                "inputmode": "decimal",
                "placeholder": "Ex.: 66,67",
                "autocomplete": "off",
            }
        ),
        help_text="Fração das unidades aptas — Art. 5 §4º (dois terços = 66,67%).",
    )
    procuracoes_por_pessoa = forms.IntegerField(
        label="Procurações por pessoa",
        required=False,
        min_value=0,
        widget=forms.NumberInput(
            attrs={**TEXTO, "min": 0, "step": 1, "inputmode": "numeric"}
        ),
        help_text="Assembleias — Art. 7.",
    )
    inadimplente_vota = forms.BooleanField(
        label="Unidade em atraso vota",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        help_text="Assembleias — Art. 5 §6º.",
    )
    mandato_sindico_anos = forms.IntegerField(
        label="Mandato do síndico (anos)",
        required=False,
        min_value=0,
        widget=forms.NumberInput(
            attrs={**TEXTO, "min": 0, "step": 1, "inputmode": "numeric"}
        ),
    )
    recurso_multa_dias = forms.IntegerField(
        label="Prazo de recurso da multa (dias)",
        required=False,
        min_value=0,
        widget=forms.NumberInput(
            attrs={**TEXTO, "min": 0, "step": 1, "inputmode": "numeric"}
        ),
    )
    silencio_inicio = forms.TimeField(
        label="Silêncio a partir de",
        required=False,
        widget=forms.TimeInput(attrs={"class": "form-control", "type": "time"}),
        help_text="Regimento — item 10.",
    )
    silencio_fim = forms.TimeField(
        label="Silêncio até",
        required=False,
        widget=forms.TimeInput(attrs={"class": "form-control", "type": "time"}),
        help_text="Regimento — item 10.",
    )
    mudanca_inicio = forms.TimeField(
        label="Mudança a partir de",
        required=False,
        widget=forms.TimeInput(attrs={"class": "form-control", "type": "time"}),
        help_text="Regimento — item 15.",
    )
    mudanca_fim = forms.TimeField(
        label="Mudança até",
        required=False,
        widget=forms.TimeInput(attrs={"class": "form-control", "type": "time"}),
        help_text="Regimento — item 15.",
    )

    class Meta:
        model = Condominio
        fields = (
            "nome",
            "cnpj",
            "logradouro",
            "numero",
            "complemento",
            "bairro",
            "cidade",
            "uf",
            "cep",
            "telefone_administrativo",
            "email_administrativo",
            "whatsapp_sindica",
            "quantidade_unidades",
            "arrecadacao_ordinaria_mensal",
            "isencao_sindica",
            "taxa_extra_termina_em",
            "observacao_administrativa",
            "cor_principal",
        )
        widgets = {
            "nome": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "cnpj": forms.TextInput(
                attrs={**TEXTO, "placeholder": "00.000.000/0000-00", "autocomplete": "off"}
            ),
            "logradouro": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "numero": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "complemento": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "bairro": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "cidade": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "uf": forms.TextInput(
                attrs={**TEXTO, "maxlength": 2, "placeholder": "UF", "autocomplete": "off"}
            ),
            "cep": forms.TextInput(
                attrs={**TEXTO, "placeholder": "00000-000", "autocomplete": "off"}
            ),
            "telefone_administrativo": forms.TextInput(
                attrs={**TEXTO, "placeholder": "(00) 00000-0000", "autocomplete": "off"}
            ),
            "email_administrativo": forms.EmailInput(attrs={**TEXTO, "autocomplete": "off"}),
            "whatsapp_sindica": forms.TextInput(
                attrs={**TEXTO, "placeholder": "(00) 00000-0000", "autocomplete": "off"}
            ),
            "quantidade_unidades": forms.NumberInput(
                attrs={**TEXTO, "min": 0, "step": 1, "inputmode": "numeric"}
            ),
            "isencao_sindica": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "taxa_extra_termina_em": forms.DateInput(attrs=DATA),
            "observacao_administrativa": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "O que a gestão precisa lembrar deste condomínio"}
            ),
            # A cor é digitada como um campo de texto, e não em um seletor do
            # navegador: um seletor não tem como ficar vazio, e um condomínio
            # sem cor terminaria pintado de preto só por ter sido salvo. A marca
            # de baixo é o gancho da amostra de cor na tela.
            "cor_principal": forms.TextInput(
                attrs={
                    **TEXTO,
                    "maxlength": 7,
                    "placeholder": "#1B2431",
                    "autocomplete": "off",
                    "data-eithra-cor": "true",
                }
            ),
        }

    def __init__(self, *args, somente_leitura=False, **kwargs):
        super().__init__(*args, **kwargs)
        if somente_leitura:
            for campo in self.fields.values():
                campo.disabled = True
        # As regras da convenção vêm do registro ligado ao condomínio — e não
        # dos campos do modelo, que não as têm. Sem registro ainda, os campos
        # aparecem vazios e as respostas padrão do domínio valem no salvamento.
        regras = (
            getattr(self.instance, "regras_da_convencao", None)
            if self.instance and self.instance.pk
            else None
        )
        if regras is not None and not self.is_bound:
            self.initial.setdefault(
                "limite_conselho_percentual",
                _numero_em_texto(regras.limite_conselho_percentual),
            )
            self.initial.setdefault(
                "antecedencia_convocacao_dias", regras.antecedencia_convocacao_dias
            )
            self.initial.setdefault(
                "quorum_primeira_convocacao_percentual",
                _numero_em_texto(regras.quorum_primeira_convocacao * Decimal("100")),
            )
            self.initial.setdefault(
                "procuracoes_por_pessoa", regras.procuracoes_por_pessoa
            )
            self.initial.setdefault("inadimplente_vota", regras.inadimplente_vota)
            self.initial.setdefault("mandato_sindico_anos", regras.mandato_sindico_anos)
            self.initial.setdefault("recurso_multa_dias", regras.recurso_multa_dias)
            self.initial.setdefault("silencio_inicio", regras.silencio_inicio)
            self.initial.setdefault("silencio_fim", regras.silencio_fim)
            self.initial.setdefault("mudanca_inicio", regras.mudanca_inicio)
            self.initial.setdefault("mudanca_fim", regras.mudanca_fim)

    def valores_das_regras(self) -> dict:
        """Os números da convenção já lidos, prontos para gravar.

        Só entram os que vieram preenchidos: o que ficou em branco mantém o que
        já estava gravado, e um condomínio novo nasce com as respostas padrão
        do domínio. O quórum digitado em por cento vira fração.
        """
        dados = self.cleaned_data
        quorum_percentual = _texto_em_decimal(
            dados.get("quorum_primeira_convocacao_percentual")
        )
        valores = {
            "limite_conselho_percentual": _texto_em_decimal(
                dados.get("limite_conselho_percentual")
            ),
            "antecedencia_convocacao_dias": dados.get("antecedencia_convocacao_dias"),
            "quorum_primeira_convocacao": (
                (quorum_percentual / Decimal("100"))
                if quorum_percentual is not None
                else None
            ),
            "procuracoes_por_pessoa": dados.get("procuracoes_por_pessoa"),
            "inadimplente_vota": dados.get("inadimplente_vota"),
            "mandato_sindico_anos": dados.get("mandato_sindico_anos"),
            "recurso_multa_dias": dados.get("recurso_multa_dias"),
            "silencio_inicio": dados.get("silencio_inicio"),
            "silencio_fim": dados.get("silencio_fim"),
            "mudanca_inicio": dados.get("mudanca_inicio"),
            "mudanca_fim": dados.get("mudanca_fim"),
        }
        return {chave: valor for chave, valor in valores.items() if valor is not None}

    def clean_logo(self):
        return _logo_conferida(self.cleaned_data.get("logo"))

    def clean_arrecadacao_ordinaria_mensal(self):
        """Lê a arrecadação no formato daqui e recusa o que não é valor."""
        texto = (self.cleaned_data.get("arrecadacao_ordinaria_mensal") or "").strip()
        if not texto:
            return None
        numero = texto.replace("R$", "").strip()
        numero = numero.replace(".", "").replace(",", ".") if "," in numero else numero
        try:
            return Decimal(numero)
        except (InvalidOperation, ValueError):
            raise forms.ValidationError(
                "Escreva o valor como 53.234,10."
            ) from None

    def clean(self):
        dados = super().clean()
        if dados.get("remover_logo"):
            # Tirar é declarado. Escolher outra imagem também tira a anterior,
            # mas aí quem decide é o próprio arquivo enviado.
            dados["logo"] = None
        return dados


class TipoLocalOperacionalForm(forms.ModelForm):
    """A lista com que o condomínio classifica os seus lugares.

    O nome é único dentro do condomínio, sem distinguir maiúsculas de
    minúsculas — a mesma regra do domínio, conferida pelo próprio cadastro.
    """

    class Meta:
        model = TipoLocalOperacional
        fields = ("nome", "descricao")
        widgets = {
            "nome": forms.TextInput(
                attrs={
                    **TEXTO,
                    "placeholder": "Ex.: Área comum, Garagem, Torre",
                    "autocomplete": "off",
                }
            ),
            "descricao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "Detalhe opcional do que entra neste tipo"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        # O tipo pertence a um condomínio: a lista de um prédio não classifica
        # o lugar do prédio do lado.
        if condominio is not None:
            self.instance.condominio = condominio


class TipoEquipamentoForm(forms.ModelForm):
    """A lista com que o condomínio classifica o que mantém."""

    class Meta:
        model = TipoEquipamento
        fields = ("nome", "descricao")
        widgets = {
            "nome": forms.TextInput(
                attrs={
                    **TEXTO,
                    "placeholder": "Ex.: Bomba, Portão, Elevador",
                    "autocomplete": "off",
                }
            ),
            "descricao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "Detalhe opcional do que entra neste tipo"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        if condominio is not None:
            self.instance.condominio = condominio


class EspecialidadeFornecedorForm(forms.ModelForm):
    """A lista do que um fornecedor sabe fazer neste condomínio."""

    class Meta:
        model = EspecialidadeFornecedor
        fields = ("nome", "descricao")
        widgets = {
            "nome": forms.TextInput(
                attrs={
                    **TEXTO,
                    "placeholder": "Ex.: Elétrica, Hidráulica, Elevadores",
                    "autocomplete": "off",
                }
            ),
            "descricao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "Detalhe opcional do que entra nesta especialidade"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        if condominio is not None:
            self.instance.condominio = condominio


class LocalForm(forms.ModelForm):
    """Cadastro de um lugar do condomínio."""

    class Meta:
        model = LocalOperacional
        fields = ("nome", "tipo_local", "descricao")
        widgets = {
            "nome": forms.TextInput(
                attrs={
                    **TEXTO,
                    "placeholder": "Ex.: Bloco A, Garagem subsolo, Elevador social",
                    "autocomplete": "off",
                }
            ),
            "tipo_local": forms.Select(attrs=SELECAO),
            "descricao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "Detalhe opcional deste lugar"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        local = self.instance
        # A lista de tipos é a deste condomínio — e traz de volta o tipo já
        # escolhido, mesmo que ele tenha sido desativado depois.
        self.fields["tipo_local"].queryset = _escolhiveis(
            TipoLocalOperacional,
            condominio,
            [local.tipo_local_id] if local.pk else (),
        )
        # Não classificar o lugar é uma resposta legítima.
        self.fields["tipo_local"].required = False
        self.fields["tipo_local"].empty_label = "Sem tipo definido"


class EquipamentoForm(forms.ModelForm):
    """Cadastro de um equipamento do condomínio.

    O local e o tipo só oferecem opções do próprio condomínio: a lista vem do
    vínculo da pessoa com o condomínio em que ela está trabalhando, e nunca do
    navegador. Quando o mesmo equipamento existe em vários andares, "Repetir em"
    marca todos de uma vez — um cadastro por lugar, no mesmo salvamento.
    """

    repetir_em = forms.ModelMultipleChoiceField(
        label="Repetir em",
        queryset=LocalOperacional.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
        help_text="Marque os lugares onde este mesmo equipamento também existe: "
        "um cadastro é criado por lugar.",
    )

    class Meta:
        model = Equipamento
        fields = (
            "nome",
            "tipo_equipamento",
            "local",
            "fabricante",
            "modelo",
            "numero_serie",
            "patrimonio",
            "data_aquisicao",
            "data_instalacao",
            "observacao",
        )
        widgets = {
            "nome": forms.TextInput(
                attrs={
                    **TEXTO,
                    "placeholder": "Ex.: Bomba de recalque, Portão da garagem",
                    "autocomplete": "off",
                }
            ),
            "tipo_equipamento": forms.Select(attrs=SELECAO),
            "local": forms.Select(attrs=SELECAO),
            "fabricante": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "modelo": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "numero_serie": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "patrimonio": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "data_aquisicao": forms.DateInput(attrs=DATA),
            "data_instalacao": forms.DateInput(attrs=DATA),
            "observacao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "O que se sabe sobre o equipamento"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        equipamento = self.instance
        self._condominio_da_tela = condominio
        self.fields["local"].queryset = _escolhiveis(
            LocalOperacional,
            condominio,
            [equipamento.local_id] if equipamento.pk else (),
        )
        self.fields["local"].empty_label = "Sem local definido"
        self.fields["repetir_em"].queryset = _escolhiveis(
            LocalOperacional, condominio, ()
        )
        self.fields["tipo_equipamento"].queryset = _escolhiveis(
            TipoEquipamento,
            condominio,
            [equipamento.tipo_equipamento_id] if equipamento.pk else (),
        )
        # Não classificar é uma resposta legítima: o equipamento existe e serve
        # sem tipo.
        self.fields["tipo_equipamento"].required = False
        self.fields["tipo_equipamento"].empty_label = "Sem tipo definido"

    def atalhos_de_repetir(self):
        """Os atalhos que marcam vários andares ou garagens de uma vez.

        A leitura é a mesma do relato da demanda: só entra o que existe no
        cadastro deste condomínio, e o atalho vazio não é oferecido. As chaves
        são os próprios identificadores dos locais — é o valor que a
        multi-seleção devolve.
        """

        def chaves(texto):
            return [
                str(local.pk)
                for local in locais_do_relato(texto, self._condominio_da_tela)
                if isinstance(local, LocalOperacional)
            ]

        atalhos = [
            {"rotulo": "1º ao 8º", "chaves": chaves("andares 1º ao 8º")},
            {"rotulo": "9º ao 16º", "chaves": chaves("andares 9º ao 16º")},
            {"rotulo": "Todos os andares", "chaves": chaves("todos os andares")},
            {"rotulo": "Todas as garagens", "chaves": chaves("todas as garagens")},
        ]
        return [atalho for atalho in atalhos if atalho["chaves"]]


class TrocaDeEquipamentoForm(forms.Form):
    """A troca da peça de um equipamento: o lugar fica, a peça muda.

    O equipamento é uma posição — bomba 1, extintor do 7º andar. Quando a peça
    é substituída, o cadastro continua sendo do lugar e o serviço guarda o que
    saiu. O que se digita aqui descreve a peça que entra; a que sai é lida do
    próprio cadastro na hora de registrar, no serviço, e nunca do navegador.
    """

    data = forms.DateField(
        label="Data da troca", widget=forms.DateInput(attrs=DATA)
    )
    fabricante = forms.CharField(
        label="Fabricante", required=False, widget=forms.TextInput(attrs={**TEXTO, "autocomplete": "off"})
    )
    modelo = forms.CharField(
        label="Modelo", required=False, widget=forms.TextInput(attrs={**TEXTO, "autocomplete": "off"})
    )
    numero_serie = forms.CharField(
        label="Número de série", required=False, widget=forms.TextInput(attrs={**TEXTO, "autocomplete": "off"})
    )
    fornecedor = forms.ModelChoiceField(
        label="Fornecedor",
        required=False,
        queryset=Fornecedor.objects.none(),
        widget=forms.Select(attrs=SELECAO),
    )
    valor = forms.DecimalField(
        label="Valor",
        required=False,
        max_digits=12,
        decimal_places=2,
        widget=forms.NumberInput(attrs={**TEXTO, "step": "0.01", "min": "0"}),
    )
    motivo = forms.CharField(
        label="Motivo", required=False, widget=forms.TextInput(attrs={**TEXTO, "autocomplete": "off"})
    )

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["fornecedor"].queryset = _escolhiveis(Fornecedor, condominio, ())
        self.fields["fornecedor"].empty_label = "Sem fornecedor"


class FornecedorForm(forms.ModelForm):
    """Cadastro de quem atende o condomínio.

    O cadastro do dia a dia e a disponibilização aos moradores são a mesma
    ficha: quem corrige o telefone do fornecedor é quem sabe se ele pode ser
    mostrado aos moradores. Os dados dos moradores ficam em campos próprios,
    recolhidos na tela, e nunca são lidos dos campos internos.
    """

    especialidades = forms.ModelMultipleChoiceField(
        label="Especialidades atendidas",
        queryset=EspecialidadeFornecedor.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )

    class Meta:
        model = Fornecedor
        fields = (
            "nome_razao_social",
            "nome_fantasia",
            "tipo_pessoa",
            "documento",
            "email",
            "telefone",
            "whatsapp_chamado",
            "telefone_24h",
            "contato",
            "observacao",
            "indicado_para_moradores",
            "ativo_para_moradores",
            "descricao_publica",
            "telefone_publico",
            "whatsapp_publico",
            "site_publico",
            "observacao_publica",
        )
        widgets = {
            "nome_razao_social": forms.TextInput(
                attrs={
                    **TEXTO,
                    "placeholder": "Ex.: Elevadores Silva Ltda.",
                    "autocomplete": "off",
                }
            ),
            "nome_fantasia": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            # Poucas alternativas que mudam o sentido do cadastro: os botões
            # ficam visíveis o tempo todo, em vez de escondidos em uma lista.
            "tipo_pessoa": forms.RadioSelect(attrs={"class": "btn-check"}),
            "documento": forms.TextInput(
                attrs={**TEXTO, "placeholder": "CPF ou CNPJ", "autocomplete": "off"}
            ),
            "email": forms.EmailInput(attrs={**TEXTO, "autocomplete": "off"}),
            "telefone": forms.TextInput(
                attrs={**TEXTO, "placeholder": "(00) 00000-0000", "autocomplete": "off"}
            ),
            "whatsapp_chamado": forms.TextInput(
                attrs={**TEXTO, "placeholder": "(00) 00000-0000", "autocomplete": "off"}
            ),
            "telefone_24h": forms.TextInput(
                attrs={**TEXTO, "placeholder": "(00) 00000-0000", "autocomplete": "off"}
            ),
            "contato": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "observacao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "O que se sabe sobre o fornecedor"}
            ),
            "indicado_para_moradores": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            ),
            "ativo_para_moradores": forms.CheckboxInput(
                attrs={"class": "form-check-input"}
            ),
            "descricao_publica": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "Como o morador procura este fornecedor"}
            ),
            "telefone_publico": forms.TextInput(
                attrs={**TEXTO, "placeholder": "(00) 00000-0000", "autocomplete": "off"}
            ),
            "whatsapp_publico": forms.TextInput(
                attrs={**TEXTO, "placeholder": "(00) 00000-0000", "autocomplete": "off"}
            ),
            "site_publico": forms.URLInput(
                attrs={**TEXTO, "placeholder": "https://", "autocomplete": "off"}
            ),
            "observacao_publica": forms.Textarea(
                attrs={**TEXTO, "rows": 2, "placeholder": "Horário, como funciona o atendimento"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Não saber se é pessoa física ou jurídica é comum no primeiro contato:
        # quem não escolhe fica com "Não informado", o padrão do domínio. Sem
        # isto, o formulário obrigaria a escolher e já viria apontando para
        # "Pessoa física".
        self.fields["tipo_pessoa"].required = False
        self.fields["tipo_pessoa"].choices = [("", "Não informado")] + list(
            TipoPessoa.choices
        )
        # Marcar é escolher, não preencher: a caixa desmarcada é uma resposta
        # legítima — "não indico" —, e não um campo em falta.
        self.fields["indicado_para_moradores"].required = False
        self.fields["ativo_para_moradores"].required = False
        # O condomínio não é campo do formulário — quem decide é o vínculo da
        # pessoa, na view. Mas o cadastro precisa saber a que condomínio
        # pertence para o domínio recusar, na própria validação, um documento
        # que já existe ali. Sem isso, a regra só apareceria como erro do banco.
        if condominio is not None:
            self.instance.condominio = condominio

        ids_especialidades = (
            list(self.instance.especialidades.values_list("especialidade_id", flat=True))
            if self.instance.pk
            else []
        )
        self.fields["especialidades"].queryset = _escolhiveis(
            EspecialidadeFornecedor, condominio, ids_especialidades
        )
        if not self.is_bound and self.instance.pk:
            # O que já é atendido aparece marcado: corrigir o fornecedor não
            # pode começar com a lista em branco.
            self.initial["especialidades"] = ids_especialidades

    def clean_tipo_pessoa(self):
        return self.cleaned_data.get("tipo_pessoa") or TipoPessoa.NAO_INFORMADO


def _foto_conferida(arquivo):
    """A imagem escolhida, já conferida pelo conteúdo real.

    O que não é imagem aceita é recusado antes de qualquer gravação — pelo
    conteúdo, e não pela extensão nem pelo tipo que o navegador informou.
    """
    if not arquivo:
        return None
    try:
        validar_foto(arquivo)
    except ErroDeFoto as erro:
        raise forms.ValidationError(str(erro)) from None
    return arquivo


class EnviarFotoMixin(forms.Form):
    """O campo de foto e a sua conferência, comuns a criar e a editar.

    A base é um formulário, e não uma classe solta: o Django só recolhe os
    campos declarados em bases que também sejam formulários. Fora disso, o
    campo existiria como atributo da classe e não como campo do formulário —
    a tela não o desenharia e o valor enviado seria simplesmente ignorado.
    """

    foto = forms.FileField(
        label="Foto",
        required=False,
        widget=forms.ClearableFileInput(attrs=ARQUIVO_DE_IMAGEM),
        help_text="Opcional. JPG, PNG ou WEBP.",
    )

    def clean_foto(self):
        return _foto_conferida(self.cleaned_data.get("foto"))


class AdicionarAcessoForm(EnviarFotoMixin, forms.Form):
    """Dar acesso a alguém neste condomínio.

    O nome só é exigido quando o e-mail ainda não pertence a ninguém conhecido —
    e quem diz isso é o domínio, não o formulário. Sem isto, a tela recusaria
    uma pessoa que já existe por falta de um dado que já se sabe.

    A senha tem dois caminhos, e a escolha é explícita na tela: a própria
    pessoa definirá a dela no primeiro acesso — o caminho de sempre —, ou quem
    responde pelo condomínio define uma agora. O segundo caminho só existe
    quando a view diz que a pessoa pode: sem essa permissão, os campos nem
    chegam a ser criados, porque o que não existe não pode ser enviado por
    fora. Quem decide é a permissão de gestão dos cadastros do condomínio, que
    é do domínio — e não um atributo técnico de administração.
    """

    # A tela compara a escolha do caminho de senha para mostrar ou esconder os
    # campos. Deixar os valores aqui evita que o mesmo texto seja escrito de
    # novo no template, onde ele envelheceria sem ninguém notar.
    SENHA_DA_PROPRIA_PESSOA = SENHA_DA_PROPRIA_PESSOA
    SENHA_DA_GESTAO = SENHA_DA_GESTAO

    nome_completo = forms.CharField(
        label="Nome",
        max_length=150,
        required=False,
        widget=forms.TextInput(
            attrs={**TEXTO, "placeholder": "Nome de quem vai ter acesso", "autocomplete": "off"}
        ),
    )
    email = forms.EmailField(
        label="E-mail",
        widget=forms.EmailInput(attrs={**TEXTO, "autocomplete": "off"}),
    )
    papel = forms.ChoiceField(
        label="Papel no condomínio",
        choices=Papel.choices,
        widget=forms.Select(attrs=SELECAO),
    )
    modo_senha = forms.ChoiceField(
        label="Senha de acesso",
        choices=(
            (SENHA_DA_PROPRIA_PESSOA, "A pessoa definirá a própria senha"),
            (SENHA_DA_GESTAO, "Definir senha agora"),
        ),
        initial=SENHA_DA_PROPRIA_PESSOA,
        required=False,
        widget=forms.RadioSelect(
            attrs={"class": "form-check-input", "data-eithra-modo-senha": "true"}
        ),
    )
    senha = forms.CharField(
        label="Nova senha",
        required=False,
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": "new-password",
                "placeholder": "A senha que a pessoa vai usar",
            }
        ),
    )
    confirmacao = forms.CharField(
        label="Confirmar nova senha",
        required=False,
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": "new-password",
                "placeholder": "Repita a mesma senha",
            }
        ),
    )

    def __init__(self, *args, pode_definir_senha=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.pode_definir_senha = bool(pode_definir_senha)
        if not self.pode_definir_senha:
            # Sem permissão de gestão, a escolha de senha nem é oferecida.
            for campo in ("modo_senha", "senha", "confirmacao"):
                self.fields.pop(campo, None)

    @property
    def senha_definida_aqui(self) -> bool:
        """Diz se a gestão escolheu definir a senha agora."""
        if not self.pode_definir_senha:
            return False
        return self.cleaned_data.get("modo_senha") == SENHA_DA_GESTAO

    @property
    def senha_aberta_na_tela(self) -> bool:
        """Diz se os campos de senha já devem aparecer abertos na tela.

        Vale também para o formulário que voltou com erro: o caminho que a
        pessoa escolheu não pode se fechar sozinho ao reapresentar a tela.
        """
        if not self.pode_definir_senha:
            return False
        if self.is_bound:
            return self.data.get("modo_senha") == SENHA_DA_GESTAO
        return False

    def clean(self):
        dados = super().clean()
        if not self.pode_definir_senha:
            return dados

        if dados.get("modo_senha") != SENHA_DA_GESTAO:
            # A senha é da própria pessoa: o que veio no campo não é usado.
            dados["senha"] = ""
            dados["confirmacao"] = ""
            return dados

        senha = dados.get("senha") or ""
        confirmacao = dados.get("confirmacao") or ""
        if not senha:
            self.add_error("senha", "Escolha a senha inicial desta pessoa.")
        else:
            # Quem protege a senha é o próprio Django, com as regras do projeto.
            # A conta ainda não existe, mas os dados dela já são conhecidos: a
            # comparação com o e-mail e o nome vale desde aqui.
            Usuario = get_user_model()
            conta = Usuario(
                email=dados.get("email") or "",
                full_name=dados.get("nome_completo") or "",
            )
            try:
                validate_password(senha, conta)
            except ValidationError as erro:
                self.add_error("senha", erro)

        if senha and not confirmacao:
            self.add_error("confirmacao", "Repita a senha para confirmar.")
        elif senha and confirmacao and senha != confirmacao:
            self.add_error("confirmacao", "As duas senhas não são iguais.")
        return dados


class EditarAcessoForm(EnviarFotoMixin, forms.Form):
    """O que a gestão corrige no acesso de quem já está aqui.

    São duas coisas, e as duas pertencem ao vínculo, não à conta: o papel que a
    pessoa exerce neste condomínio e a foto que a representa. Mudar o papel aqui
    não muda o que ela é em outro condomínio.

    A imagem tem três respostas possíveis, e todas são explícitas: manter a
    atual, substituí-la por outra, ou tirá-la. Tirar é uma escolha declarada —
    nunca a ausência de arquivo —, senão salvar o formulário sem escolher nada
    apagaria a foto de quem não pediu para apagá-la.
    """

    papel = forms.ChoiceField(
        label="Papel no condomínio",
        choices=Papel.choices,
        widget=forms.Select(attrs=SELECAO),
    )
    remover_foto = forms.BooleanField(
        label="Tirar a foto atual",
        required=False,
        widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
    )

    def clean(self):
        dados = super().clean()
        if dados.get("remover_foto"):
            dados["foto"] = None
        return dados
