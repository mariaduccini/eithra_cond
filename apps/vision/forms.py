"""O formulário que configura uma câmera do Vision.

O cadastro de patrimônio continua sendo o mesmo — o nome e o local moram no
:class:`apps.cadastros.models.Equipamento`. Aqui só se ajusta o que é próprio da
visão: para que a câmera serve, se ela é crítica, se o Eithra deve vigiá-la e
analisá-la, quando entra em manutenção e que pedaço do quadro interessa.

A regra que impede configuração incoerente mora aqui, no backend, e não no
navegador: análise ligada sem finalidade cadastrada é recusada, porque é a
finalidade que diz a que a câmera serve. Sem ela, a análise não tem o que
observar — e uma configuração assim não pode começar a analisar.
"""
from django import forms

from apps.cadastros.models import LocalOperacional

from .constants import FinalidadeCamera, ResultadoDaRegra

TEXTO = {"class": "form-control"}
SELECAO = {"class": "form-select"}
CAIXA = {"class": "form-check-input"}

# O retângulo de interesse é pedido em porcentagem — é como a pessoa pensa a
# tela —, mas guardado em fração do quadro (0 a 1), como o resto do Vision lê.
ROI_CAMPOS = ("roi_x", "roi_y", "roi_largura", "roi_altura")


class FormularioDeCamera(forms.Form):
    """Configura uma câmera já descoberta. Não cria nem apaga equipamento."""

    nome = forms.CharField(
        label="Nome",
        max_length=120,
        widget=forms.TextInput(attrs=TEXTO),
        help_text="Como esta câmera aparece na operação (ex.: Portaria — entrada).",
    )
    local = forms.ModelChoiceField(
        label="Local",
        required=False,
        queryset=LocalOperacional.objects.none(),
        widget=forms.Select(attrs=SELECAO),
        help_text="Onde a câmera está, no mapa de locais do condomínio.",
    )
    finalidade = forms.ChoiceField(
        label="Finalidade",
        required=False,
        choices=[("", "—")] + list(FinalidadeCamera.choices),
        widget=forms.Select(attrs=SELECAO),
        help_text="Para que esta câmera serve. É o que orienta a análise.",
    )
    critica = forms.BooleanField(
        label="Crítica",
        required=False,
        widget=forms.CheckboxInput(attrs=CAIXA),
        help_text="Portaria, portões e garagens: o aviso sobe com prioridade alta.",
    )
    monitoramento_ativo = forms.BooleanField(
        label="Monitorar disponibilidade",
        required=False,
        widget=forms.CheckboxInput(attrs=CAIXA),
        help_text="Desligar retira a câmera da checagem de imagem sem apagá-la.",
    )
    analise_habilitada = forms.BooleanField(
        label="Análise habilitada",
        required=False,
        widget=forms.CheckboxInput(attrs=CAIXA),
        help_text="Ligar permite que a análise local de imagem olhe esta câmera.",
    )
    manutencao_ate = forms.DateTimeField(
        label="Em manutenção até",
        required=False,
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"],
        widget=forms.DateTimeInput(
            attrs={"class": "form-control", "type": "datetime-local"}
        ),
        help_text="Enquanto o horário não passa, a câmera fica fora da checagem.",
    )
    timeout_s = forms.IntegerField(
        label="Timeout (s)",
        required=False,
        min_value=0,
        max_value=300,
        widget=forms.NumberInput(attrs=TEXTO),
        help_text="Tempo máximo de leitura só desta câmera. Zero usa o padrão.",
    )
    roi_x = forms.IntegerField(label="X (%)", required=False, min_value=0, max_value=100, widget=forms.NumberInput(attrs=TEXTO))
    roi_y = forms.IntegerField(label="Y (%)", required=False, min_value=0, max_value=100, widget=forms.NumberInput(attrs=TEXTO))
    roi_largura = forms.IntegerField(label="Largura (%)", required=False, min_value=0, max_value=100, widget=forms.NumberInput(attrs=TEXTO))
    roi_altura = forms.IntegerField(label="Altura (%)", required=False, min_value=0, max_value=100, widget=forms.NumberInput(attrs=TEXTO))

    def __init__(self, *args, camera, **kwargs):
        super().__init__(*args, **kwargs)
        self.camera = camera
        condominio = camera.condominio
        self.fields["local"].queryset = LocalOperacional.objects.filter(
            condominio=condominio, ativo=True
        ).order_by("nome")
        if not self.is_bound:
            self.initial.update(self._valores_atuais())

    def _valores_atuais(self) -> dict:
        """O que a câmera já tem, para o formulário abrir preenchido."""
        camera = self.camera
        equipamento = camera.equipamento
        dado = {
            "nome": equipamento.nome,
            "local": equipamento.local_id,
            "finalidade": camera.finalidade,
            "critica": camera.critica,
            "monitoramento_ativo": camera.monitoramento_ativo,
            "analise_habilitada": camera.analise_habilitada,
            "manutencao_ate": camera.manutencao_ate,
            "timeout_s": camera.timeout_s,
        }
        roi = camera.regiao_de_interesse
        if roi and len(roi) == 4:
            dado.update(
                {
                    "roi_x": int(round(roi[0] * 100)),
                    "roi_y": int(round(roi[1] * 100)),
                    "roi_largura": int(round(roi[2] * 100)),
                    "roi_altura": int(round(roi[3] * 100)),
                }
            )
        return dado

    def clean(self):
        dados = super().clean()
        # Análise ligada sem finalidade não tem o que observar: recusa a
        # configuração, para que ela não chegue a iniciar a análise.
        if dados.get("analise_habilitada") and not dados.get("finalidade"):
            self.add_error(
                "finalidade",
                "Para habilitar a análise, escolha a finalidade da câmera.",
            )
        self._limpar_roi(dados)
        return dados

    def _limpar_roi(self, dados):
        """Confere o retângulo de interesse, se algum pedaço foi informado."""
        valores = [dados.get(campo) for campo in ROI_CAMPOS]
        informados = [valor for valor in valores if valor is not None]
        if not informados:
            dados["regiao_de_interesse"] = None
            return
        if len(informados) != 4:
            self.add_error(
                "roi_x",
                "Preencha os quatro valores da região de interesse, ou deixe todos vazios.",
            )
            return
        x, y, largura, altura = valores
        if largura <= 0 or altura <= 0:
            self.add_error("roi_largura", "Largura e altura da região precisam ser maiores que zero.")
            return
        if x + largura > 100 or y + altura > 100:
            self.add_error("roi_largura", "A região de interesse precisa caber dentro do quadro.")
            return
        dados["regiao_de_interesse"] = [
            x / 100.0,
            y / 100.0,
            largura / 100.0,
            altura / 100.0,
        ]

    def salvar(self, camera):
        """Grava a configuração no equipamento e na câmera, sem tocar o resto."""
        dados = self.cleaned_data
        equipamento = camera.equipamento
        equipamento.nome = dados["nome"]
        equipamento.local = dados.get("local")
        equipamento.save()

        camera.finalidade = dados.get("finalidade") or ""
        camera.critica = dados.get("critica") or False
        camera.monitoramento_ativo = dados.get("monitoramento_ativo") or False
        camera.analise_habilitada = dados.get("analise_habilitada") or False
        camera.manutencao_ate = dados.get("manutencao_ate")
        camera.timeout_s = dados.get("timeout_s") or 0
        camera.regiao_de_interesse = dados.get("regiao_de_interesse")
        camera.save()
        return camera


