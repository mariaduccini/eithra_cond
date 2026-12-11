"""Formulários da governança.

Contrato, garantia e documento são registrados aos poucos: o essencial primeiro,
o resto quando a gestão souber. Por isso quase tudo é opcional, e o que é
obrigatório é o que dá sentido ao registro — o que foi contratado, o que a
garantia assegura, o título do documento.

Duas regras valem em todos:

- **O condomínio manda nas opções.** Fornecedor, equipamento, local, rotina,
  manutenção, item de compra, contrato, garantia e tipo só aparecem se forem do
  condomínio em vista. A lista vem do domínio, nunca do navegador.
- **Nada some em silêncio.** As opções novas vêm do que está ativo, mas o que já
  estava escolhido continua na lista mesmo que tenha sido desativado depois —
  abrir a tela para corrigir outra coisa não pode apagar um vínculo existente
  sem ninguém perceber.

Os vínculos — o que o contrato cobre, o que a garantia assegura, os contextos de
um documento — são escolhidos aqui e confirmados pelo domínio, em uma transação
só. A validação de coerência é a do modelo: não existe uma segunda lista de
regras no formulário para divergir com o tempo.
"""
from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from apps.cadastros.models import Equipamento, Fornecedor, LocalOperacional
from apps.condominios.models import AcessoUsuarioCondominio
from apps.demandas.derivacao import locais_do_relato
from apps.demandas.models import Demanda
from apps.estoque.models import ItemCompra
from apps.manutencoes.models import Manutencao
from apps.rotinas.models import RotinaRecorrente

from .constants import MAXIMO_DA_FICHA, DisciplinaTecnica, PeriodicidadeCobranca
from .models import (
    Ata,
    ContratoFornecedor,
    DocumentoOperacional,
    Garantia,
    ItemAta,
    Projeto,
    ProjetoItem,
    TipoContrato,
    TipoDocumento,
)

# Aparência é assunto do tema Sneat: aqui só se diz qual classe de campo usar.
TEXTO = {"class": "form-control"}
SELECAO = {"class": "form-select"}
MULTIPLA = {"class": "form-select", "size": 6}
DATA = {"class": "form-control", "type": "date"}
INTEIRO = {"class": "form-control", "min": 0, "step": 1, "inputmode": "numeric"}
DINHEIRO = {"class": "form-control", "min": 0, "step": "0.01", "inputmode": "decimal"}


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
    escolhidos = [chave for chave in ids_escolhidos if chave is not None]
    return _do_condominio(modelo, condominio).filter(
        Q(ativo=True) | Q(pk__in=escolhidos)
    )


def _itens_de_compra(condominio, ids_escolhidos=()):
    """Os itens de compra do condomínio.

    O item de compra não tem condomínio próprio — ele pertence à compra, e é a
    compra que diz de qual condomínio ele é. Não há campo de ativo aqui: um item
    de compra de uma compra já registrada continua sendo o que foi comprado.
    """
    if condominio is None or not getattr(condominio, "pk", None):
        return ItemCompra.objects.none()
    return ItemCompra.objects.filter(compra__condominio=condominio)


def _pessoas_do_condominio(condominio):
    """Quem tem vínculo ativo com este condomínio, para responder por algo."""
    Usuario = get_user_model()
    if condominio is None or not getattr(condominio, "pk", None):
        return Usuario.objects.none()
    ids = AcessoUsuarioCondominio.objects.filter(
        condominio=condominio, ativo=True
    ).values_list("usuario_id", flat=True)
    return Usuario.objects.filter(pk__in=list(ids)).order_by("full_name")


class TipoContratoForm(forms.ModelForm):
    """A classificação que o condomínio dá aos seus contratos."""

    class Meta:
        model = TipoContrato
        fields = ("nome", "descricao")
        widgets = {
            "nome": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Ex.: Manutenção preventiva, Seguro", "autocomplete": "off"}
            ),
            "descricao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "Detalhe opcional do que entra neste tipo"}
            ),
        }


