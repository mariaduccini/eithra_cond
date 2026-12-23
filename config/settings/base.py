"""Configurações comuns a todos os ambientes do Eithra."""
import os
from datetime import timedelta
from pathlib import Path

import environ
from django.core.exceptions import ImproperlyConfigured

# Diretório raiz do projeto (onde ficam manage.py, apps/, templates/, static/).
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_SECRET_KEY=(str, ""),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
)


def _arquivo_de_ambiente(nome: str) -> Path:
    """Resolve o arquivo de ambiente escolhido, sem deixar o projeto.

    O nome vem de ``EITHRA_ENV_FILE`` e existe para escolher de forma
    consciente entre ambientes — o local e o remoto não podem ser confundidos
    por descuido. Como o valor vem do ambiente, é tratado como entrada não
    confiável: um caminho absoluto ou com ".." apontaria para qualquer arquivo
    da máquina, e um arquivo de ambiente carrega segredos. Só o que fica dentro
    do projeto é aceito.
    """
    candidato = (BASE_DIR / nome).resolve()
    if BASE_DIR not in candidato.parents:
        raise ImproperlyConfigured(
            f"EITHRA_ENV_FILE aponta para fora do projeto: {nome!r}. "
            "Informe apenas o nome do arquivo, como .env.local."
        )
    return candidato


# O Eithra tem mais de um arquivo de ambiente — o remoto e o local —, e a
# escolha é explícita por EITHRA_ENV_FILE. Sem a variável, o padrão é o ambiente
# LOCAL (".env.local"): o caminho seguro por omissão. Subir contra um banco de
# nuvem precisa ser um ato consciente, nunca o acaso de rodar manage.py.
_env_file_name = os.environ.get("EITHRA_ENV_FILE", "").strip() or ".env.local"
_env_file = _arquivo_de_ambiente(_env_file_name)

if _env_file.exists():
    environ.Env.read_env(_env_file)
elif _env_file_name != ".env.local":
    # Escolher um arquivo que não existe é engano de configuração: seguir em
    # frente faria o ambiente subir contra o banco errado sem avisar.
    raise ImproperlyConfigured(
        f"EITHRA_ENV_FILE aponta para {_env_file_name!r}, mas o arquivo não "
        f"existe em {BASE_DIR}. Confira o nome ou crie o arquivo."
    )


DEBUG = env.bool("DJANGO_DEBUG", default=False)

SECRET_KEY = env("DJANGO_SECRET_KEY", default="").strip()

ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

# ---------------------------------------------------------------------------
# Aplicações
# ---------------------------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

LOCAL_APPS = [
    "apps.accounts",
    "apps.condominios",
    "apps.cadastros",
    "apps.balancos",
    "apps.demandas",
    "apps.manutencoes",
    "apps.comunicacao",
    "apps.rotinas",
    "apps.estoque",
    "apps.governanca",
    "apps.inspecao",
    "apps.comunidade",
    "apps.portaria",
    "apps.vision",
    "apps.core",
]

INSTALLED_APPS = DJANGO_APPS + ["axes"] + LOCAL_APPS

# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # O bloqueio de tentativas de senha é o último a olhar a requisição: ele
    # precisa da sessão e da autenticação já resolvidas para reconhecer quem
    # tentou entrar e de onde.
    "axes.middleware.AxesMiddleware",
]

ROOT_URLCONF = "config.urls"

# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.navigation",
                "apps.core.context_processors.marca_do_condominio",
                "apps.core.context_processors.configuracao_da_voz",
                "apps.core.context_processors.acesso_ao_pergunte",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ---------------------------------------------------------------------------
# Banco de dados
# ---------------------------------------------------------------------------
# O banco canônico vem de DATABASE_URL, definida por ambiente. O Eithra não
# define banco padrão: um ambiente que não informe a conexão falha de forma
# explícita (ver development.py e production.py). Isso evita o fallback
# silencioso para um banco local que não é o canônico.
DATABASE_URL = env("DATABASE_URL", default="").strip()

