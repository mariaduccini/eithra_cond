"""Vocabulário do domínio de governança.

Contratos, garantias e documentos são obrigações com prazo. O que muda entre
eles é o que vence e o que cobre; o que eles têm em comum é a pergunta "isto
ainda vale?". Por isso as situações de vigência são declaradas uma vez só, e
lidas pelos três domínios com as mesmas palavras.
"""
from decimal import Decimal

from django.db import models


class PeriodicidadeCobranca(models.TextChoices):
    """De quanto em quanto tempo o contrato é cobrado.

    É informação operacional — serve para a gestão reconhecer a cobrança que
    chega — e não substitui a contabilidade.
    """

    MENSAL = "mensal", "Mensal"
    BIMESTRAL = "bimestral", "Bimestral"
    TRIMESTRAL = "trimestral", "Trimestral"
    SEMESTRAL = "semestral", "Semestral"
    ANUAL = "anual", "Anual"
    UNICA = "unica", "Cobrança única"
    OUTRO = "outro", "Outro"


class SituacaoVigencia(models.TextChoices):
    """A situação de um prazo, lida do próprio dado e nunca guardada.

    Nada disso é persistido: a situação de hoje é calculada do vencimento e da
    data em que se pergunta. Um campo de status precisaria ser atualizado por
    alguém, todos os dias, e ficaria errado no dia em que ninguém atualizasse.
    """

    INATIVO = "inativo", "Inativo"
    FUTURO = "futuro", "Ainda não começou"
    VIGENTE = "vigente", "Em vigor"
    VENCENDO = "vencendo", "Vence em breve"
    VENCIDO = "vencido", "Vencido"
    SEM_VALIDADE = "sem_validade", "Sem validade"


class StatusProjeto(models.TextChoices):
    """Em que ponto do seu andamento um projeto está.

    Diferente da situação de vigência de um prazo, isto não é lido de uma data:
    é o estado que a gestão declara sobre o projeto. Por isso é guardado, e não
    recalculado.
    """

    EM_ESTUDO = "em_estudo", "Em estudo"
    EM_ANDAMENTO = "em_andamento", "Em andamento"
    AGUARDANDO = "aguardando", "Aguardando"
    CONCLUIDO = "concluido", "Concluído"
    CANCELADO = "cancelado", "Cancelado"


class TipoItemProjeto(models.TextChoices):
    """O nível que um item ocupa dentro da hierarquia do projeto.

    Um projeto se abre em etapas, e cada etapa em entregas — a mesma tabela,
    apontando para si mesma. O tipo diz em que nível o item está.
    """

    ETAPA = "etapa", "Etapa"
    ENTREGA = "entrega", "Entrega"


class ClasseProjeto(models.TextChoices):
    """O que um projeto representa para o condomínio.

    A classe é o que a assembleia usa para separar o que é urgente do que é
    desejo: a mesma obra custa o mesmo, mas pesa diferente na hora de decidir o
    que fazer primeiro. Não muda o andamento — é uma leitura sobre o projeto.
    """

    CRITICA = "critica", "Crítica (segurança, lei ou risco ao prédio)"
    NECESSARIA = "necessaria", "Necessária (conservação)"
    MELHORIA = "melhoria", "Melhoria geral"
    PEDIDO = "pedido", "Pedido dos moradores"


class FonteDoValor(models.TextChoices):
    """De onde veio o valor previsto de um projeto.

    Diz o quanto se pode confiar no número: um orçamento recebido é um
    compromisso mais firme do que uma estimativa. A tela mostra o selo, e a
    assembleia sabe o que ainda pode mudar.
    """

    ORCAMENTO = "orcamento", "Orçamento recebido"
    ESTIMATIVA = "estimativa", "Estimativa"


