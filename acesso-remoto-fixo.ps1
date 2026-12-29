#Requires -Version 5.1
<#
.SYNOPSIS
    Sobe o Eithra para acesso remoto com tunel NOMEADO da Cloudflare (link fixo).

.DESCRIPTION
    Diferente do Quick Tunnel de acesso-remoto-seguro.ps1, que entrega um
    endereco novo a cada reinicio, o tunel NOMEADO tem um hostname que nao muda:
    e o que voce configurou uma vez em ~/.cloudflared/config.yml.

    Este script reaproveita a mesma base de seguranca do acesso remoto seguro:
    sobe o Eithra com o waitress (servidor de producao) em 127.0.0.1:8000,
    usando config.settings.remoto (depuracao SEMPRE desligada, host e CSRF
    restritos) e apenas quando o tunel nomeado ja existe. O servidor nunca
    escuta em 0.0.0.0: quem chega de fora passa pelo tunel.

    Os passos de CRIACAO do tunel (registrar o dominio, login, create, route dns
    e o config.yml) sao feitos UMA vez, a mao. Se ainda faltarem, o script
    imprime o roteiro e para, em vez de falhar em silencio.

    Nenhuma senha vive aqui. A credencial do banco fica em ".env.local", que nao
    e versionado; a conferencia le somente a PRESENCA das variaveis.

.EXAMPLE
    .\acesso-remoto-fixo.ps1

.EXAMPLE
    .\acesso-remoto-fixo.ps1 -Tunel eithra -Porta 8000
#>
param(
    [string]$Tunel = 'eithra',
    [int]$Porta = 8000
)

$ErrorActionPreference = 'Stop'

$raiz = $PSScriptRoot
$arquivoDeAmbiente = '.env.local'
$caminhoDoAmbiente = Join-Path $raiz $arquivoDeAmbiente
$python = Join-Path $raiz '.venv\Scripts\python.exe'
$cloudflaredPadrao = 'C:\Program Files (x86)\cloudflared\cloudflared.exe'
$pastaTunel = Join-Path $env:USERPROFILE '.cloudflared'
$arquivoConfig = Join-Path $pastaTunel 'config.yml'

Write-Host ''
Write-Host 'Eithra - acesso remoto com tunel FIXO (nomeado)' -ForegroundColor Cyan
Write-Host "Servidor: 127.0.0.1:$Porta (apenas local)   Ambiente: config.settings.remoto"
Write-Host ''

# --- Roteiro que aparece quando o tunel ainda nao existe ---------------------
$roteiro = @'
O tunel nomeado ainda nao esta pronto. Sao passos feitos UMA vez, a mao:

  1. Dominio gratuito (DigitalPlat FreeDomain)
     - Crie a conta em https://dash.domain.digitalplat.org/ e escolha um nome
       (ex.: eithra-rve.dpdns.org). Guarde o label.
     - No painel, conecte o DNS apontando para os NAMESERVERS da Cloudflare
       (os dois que a Cloudflare mostra ao adicionar o dominio, no passo 2).

  2. Cloudflare
     - Adicione o dominio eithra-rve.dpdns.org na sua conta Cloudflare (plano Free).
     - Copie os dois nameservers que a Cloudflare informa e cole-os no painel
       do DigitalPlat (delegacao de NS). Espere a Cloudflare marcar "active".

  3. Login e criacao do tunel (uma vez, nesta maquina)
     cloudflared tunnel login
     cloudflared tunnel create eithra
     cloudflared tunnel route dns eithra eithra.eithra-rve.dpdns.org

  4. Arquivo ~/.cloudflared/config.yml (troque o UUID e o hostname):
     tunnel: eithra
     credentials-file: C:\Users\<voce>\.cloudflared\<UUID>.json
     ingress:
       - hostname: eithra.eithra-rve.dpdns.org
         service: http://127.0.0.1:8000
       - service: http_status:404

  5. Em .env.local, autorize o host fixo no Django:
     DJANGO_ALLOWED_HOSTS=eithra.eithra-rve.dpdns.org
     DJANGO_CSRF_TRUSTED_ORIGINS=https://eithra.eithra-rve.dpdns.org

Depois disso, rode este script de novo.
'@

# --- 1. Python da venv -------------------------------------------------------
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host "Nao encontrei o Python da venv em: $python" -ForegroundColor Yellow
    Write-Host 'Crie a venv e instale as dependencias: pip install -r requirements.txt'
    exit 1
}

# --- 2. .env.local com as duas variaveis obrigatorias ------------------------
if (-not (Test-Path -LiteralPath $caminhoDoAmbiente)) {
    Write-Host "Nao encontrei o arquivo $arquivoDeAmbiente." -ForegroundColor Yellow
    Write-Host 'Copie .env.local.example para .env.local e preencha DATABASE_URL.'
    exit 1
}