# Preenchido por cada ambiente. Nunca há valor assumido por omissão.
DATABASES: dict = {}

# ---------------------------------------------------------------------------
# Autenticação
# ---------------------------------------------------------------------------
AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    # A barreira de tentativas vem antes de qualquer back-end que autentique: a
    # ela cabe recusar quem já estourou o limite, sem depender da senha.
    "apps.accounts.backends.BackendDeBloqueio",
    "apps.accounts.backends.EmailCaseInsensitiveBackend",
    "django.contrib.auth.backends.ModelBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    # Mínimo de 10 caracteres: a senha do Eithra protege a operação de um
    # condomínio inteiro, e a régua curta de 8 deixava passar o que não devia.
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ---------------------------------------------------------------------------
# Proteção contra tentativa de invasão (django-axes)
# ---------------------------------------------------------------------------
# Cinco senhas erradas seguidas bloqueiam a combinação usuário+IP por meia hora.
# O bloqueio é por combinação, e não só por IP: trancar o IP inteiro puniria uma
# rede compartilhada por causa de uma pessoa, e trancar só o usuário deixaria a
# conta aberta a tentativas vindas de vários lugares. As tentativas ficam
# registradas (AccessAttempt/AccessLog) e visíveis no admin do Django.
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = timedelta(minutes=30)
AXES_LOCKOUT_PARAMETERS = [["username", "ip_address"]]
# O nome do campo de login do formulário é "username" (o e-mail viaja nesse
# campo). Sem fixá-lo aqui, o Axes procuraria o campo "email" — que existe só no
# modelo — e gravaria a tentativa sem usuário, deixando de reconhecer o próprio
# bloqueio. Amarrando ao campo do formulário, quem tenta e quem é consultado
# usam a mesma chave.
AXES_USERNAME_FORM_FIELD = "username"
# Acertar a senha depois zera o contador: quem lembrou não carrega as tentativas
# antigas para a próxima vez.
AXES_RESET_ON_SUCCESS = True

# Quanto tempo vale o endereço de primeiro acesso: tempo de a gestão entregar e
# a pessoa usar, sem ficar aberto para sempre. O endereço também deixa de valer
# assim que a senha é definida, e ninguém define senha por outra pessoa.
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24 * 3

# ---------------------------------------------------------------------------
# E-mail transacional
# ---------------------------------------------------------------------------
# O backend de envio varia por ambiente. Aqui ficam apenas os parâmetros comuns
# aos backends reais: o ambiente local pode continuar imprimindo no console, e
# produção pode apontar para SMTP ou outro backend equivalente.
DEFAULT_FROM_EMAIL = env(
    "DEFAULT_FROM_EMAIL", default="Eithra <nao-responda@localhost>"
)
EMAIL_HOST = env("EMAIL_HOST", default="")
EMAIL_PORT = env.int("EMAIL_PORT", default=587)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_USE_SSL = env.bool("EMAIL_USE_SSL", default=False)
EMAIL_TIMEOUT = env.int("EMAIL_TIMEOUT", default=10)

# O endereço pelo qual o sistema é alcançado de fora (o túnel). Entra nos
# e-mails — como o resumo da manhã — para que o link abra o sistema certo.
# Vazio é um valor aceitável: sem túnel, o link do e-mail fica relativo.
EITHRA_URL_PUBLICA = env("EITHRA_URL_PUBLICA", default="")

# ---------------------------------------------------------------------------
# Internacionalização
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Bahia"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Arquivos estáticos e mídia
# ---------------------------------------------------------------------------
# Caminhos absolutos: o sistema é servido em páginas de vários níveis
# (ex.: /conta/entrar/), onde um caminho relativo se perderia.
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# A pasta de registros (logs/) não é versionada: guarda o log do servidor e o
# resultado da última verificação de backup. Fica aqui para que o mesmo lugar
# valha no acesso remoto, nos comandos do dia e no Inspetor.
EITHRA_LOGS_DIR = BASE_DIR / "logs"