class TipoDocumentoForm(forms.ModelForm):
    """A classificação dos documentos, com a regra de validade do tipo.

    A antecedência mora no tipo, e não em cada documento: é a mesma pergunta
    para todos os laudos do condomínio. Um tipo que exige validade obriga o
    documento a ter data de validade.
    """

    class Meta:
        model = TipoDocumento
        fields = (
            "nome",
            "exige_validade",
            "antecedencia_alerta_padrao_dias",
            "descricao",
        )
        widgets = {
            "nome": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Ex.: Ata, Laudo, Certificado", "autocomplete": "off"}
            ),
            "exige_validade": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "antecedencia_alerta_padrao_dias": forms.NumberInput(attrs=INTEIRO),
            "descricao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "Detalhe opcional do que entra neste tipo"}
            ),
        }


class ContratoForm(forms.ModelForm):
    """O contrato e o que ele cobre, registrados juntos.

    O fornecedor é obrigatório: um contrato sem fornecedor não diz com quem o
    condomínio contratou. O resto pode chegar depois — prazo indeterminado é um
    contrato válido, e valor é informação operacional, não contábil.
    """

    equipamentos = forms.ModelMultipleChoiceField(
        label="Equipamentos cobertos",
        queryset=Equipamento.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )
    locais = forms.ModelMultipleChoiceField(
        label="Locais cobertos",
        queryset=LocalOperacional.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )
    rotinas = forms.ModelMultipleChoiceField(
        label="Preventivas cobertas",
        queryset=RotinaRecorrente.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )

    class Meta:
        model = ContratoFornecedor
        fields = (
            "fornecedor",
            "tipo_contrato",
            "numero_referencia",
            "objeto",
            "descricao",
            "data_inicio",
            "data_fim",
            "valor",
            "periodicidade_cobranca",
            "renovacao_automatica",
            "antecedencia_alerta_dias",
            "prazo_aviso_rescisao_dias",
            "sla_dias",
            "data_proximo_reajuste",
            "indice_reajuste_texto",
            "responsavel_interno",
            "observacao",
        )
        widgets = {
            "fornecedor": forms.Select(attrs=SELECAO),
            "tipo_contrato": forms.Select(attrs=SELECAO),
            "numero_referencia": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "objeto": forms.TextInput(
                attrs={**TEXTO, "placeholder": "O que foi contratado, em uma linha", "autocomplete": "off"}
            ),
            "descricao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "O que mais importa saber deste contrato"}
            ),
            "data_inicio": forms.DateInput(attrs=DATA),
            "data_fim": forms.DateInput(attrs=DATA),
            "valor": forms.NumberInput(attrs=DINHEIRO),
            "periodicidade_cobranca": forms.Select(
                attrs=SELECAO, choices=PeriodicidadeCobranca.choices
            ),
            "renovacao_automatica": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "antecedencia_alerta_dias": forms.NumberInput(attrs=INTEIRO),
            "prazo_aviso_rescisao_dias": forms.NumberInput(attrs=INTEIRO),
            "sla_dias": forms.NumberInput(attrs=INTEIRO),
            "data_proximo_reajuste": forms.DateInput(attrs=DATA),
            "indice_reajuste_texto": forms.TextInput(
                attrs={**TEXTO, "placeholder": "IGP-M, IPCA…", "autocomplete": "off"}
            ),
            "responsavel_interno": forms.Select(attrs=SELECAO),
            "observacao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "O que se sabe e não cabe nos outros campos"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        contrato = self.instance

        self.fields["fornecedor"].queryset = _escolhiveis(
            Fornecedor,
            condominio,
            [contrato.fornecedor_id] if contrato.pk else (),
        )
        self.fields["fornecedor"].empty_label = "Escolha o fornecedor"
        self.fields["tipo_contrato"].queryset = _escolhiveis(
            TipoContrato,
            condominio,
            [contrato.tipo_contrato_id] if contrato.pk else (),
        )
        self.fields["tipo_contrato"].empty_label = "Sem tipo definido"
        self.fields["responsavel_interno"].queryset = _pessoas_do_condominio(condominio)
        self.fields["responsavel_interno"].empty_label = "Sem responsável definido"

        # Prazo indeterminado, valor não informado e ausência de reajuste são
        # respostas legítimas: sem isto, o formulário obrigaria a preencher.
        for campo in (
            "tipo_contrato",
            "data_fim",
            "valor",
            "prazo_aviso_rescisao_dias",
            "sla_dias",
            "data_proximo_reajuste",
            "responsavel_interno",
        ):
            self.fields[campo].required = False

        ids_equipamentos = (
            list(contrato.equipamentos_vinculados.values_list("equipamento_id", flat=True))
            if contrato.pk
            else []
        )
        ids_locais = (
            list(contrato.locais_vinculados.values_list("local_id", flat=True))
            if contrato.pk
            else []
        )
        ids_rotinas = (
            list(contrato.rotinas_vinculadas.values_list("rotina_id", flat=True))
            if contrato.pk
            else []
        )

        self.fields["equipamentos"].queryset = _escolhiveis(
            Equipamento, condominio, ids_equipamentos
        )
        self.fields["locais"].queryset = _escolhiveis(
            LocalOperacional, condominio, ids_locais
        )
        self.fields["rotinas"].queryset = _escolhiveis(
            RotinaRecorrente, condominio, ids_rotinas
        )

        if not self.is_bound and contrato.pk:
            # O que já está coberto aparece marcado: corrigir o contrato não
            # pode começar com a lista de vínculos em branco.
            self.initial["equipamentos"] = ids_equipamentos
            self.initial["locais"] = ids_locais
            self.initial["rotinas"] = ids_rotinas