# Como cada situação aparece na tela. Um vencimento próximo pede atenção sem
# alarme; um vencimento passado é um fato consumado.
TOM_POR_SITUACAO = {
    SituacaoVigencia.INATIVO: "secondary",
    SituacaoVigencia.FUTURO: "info",
    SituacaoVigencia.VIGENTE: "success",
    SituacaoVigencia.VENCENDO: "warning",
    SituacaoVigencia.VENCIDO: "danger",
    SituacaoVigencia.SEM_VALIDADE: "secondary",
}


# -- Atas -----------------------------------------------------------------------
#
# A ata é o registro do que a assembleia decidiu. Cada ata se abre em itens, e
# cada item é uma decisão, uma regra, uma aprovação de dinheiro ou apenas um
# assunto discutido. O vocabulário abaixo dá nome a esses pedaços.


class TipoAta(models.TextChoices):
    """Que reunião produziu esta ata."""

    AGO = "ago", "AGO"
    AGE = "age", "AGE"
    CONSELHO = "conselho", "Reunião do conselho"
    REUNIAO = "reuniao", "Outra reunião"


class SituacaoAta(models.TextChoices):
    """O quanto a ata já foi relida pela gestão.

    Nasce em conferência e vira conferida quando alguém abriu o PDF e registrou
    os itens. Não é estado do documento: é o registro de que o trabalho de
    leitura foi feito.
    """

    RASCUNHO = "rascunho", "Em conferência"
    CONFERIDA = "conferida", "Conferida"


class TipoItemAta(models.TextChoices):
    """O que um item da ata representa.

    A distinção governa tudo: uma decisão pede acompanhamento, uma regra vale
    sem prazo, uma aprovação financeira cruza com o balanço, um encaminhamento
    tem alguém responsável.
    """

    DECISAO = "decisao", "Decisão"
    REGRA = "regra", "Regra aprovada"
    FINANCEIRA = "financeira", "Aprovação financeira"
    ENCAMINHAMENTO = "encaminhamento", "Encaminhamento"
    PEDIDO = "pedido", "Pedido de morador"
    DISCUTIDO = "discutido", "Assunto discutido sem decisão"
    REFERENCIA = "referencia", "Cita outra ata"


class VotacaoItemAta(models.TextChoices):
    """Como a ata registra a votação de um item."""

    UNANIMIDADE = "unanimidade", "Unanimidade"
    MAIORIA = "maioria", "Maioria"
    NAO_INFORMADO = "nao_informado", "Não informado"


class SituacaoItemAta(models.TextChoices):
    """Onde o item está agora.

    ``SUBSTITUIDO`` não é escolhido à mão: um item vira substituído quando outro
    diz explicitamente que o altera.
    """

    ABERTO = "aberto", "Em aberto"
    AGUARDANDO = "aguardando", "Aguardando retorno"
    CONCLUIDO = "concluido", "Concluído"
    SUBSTITUIDO = "substituido", "Substituído"
    CANCELADO = "cancelado", "Cancelado"


# As situações que ainda pedem acompanhamento: só elas entram na aba de trabalho.
SITUACOES_EM_ACOMPANHAMENTO = (SituacaoItemAta.ABERTO, SituacaoItemAta.AGUARDANDO)


class OrigemDoPrazo(models.TextChoices):
    """De onde veio o prazo de um item.

    Diz se o prazo estava escrito na ata ou se a gestão o definiu depois — o
    acompanhamento mostra o selo, e quem cumpre precisa saber de quem é a data.
    """

    ATA = "ata", "Da ata"
    GESTAO = "gestao", "Definido pela gestão"


class FonteDaAprovacao(models.TextChoices):
    """De onde sai o dinheiro aprovado numa deliberação financeira."""

    TAXA_EXTRA = "taxa_extra", "Taxa extra"
    FUNDO_RESERVA = "fundo_reserva", "Fundo de reserva"
    ORDINARIO = "ordinario", "Caixa ordinário"
    OUTRO = "outro", "Outro"