class FormularioDeRegra(forms.Form):
    """Cria ou ajusta uma regra operacional do condomínio.

    A regra diz quando o que foi visto vira algo que a gestão precisa olhar. Ela
    **não** nasce ativa: quem cria uma regra não a liga de uma vez — a ativação é
    uma decisão à parte, tomada depois, com a regra à vista. É o que impede que
    uma regra experimental passe a valer sem revisão.
    """

    nome = forms.CharField(
        label="Nome",
        max_length=80,
        widget=forms.TextInput(attrs=TEXTO),
        help_text="Como a regra é chamada na operação (ex.: Pessoa na garagem à noite).",
    )
    rotulo = forms.CharField(
        label="O que procura",
        max_length=60,
        widget=forms.TextInput(attrs=TEXTO),
        help_text="O rótulo detectado que a regra observa (ex.: pessoa).",
    )
    finalidades = forms.MultipleChoiceField(
        label="Finalidades",
        required=False,
        choices=FinalidadeCamera.choices,
        widget=forms.SelectMultiple(attrs={"class": "form-select", "size": 6}),
        help_text="A que finalidades de câmera a regra se aplica. Vazio vale para todas.",
    )
    janela_min = forms.IntegerField(
        label="Janela (min)",
        min_value=1,
        max_value=1440,
        widget=forms.NumberInput(attrs=TEXTO),
        help_text="Por quanto tempo detecções iguais contam como a mesma ocorrência.",
    )
    repeticoes = forms.IntegerField(
        label="Repetições",
        min_value=1,
        max_value=100,
        widget=forms.NumberInput(attrs=TEXTO),
        help_text="Quantas detecções na janela antes de a regra disparar.",
    )
    confianca_min = forms.FloatField(
        label="Confiança mínima",
        required=False,
        min_value=0.0,
        max_value=1.0,
        widget=forms.NumberInput(attrs={**TEXTO, "step": "0.05"}),
        help_text="Só conta a detecção com confiança a partir daqui (0 a 1).",
    )
    resultado = forms.ChoiceField(
        label="Resultado",
        choices=ResultadoDaRegra.choices,
        widget=forms.Select(attrs=SELECAO),
        help_text="O que a regra produz quando dispara.",
    )

    def __init__(self, *args, regra=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.regra = regra
        if regra is not None and not self.is_bound:
            self.initial.update(
                {
                    "nome": regra.nome,
                    "rotulo": regra.rotulo,
                    "finalidades": regra.finalidades,
                    "janela_min": regra.janela_min,
                    "repeticoes": regra.repeticoes,
                    "confianca_min": regra.confianca_min,
                    "resultado": regra.resultado,
                }
            )

    def salvar(self, condominio, usuario):
        """Grava a regra. Na criação, atribui quem a criou; sempre, quem mexeu."""
        dados = self.cleaned_data
        regra = self.regra
        if regra is None:
            from .models import RegraOperacional

            regra = RegraOperacional(condominio=condominio, criado_por=usuario)

        regra.nome = dados["nome"]
        regra.rotulo = dados["rotulo"]
        regra.finalidades = list(dados.get("finalidades") or [])
        regra.janela_min = dados["janela_min"]
        regra.repeticoes = dados["repeticoes"]
        regra.confianca_min = dados.get("confianca_min") or 0.0
        regra.resultado = dados["resultado"]
        regra.atualizado_por = usuario
        regra.save()
        return regra