# Onde os pacotes de backup ficam guardados — o mesmo lugar que o
# scripts\backup.ps1 grava e que o comando verificar_backup abre para conferir.
EITHRA_BACKUP_DESTINO = env("EITHRA_BACKUP_DESTINO", default=r"D:\backups_eithra")

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Arquivos privados (storage compartilhado entre os domínios)
# ---------------------------------------------------------------------------
# O arquivo privado nunca vai para o banco: o que se guarda ali é a referência
# do objeto, e quem guarda o arquivo é o provedor configurado. Em produção o
# disco é efêmero, e por isso o arquivo vive em bucket privado remoto; no
# desenvolvimento, ele fica no sistema de arquivos da própria aplicação
# (MEDIA_ROOT), servido pelo Django enquanto DJANGO_DEBUG for verdadeiro.
#
# Qual provedor guarda os arquivos privados do Eithra. A infraestrutura
# compartilhada vive em apps/core/storage.py.
EITHRA_STORAGE_PROVIDER = env("EITHRA_STORAGE_PROVIDER", default="").strip().lower()

# O primeiro nome dado a essa escolha, mantido para os ambientes que já o usam.
# As credenciais vêm do ambiente e são usadas somente no backend. Se o provedor
# remoto estiver escolhido e as variáveis obrigatórias faltarem, o envio é
# recusado: não existe queda silenciosa para outro lugar.
BALANCOS_STORAGE_PROVIDER = env("BALANCOS_STORAGE_PROVIDER", default="")
BALANCOS_STORAGE_BUCKET = env("BALANCOS_STORAGE_BUCKET", default="")
# 50 MB. Um balanço antigo pode vir escaneado, com muitas páginas e anexos; o
# limite existe para recusar cedo um arquivo absurdo, não para apertar o uso. O
# que passar do limite é comprimido (Ghostscript, quando existe) e reescrito
# (pypdf/pypdfium2, a 150 dpi) antes de ser recusado — o limite não sobe para
# aceitar.
BALANCOS_MAX_UPLOAD_BYTES = env.int(
    "BALANCOS_MAX_UPLOAD_BYTES", default=50 * 1024 * 1024
)
# Validade do acesso temporário ao arquivo. Curta de propósito: é o suficiente
# para abrir o documento, não para deixar um endereço circulando.
BALANCOS_URL_ACESSO_SEGUNDOS = env.int("BALANCOS_URL_ACESSO_SEGUNDOS", default=60)
# 10 MB por foto de evidência. É uma imagem para explicar uma despesa, não um
# arquivo de trabalho: um limite menor que o do PDF recusa cedo a foto errada.
BALANCOS_MAX_FOTO_BYTES = env.int(
    "BALANCOS_MAX_FOTO_BYTES", default=10 * 1024 * 1024
)
# Leitura economica para detectar o formato: le apenas a abertura estrutural do
# documento (indice, resumo e primeiras secoes financeiras) e para cedo. Nao ha
# motivo para varrer centenas de paginas — nem para espalhar a amostra pelo
# arquivo — so para distinguir o layout; anexos e comprovantes nao definem o
# formato.
BALANCOS_DETECTOR_MAX_PAGINAS = env.int("BALANCOS_DETECTOR_MAX_PAGINAS", default=15)

# Documentos operacionais usam o mesmo provedor e as mesmas credenciais, em um
# bucket privado próprio: o arquivo de um domínio não deve ficar no bucket de
# outro. A infraestrutura compartilhada vive em ``apps/core/storage.py``.
DOCUMENTOS_STORAGE_BUCKET = env("DOCUMENTOS_STORAGE_BUCKET", default="")

