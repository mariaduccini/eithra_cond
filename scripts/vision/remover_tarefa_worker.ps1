# Eithra Vision - remove a tarefa do worker do Agendador de Tarefas do Windows.
#
# E o rollback de instalar_tarefa_worker.ps1: apaga a tarefa do Agendador e para
# o worker. Nao mexe em arquivo do projeto nem no banco.
#
# Uso (a partir de um PowerShell como Administrador):
#   powershell -ExecutionPolicy Bypass -File scripts\vision\remover_tarefa_worker.ps1

param(
    [string]$NomeTarefa = 'Eithra - Vision Worker'
)

$ErrorActionPreference = 'Stop'

$identidade = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = New-Object Security.Principal.WindowsPrincipal($identidade)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Error 'Rode este script em um PowerShell como Administrador.'
    exit 1
}

$tarefa = Get-ScheduledTask -TaskName $NomeTarefa -ErrorAction SilentlyContinue
if (-not $tarefa) {
    Write-Host "A tarefa '$NomeTarefa' nao existe. Nada a remover." -ForegroundColor Yellow
    exit 0
}

Stop-ScheduledTask -TaskName $NomeTarefa -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $NomeTarefa -Confirm:$false
Write-Host "Tarefa '$NomeTarefa' removida." -ForegroundColor Green
