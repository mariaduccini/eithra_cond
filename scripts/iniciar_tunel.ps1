#Requires -Version 5.1
<#
.SYNOPSIS
    Mantem o tunel fixo (nomeado) da Cloudflare apontando para o Eithra local.

.DESCRIPTION
    Abre o tunel NOMEADO da Cloudflare, que da ao Eithra um endereco estavel sem
    abrir porta no roteador. O nome do tunel vem de EITHRA_TUNEL_NOME, lido de
    ".env.local" (que nao e versionado).

    A credencial do tunel NAO vive no repositorio nem neste arquivo: ela fica em
    %USERPROFILE%\.cloudflared, como a propria Cloudflare grava, e e o
    "cloudflared tunnel run" que a encontra pelo nome. Nenhum valor e impresso.

    Sem EITHRA_TUNEL_NOME declarada, este script para e mostra o passo a passo
    do docs\colocar_no_ar.md: sem o nome, nao ha tunel a abrir.

    O servidor local precisa estar de pe (scripts\iniciar_eithra.ps1) antes de
    o tunel servir alguma coisa: o tunel apenas leva ate ele.

.EXAMPLE
    .\scripts\iniciar_tunel.ps1
#>
$ErrorActionPreference = 'Stop'

$raiz = Split-Path -Parent $PSScriptRoot
$arquivoDeAmbiente = '.env.local'
$caminhoDoAmbiente = Join-Path $raiz $arquivoDeAmbiente
$documento = Join-Path $raiz 'docs\colocar_no_ar.md'
$cloudflaredPadrao = 'C:\Program Files (x86)\cloudflared\cloudflared.exe'

Write-Host ''
Write-Host 'Eithra - tunel fixo da Cloudflare' -ForegroundColor Cyan
Write-Host ''

if (-not (Test-Path -LiteralPath $caminhoDoAmbiente)) {
    Write-Host "Nao encontrei o arquivo $arquivoDeAmbiente." -ForegroundColor Yellow
    Write-Host "Copie .env.local.example para .env.local e siga $documento."
    exit 1
}

# O nome do tunel vem so do arquivo de ambiente; nenhum valor e impresso.
$linha = Get-Content -LiteralPath $caminhoDoAmbiente |
    Where-Object { $_ -match '^\s*EITHRA_TUNEL_NOME\s*=' } | Select-Object -First 1
$nome = ''
if ($linha) { $nome = ($linha -split '=', 2)[1].Trim().Trim('"') }

if ([string]::IsNullOrWhiteSpace($nome)) {
    Write-Host 'EITHRA_TUNEL_NOME nao esta definida em .env.local.' -ForegroundColor Yellow
    Write-Host ''
    Write-Host 'O passo a passo para criar o tunel fixo esta em:' -ForegroundColor Gray
    Write-Host "    $documento"
    Write-Host ''
    Write-Host 'Em resumo:' -ForegroundColor Gray
    Write-Host '  1. Crie a conta na Cloudflare e ajuste o "cloudflared tunnel login".' -ForegroundColor Gray
    Write-Host '  2. Crie o tunel nomeado: cloudflared tunnel create eithra' -ForegroundColor Gray
    Write-Host '  3. Aponte o DNS: cloudflared tunnel route dns eithra eithra.SeuDominio' -ForegroundColor Gray
    Write-Host '  4. Escreva em .env.local: EITHRA_TUNEL_NOME=eithra' -ForegroundColor Gray
    Write-Host '  5. Rode de novo este script.' -ForegroundColor Gray
    exit 1
}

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

Write-Host "Abrindo o tunel '$nome'..." -ForegroundColor Gray
Write-Host 'Feche esta janela (Ctrl+C) para encerrar o tunel.' -ForegroundColor Gray
Write-Host ''

# O servidor continua sendo o scripts\iniciar_eithra.ps1; aqui apenas se abre a
# porta de entrada. O endereco fixo e o que estiver roteado para este tunel.
& $exeTunel tunnel --no-autoupdate run $nome