# A foto de quem usa o Eithra fica no mesmo provedor privado, em um bucket
# próprio: a imagem de uma pessoa não se mistura com os arquivos de outro
# domínio. Como o arquivo é privado, o acesso é sempre temporário e gerado na
# hora — nunca uma URL pública guardada.
EITHRA_AVATAR_BUCKET = env("EITHRA_AVATAR_BUCKET", default="")
# 2 MB. É um retrato de identificação, não um arquivo de trabalho: um limite
# menor que o do documento recusa cedo a imagem errada.
EITHRA_AVATAR_MAX_BYTES = env.int(
    "EITHRA_AVATAR_MAX_BYTES", default=2 * 1024 * 1024
)

# A logo do condomínio é identificação de contexto, não acervo: pequena, ao lado
# do nome. Fica em um bucket próprio pelo mesmo motivo da foto — a marca de um
# condomínio não se mistura com a imagem de outro domínio — e o acesso também é
# temporário e gerado na hora.
EITHRA_CONDOMINIO_LOGO_BUCKET = env("EITHRA_CONDOMINIO_LOGO_BUCKET", default="")
# 1 MB. Uma logo é um símbolo pequeno, exibido em poucos pixels: um limite
# apertado recusa cedo a imagem errada sem atrapalhar a legítima.
EITHRA_CONDOMINIO_LOGO_MAX_BYTES = env.int(
    "EITHRA_CONDOMINIO_LOGO_MAX_BYTES", default=1 * 1024 * 1024
)

# O card de um comunicado é um arquivo privado: ele é feito para ser
# compartilhado pela gestão, não para ficar exposto num endereço público. Fica
# em um bucket próprio pelo mesmo motivo dos demais — o card de um domínio não
# se mistura com o arquivo de outro. O acesso é temporário e gerado na hora,
# nunca uma URL pública guardada.
COMUNICACAO_STORAGE_BUCKET = env("COMUNICACAO_STORAGE_BUCKET", default="")
# Validade do acesso temporário ao card. Curta de propósito: é o suficiente para
# abrir a imagem ou baixá-la, não para deixar um endereço circulando.
COMUNICACAO_URL_ACESSO_SEGUNDOS = env.int(
    "COMUNICACAO_URL_ACESSO_SEGUNDOS", default=60
)

# A evidência de uma demanda — a foto ou o vídeo que sustenta o que foi
# relatado — fica em um bucket privado próprio, pelo mesmo motivo dos demais: o
# arquivo de um domínio não se mistura com o de outro. O acesso é temporário e
# gerado na hora, nunca uma URL pública guardada.
DEMANDAS_STORAGE_BUCKET = env("DEMANDAS_STORAGE_BUCKET", default="")
# 10 MB por foto. É uma imagem para mostrar o que aconteceu, não um arquivo de
# trabalho: um limite que recusa cedo a foto errada sem apertar a legítima.
DEMANDAS_MAX_FOTO_BYTES = env.int(
    "DEMANDAS_MAX_FOTO_BYTES", default=10 * 1024 * 1024
)
# 25 MB por vídeo. Vídeo curto — o suficiente para mostrar o problema em
# movimento —, com espaço para um clipe de celular sem abrir a porta para
# arquivos longos de câmera.
DEMANDAS_MAX_VIDEO_BYTES = env.int(
    "DEMANDAS_MAX_VIDEO_BYTES", default=25 * 1024 * 1024
)
# 20 MB por documento. A proposta, o laudo ou a nota em PDF sustentam a demanda
# e costumam ser maiores que uma foto; o limite dá espaço ao documento real sem
# abrir a porta para um arquivo de trabalho disfarçado.
DEMANDAS_MAX_DOCUMENTO_BYTES = env.int(
    "DEMANDAS_MAX_DOCUMENTO_BYTES", default=20 * 1024 * 1024
)
# Quantos arquivos a gestão pode anexar numa mesma atualização. Em excesso, o
# histórico vira galeria e deixa de ser memória.
DEMANDAS_MAX_EVIDENCIAS_POR_ENVIO = env.int(
    "DEMANDAS_MAX_EVIDENCIAS_POR_ENVIO", default=10
)
# Validade do acesso temporário ao arquivo. Curta de propósito: é o suficiente
# para abrir a foto ou o vídeo, não para deixar um endereço circulando.
DEMANDAS_URL_ACESSO_SEGUNDOS = env.int("DEMANDAS_URL_ACESSO_SEGUNDOS", default=60)

