#Requires -Version 5.1
<#
.SYNOPSIS
    Mantem o servidor do Eithra de pe, sozinho e sem depuracao.

.DESCRIPTION
    Sobe o Eithra com o waitress (servidor de producao) em 127.0.0.1:8000, com
    o ambiente config.settings.remoto: DEBUG sempre falso, o unico host aceito
    e o do tunel, cookies seguros e nenhuma pagina mostra segredo.

    O servidor escuta apenas em 127.0.0.1 - nunca em 0.0.0.0. Quem chega de
    fora passa pelo tunel (scripts\iniciar_tunel.ps1); ninguem alcanca o
    servidor direto pela rede local, e nenhuma porta e aberta no roteador.

    O log do servidor vai para logs\servidor_<data>.log (a pasta logs\ nao e
    versionada). Se o servidor cair, este script o reinicia apos 10 segundos.
    Para nao insistir num erro que se repete, admite no maximo 5 reinicios por
    hora: ao passar disso, grava o motivo no log e encerra.

    Nenhuma senha vive neste arquivo. A credencial fica apenas em ".env.local",
    que nao e versionado; a conferencia le somente a PRESENCA das variaveis,
    nunca o valor.

.EXAMPLE
    .\scripts\iniciar_eithra.ps1
#>
$ErrorActionPreference = 'Stop'

$raiz = Split-Path -Parent $PSScriptRoot
$python = Join-Path $raiz '.venv\Scripts\python.exe'
$arquivoDeAmbiente = '.env.local'
$caminhoDoAmbiente = Join-Path $raiz $arquivoDeAmbiente
$pastaLogs = Join-Path $raiz 'logs'
$porta = 8000
$limiteReinicios = 5
$janelaMinutos = 60
$esperaSegundos = 10


function Gravar-Log {
    param([string]$Mensagem)
    if (-not (Test-Path -LiteralPath $pastaLogs)) {
        New-Item -ItemType Directory -Path $pastaLogs -Force | Out-Null
    }
    $arquivo = Join-Path $pastaLogs ('servidor_{0}.log' -f (Get-Date -Format 'yyyy-MM-dd'))
    $linha = '{0} {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Mensagem
    Add-Content -LiteralPath $arquivo -Value $linha -Encoding UTF8
    Write-Host $linha
}


if (-not (Test-Path -LiteralPath $pastaLogs)) {
    New-Item -ItemType Directory -Path $pastaLogs -Force | Out-Null
}

Write-Host ''
Write-Host 'Eithra - servidor (waitress, acesso remoto seguro)' -ForegroundColor Cyan
Write-Host 'Endereco: 127.0.0.1:8000 (apenas local)   Ambiente: config.settings.remoto'
Write-Host ''

if (-not (Test-Path -LiteralPath $python)) {
    Gravar-Log "Nao encontrei o Python da venv em: $python"
    Write-Host 'Crie a venv e instale as dependencias: pip install -r requirements.txt' -ForegroundColor Yellow
    exit 1
}

if (-not (Test-Path -LiteralPath $caminhoDoAmbiente)) {
    Gravar-Log "Nao encontrei o arquivo $arquivoDeAmbiente."
    Write-Host 'Copie .env.local.example para .env.local e preencha DATABASE_URL.' -ForegroundColor Yellow
    exit 1
}

# Le a PRESENCA das variaveis obrigatorias; nunca imprime valor nenhum.
$conteudo = Get-Content -LiteralPath $caminhoDoAmbiente -Raw
if ($conteudo -notmatch '(?m)^\s*DATABASE_URL\s*=\s*\S') {
    Gravar-Log 'DATABASE_URL nao esta definida em .env.local.'
    Write-Host 'Falta DATABASE_URL em .env.local (conexao com o PostgreSQL).' -ForegroundColor Yellow
    exit 1
}
if ($conteudo -notmatch '(?m)^\s*DJANGO_SECRET_KEY\s*=\s*\S') {
    Gravar-Log 'DJANGO_SECRET_KEY nao esta definida em .env.local.'
    Write-Host 'Falta DJANGO_SECRET_KEY em .env.local (o ambiente remoto exige uma propria).' -ForegroundColor Yellow
    exit 1
}

$env:EITHRA_ENV_FILE = $arquivoDeAmbiente
$env:DJANGO_SETTINGS_MODULE = 'config.settings.remoto'

# Os estaticos sao coletados uma vez, antes do laco: se o servidor reiniciar,
# nao precisa repetir a coleta.
Write-Host 'Coletando os arquivos estaticos...' -ForegroundColor Gray
Push-Location $raiz
try {
    & $python manage.py collectstatic --noinput | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Gravar-Log 'Falha ao coletar os estaticos. O servidor nao foi iniciado.'
        Write-Host 'Falha ao coletar os estaticos. Nada foi iniciado.' -ForegroundColor Red
        exit 1
    }
} finally { Pop-Location }

# Reinicia se o servidor cair, sem insistir num erro que se repete.
$encerramentos = New-Object 'System.Collections.Generic.List[datetime]'
while ($true) {
    $agora = Get-Date
    $limite = $agora.AddMinutes(-$janelaMinutos)
    $recentes = @($encerramentos | Where-Object { $_ -gt $limite })
    $encerramentos.Clear()
    foreach ($momento in $recentes) { $encerramentos.Add($momento) }

    if ($encerramentos.Count -ge $limiteReinicios) {
        Gravar-Log ("O servidor encerrou $($encerramentos.Count) vezes em $janelaMinutos min; parando para nao insistir. Confira logs\servidor_*.log.")
        Write-Host 'Muitas quedas seguidas; o servidor nao sera reiniciado. Veja logs\servidor_*.log.' -ForegroundColor Red
        exit 1
    }

    $log = Join-Path $pastaLogs ('servidor_{0}.log' -f (Get-Date -Format 'yyyy-MM-dd'))
    Gravar-Log "Iniciando o servidor em 127.0.0.1:$porta."
    Push-Location $raiz
    try {
        # *>> acumula toda a saida do waitress no log do dia.
        & $python -m waitress --listen=127.0.0.1:$porta config.wsgi:application *>> $log
        $codigo = $LASTEXITCODE
    } finally { Pop-Location }

    $encerramentos.Add((Get-Date))
    Gravar-Log "O servidor encerrou (codigo $codigo). Reiniciando em $esperaSegundos s."
    Start-Sleep -Seconds $esperaSegundos
}
