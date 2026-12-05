#Requires -Version 5.1
<#
.SYNOPSIS
    Registra de uma vez todas as tarefas do Eithra no Agendador do Windows.

.DESCRIPTION
    Cria (ou atualiza) as tarefas que mantem o Eithra no ar e fazem a rotina do
    dia sem ninguem lembrar:

      - Eithra - Servidor          ao fazer logon  -> scripts\iniciar_eithra.ps1
      - Eithra - Tunel             ao fazer logon  -> scripts\iniciar_tunel.ps1
      - Eithra - Backup            02:00           -> scripts\backup.ps1
      - Eithra - Inspetor          03:00           -> manage.py inspecionar_predio
      - Eithra - Verificar backup  04:00 (domingo) -> manage.py verificar_backup
      - Eithra - Preventivas       05:00           -> manage.py gerar_programadas
      - Eithra - Resumo da manhã   07:00           -> manage.py enviar_resumo_da_manha
      - Eithra - Fotos pendentes   a cada 30 min   -> manage.py ler_fotos_pendentes

    As duas tarefas de logon (servidor e tunel) reiniciam sozinhas a cada 5
    minutos se falharem, no maximo 3 vezes. As demais usam "iniciar quando
    disponivel": se o computador estiver desligado na hora marcada, rodam
    quando ele voltar.

    O script e idempotente: usa Register-ScheduledTask -Force, de modo que
    rodar duas vezes nao duplica nada - apenas regrava as mesmas tarefas.

    A opcao "Executar mesmo sem o usuario estar conectado" fica DESLIGADA:
    liga-la exigiria guardar a senha da conta na tarefa, o que contraria a regra
    do projeto de nao espalhar credencial. Nenhuma senha vive aqui.

.EXAMPLE
    .\scripts\registrar_tarefas.ps1
#>
$ErrorActionPreference = 'Stop'

# Quantas tarefas deixaram de ser registradas (falta de privilegio, por ex.).
$falhas = 0

$raiz = Split-Path -Parent $PSScriptRoot
$python = Join-Path $raiz '.venv\Scripts\python.exe'
$scriptServidor = Join-Path $raiz 'scripts\iniciar_eithra.ps1'
$scriptTunel = Join-Path $raiz 'scripts\iniciar_tunel.ps1'
$scriptBackup = Join-Path $raiz 'scripts\backup.ps1'

Write-Host ''
Write-Host 'Eithra - registro das tarefas do Agendador' -ForegroundColor Cyan
Write-Host ''


function Registrar-Tarefa {
    param(
        [string]$Nome,
        [string]$Argumentos,
        [object]$Gatilho,
        [object]$Configuracao
    )
    $acao = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $Argumentos
    $principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
    try {
        Register-ScheduledTask -TaskName $Nome -Action $acao -Trigger $Gatilho `
            -Settings $Configuracao -Principal $principal -Force -ErrorAction Stop | Out-Null
        Write-Host "  - $Nome registrada." -ForegroundColor Green
    } catch {
        Write-Host "  - $Nome NAO registrada: $($_.Exception.Message)" -ForegroundColor Red
        $script:falhas++
    }
}


function ArgumentoPython {
    param([string]$Comando)
    return '-NoProfile -ExecutionPolicy Bypass -Command "cd ''{0}''; .\.venv\Scripts\python.exe manage.py {1}"' -f $raiz, $Comando
}


function ComandoExiste {
    param([string]$Nome)
    Push-Location $raiz
    try {
        & $python manage.py help $Nome *> $null
        return ($LASTEXITCODE -eq 0)
    } finally { Pop-Location }
}


# --- Configuracoes reutilizadas ---------------------------------------------
$configDiaria = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$configContinua = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 5)
$gatilhoLogon = New-ScheduledTaskTrigger -AtLogOn

# --- Servidor e tunel: sobem junto com o computador --------------------------
Registrar-Tarefa -Nome 'Eithra - Servidor' `
    -Argumentos ('-NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $scriptServidor) `
    -Gatilho $gatilhoLogon -Configuracao $configContinua

Registrar-Tarefa -Nome 'Eithra - Tunel' `
    -Argumentos ('-NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $scriptTunel) `
    -Gatilho $gatilhoLogon -Configuracao $configContinua

# --- Backup do banco e dos arquivos -----------------------------------------
Registrar-Tarefa -Nome 'Eithra - Backup' `
    -Argumentos ('-NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $scriptBackup) `
    -Gatilho (New-ScheduledTaskTrigger -Daily -At '02:00') -Configuracao $configDiaria

# --- Inspetor do predio ------------------------------------------------------
Registrar-Tarefa -Nome 'Eithra - Inspetor' `
    -Argumentos (ArgumentoPython -Comando 'inspecionar_predio') `
    -Gatilho (New-ScheduledTaskTrigger -Daily -At '03:00') -Configuracao $configDiaria

# --- Verificacao do backup (domingo) ----------------------------------------
Registrar-Tarefa -Nome 'Eithra - Verificar backup' `
    -Argumentos (ArgumentoPython -Comando 'verificar_backup') `
    -Gatilho (New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At '04:00') -Configuracao $configDiaria

# --- Preventivas e rotinas do dia -------------------------------------------
Registrar-Tarefa -Nome 'Eithra - Preventivas' `
    -Argumentos (ArgumentoPython -Comando 'gerar_programadas') `
    -Gatilho (New-ScheduledTaskTrigger -Daily -At '05:00') -Configuracao $configDiaria

# --- Resumo da manha para a sindica e a supervisao --------------------------
Registrar-Tarefa -Nome 'Eithra - Resumo da manhã' `
    -Argumentos (ArgumentoPython -Comando 'enviar_resumo_da_manha') `
    -Gatilho (New-ScheduledTaskTrigger -Daily -At '07:00') -Configuracao $configDiaria

# --- Leitura das fotos pendentes (a cada 30 minutos) ------------------------
if (ComandoExiste -Nome 'ler_fotos_pendentes') {
    $gatilhoMeiaHora = New-ScheduledTaskTrigger -Once -At '00:00' `
        -RepetitionInterval (New-TimeSpan -Minutes 30) `
        -RepetitionDuration (New-TimeSpan -Days 3650)
    Registrar-Tarefa -Nome 'Eithra - Fotos pendentes' `
        -Argumentos (ArgumentoPython -Comando 'ler_fotos_pendentes') `
        -Gatilho $gatilhoMeiaHora -Configuracao $configDiaria
} else {
    Write-Host '  - Eithra - Fotos pendentes: comando ler_fotos_pendentes nao existe; tarefa nao registrada.' -ForegroundColor Yellow
}

Write-Host ''
if ($falhas -gt 0) {
    Write-Host "Falharam $falhas tarefa(s). Abra o PowerShell como Administrador e rode de novo." -ForegroundColor Red
    exit 1
}
Write-Host 'Tarefas registradas. Veja o passo a passo em docs\colocar_no_ar.md.' -ForegroundColor Cyan
Write-Host 'As tarefas rodam so com a sessao aberta; nenhuma senha foi guardada.' -ForegroundColor Gray