# A evidência de uma manutenção — a foto, o vídeo ou o documento que sustenta a
# execução e apoia a conferência — fica em um bucket privado próprio, pelo mesmo
# motivo dos demais: o arquivo de um domínio não se mistura com o de outro. O
# acesso é temporário e gerado na hora, nunca uma URL pública guardada.
MANUTENCOES_STORAGE_BUCKET = env("MANUTENCOES_STORAGE_BUCKET", default="")
# 10 MB por foto. A mesma régua da evidência de demanda: é uma imagem para
# mostrar o que foi feito, não um arquivo de trabalho.
MANUTENCOES_MAX_FOTO_BYTES = env.int(
    "MANUTENCOES_MAX_FOTO_BYTES", default=10 * 1024 * 1024
)
# 25 MB por vídeo. Vídeo curto — o suficiente para mostrar o serviço em
# movimento —, com espaço para um clipe de celular sem abrir a porta para
# arquivos longos de câmera.
MANUTENCOES_MAX_VIDEO_BYTES = env.int(
    "MANUTENCOES_MAX_VIDEO_BYTES", default=25 * 1024 * 1024
)
# 25 MB por documento. É o relatório técnico ou a ordem de serviço que
# acompanha a manutenção — um punhado de páginas —, e não um balanço inteiro:
# o mesmo limite do vídeo basta e recusa cedo o arquivo trocado.
MANUTENCOES_MAX_DOCUMENTO_BYTES = env.int(
    "MANUTENCOES_MAX_DOCUMENTO_BYTES", default=25 * 1024 * 1024
)
# Quantos arquivos podem ser anexados numa mesma vez. Em excesso, o histórico
# vira galeria e deixa de ser memória.
MANUTENCOES_MAX_EVIDENCIAS_POR_ENVIO = env.int(
    "MANUTENCOES_MAX_EVIDENCIAS_POR_ENVIO", default=10
)
# Validade do acesso temporário ao arquivo. Curta de propósito: é o suficiente
# para abrir a prova, não para deixar um endereço circulando.
MANUTENCOES_URL_ACESSO_SEGUNDOS = env.int("MANUTENCOES_URL_ACESSO_SEGUNDOS", default=60)
# Quantas competências atrasadas um plano preventivo pode recuperar em uma única
# execução do gerador. Não é uma regra de negócio: é um teto defensivo, para que
# um dado defeituoso — uma periodicidade que não avança, por exemplo — não vire
# laço infinito. Ao alcançá-lo, o plano para e a rodada relata o que ficou
# pendente; a próxima execução continua de onde parou.
MANUTENCOES_MAX_OCORRENCIAS_RECUPERADAS_POR_PLANO = env.int(
    "MANUTENCOES_MAX_OCORRENCIAS_RECUPERADAS_POR_PLANO", default=24
)
# Com quantos dias de antecedência uma preventiva passa a merecer atenção. É
# leitura, não regra de negócio: define quando o item entra na lista de atenção,
# sem tocar na data prevista. O padrão é conservador de propósito — a lista não
# deve antecipar o calendário inteiro.
MANUTENCOES_ALERTA_ANTECEDENCIA_DIAS = env.int(
    "MANUTENCOES_ALERTA_ANTECEDENCIA_DIAS", default=3
)

# A foto de uma chegada registrada na portaria — evidência opcional do acesso —
# fica em um bucket privado próprio, pelo mesmo motivo dos demais: o arquivo de
# um domínio não se mistura com o de outro. O acesso é temporário e gerado na
# hora, nunca uma URL pública guardada.
PORTARIA_STORAGE_BUCKET = env("PORTARIA_STORAGE_BUCKET", default="")
# 10 MB por foto. É uma imagem para comprovar quem chegou, não um arquivo de
# trabalho: um limite que recusa cedo a imagem errada sem apertar a legítima.
PORTARIA_MAX_FOTO_BYTES = env.int(
    "PORTARIA_MAX_FOTO_BYTES", default=10 * 1024 * 1024
)