class RateioItemAta(models.TextChoices):
    """Como a aprovação financeira é dividida entre as unidades."""

    FRACAO = "fracao", "Fração ideal"
    IGUAL = "igual", "Igual"
    NAO_INFORMADO = "nao_informado", "Não informado"


# Como cada situação de item aparece na tela: o tom do selo.
TOM_POR_SITUACAO_ITEM = {
    SituacaoItemAta.ABERTO: "warning",
    SituacaoItemAta.AGUARDANDO: "info",
    SituacaoItemAta.CONCLUIDO: "success",
    SituacaoItemAta.SUBSTITUIDO: "secondary",
    SituacaoItemAta.CANCELADO: "secondary",
}

# As situações em que um item nasce concluído: uma regra vale desde que foi
# aprovada e um assunto discutido não pede mais nada.
TIPOS_QUE_NASCEM_CONCLUIDOS = (TipoItemAta.REGRA, TipoItemAta.DISCUTIDO)


class SituacaoImportacaoAta(models.TextChoices):
    """Em que ponto está a leitura de uma ata que chegou de arquivo.

    A importação nasce "lendo" o texto do arquivo; passa a "para conferir"
    quando a leitura terminou e há o que a síndica revisar; e fecha como
    "gravada" (virou ata) ou "descartada" (não serviu).
    """

    LENDO = "lendo", "Lendo"
    PARA_CONFERIR = "para_conferir", "Para conferir"
    GRAVADA = "gravada", "Gravada"
    DESCARTADA = "descartada", "Descartada"


# -- Propostas de fornecedor ----------------------------------------------------
#
# A proposta é o orçamento que chegou de arquivo para uma entrega de projeto ou
# uma demanda. Ela não é o contrato: é o que se lê e se compara antes de
# escolher. A verificação é o que a leitura não conseguiu fechar sozinha.


class SituacaoProposta(models.TextChoices):
    """O que já se decidiu sobre a proposta.

    Nasce "recebida"; vira "escolhida" quando a gestão a adota para a entrega; e
    as demais do mesmo item viram "descartadas" nesse mesmo ato.
    """

    RECEBIDA = "recebida", "Recebida"
    ESCOLHIDA = "escolhida", "Escolhida"
    DESCARTADA = "descartada", "Descartada"


class NivelDaVerificacao(models.TextChoices):
    """O peso de cada conferência automática da proposta.

    ``OK`` é o que confere; ``ATENCAO`` pede uma pergunta ao fornecedor;
    ``FALTA`` é o que não dá para aceitar sem corrigir.
    """

    OK = "ok", "Confere"
    ATENCAO = "atencao", "Atenção"
    FALTA = "falta", "Falta"


# -- Análise de propostas: a natureza de cada achado ----------------------------
#
# Toda conferência de proposta diz o que encontrou e a que natureza aquilo
# pertence. A natureza responde "isto é o quê?": um preço, uma condição de
# execução, um risco comercial, um dado de cadastro. É ela que decide o peso do
# achado na decisão — um cadastro pendente não vale o mesmo que um pagamento
# concentrado antes da entrega.


class CategoriaDoAchado(models.TextChoices):
    """A natureza de cada achado da conferência de propostas."""

    PRECO = "preco", "Preço"
    CUSTO_EM_ABERTO = "custo_em_aberto", "Custo em aberto"
    PAGAMENTO = "pagamento", "Pagamento"
    IMPOSTOS = "impostos", "Tributos"
    PRAZO = "prazo", "Prazo"
    VALIDADE = "validade", "Validade"
    GARANTIA = "garantia", "Garantia"
    RESPONSABILIDADE_TECNICA = "responsabilidade_tecnica", "Responsabilidade técnica"
    EXCLUSAO = "exclusao", "Exclusão de escopo"
    CONDICAO = "condicao", "Condição de execução"
    LIMITACAO = "limitacao", "Limitação técnica"
    RISCO_COMERCIAL = "risco_comercial", "Risco comercial"
    COMPROMISSO = "compromisso", "Compromisso quantitativo"
    COBERTURA = "cobertura", "Cobertura do objeto"
    CADASTRO = "cadastro", "Cadastro"


