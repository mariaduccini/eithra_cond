"""Constantes do domínio de demandas operacionais.

Demanda é algo com consequência operacional que precisa de acompanhamento: um
vazamento, uma compra, um orçamento a pedir, uma reclamação que exige ação.
Não é conversa, comentário, informação sem ação, feed nem mensagem social.

Por isso os ciclos aqui são curtos e diretos. Não existe situação de revisão,
nem fila, nem etapas de atendimento: a demanda está aberta, andando, esperando,
concluída ou cancelada — e nada além disso.
"""
from django.db import models


class StatusDemanda(models.TextChoices):
    """Onde a demanda está agora.

    Cinco situações bastam para acompanhar trabalho de verdade. ``AGUARDANDO``
    existe para o que depende de terceiro ou de uma decisão e não deve ser lido
    como atraso: o prazo continua sendo prazo.
    """

    ABERTA = "aberta", "Aberta"
    EM_ANDAMENTO = "em_andamento", "Em andamento"
    AGUARDANDO = "aguardando", "Aguardando"
    CONCLUIDA = "concluida", "Concluída"
    CANCELADA = "cancelada", "Cancelada"


# Como uma demanda sai de onde está: cada situação do ciclo tem uma ação com
# nome próprio, e é a ação — não uma lista de estados — que a alcança. "Iniciar"
# não é escolher "Em andamento": é dizer o que aconteceu com a demanda. Por isso
# o verbo, e não o rótulo do estado, é o que a tela oferece.
ACOES_DE_STATUS = (
    (StatusDemanda.EM_ANDAMENTO, "Iniciar"),
    (StatusDemanda.AGUARDANDO, "Aguardar"),
    (StatusDemanda.CONCLUIDA, "Concluir"),
    (StatusDemanda.CANCELADA, "Cancelar"),
)

# A demanda encerrada não volta a andar por movimento comum: a única ação é
# devolvê-la à operação. O verbo diz isso, e a situação alcançada é "Aberta".
ACAO_DE_REABERTURA = (StatusDemanda.ABERTA, "Reabrir")


class PrioridadeDemanda(models.TextChoices):
    """O peso operacional da demanda, na taxonomia de Demandas.

    Os valores gravados continuam os de sempre — ``baixa``, ``normal``,
    ``alta`` e ``urgente`` —, para que nada do que já está no banco precise ser
    reescrito nem o histórico já auditado mude de sentido. O que muda é a
    leitura operacional: ``normal`` passa a ser lido como "Média" e ``urgente``
    como "Crítica", como este domínio passou a nomear.

    Manutenções e Rotinas continuam com o vocabulário compartilhado de
    ``apps.core.constants.Prioridade``: alinhá-las à mesma taxonomia é uma etapa
    à parte, e mexer nelas agora arrastaria um escopo que não é desta entrega.
    """

    BAIXA = "baixa", "Baixa"
    NORMAL = "normal", "Média"
    ALTA = "alta", "Alta"
    URGENTE = "urgente", "Crítica"


class OrigemDemanda(models.TextChoices):
    """De onde a demanda veio.

    Nesta fase a criação é sempre manual. Os demais valores existem para
    registrar a procedência quando houver integração — portaria, morador,
    e-mail, WhatsApp —, e nenhuma delas é ingerida automaticamente ainda.
    """

    MANUAL = "manual", "Registrada pela gestão"
    MORADOR = "morador", "Morador"
    PORTARIA = "portaria", "Portaria"
    EMAIL = "email", "E-mail"
    WHATSAPP = "whatsapp", "WhatsApp"
    SISTEMA = "sistema", "Sistema"
    OUTRA = "outra", "Outra"


