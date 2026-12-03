#Requires -Version 5.1
<#
.SYNOPSIS
    Mantem o tunel da Cloudflare levando o Eithra local ate a internet.

.DESCRIPTION
    Abre o tunel da Cloudflare que da ao Eithra um endereco na internet SEM abrir
    porta no roteador. Ha dois modos:

      - Quick Tunnel (padrao, sem dominio): a Cloudflare entrega de graca um
        endereco *.trycloudflare.com. Ele MUDA a cada reinicio, por isso o
        endereco em vigor fica gravado em logs\tunel_atual.txt, para consulta.
      - Tunel nomeado (opcional): se EITHRA_TUNEL_NOME estiver definida no
        .env.local, o script abre cloudflared tunnel run <nome> e o endereco
        passa a ser o dominio fixo roteado para esse tunel.

    A credencial de um tunel nomeado NAO vive no repositorio: fica em
    %USERPROFILE%\.cloudflared, como a propria Cloudflare grava. Nenhum valor e
    impresso.

    O servidor precisa estar de pe (scripts\iniciar_eithra.ps1) antes de o tunel
    servir alguma coisa: o tunel apenas leva ate ele. Se o tunel cair, este
    script o reabre apos 10 segundos.

.EXAMPLE
    .\scripts\iniciar_tunel.ps1
#>
$ErrorActionPreference = 'Stop'

$raiz = Split-Path -Parent $PSScriptRoot
$arquivoDeAmbiente = '.env.local'
$caminhoDoAmbiente = Join-Path $raiz $arquivoDeAmbiente
$pastaLogs = Join-Path $raiz 'logs'
$alvoLocal = 'http://127.0.0.1:8000'
$cloudflaredPadrao = 'C:\Program Files (x86)\cloudflared\cloudflared.exe'
$esperaReinicioSegundos = 10

if (-not (Test-Path -LiteralPath $pastaLogs)) {
    New-Item -ItemType Directory -Path $pastaLogs -Force | Out-Null
}

$data = Get-Date -Format 'yyyy-MM-dd'
$log = Join-Path $pastaLogs "tunel_$data.log"
$logSaida = Join-Path $pastaLogs "tunel_$data.out.log"
$arquivoDoEndereco = Join-Path $pastaLogs 'tunel_atual.txt'

Write-Host ''
Write-Host 'Eithra - tunel da Cloudflare' -ForegroundColor Cyan
Write-Host ''

# --- cloudflared ------------------------------------------------------------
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

# --- nome do tunel, se houver (opcional) ------------------------------------
$nome = ''
if (Test-Path -LiteralPath $caminhoDoAmbiente) {
    $linha = Get-Content -LiteralPath $caminhoDoAmbiente |
        Where-Object { $_ -match '^\s*EITHRA_TUNEL_NOME\s*=' } | Select-Object -First 1
    if ($linha) { $nome = ($linha -split '=', 2)[1].Trim().Trim('"') }
}

$processo = $null
try {
    if (-not [string]::IsNullOrWhiteSpace($nome)) {
        # Modo nomeado: endereco fixo roteado no DNS desse tunel.
        Write-Host "Tunel nomeado '$nome'. O endereco fixo e o dominio roteado para ele." -ForegroundColor Green
        while ($true) {
            & $exeTunel tunnel --no-autoupdate run $nome *>> $log
            Write-Host "O tunel nomeado encerrou. Reabrindo em $esperaReinicioSegundos s." -ForegroundColor Yellow
            Start-Sleep -Seconds $esperaReinicioSegundos
        }
    }

    # Modo padrao: Quick Tunnel, sem dominio. O endereco muda a cada reinicio.
    Write-Host 'Quick Tunnel: sem dominio, o endereco muda a cada reinicio.' -ForegroundColor Gray
    while ($true) {
        $processo = Start-Process -FilePath $exeTunel `
            -ArgumentList @('tunnel', '--url', $alvoLocal, '--no-autoupdate') `
            -RedirectStandardError $log -RedirectStandardOutput $logSaida `
            -NoNewWindow -PassThru

        $endereco = $null
        for ($tentativa = 0; $tentativa -lt 60 -and -not $endereco; $tentativa++) {
            Start-Sleep -Milliseconds 500
            $texto = ''
            foreach ($origem in @($log, $logSaida)) {
                if (Test-Path -LiteralPath $origem) {
                    $texto += (Get-Content -LiteralPath $origem -Raw -ErrorAction SilentlyContinue)
                }
            }
            $achado = [regex]::Match($texto, 'https://[A-Za-z0-9-]+\.trycloudflare\.com')
            if ($achado.Success) { $endereco = $achado.Value }
        }

        if ($endereco) {
            Set-Content -LiteralPath $arquivoDoEndereco -Value $endereco -Encoding UTF8
            Write-Host ''
            Write-Host '============================================================' -ForegroundColor Green
            Write-Host '  Eithra disponivel em:' -ForegroundColor Green
            Write-Host ''
            Write-Host "    $endereco" -ForegroundColor Green
            Write-Host ''
            Write-Host "  (guardado em $arquivoDoEndereco)" -ForegroundColor Gray
            Write-Host '============================================================' -ForegroundColor Green
        } else {
            Write-Host 'O tunel ainda nao entregou um endereco; veja o log em logs\.' -ForegroundColor Yellow
        }

        Wait-Process -Id $processo.Id -ErrorAction SilentlyContinue
        Write-Host "O tunel encerrou. Reabrindo em $esperaReinicioSegundos s." -ForegroundColor Yellow
        Start-Sleep -Seconds $esperaReinicioSegundos
    }
} finally {
    # Ao encerrar esta janela, o cloudflared filho nao fica orfao.
    if ($processo -and -not $processo.HasExited) {
        Stop-Process -Id $processo.Id -Force -ErrorAction SilentlyContinue
    }
}