# O que pesa mais na decisão da gestão, do mais alto para o mais baixo. O risco
# pago antes da entrega vem antes do preço; o cadastro — que é só conferência de
# dado — vem por último. Não é o nível (confere/atenção/falta): é a natureza.
PRIORIDADE_DA_CATEGORIA = {
    CategoriaDoAchado.RISCO_COMERCIAL: 0,
    CategoriaDoAchado.CUSTO_EM_ABERTO: 1,
    CategoriaDoAchado.PRECO: 2,
    CategoriaDoAchado.PAGAMENTO: 3,
    CategoriaDoAchado.COBERTURA: 4,
    CategoriaDoAchado.EXCLUSAO: 5,
    CategoriaDoAchado.CONDICAO: 6,
    CategoriaDoAchado.LIMITACAO: 7,
    CategoriaDoAchado.PRAZO: 8,
    CategoriaDoAchado.GARANTIA: 9,
    CategoriaDoAchado.RESPONSABILIDADE_TECNICA: 10,
    CategoriaDoAchado.IMPOSTOS: 11,
    CategoriaDoAchado.VALIDADE: 12,
    CategoriaDoAchado.COMPROMISSO: 13,
    CategoriaDoAchado.CADASTRO: 14,
}

# As categorias que, pela própria natureza, pedem mais que esclarecimento: são
# risco para a decisão do condomínio, mesmo quando o nível é só "atenção".
CATEGORIAS_CRITICAS = frozenset(
    {
        CategoriaDoAchado.RISCO_COMERCIAL,
        CategoriaDoAchado.CUSTO_EM_ABERTO,
        CategoriaDoAchado.EXCLUSAO,
    }
)


def peso_da_categoria(categoria: str) -> int:
    """A posição de uma categoria na ordem de relevância. Desconhecida vai ao fim."""
    return PRIORIDADE_DA_CATEGORIA.get(categoria, 99)


def papel_do_achado(nivel: str, categoria: str) -> str:
    """Resume o que o achado representa para a decisão.

    ``confere`` é o que está certo; ``cadastral`` é dado a completar; ``critico``
    é o que pesa contra a contratação; ``esclarecimento`` é o que se pergunta.
    """
    if nivel == NivelDaVerificacao.OK:
        return "confere"
    if categoria == CategoriaDoAchado.CADASTRO:
        return "cadastral"
    if nivel == NivelDaVerificacao.FALTA or categoria in CATEGORIAS_CRITICAS:
        return "critico"
    return "esclarecimento"


# -- Convenção e regimento ------------------------------------------------------
#
# A convenção diz quem aprova cada gasto e como a assembleia se convoca; o
# regimento diz o que é infração e quanto pesa. O sistema lê os dois e aplica,
# sempre citando o artigo. Os números moram em ``RegrasDaConvencao`` — um por
# condomínio —, porque mudam de prédio para prédio e por emenda; o que é
# vocabulário fica aqui.


class AlcadaDaDespesa(models.TextChoices):
    """Quem aprova um gasto, conforme o valor e a natureza da despesa.

    O serviço necessário de rotina é da síndica; a despesa extraordinária até o
    limite é do conselho; acima dele, só a assembleia decide.
    """

    SINDICA = "sindica", "Síndica"
    CONSELHO = "conselho", "Conselho"
    ASSEMBLEIA = "assembleia", "Assembleia"