class AreaDemanda(models.TextChoices):
    """A que lado da operação a demanda pertence.

    Operacional é o que acontece com o prédio e sua gente: um vazamento, uma
    luz queimada, um portão travado — assunto que pede local e, quando for o
    caso, equipamento. Administrativa é o que se resolve no escritório: uma
    cobrança, um contrato, um seguro, uma assembleia — assunto que não tem
    lugar no prédio e por isso nunca pergunta local nem equipamento.

    O padrão é operacional, para que tudo o que já existe continue sendo lido
    como sempre foi. A área é uma lente, não uma hierarquia: não muda o ciclo
    da demanda nem substitui a situação.
    """

    OPERACIONAL = "operacional", "Operacional"
    ADMINISTRATIVA = "administrativa", "Administrativa"


class TipoAdministrativo(models.TextChoices):
    """A natureza da demanda administrativa.

    É um vocabulário separado do de ``TipoProblema`` de propósito: uma cobrança
    não é "outro" vazamento, e misturar os dois faria a leitura de falha
    hidráulica sugerir "cobrança" e vice-versa. A ausência de classificação
    continua sendo ``None`` — "não identificado", diferente de qualquer valor.
    """

    FINANCEIRO_COBRANCA = "financeiro_cobranca", "Financeiro e cobrança"
    CONTRATOS_FORNECEDORES = "contratos_fornecedores", "Contratos e fornecedores"
    SEGUROS = "seguros", "Seguros"
    DOCUMENTOS_LEGAL = "documentos_legal", "Documentos e legal"
    ASSEMBLEIA_COMUNICACAO = "assembleia_comunicacao", "Assembleia e comunicação"
    PESSOAL = "pessoal", "Pessoal"


class StatusAlvo(models.TextChoices):
    """O andamento de um lugar da demanda que alcança mais de um lugar.

    Uma demanda como "pintar os andares 1º ao 4º" tem um alvo por andar, e cada
    um anda por conta própria: o 1º pode estar feito enquanto o 4º ainda espera.
    São três estados honestos e nenhum a mais — não precisou é resposta, não
    ausência: o lugar foi olhado e não havia o que fazer ali.
    """

    PENDENTE = "pendente", "Pendente"
    FEITO = "feito", "Feito"
    NAO_PRECISOU = "nao_precisou", "Não precisou"


class TipoProblema(models.TextChoices):
    """A natureza do que está acontecendo, na linguagem de quem lê o relato.

    É uma lista curta de propósito. Não é uma taxonomia de engenharia: é o
    suficiente para agrupar ocorrências semelhantes e reconhecer repetição. A
    ausência de classificação não vira um valor — ``None`` é "não identificado",
    que é diferente de "outro".
    """

    VAZAMENTO = "vazamento", "Vazamento"
    INFILTRACAO = "infiltracao", "Infiltração"
    HIDRAULICA = "hidraulica", "Falha hidráulica"
    ELETRICA = "eletrica", "Falha elétrica"
    ILUMINACAO = "iluminacao", "Iluminação"
    ACESSO = "acesso", "Falha de acesso ou automação"
    ESTRUTURA = "estrutura", "Estrutura ou alvenaria"
    LIMPEZA = "limpeza", "Limpeza ou conservação"
    RUIDO = "ruido", "Ruído"
    INCENDIO = "incendio", "Incêndio e segurança"
    EQUIPAMENTO = "equipamento", "Equipamento com defeito"
    AGUA = "agua", "Qualidade da água"
    OUTRO = "outro", "Outro"


class ImpactoDemanda(models.TextChoices):
    """Até onde a consequência da demanda alcança."""

    UNIDADE = "unidade", "Uma unidade"
    AREA = "area", "Uma área do condomínio"
    EQUIPAMENTO = "equipamento", "Um equipamento"
    COLETIVO = "coletivo", "O condomínio inteiro"


class RiscoDemanda(models.TextChoices):
    """O risco identificado no relato, quando houver algum.

    ``SEM_RISCO`` é uma resposta declarada, e não a ausência de resposta:
    "sem risco identificado" é diferente de "não deu para avaliar". A ausência
    continua sendo ``None``.
    """

    SEM_RISCO = "sem_risco", "Sem risco identificado"
    SEGURANCA = "seguranca", "Risco à segurança"
    INCENDIO = "incendio", "Risco de incêndio ou explosão"
    ELETRICO = "eletrico", "Risco elétrico"
    ESTRUTURAL = "estrutural", "Risco estrutural"
    SAUDE = "saude", "Risco à saúde"


