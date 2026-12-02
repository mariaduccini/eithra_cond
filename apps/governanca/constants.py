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