class ItemDoRegimento(models.TextChoices):
    """A lista fixa de infrações do regimento interno."""

    BARULHO_FORA_DE_HORA = "barulho_fora_de_hora", "Barulho fora de hora"
    MUDANCA_FORA_DE_HORARIO = "mudanca_fora_de_horario", "Mudança fora de horário"
    LIXO_FORA_DO_LUGAR = "lixo_fora_do_lugar", "Lixo fora do lugar"
    OBJETO_EM_AREA_COMUM = "objeto_em_area_comum", "Objeto em área comum"
    ANIMAL_FORA_DA_REGRA = "animal_fora_da_regra", "Animal fora da regra"
    TRAJE_DE_BANHO_NO_SOCIAL = "traje_de_banho_no_social", "Traje de banho no social"
    USO_NAO_RESIDENCIAL = "uso_nao_residencial", "Uso não residencial"
    OBRA_SEM_AUTORIZACAO = "obra_sem_autorizacao", "Obra sem autorização"
    OUTRO = "outro", "Outro"


class GravidadeDaOcorrencia(models.TextChoices):
    """O peso de uma infração, que define quantas cotas a multa vale."""

    LEVE = "leve", "Leve"
    MEDIA = "media", "Média"
    GRAVE = "grave", "Grave"


class OrigemDaOcorrencia(models.TextChoices):
    """De onde veio o registro de uma ocorrência do regimento."""

    PORTARIA = "portaria", "Portaria"
    DEMANDA = "demanda", "Demanda"
    SINDICA = "sindica", "Síndica"


class MedidaDaOcorrencia(models.TextChoices):
    """A consequência sugerida pela reincidência, em doze meses."""

    ADVERTENCIA = "advertencia", "Advertência por escrito"
    MULTA_PARCIAL = "multa_parcial", "Multa de metade"
    MULTA_INTEGRAL = "multa_integral", "Multa integral"


# A gravidade que o item do regimento costuma ter. É sugestão: a síndica
# corrige antes de aplicar.
GRAVIDADE_SUGERIDA = {
    ItemDoRegimento.BARULHO_FORA_DE_HORA: GravidadeDaOcorrencia.MEDIA,
    ItemDoRegimento.MUDANCA_FORA_DE_HORARIO: GravidadeDaOcorrencia.LEVE,
    ItemDoRegimento.LIXO_FORA_DO_LUGAR: GravidadeDaOcorrencia.LEVE,
    ItemDoRegimento.OBJETO_EM_AREA_COMUM: GravidadeDaOcorrencia.LEVE,
    ItemDoRegimento.ANIMAL_FORA_DA_REGRA: GravidadeDaOcorrencia.MEDIA,
    ItemDoRegimento.TRAJE_DE_BANHO_NO_SOCIAL: GravidadeDaOcorrencia.LEVE,
    ItemDoRegimento.USO_NAO_RESIDENCIAL: GravidadeDaOcorrencia.GRAVE,
    ItemDoRegimento.OBRA_SEM_AUTORIZACAO: GravidadeDaOcorrencia.GRAVE,
    ItemDoRegimento.OUTRO: GravidadeDaOcorrencia.LEVE,
}

# Quantas cotas da taxa ordinária a multa integral vale por gravidade.
COTAS_DA_MULTA = {
    GravidadeDaOcorrencia.LEVE: Decimal("0.5"),
    GravidadeDaOcorrencia.MEDIA: Decimal("1"),
    GravidadeDaOcorrencia.GRAVE: Decimal("2"),
}

# A obra sem autorização que comprometa a estrutura pesa mais que qualquer
# gravidade: cinco cotas.
COTAS_OBRA_SEM_AUTORIZACAO = Decimal("5")


# -- Acervo técnico -------------------------------------------------------------
#
# As pranchas e os projetos do prédio: incêndio, elétrica, hidrossanitária,
# arquitetura, estrutura e o SPDA. Um documento continua sendo um documento do
# condomínio como qualquer outro; o que o torna peça do acervo é a disciplina.
# Sem disciplina, ele é o documento comum e não disputa a aba técnica.