class RecorrenciaDemanda(models.TextChoices):
    """Se o que está sendo relatado já aconteceu antes.

    ``DECLARADA`` é o que o relato afirma; ``OBSERVADA`` é o que o histórico do
    condomínio mostra. São coisas diferentes e continuam separadas: uma é o que
    a pessoa disse, a outra é o que os registros sustentam.
    """

    PRIMEIRA = "primeira", "Primeira ocorrência"
    DECLARADA = "declarada", "O relato indica que já aconteceu antes"
    OBSERVADA = "observada", "Há ocorrência anterior no histórico"


class AguardandoTipo(models.TextChoices):
    """Por quem — ou pelo quê — a demanda espera agora.

    Isto não é situação da demanda. O ciclo continua o de sempre, e uma demanda
    pode estar "Em andamento" enquanto aguarda o fornecedor: são duas perguntas
    diferentes, e misturá-las encheria o ciclo de estados que não são ciclo.

    A lista é curta e fechada de propósito. O que a gestão precisa saber é a
    quem cobrar; o resto vai na descrição do que se espera.
    """

    NINGUEM = "", "Ninguém"
    FORNECEDOR = "fornecedor", "Fornecedor"
    MORADOR = "morador", "Morador"
    ADMINISTRACAO = "administracao", "Administração"
    APROVACAO = "aprovacao", "Aprovação"
    MATERIAL = "material", "Material"
    TERCEIRO = "terceiro", "Terceiro"
    OUTRO = "outro", "Outro"


class TipoMidiaEvidencia(models.TextChoices):
    """O que a evidência é, do ponto de vista de quem vai olhar.

    Foto e vídeo são a mesma coisa — prova do que se sabe — ditas em duas
    linguagens. O documento é a terceira: uma proposta, um laudo ou uma nota
    que sustenta a demanda sem ser uma imagem. O tipo existe porque a tela
    mostra cada um do seu jeito: miniatura e ampliação para a foto, reprodução
    sob ação para o vídeo, e uma linha com o nome e o tamanho para o documento.
    """

    FOTO = "foto", "Foto"
    VIDEO = "video", "Vídeo"
    DOCUMENTO = "documento", "Documento"


# O que a evidência pode ser, no banco e na borda. A mesma lista serve à
# validação do upload e à restrição do modelo, para que aplicação e banco não
# divirjam sobre o que é uma evidência aceita.
#
# HEIC e HEIF não entram aqui de propósito: a foto de celular é convertida para
# JPG ainda na borda, e o que o banco conhece é o tipo guardado — nunca o
# formato de origem. O que o seletor de arquivo oferece é maior do que esta
# lista, e é dito em ``ACEITE_DE_EVIDENCIA``.
MIMES_DE_EVIDENCIA = (
    "image/jpeg",
    "image/png",
    "image/webp",
    "video/mp4",
    "video/webm",
    "application/pdf",
)


class AvaliacaoMorador(models.TextChoices):
    """A resposta do morador à pergunta "Ficou resolvido?".

    É uma leitura de fora da operação, e por isso não se confunde com a situação
    da demanda: "Não resolvido" não reabre nada e não move o ciclo. O que a
    resposta faz é registrar o que o morador achou — e ficar disponível para
    quem responde pelo condomínio olhar depois.
    """

    RESOLVIDO = "resolvido", "Resolvido"
    NAO_RESOLVIDO = "nao_resolvido", "Não resolvido"