def _dias_por_prioridade(bruto: str) -> dict[str, int]:
    """A política de prazo no formato ``prioridade:dias``, separada por vírgula.

    Lida do ambiente para que o valor seja configuração do sistema, e não
    constante no código. O que não estiver no formato certo é ignorado em
    silêncio — a ausência de regra é um estado legítimo (ver
    ``apps/demandas/prazos.py``).
    """
    politica: dict[str, int] = {}
    for parte in (bruto or "").split(","):
        prioridade, _, dias = parte.partition(":")
        prioridade, dias = prioridade.strip().lower(), dias.strip()
        if prioridade and dias.isdigit() and int(dias) > 0:
            politica[prioridade] = int(dias)
    return politica


# Quantos dias cada prioridade concede a uma demanda, a partir do dia do
# registro. Vazio — o padrão — significa "sem prazo automático": nenhuma data é
# inventada sem regra configurada. Exemplo: "baixa:30,normal:15,alta:5,urgente:1".
EITHRA_DEMANDAS_PRAZO_DIAS = _dias_por_prioridade(
    env("EITHRA_DEMANDAS_PRAZO_DIAS", default="")
)

SUPABASE_URL = env("SUPABASE_URL", default="")
SUPABASE_SERVICE_ROLE_KEY = env("SUPABASE_SERVICE_ROLE_KEY", default="")

# ---------------------------------------------------------------------------
# Leitura semântica do relato (opcional)
# ---------------------------------------------------------------------------
# O Eithra lê o relato com regras próprias, e isso já basta para registrar uma
# demanda. Quando existe um serviço de linguagem configurado, ele entra como uma
# segunda leitura — para o que as palavras exatas não alcançam — e nunca como a
# única fonte: sem chave ou sem modelo, o sistema simplesmente segue
# determinístico, sem erro e sem tela quebrada (ver apps/core/llm.py).
#
# A credencial vive só no ambiente, é usada só no backend e nunca é registrada
# em log. O endereço segue o formato da API de chat da OpenAI, o que mantém a
# escolha de provedor fora do código.
EITHRA_LLM_API_KEY = env("EITHRA_LLM_API_KEY", default="").strip()
EITHRA_LLM_BASE_URL = env(
    "EITHRA_LLM_BASE_URL", default="https://api.openai.com/v1"
).strip()
EITHRA_LLM_MODEL = env("EITHRA_LLM_MODEL", default="").strip()
# Curto de propósito: a leitura semântica é uma ajuda, e o registro da demanda
# não pode ficar esperando por ela.
EITHRA_LLM_TIMEOUT = env.float("EITHRA_LLM_TIMEOUT", default=6.0)
# Ler um documento inteiro — uma proposta anexada, por exemplo — leva bem mais
# que ler um relato curto. Quem lê arquivo usa este limite; a leitura semântica
# de demanda continua com o curto acima.
EITHRA_LLM_TIMEOUT_DOCUMENTO = env.float("EITHRA_LLM_TIMEOUT_DOCUMENTO", default=60.0)