$conteudo = Get-Content -LiteralPath $caminhoDoAmbiente -Raw
$temBanco = $conteudo -match '(?m)^\s*DATABASE_URL\s*=\s*\S'
$temChave = $conteudo -match '(?m)^\s*DJANGO_SECRET_KEY\s*=\s*\S'
if (-not $temBanco -or -not $temChave) {
    Write-Host 'Falta configuracao obrigatoria em .env.local:' -ForegroundColor Yellow
    if (-not $temBanco) { Write-Host '  - DATABASE_URL (conexao com o PostgreSQL)' }
    if (-not $temChave) { Write-Host '  - DJANGO_SECRET_KEY (o ambiente remoto nao usa a chave de desenvolvimento)' }
    Write-Host 'Nenhum valor foi impresso. Edite .env.local e rode de novo.'
    exit 1
}

# --- 3. cloudflared ----------------------------------------------------------
$exeTunel = $cloudflaredPadrao
if (-not (Test-Path -LiteralPath $exeTunel)) {
    $encontrado = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($encontrado) { $exeTunel = $encontrado.Source }
}
if (-not $exeTunel -or -not (Test-Path -LiteralPath $exeTunel)) {
    Write-Host 'Nao encontrei o cloudflared.' -ForegroundColor Yellow
    Write-Host 'Instale com: winget install --id Cloudflare.cloudflared'
    exit 1
}

# --- 4. O tunel nomeado existe? Se nao, ensina o caminho e para --------------
if (-not (Test-Path -LiteralPath $arquivoConfig)) {
    Write-Host "Nao encontrei o arquivo de configuracao: $arquivoConfig" -ForegroundColor Yellow
    Write-Host ''
    Write-Host $roteiro -ForegroundColor Gray
    exit 1
}

# O hostname fixo vem do proprio config.yml: e ele que o visitante abre.
$config = Get-Content -LiteralPath $arquivoConfig -Raw
$achado = [regex]::Match($config, 'hostname:\s*([A-Za-z0-9.-]+)')
$hostname = if ($achado.Success) { $achado.Groups[1].Value } else { '' }

# --- 5. Porta livre ----------------------------------------------------------
if (Get-NetTCPConnection -State Listen -LocalPort $Porta -ErrorAction SilentlyContinue) {
    Write-Host "A porta $Porta ja esta em uso." -ForegroundColor Yellow
    Write-Host 'Feche o que estiver nela (por exemplo, um runserver) e rode de novo.'
    exit 1
}

# --- 6. Ambiente do processo -------------------------------------------------
$env:EITHRA_ENV_FILE = $arquivoDeAmbiente
$env:DJANGO_SETTINGS_MODULE = 'config.settings.remoto'

# --- 7. Estaticos ------------------------------------------------------------
Write-Host 'Coletando os arquivos estaticos...' -ForegroundColor Gray
& $python manage.py collectstatic --noinput
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Falha ao coletar os estaticos. Nada foi iniciado.' -ForegroundColor Red
    exit 1
}

$jobTunel = $null
try {
    # --- 8. Tunel nomeado em segundo plano -------------------------------------
    Write-Host "Ligando o tunel nomeado '$Tunel'..." -ForegroundColor Gray
    $jobTunel = Start-Job -ScriptBlock {
        param($exe, $nome, $arquivo)
        & $exe tunnel --config $arquivo run $nome 2>&1
    } -ArgumentList $exeTunel, $Tunel, $arquivoConfig

    Start-Sleep -Seconds 3
    $saida = Receive-Job -Job $jobTunel -Keep
    if ($saida -match 'ERR|failed|error') {
        Write-Host 'O tunel reclamou. Ultimas linhas:' -ForegroundColor Red
        $saida | Select-Object -Last 20
        exit 1
    }

    Write-Host ''
    Write-Host '============================================================' -ForegroundColor Green
    if ($hostname) {
        Write-Host '  Eithra disponivel em (endereco FIXO):' -ForegroundColor Green
        Write-Host ''
        Write-Host "    https://$hostname" -ForegroundColor Green
    } else {
        Write-Host '  Eithra no ar pelo tunel nomeado.' -ForegroundColor Green
        Write-Host '  (Nao consegui ler o hostname no config.yml; confira o arquivo.)' -ForegroundColor Yellow
    }
    Write-Host ''
    Write-Host '============================================================' -ForegroundColor Green
    Write-Host 'Feche esta janela (Ctrl+C) para encerrar o servidor e o tunel.' -ForegroundColor Gray
    Write-Host 'O endereco continua o mesmo no proximo reinicio.' -ForegroundColor Gray
    Write-Host ''

    # --- 9. Servidor (waitress) em primeiro plano -----------------------------
    & $python -m waitress --listen=127.0.0.1:$Porta config.wsgi:application
}
finally {
    if ($jobTunel) {
        Stop-Job -Job $jobTunel -ErrorAction SilentlyContinue
        Remove-Job -Job $jobTunel -Force -ErrorAction SilentlyContinue
    }
    Write-Host ''
    Write-Host 'Acesso remoto encerrado.' -ForegroundColor Cyan
}
