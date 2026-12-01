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