# ---------------------------------------------------------------------------
# Inspetor do prédio: resumo pela IA local (opcional)
# ---------------------------------------------------------------------------
# O Inspetor confere o prédio por regras — isso é determinístico e não depende
# de ninguém. A IA local (Ollama, na própria máquina) entra só para escrever o
# resumo em linguagem simples e as perguntas para a síndica: ela nunca decide
# nada. Esta configuração é própria do Inspetor e é reaproveitada pelos próximos
# recursos que também rodam no Ollama local (balancete da noite, leitura de foto).
#
# O modelo é pequeno de propósito: a máquina não tem placa de vídeo NVIDIA, e um
# modelo grande aqui demoraria mais do que ajuda. O tempo limite é longo porque
# gerar texto na CPU leva bem mais que uma leitura curta.
#
# SEM o Ollama respondendo, nada quebra: a inspeção continua válida com os
# achados das regras, e o resumo simplesmente fica para a próxima rodada.
EITHRA_INSPETOR_BASE_URL = env(
    "EITHRA_INSPETOR_BASE_URL", default="http://localhost:11434/v1"
).strip()
EITHRA_INSPETOR_MODEL = env("EITHRA_INSPETOR_MODEL", default="qwen3:4b-instruct").strip()
EITHRA_INSPETOR_API_KEY = env("EITHRA_INSPETOR_API_KEY", default="ollama").strip()
# 10 minutos: escrever um resumo na CPU não é instantâneo, e a rodada é da noite.
EITHRA_INSPETOR_TIMEOUT = env.float("EITHRA_INSPETOR_TIMEOUT", default=600.0)

# ---------------------------------------------------------------------------
# Áudio: fala em texto (opcional)
# ---------------------------------------------------------------------------
# A entrada por voz passa por um núcleo único (apps/core/audio.py), que devolve o
# texto fiel da fala e para aí — quem interpreta o texto é o domínio. O provedor
# e a credencial são os mesmos da leitura semântica acima; o que o áudio tem de
# próprio é o modelo de transcrição.
#
# SEM o modelo configurado, a entrada por voz fica indisponível e o registro por
# texto continua igual: não há erro 500 e nenhuma tela quebra.
EITHRA_AUDIO_MODEL = env("EITHRA_AUDIO_MODEL", default="").strip()
# Endereço e credencial próprios da transcrição, quando o áudio é servido por
# outro provedor que a leitura semântica. Vazios, valem os da leitura semântica
# acima — é o mesmo provedor no caso comum.
EITHRA_AUDIO_BASE_URL = env("EITHRA_AUDIO_BASE_URL", default="").strip()
EITHRA_AUDIO_API_KEY = env("EITHRA_AUDIO_API_KEY", default="").strip()
# Idioma padrão da transcrição, quando o pedido não informa outro.
EITHRA_AUDIO_IDIOMA = env("EITHRA_AUDIO_IDIOMA", default="pt").strip()
# Um recado operacional é curto, mas transcrever é mais lento que ler: o limite
# é maior que o da leitura semântica de propósito.
EITHRA_AUDIO_TIMEOUT = env.float("EITHRA_AUDIO_TIMEOUT", default=30.0)
# 10 MB. Recusa cedo o arquivo errado, sem apertar o recado legítimo.
EITHRA_AUDIO_MAX_BYTES = env.int("EITHRA_AUDIO_MAX_BYTES", default=10 * 1024 * 1024)
# 90 segundos. Um recado operacional é curto: a gravação se encerra sozinha
# nesse limite (a tela mostra o contador e avisa perto do fim), para que o
# áudio enviado — e pago — continue sendo um recado. O valor chega à tela pelo
# template, não fica fixo no JavaScript.
EITHRA_AUDIO_MAX_SEGUNDOS = env.int("EITHRA_AUDIO_MAX_SEGUNDOS", default=90)

