# Eithra Vision - instala a tarefa do worker no Agendador de Tarefas do Windows.
#
# PARA IMPLANTACAO FUTURA. Este script NAO foi executado durante o Ciclo 02: ele
# fica pronto para a responsavel rodar quando for a hora da homologacao real.
# Nada de servico permanente e criado aqui - so uma tarefa do Agendador, que pode
# ser removida com remover_tarefa_worker.ps1.
#
# O que a tarefa faz: sobe o worker (manage.py vision_worker) no logon, reabre se
# ele cair (restart em caso de falha) e nao tem limite de tempo de execucao -
# o worker foi feito para ficar de pe. O intervalo entre rodadas e o proprio
# worker que controla (padrao: 600 s).
#
# Pre-requisitos conferidos por este script:
#   - rodar como Administrador (registrar tarefa exige elevacao);
#   - existir o .venv e o manage.py na pasta do projeto;
#   - existir o .env.local (a credencial do DVR vive la, nunca no Git).
#
# Uso (a partir de um PowerShell como Administrador):
#   powershell -ExecutionPolicy Bypass -File scripts\vision\instalar_tarefa_worker.ps1
#
# Decisao registrada: a tarefa roda no logon do usuario (AtLogOn), nao "sem
# usuario conectado". Ligar a opcao "executar sem usuario conectado" exigiria
# guardar a senha da conta na tarefa, o que nao combina com a regra do projeto de
# nao espalhar credenciais. Reavalie com a instalacao.

param(
    [string]$PastaProjeto = 'D:\github\eithra_v3',
    [string]$NomeTarefa = 'Eithra - Vision Worker'
)

$ErrorActionPreference = 'Stop'

# 1. Elevacao.
$identidade = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identidade)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error 'Rode este script em um PowerShell como Administrador.'
    exit 1
}

# 2. O projeto existe de verdade?
$python = Join-Path $PastaProjeto '.venv\Scripts\python.exe'
$manage = Join-Path $PastaProjeto 'manage.py'
$envLocal = Join-Path $PastaProjeto '.env.local'
foreach ($caminho in @($python, $manage, $envLocal)) {
    if (-not (Test-Path -LiteralPath $caminho)) {
        Write-Error "Nao encontrei: $caminho"
        exit 1
    }
}

# 3. A acao: subir o worker dentro da pasta do projeto.
$comando = "cd '$PastaProjeto'; & '$python' manage.py vision_worker"
$acao = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -Command `"$comando`"" `
    -WorkingDirectory $PastaProjeto

# 4. O gatilho: no logon (decisao acima).
$gatilho = New-ScheduledTaskTrigger -AtLogOn

# 5. As opcoes: reabre se cair, sem limite de tempo, não perde a vez por bateria.
$config = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero)
$config.Hidden = $true

# 6. Registra (ou atualiza) a tarefa.
if (Get-ScheduledTask -TaskName $NomeTarefa -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $NomeTarefa -Confirm:$false
}
Register-ScheduledTask -TaskName $NomeTarefa -Action $acao -Trigger $gatilho `
    -Settings $config -Description 'Worker do Eithra Vision (checagem das cameras).'

Write-Host "Tarefa '$NomeTarefa' registrada." -ForegroundColor Green
Write-Host 'Confira a saude depois de subir com: .\.venv\Scripts\python.exe manage.py vision_saude'
Write-Host 'Para remover: scripts\vision\remover_tarefa_worker.ps1'