class GarantiaForm(forms.ModelForm):
    """A garantia e o que ela assegura, registrados juntos.

    Uma garantia em uso precisa dizer o que cobre — pelo menos um equipamento,
    uma manutenção ou um item de compra. A regra é do domínio, e é ele que
    recusa a operação que terminaria com uma garantia ativa sem cobertura.
    """

    equipamentos = forms.ModelMultipleChoiceField(
        label="Equipamentos cobertos",
        queryset=Equipamento.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )
    manutencoes = forms.ModelMultipleChoiceField(
        label="Manutenções cobertas",
        queryset=Manutencao.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )
    itens_de_compra = forms.ModelMultipleChoiceField(
        label="Itens de compra cobertos",
        queryset=ItemCompra.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )

    class Meta:
        model = Garantia
        fields = (
            "fornecedor",
            "descricao",
            "numero_referencia",
            "data_inicio",
            "data_fim",
            "antecedencia_alerta_dias",
            "observacao",
        )
        widgets = {
            "fornecedor": forms.Select(attrs=SELECAO),
            "descricao": forms.TextInput(
                attrs={**TEXTO, "placeholder": "O que esta garantia assegura", "autocomplete": "off"}
            ),
            "numero_referencia": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "data_inicio": forms.DateInput(attrs=DATA),
            "data_fim": forms.DateInput(attrs=DATA),
            "antecedencia_alerta_dias": forms.NumberInput(attrs=INTEIRO),
            "observacao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "O que se sabe e não cabe nos outros campos"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        garantia = self.instance

        self.fields["fornecedor"].queryset = _escolhiveis(
            Fornecedor,
            condominio,
            [garantia.fornecedor_id] if garantia.pk else (),
        )
        self.fields["fornecedor"].empty_label = "Sem fornecedor definido"
        self.fields["fornecedor"].required = False
        self.fields["data_fim"].required = False

        ids_equipamentos = (
            list(garantia.equipamentos.values_list("equipamento_id", flat=True))
            if garantia.pk
            else []
        )
        ids_manutencoes = (
            list(garantia.manutencoes.values_list("manutencao_id", flat=True))
            if garantia.pk
            else []
        )
        ids_itens = (
            list(garantia.itens_de_compra.values_list("item_compra_id", flat=True))
            if garantia.pk
            else []
        )

        self.fields["equipamentos"].queryset = _escolhiveis(
            Equipamento, condominio, ids_equipamentos
        )
        self.fields["manutencoes"].queryset = _do_condominio(Manutencao, condominio)
        self.fields["itens_de_compra"].queryset = _itens_de_compra(
            condominio, ids_itens
        )

        if not self.is_bound and garantia.pk:
            self.initial["equipamentos"] = ids_equipamentos
            self.initial["manutencoes"] = ids_manutencoes
            self.initial["itens_de_compra"] = ids_itens


class DocumentoForm(forms.ModelForm):
    """O documento e os contextos em que ele vale, registrados juntos.

    O mesmo arquivo pode valer para um contrato e para um equipamento ao mesmo
    tempo, e não é guardado duas vezes. Sem vínculo nenhum o documento continua
    válido: uma ata ou um regimento pertencem só ao condomínio.
    """

    fornecedores = forms.ModelMultipleChoiceField(
        label="Fornecedores relacionados",
        queryset=Fornecedor.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )
    contratos = forms.ModelMultipleChoiceField(
        label="Contratos relacionados",
        queryset=ContratoFornecedor.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )
    equipamentos = forms.ModelMultipleChoiceField(
        label="Equipamentos relacionados",
        queryset=Equipamento.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )
    garantias = forms.ModelMultipleChoiceField(
        label="Garantias relacionadas",
        queryset=Garantia.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs=MULTIPLA),
    )

    class Meta:
        model = DocumentoOperacional
        fields = (
            "tipo_documento",
            "titulo",
            "numero_referencia",
            "data_emissao",
            "data_validade",
            "emissor",
            "observacao",
        )
        widgets = {
            "tipo_documento": forms.Select(attrs=SELECAO),
            "titulo": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Como este documento é conhecido", "autocomplete": "off"}
            ),
            "numero_referencia": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "data_emissao": forms.DateInput(attrs=DATA),
            "data_validade": forms.DateInput(attrs=DATA),
            "emissor": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Quem emitiu, quando não for um fornecedor", "autocomplete": "off"}
            ),
            "observacao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "O que se sabe e não cabe nos outros campos"}
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        documento = self.instance

        self.fields["tipo_documento"].queryset = _escolhiveis(
            TipoDocumento,
            condominio,
            [documento.tipo_documento_id] if documento.pk else (),
        )
        self.fields["tipo_documento"].empty_label = "Escolha o tipo"

        for campo in ("data_emissao", "data_validade"):
            self.fields[campo].required = False

        ids_fornecedores = (
            list(documento.fornecedores_vinculados.values_list("fornecedor_id", flat=True))
            if documento.pk
            else []
        )
        ids_contratos = (
            list(documento.contratos_vinculados.values_list("contrato_id", flat=True))
            if documento.pk
            else []
        )
        ids_equipamentos = (
            list(documento.equipamentos_vinculados.values_list("equipamento_id", flat=True))
            if documento.pk
            else []
        )
        ids_garantias = (
            list(documento.garantias_vinculadas.values_list("garantia_id", flat=True))
            if documento.pk
            else []
        )

        self.fields["fornecedores"].queryset = _escolhiveis(
            Fornecedor, condominio, ids_fornecedores
        )
        self.fields["contratos"].queryset = _escolhiveis(
            ContratoFornecedor, condominio, ids_contratos
        )
        self.fields["equipamentos"].queryset = _escolhiveis(
            Equipamento, condominio, ids_equipamentos
        )
        self.fields["garantias"].queryset = _escolhiveis(
            Garantia, condominio, ids_garantias
        )

        if not self.is_bound and documento.pk:
            self.initial["fornecedores"] = ids_fornecedores
            self.initial["contratos"] = ids_contratos
            self.initial["equipamentos"] = ids_equipamentos
            self.initial["garantias"] = ids_garantias


