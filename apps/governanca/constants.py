"""Vocabulário do domínio de governança.

Contratos, garantias e documentos são obrigações com prazo. O que muda entre
eles é o que vence e o que cobre; o que eles têm em comum é a pergunta "isto
ainda vale?". Por isso as situações de vigência são declaradas uma vez só, e
lidas pelos três domínios com as mesmas palavras.
"""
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
