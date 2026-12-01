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

# Quantas rodadas ruins seguidas antes de incomodar a gestão com uma demanda.
FALHAS_PARA_AVISO = 3

# Frequência da checagem e reconexão progressiva. No ritmo normal, uma rodada a
# cada 10 minutos; um aparelho que já falhou é reexaminado com intervalo maior,
# para não insistir à toa. O teto evita que ele fique horas sem ser visto.
INTERVALO_BASE_MIN = 10
INTERVALO_MAX_MIN = 60

# Análise local de imagem (Fase 08). A confiança mínima é o corte para o que
# conta como detecção; a região de interesse é opcional, por câmera.
LIMITE_DE_CONFIANCA = 0.5
ROTULO_PESSOA = "pessoa"

# Motor de eventos (Fase 09). Uma detecção repetida dentro desta janela não gera
# evento novo — vira a mesma ocorrência. Ao passar das repetições mínimas, ela
# vira uma sugestão de demanda para a gestão confirmar.
JANELA_DE_DEDUPLICACAO_MIN = 10
REPETICOES_PARA_SUGESTAO = 3


class EstadoGravador(models.TextChoices):
    """Como o gravador respondeu na última checagem."""

    OK = "ok", "Ok"
    SEM_CONEXAO = "sem_conexao", "Sem conexão"
    CREDENCIAL_RECUSADA = "credencial_recusada", "Credencial recusada"


class EstadoCamera(models.TextChoices):
    """Como a câmera respondeu na última checagem."""

    OK = "ok", "Ok"
    SEM_IMAGEM = "sem_imagem", "Sem imagem"
    IMAGEM_CONGELADA = "imagem_congelada", "Imagem congelada"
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