class _SelectComDisciplina(forms.Select):
    """A lista de revisões que sabe a disciplina de cada opção.

    Serve para a tela esconder as pranchas de outra disciplina enquanto a gestão
    escolhe qual revisão esta substitui — a mesma disciplina é regra do domínio,
    e a lista não pode oferecer o que ele vai recusar.
    """

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        opcao = super().create_option(
            name, value, label, selected, index, subindex, attrs
        )
        documento = getattr(value, "instance", None)
        if documento is not None:
            opcao["attrs"]["data-disciplina"] = documento.disciplina
        return opcao


class PranchaForm(forms.ModelForm):
    """A ficha curta de uma prancha do acervo técnico.

    A prancha é um documento como qualquer outro; este formulário registra o que
    a torna peça do acervo — a disciplina, a numeração no jogo, a ficha que
    substitui o desenho ilegível — e o que ela cobre: os locais e os
    equipamentos. O tipo do documento não aparece aqui: é decidido pelo domínio,
    porque um acervo tem um tipo só.
    """

    locais = forms.ModelMultipleChoiceField(
        label="Locais",
        queryset=LocalOperacional.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={**MULTIPLA, "data-eithra-filtra": ""}),
    )
    equipamentos = forms.ModelMultipleChoiceField(
        label="Equipamentos",
        queryset=Equipamento.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={**MULTIPLA, "data-eithra-filtra": ""}),
    )
    substitui = forms.ModelChoiceField(
        label="Substitui a revisão",
        queryset=DocumentoOperacional.objects.none(),
        required=False,
        widget=_SelectComDisciplina(attrs=SELECAO),
    )

    class Meta:
        model = DocumentoOperacional
        fields = ("titulo", "disciplina", "prancha", "revisao", "ficha")
        widgets = {
            "titulo": forms.TextInput(
                attrs={**TEXTO, "autocomplete": "off", "placeholder": "Ex.: PPCI — prancha de incêndio"}
            ),
            "disciplina": forms.RadioSelect,
            "prancha": forms.TextInput(
                attrs={**TEXTO, "autocomplete": "off", "placeholder": "05/15"}
            ),
            "revisao": forms.TextInput(
                attrs={**TEXTO, "autocomplete": "off", "placeholder": "R01"}
            ),
            "ficha": forms.Textarea(
                attrs={
                    **TEXTO,
                    "rows": 4,
                    "maxlength": MAXIMO_DA_FICHA,
                    "placeholder": "O que esta prancha mostra, em poucas linhas",
                }
            ),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._condominio = condominio
        documento = self.instance

        self.fields["locais"].queryset = _escolhiveis(
            LocalOperacional,
            condominio,
            list(documento.locais.values_list("pk", flat=True)) if documento.pk else (),
        )
        self.fields["equipamentos"].queryset = _escolhiveis(
            Equipamento,
            condominio,
            list(documento.equipamentos.values_list("pk", flat=True)) if documento.pk else (),
        )
        self.fields["substitui"].queryset = (
            _do_condominio(DocumentoOperacional, condominio)
            .exclude(disciplina="")
            .exclude(pk=documento.pk if documento.pk else None)
            .order_by("prancha", "titulo")
        )
        self.fields["substitui"].empty_label = "Não substitui nenhuma"

    def atalhos_de_repetir(self):
        """Os atalhos que marcam vários andares ou garagens de uma vez.

        É a mesma leitura do relato da demanda e o mesmo atalho do cadastro de
        equipamento: só entra o que existe neste condomínio.
        """

        def chaves(texto):
            return [
                str(local.pk)
                for local in locais_do_relato(texto, self._condominio)
                if isinstance(local, LocalOperacional)
            ]

        atalhos = [
            {"rotulo": "1º ao 8º", "chaves": chaves("andares 1º ao 8º")},
            {"rotulo": "9º ao 16º", "chaves": chaves("andares 9º ao 16º")},
            {"rotulo": "Todas as garagens", "chaves": chaves("todas as garagens")},
        ]
        return [atalho for atalho in atalhos if atalho["chaves"]]


class ProjetoForm(forms.ModelForm):
    """O projeto criado pela própria tela: o nome primeiro, o resto se quiser.

    Só o nome é obrigatório — a descrição e as datas ficam atrás de "Mais
    detalhes", porque quem abre um projeto quase sempre sabe o nome e ainda não
    sabe o prazo. A identificação (PRJ-…) não está aqui: ela é gerada pelo
    domínio, a partir do próximo número livre do condomínio.
    """

    class Meta:
        model = Projeto
        fields = (
            "nome",
            "classe",
            "fonte_do_valor",
            "descricao",
            "data_inicio",
            "data_prevista_fim",
        )
        widgets = {
            "nome": forms.TextInput(
                attrs={
                    **TEXTO,
                    "placeholder": "Ex.: Regularização do AVCB",
                    "autocomplete": "off",
                }
            ),
            # Classe e fonte do valor são escolhas curtas que decidem como o
            # projeto pesa na assembleia: aparecem como botões, não como lista
            # suspensa. O tema estiliza o rótulo; o `btn-check` esconde o rádio.
            "classe": forms.RadioSelect(attrs={"class": "btn-check"}),
            "fonte_do_valor": forms.RadioSelect(attrs={"class": "btn-check"}),
            "descricao": forms.Textarea(
                attrs={**TEXTO, "rows": 3, "placeholder": "O que este projeto é, se quiser detalhar"}
            ),
            "data_inicio": forms.DateInput(attrs=DATA),
            "data_prevista_fim": forms.DateInput(attrs=DATA),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in ("classe", "fonte_do_valor", "data_inicio", "data_prevista_fim"):
            self.fields[campo].required = False


class ProjetoItemForm(forms.ModelForm):
    """Uma etapa ou entrega, criada ou renomeada na própria linha.

    O mesmo formulário serve aos dois níveis: o que muda entre etapa e entrega é
    o ``tipo`` e, na entrega, o ``parent`` — decididos pelo domínio, nunca por um
    campo escondido na tela. O valor previsto da entrega não passa por aqui: ele
    é lido como o resto dos valores da linha, com a mesma tolerância à vírgula.
    """

    class Meta:
        model = ProjetoItem
        fields = ("nome",)
        widgets = {
            "nome": forms.TextInput(
                attrs={**TEXTO, "placeholder": "Nome", "autocomplete": "off"}
            ),
        }


# -- Atas -----------------------------------------------------------------------


class AtaForm(forms.ModelForm):
    """A ata registrada pela gestão, no modal curto da lista.

    Só o essencial aparece primeiro: o tipo, a data e o assunto. A pauta, os
    presentes e a observação ficam atrás de "Mais detalhes". O PDF é um
    documento já cadastrado — a ata aponta para ele, e o arquivo continua no
    armazenamento que os documentos usam.
    """

    class Meta:
        model = Ata
        fields = (
            "tipo",
            "data",
            "assunto",
            "documento",
            "registrada",
            "registro_cartorio",
            "pauta",
            "presentes",
            "observacao",
        )
        widgets = {
            # Tipo é uma escolha curta: aparece como botões, não como lista.
            "tipo": forms.RadioSelect(attrs={"class": "btn-check"}),
            "data": forms.DateInput(attrs=DATA),
            "assunto": forms.TextInput(
                attrs={
                    **TEXTO,
                    "autocomplete": "off",
                    "placeholder": "Ex.: Aprovação do orçamento da fachada",
                }
            ),
            "documento": forms.Select(attrs=SELECAO),
            "registrada": forms.CheckboxInput(attrs={"class": "form-check-input"}),
            "registro_cartorio": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "pauta": forms.Textarea(
                attrs={**TEXTO, "rows": 6, "placeholder": "Um item da pauta por linha"}
            ),
            "presentes": forms.NumberInput(attrs=INTEIRO),
            "observacao": forms.Textarea(attrs={**TEXTO, "rows": 3}),
        }

    def __init__(self, *args, condominio=None, **kwargs):
        super().__init__(*args, **kwargs)
        escolhido = [self.instance.documento_id] if self.instance.pk else []
        self.fields["documento"].queryset = _escolhiveis(
            DocumentoOperacional, condominio, escolhido
        )
        self.fields["documento"].empty_label = "Sem documento anexado"
        for campo in (
            "documento",
            "registro_cartorio",
            "pauta",
            "presentes",
            "observacao",
        ):
            self.fields[campo].required = False


class ItemAtaForm(forms.ModelForm):
    """Um item da ata, lido do PDF e registrado à mão.

    O formulário oferece todos os campos porque a tela mostra só os que o tipo
    pede — encaminhamento tem responsável e prazo, aprovação financeira tem
    valor e fonte, referência tem a ata citada. O que não se aplica ao tipo é
    limpo pelo domínio antes de gravar, para que nenhum campo fique pela metade.
    """

    class Meta:
        model = ItemAta
        fields = (
            "tipo",
            "resumo",
            "trecho",
            "pagina",
            "pauta_numero",
            "votacao",
            "responsavel_ata",
            "responsavel",
            "prazo",
            "prazo_origem",
            "substitui",
            "ata_citada",
            "ata_citada_texto",
            "projeto",
            "demanda",
            "valor_aprovado",
            "fonte",
            "parcelas",
            "primeira_competencia",
            "rateio",
            "chave_receita",
        )
        widgets = {
            "tipo": forms.RadioSelect(attrs={"class": "btn-check"}),
            "resumo": forms.TextInput(
                attrs={**TEXTO, "autocomplete": "off", "placeholder": "O que a ata decidiu"}
            ),
            "trecho": forms.Textarea(attrs={**TEXTO, "rows": 3, "placeholder": "Citação curta"}),
            "pagina": forms.NumberInput(attrs=INTEIRO),
            "pauta_numero": forms.NumberInput(attrs=INTEIRO),
            "votacao": forms.RadioSelect(attrs={"class": "btn-check"}),
            "responsavel_ata": forms.TextInput(attrs={**TEXTO, "autocomplete": "off"}),
            "responsavel": forms.Select(attrs=SELECAO),
            "prazo": forms.DateInput(attrs=DATA),
            "prazo_origem": forms.RadioSelect(attrs={"class": "btn-check"}),
            "substitui": forms.Select(attrs=SELECAO),
            "ata_citada": forms.Select(attrs=SELECAO),
            "ata_citada_texto": forms.TextInput(
                attrs={**TEXTO, "autocomplete": "off", "placeholder": "Ata citada, se não localizada"}
            ),
            "projeto": forms.Select(attrs=SELECAO),
            "demanda": forms.Select(attrs=SELECAO),
            "valor_aprovado": forms.NumberInput(attrs=DINHEIRO),
            "fonte": forms.RadioSelect(attrs={"class": "btn-check"}),
            "parcelas": forms.NumberInput(attrs=INTEIRO),
            "primeira_competencia": forms.DateInput(attrs=DATA),
            "rateio": forms.RadioSelect(attrs={"class": "btn-check"}),
            "chave_receita": forms.TextInput(
                attrs={**TEXTO, "autocomplete": "off", "placeholder": "Ex.: TAXA EXTRA"}
            ),
        }

    def __init__(self, *args, condominio=None, ata=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["responsavel"].queryset = _pessoas_do_condominio(condominio)
        self.fields["projeto"].queryset = _do_condominio(Projeto, condominio)
        self.fields["demanda"].queryset = _do_condominio(Demanda, condominio)
        self.fields["ata_citada"].queryset = _do_condominio(Ata, condominio)
        anteriores = ItemAta.objects.none()
        if condominio is not None and getattr(condominio, "pk", None):
            anteriores = ItemAta.objects.filter(ata__condominio=condominio)
            if self.instance.pk:
                anteriores = anteriores.exclude(pk=self.instance.pk)
        self.fields["substitui"].queryset = anteriores
        self.fields["substitui"].empty_label = "Não altera decisão anterior"

        for campo in self.fields:
            if campo not in ("tipo", "resumo"):
                self.fields[campo].required = False
