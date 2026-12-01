"""Constantes do Eithra Vision.

A visão não inventa categoria nova de patrimônio: gravador e câmera são
Equipamento, e é o tipo que os distingue. Os nomes dos tipos vivem aqui porque
são eles que o sistema procura ao preparar o condomínio — o texto é contrato,
não enfeite.

Os estados são poucos de propósito. Nesta fase o Vision só responde a uma
pergunta: a imagem está chegando? ``ok`` é sim; ``sem_imagem``, ``imagem_
congelada`` e ``sem_conexao`` são as três maneiras de não, e cada uma pede uma
ação diferente de quem olha a tela.
"""
from django.db import models

# Os dois tipos de equipamento que o Vision usa. Criados por comando quando não
# existirem no condomínio; nunca por migração de dados.
NOME_TIPO_GRAVADOR = "Gravador (DVR)"
NOME_TIPO_CAMERA = "Câmera"

# Parâmetros de captura. O tempo é curto porque a checagem roda em laço: esperar
# demais em um canal faz a rodada inteira perder o sentido.
TIMEOUT_TCP = 3
TIMEOUT_RTSP_MS = 8000

# Limiares da leitura do quadro. São decisões da operação, não da imagem: uma
# tela preta ou cheia de uma cor só (desvio-padrão baixo) não é imagem; um quadro
# praticamente igual ao da rodada anterior, três vezes seguidas, é congelamento.
LIMITE_UNIFORME = 4.0
LIMITE_CONGELADO = 1.0
CHECAGENS_PARA_CONGELADO = 2  # comparações iguais seguidas (3 quadros no total)

# Uma imagem muito escura ou muito clara não é "sem imagem" — pode ser a cena de
# madrugada ou um farol batendo na lente —, mas também não está boa. É degradada:
# continua valendo como imagem, e por isso não vira demanda sozinha.
LIMITE_ESCURO = 12.0
LIMITE_CLARO = 243.0

# O congelamento só é afirmado depois de repetido e de durar um tempo mínimo. Um
# quadro parado por instantes pode ser só uma cena sem movimento (garagem vazia,
# elevador parado); o que denuncia a câmera travada é a repetição *e* a duração.
CONGELADO_MINIMO_MIN = 20

# Entre a primeira repetição e a confirmação, o Vision não afirma nada: fala de
# **suspeita** de congelamento. Uma cena parada por alguns minutos é comum; só a
# insistência dentro da janela vira suspeita, e só a duração mínima confirma.
SUSPEITA_CONGELADO_MIN = 5

# Degradação (imagem escura ou clara demais): quanto tempo persistindo antes de a
# política a considerar digna de aviso. Por padrão o aviso **não** é criado —
# isto só marca o estado; ligar é decisão da gestão (``degradada_gera_aviso``).
DEGRADADA_LIMITE_MIN = 30

# Quantas rodadas ruins seguidas antes de incomodar a gestão com uma demanda.
FALHAS_PARA_AVISO = 3

# Uma rodada inteira — todos os gravadores, todas as câmeras — não deve passar
# disto. Vencido o prazo, a rodada para onde está e o que faltou é visto na
# próxima: melhor uma checagem parcial do que uma rodada que nunca termina.
LIMITE_RODADA_SEGUNDOS = 600

# Retenção das observações (minimização de dados). Observação que não virou
# evento nem alerta é descartável: guardar semana a fio o "vi algo sem
# consequência" inflaria a base sem servir à operação. Limpeza por comando.
RETENCAO_OBSERVACAO_DIAS = 30

# Frequência da checagem e reconexão progressiva. No ritmo normal, uma rodada a
# cada 10 minutos; um aparelho que já falhou é reexaminado com intervalo maior,
# para não insistir à toa. O teto evita que ele fique horas sem ser visto.
INTERVALO_BASE_MIN = 10
INTERVALO_MAX_MIN = 60

# Saúde do worker (Etapa G). A batida de coração é dada como vencida quando passa
# disto sem nova batida — três vezes o ritmo normal, para não alarmar por uma
# rodada lenta. Teto de recursos: zero significa "sem teto" (não se mede).
BATIDA_VALIDA_SEGUNDOS = 1800
MEMORIA_MAX_MB = 0
CPU_MAX_PCT = 0

# Análise local de imagem (Fase 08). A confiança mínima é o corte para o que
# conta como detecção; a região de interesse é opcional, por câmera.
LIMITE_DE_CONFIANCA = 0.5
ROTULO_PESSOA = "pessoa"

# Motor de eventos (Fase 09). Uma detecção repetida dentro desta janela não gera
# evento novo — vira a mesma ocorrência. A promoção a alerta ou sugestão depende
# de uma regra operacional ativa, que define a janela e as repetições mínimas;
# sem regra, a detecção fica só como observação.
JANELA_DE_DEDUPLICACAO_MIN = 10


class EstadoGravador(models.TextChoices):
    """Como o gravador respondeu na última checagem."""

    OK = "ok", "Ok"
    SEM_CONEXAO = "sem_conexao", "Sem conexão"
    CREDENCIAL_RECUSADA = "credencial_recusada", "Credencial recusada"


class EstadoCamera(models.TextChoices):
    """Como a câmera respondeu na última checagem."""

    OK = "ok", "Ok"
    SEM_IMAGEM = "sem_imagem", "Sem imagem"
    SUSPEITA_CONGELADO = "suspeita_congelado", "Suspeita de congelamento"
    IMAGEM_CONGELADA = "imagem_congelada", "Imagem congelada"
    DEGRADADA = "degradada", "Imagem degradada"
    SEM_CONEXAO = "sem_conexao", "Sem conexão"


class FinalidadeCamera(models.TextChoices):
    """Para que a câmera serve na operação — o porquê de ela importar.

    Não muda a leitura da imagem; orienta quem olha a tela e decide onde uma
    falta de imagem pesa mais. A câmera marcada como crítica é a de portaria,
    portões e garagens.
    """

    PORTARIA = "portaria", "Portaria"
    GARAGEM = "garagem", "Garagem"
    CORREDOR = "corredor", "Corredor"
    AREA_COMUM = "area_comum", "Área comum"
    PERIMETRO = "perimetro", "Perímetro"
    OUTRA = "outra", "Outra"


class TipoDeEvento(models.TextChoices):
    """A escada do motor de eventos: do bruto ao que pede decisão humana.

    Uma detecção isolada é só um indício; vira evento quando se repete dentro da
    janela; vira alerta quando exige atenção; e vira sugestão de demanda quando
    a gestão deve decidir se aquilo é um chamado. Nada aqui, sozinho, produz
    sanção ou medida disciplinar.
    """

    OBSERVACAO = "observacao", "Observação"
    EVENTO = "evento", "Evento"
    ALERTA = "alerta", "Alerta"
    SUGESTAO = "sugestao", "Sugestão de demanda"


class EstadoDoEvento(models.TextChoices):
    """O que a gestão fez com o evento."""

    ABERTO = "aberto", "Aberto"
    CONFIRMADO = "confirmado", "Confirmado"
    DESCARTADO = "descartado", "Descartado"


class ResultadoDaRegra(models.TextChoices):
    """O que uma regra operacional pode produzir quando dispara.

    Uma regra só promove uma observação a algo que pede atenção. O valor mais
    comum é a sugestão de demanda — aquilo que vale a pena a gestão olhar. O
    alerta é para o que exige o olhar na hora.
    """

    OBSERVACAO = "observacao", "Observação"
    ALERTA = "alerta", "Alerta"
    SUGESTAO = "sugestao", "Sugestão de demanda"