class TipoEventoDemanda(models.TextChoices):
    """O que aconteceu com a demanda, como ela é lembrada depois.

    O histórico registra decisão, não ruído técnico. Só entra aqui o que muda o
    entendimento da demanda: quem responde por ela, quanto pesa, quando vence,
    em que situação está, o que foi observado sobre ela, o que foi editado de
    relevante e a prova que passou a sustentá-la.
    """

    CRIADA = "criada", "Demanda criada"
    STATUS = "status", "Situação alterada"
    RESPONSAVEL = "responsavel", "Responsável alterado"
    PRIORIDADE = "prioridade", "Prioridade alterada"
    PRAZO = "prazo", "Prazo alterado"
    EDICAO = "edicao", "Edição"
    OBSERVACAO = "observacao", "Observação"
    EVIDENCIA = "evidencia", "Evidência anexada"
    ACOMPANHAMENTO = "acompanhamento", "Acompanhamento atualizado"
    CONCLUIDA = "concluida", "Demanda concluída"
    CANCELADA = "cancelada", "Demanda cancelada"
    # Um comunicado aos moradores foi gerado a partir desta demanda. É um evento
    # que a demanda recebe de fora: o fato é da comunicação, e a demanda apenas
    # lembra que ele existiu, sem copiar o histórico de lá.
    COMUNICADO = "comunicado", "Comunicado gerado"
    # A manutenção que nasceu desta demanda teve um desfecho — concluída ou
    # cancelada. Como o comunicado, é um evento que a demanda recebe de fora: o
    # fato pertence à manutenção, e a demanda só lembra que ele aconteceu.
    MANUTENCAO = "manutencao", "Manutenção vinculada"
    # Uma compra foi aberta a partir desta demanda. Como a manutenção, é um
    # evento que a demanda recebe de fora: o fato pertence ao estoque, e a
    # demanda só lembra que ele existiu, sem copiar o histórico de lá.
    COMPRA = "compra", "Compra registrada"
    # Outro morador relatou o mesmo problema que esta demanda já acompanha. O
    # relato foi juntado a ela em vez de virar uma demanda repetida — a demanda
    # é uma só, e o evento lembra que passou a ser pedida por mais gente.
    PEDIDO_AGRUPADO = "pedido_agrupado", "Pedido agrupado"
    # O morador respondeu "Ficou resolvido?". Também vem de fora da operação — a
    # resposta é dele, não da gestão —, mas fica no histórico da demanda porque
    # é sobre ela, e é o que quem responde pelo condomínio vai querer reler.
    AVALIACAO = "avaliacao", "Avaliação do morador"
    # A demanda entrou ou saiu do plano do condomínio. É a marca que a tira da
    # lista ativa (ou a devolve a ela) e a entrega à assembleia: nada é apagado,
    # e o evento guarda quem decidiu e quando.
    PLANO = "plano", "Plano do condomínio"
    # A gestão avisou a portaria sobre esta demanda. O fato é da portaria — o
    # aviso vive lá — e aqui fica só a lembrança de que a guarita foi avisada,
    # com quem avisou e quando.
    PORTARIA = "portaria", "Portaria avisada"
    # O equipamento ou o lugar da demanda entrou ou saiu de "fora de uso". É a
    # marca que a portaria mostra — e o desfecho da demanda a apaga sozinho.
    FORA_DE_USO = "fora_de_uso", "Fora de uso"


class EtapaDoRascunho(models.TextChoices):
    """Em que etapa da atualização a pessoa parou.

    O rascunho do arquivo existe enquanto a atualização está em andamento, e a
    etapa diz onde ela está: no relato ou já na revisão, antes de confirmar.
    """

    INFORMACOES = "informacoes", "Informações"
    CONCLUSAO = "conclusao", "Conclusão"


class SituacaoDaLeitura(models.TextChoices):
    """O que já se sabe sobre a imagem que está no rascunho.

    Hoje todo rascunho nasce e fica em ``PENDENTE``: nada é lido ainda, e a
    atualização não depende disso. É por este campo que a leitura local da
    imagem entra adiante, sem mudar o modelo nem o fluxo — o rascunho já tem
    onde guardar o que se descobriu dele.
    """

    PENDENTE = "pendente", "Aguardando leitura"
    DISPENSADA = "dispensada", "Sem leitura"