class DisciplinaTecnica(models.TextChoices):
    """A que ramo da engenharia a peça do acervo pertence."""

    ARQUITETURA = "arquitetura", "Arquitetura"
    ESTRUTURA = "estrutura", "Estrutura"
    ELETRICA = "eletrica", "Elétrica"
    HIDROSSANITARIA = "hidrossanitaria", "Hidrossanitária"
    INCENDIO = "incendio", "Incêndio (PPCI)"
    SPDA = "spda", "SPDA"
    GAS = "gas", "Gás"
    TELEFONIA_DADOS = "telefonia_dados", "Telefonia e dados"
    ELEVADORES = "elevadores", "Elevadores"
    FACHADA = "fachada", "Fachada"
    OUTRA = "outra", "Outra"


# A ordem em que as disciplinas aparecem na tela. Declarada de uma vez para que
# a lista de filtros e os cabeçalhos dos grupos não divirjam.
DISCIPLINAS_TECNICAS = tuple(DisciplinaTecnica.values)

# Como cada disciplina aparece: o ícone do chip e do cabeçalho do grupo.
ICONE_DA_DISCIPLINA = {
    DisciplinaTecnica.ARQUITETURA: "bx-buildings",
    DisciplinaTecnica.ESTRUTURA: "bx-grid-alt",
    DisciplinaTecnica.ELETRICA: "bx-bolt-circle",
    DisciplinaTecnica.HIDROSSANITARIA: "bx-water",
    DisciplinaTecnica.INCENDIO: "bxs-flame",
    DisciplinaTecnica.SPDA: "bx-cloud-lightning",
    DisciplinaTecnica.GAS: "bx-gas-pump",
    DisciplinaTecnica.TELEFONIA_DADOS: "bx-wifi",
    DisciplinaTecnica.ELEVADORES: "bx-move-vertical",
    DisciplinaTecnica.FACHADA: "bx-home",
    DisciplinaTecnica.OUTRA: "bx-file-blank",
}

# O tamanho da ficha escrita por pessoa: uma prancha de CAD quase não tem texto
# legível, então o que ela mostra cabe numa ficha curta.
MAXIMO_DA_FICHA = 1500

# As palavras que, no texto de uma demanda ou manutenção, dizem de que
# disciplina é o problema. É vocabulário operacional — sustenta a sugestão
# "Sugeridos", e nunca decide sozinha: quem liga o documento é a pessoa. O texto
# é comparado sem acento e sem caixa, com palavra inteira.
PALAVRAS_POR_DISCIPLINA = (
    (
        DisciplinaTecnica.INCENDIO,
        (
            "hidrante",
            "extintor",
            "alarme",
            "detector",
            "porta corta-fogo",
            "corta-fogo",
            "sprinkler",
            "avcb",
            "iluminação de emergência",
        ),
    ),
    (
        DisciplinaTecnica.SPDA,
        ("para-raios", "para raios", "spda", "aterramento", "descarga"),
    ),
    (
        DisciplinaTecnica.ELETRICA,
        (
            "quadro",
            "disjuntor",
            "tomada",
            "fiação",
            "energia",
            "gerador",
            "subestação",
        ),
    ),
    (
        DisciplinaTecnica.HIDROSSANITARIA,
        (
            "vazamento",
            "água",
            "esgoto",
            "bomba",
            "recalque",
            "caixa d'água",
            "ralo",
            "entupimento",
        ),
    ),
    (
        DisciplinaTecnica.FACHADA,
        ("infiltração", "fachada", "pastilha", "rachadura"),
    ),
    (
        DisciplinaTecnica.ESTRUTURA,
        ("rachadura", "trinca", "estrutura"),
    ),
    (DisciplinaTecnica.GAS, ("gás",)),
    (
        DisciplinaTecnica.TELEFONIA_DADOS,
        ("interfone", "telefone", "internet", "cabo"),
    ),
)