# ---------------------------------------------------------------------------
# Gmail: leitura de fonte externa (opcional)
# ---------------------------------------------------------------------------
# O Eithra lê a caixa do condomínio como uma fonte de informação a mais — nunca
# como uma segunda caixa de entrada nem como dona de nada (ver apps/core/gmail.py
# e docs/carga_historica_gmail_drive_auditoria.md). A leitura é somente leitura
# (gmail.readonly): não marca como lido, não arquiva, não exclui, não responde e
# não envia.
#
# A credencial vive só no ambiente, é usada só no backend e nunca é registrada
# em log. O acesso usa o fluxo *refresh token* (servidor a servidor): o refresh
# token é obtido uma única vez, fora do Eithra, por consentimento do responsável
# pela conta — nesta fase o Eithra não abre tela de consentimento.
#
# SEM essas variáveis, a leitura do Gmail fica indisponível (configurado() diz
# que não) e o resto do sistema segue igual: não há erro 500 nem tela quebrada.
#
# O interruptor da integração. Desligado — o padrão —, a leitura do Gmail não
# acontece: o comando de sincronização não roda, as telas e os blocos ligados a
# e-mail somem e nenhuma chamada de IA de e-mail é feita. A supervisão passa a
# registrar tudo manualmente. Só com esta chave ligada as variáveis abaixo têm
# efeito.
EITHRA_GMAIL_ATIVO = env.bool("EITHRA_GMAIL_ATIVO", default=False)
EITHRA_GMAIL_CLIENT_ID = env("EITHRA_GMAIL_CLIENT_ID", default="").strip()
EITHRA_GMAIL_CLIENT_SECRET = env("EITHRA_GMAIL_CLIENT_SECRET", default="").strip()
EITHRA_GMAIL_REFRESH_TOKEN = env("EITHRA_GMAIL_REFRESH_TOKEN", default="").strip()
# Rótulo humano da conta lida (ex.: portaria@condominio.com.br). Opcional.
EITHRA_GMAIL_CONTA = env("EITHRA_GMAIL_CONTA", default="").strip()
# Tempo máximo de espera ao conversar com a API do Gmail, em segundos.
EITHRA_GMAIL_TIMEOUT = env.float("EITHRA_GMAIL_TIMEOUT", default=30.0)

# Os anexos que chegam por e-mail ficam em bucket privado próprio, pelo mesmo
# motivo dos demais domínios: o arquivo de um domínio não se mistura com o de
# outro. O acesso é temporário e gerado na hora, nunca uma URL pública guardada.
CAIXA_ENTRADA_STORAGE_BUCKET = env("CAIXA_ENTRADA_STORAGE_BUCKET", default="")
# 25 MB por anexo: nota fiscal, comprovante, relatório ou contrato. É o teto de
# um arquivo de trabalho; acima disso a recusa protege o servidor.
CAIXA_ENTRADA_MAX_ANEXO_BYTES = env.int(
    "CAIXA_ENTRADA_MAX_ANEXO_BYTES", default=25 * 1024 * 1024
)

# ---------------------------------------------------------------------------
# Automação: quem assina o que o Eithra faz sozinho
# ---------------------------------------------------------------------------
# Nem toda ação do sistema tem uma pessoa por trás: quando o gerador periódico
# cria as preventivas do dia, ninguém clicou nada. Mas a manutenção nasce com
# autor, e o histórico precisa dizer de onde ela veio — uma geração automática
# não pode ficar anônima nem, pior, assinada por quem não fez.
#
# Esta é a pessoa técnica que assina o que o sistema fez por conta própria (ver
# apps/core/automacao.py). Sem ela configurada, a geração automática não
# acontece: a autoria não é atribuída a alguém por adivinhação. Criar esse
# usuário é passo de preparação da instalação, e não do código — por isso ele
# não é criado automaticamente nem fixado aqui.
EITHRA_AUTOMATION_USER_EMAIL = env("EITHRA_AUTOMATION_USER_EMAIL", default="").strip()

# ---------------------------------------------------------------------------
# Fluxos de autenticação
# ---------------------------------------------------------------------------
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "accounts:login"

# O endereço do admin do Django deixa de ser o "admin/" previsível: em produção
# ele é escolhido por EITHRA_ADMIN_URL — um caminho difícil de adivinhar reduz a
# varredura automática. O guarda-chuva das barras é feito na hora de montar a
# rota (config/urls.py), para que o valor funcione com ou sem barras.
EITHRA_ADMIN_URL = env("EITHRA_ADMIN_URL", default="admin/").strip() or "admin/"

# ---------------------------------------------------------------------------
# Cabeçalhos e cookies
# ---------------------------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
# Nenhuma tela precisa ser embutida em iframe. Se, no futuro, uma view
# específica precisar de same-origin, a exceção deve ser aplicada apenas
# naquela view (@xframe_options_sameorigin), e não no projeto inteiro.
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
