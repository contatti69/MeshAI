<#
.SYNOPSIS
    Registra/rimuove il servizio di MeshAI per l'utente corrente su Windows.

.DESCRIPTION
    Usa il **Task Scheduler** all'accesso (cap. 11.3 / 14.2): la GUI resta un
    app per utente, quindi niente servizi di sistema che girano come SYSTEM.
    Il task lancia il binario del nodo (``MeshAI-Node.exe``) oppure la CLI
    (``meshai node``) come fa ``meshai service install --role node``
    (meshai/platform/services.py): stesso nome task, stesso principio.

    Azioni:
      install     registra il task (idempotente, -Force)
      uninstall   ferma e rimuove il task (idempotente)
      status      mostra stato/ultima esecuzione; exit 1 se non registrato

    I nomi dei task ("MeshAI-node" / "MeshAI-hub") sono quelli generati
    dall'app (``windows_task_name``): non vanno cambiati, altrimenti la
    disinstallazione e il comando `meshai service` non si trovano piu'.

    Exit code: 0 = ok, 1 = errore (binario mancante, task assente, permessi).

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File service.ps1 install `
        -Role node -Exe "C:\...\MeshAI-Node.exe"

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File service.ps1 status -Role hub
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('install', 'uninstall', 'status')]
    [string]$Action = 'status',

    [ValidateSet('node', 'hub')]
    [string]$Role = 'node',

    # Percorso dell'eseguibile (default: ricerca nei percorsi di installazione
    # per utente e poi nel dist\ del repo per le build di sviluppo).
    [string]$Exe = '',

    # Argomenti del task; se vuoto si deducono dal tipo di eseguibile.
    [string]$Arguments = '',

    # Aggiunge --hidden all'argomento (solo se l'eseguibile lo supporta).
    [switch]$Hidden
)

$ErrorActionPreference = 'Stop'

$taskName = if ($Role -eq 'node') { 'MeshAI-node' } else { 'MeshAI-hub' }
$exeName = if ($Role -eq 'node') { 'MeshAI-Node.exe' } else { 'MeshAI-Hub.exe' }
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
# Identita' completa ("DOMINIO\utente" o "PC\utente"): il solo $env:USERNAME
# non basta per il Task Scheduler su macchine jointe a un dominio.
$currentUser = try { [System.Security.Principal.WindowsIdentity]::GetCurrent().Name } catch { $env:USERNAME }

function Find-MeshAIExe {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Root,
        [string]$Explicit = ''
    )

    if ($Explicit) {
        if (Test-Path -LiteralPath $Explicit) { return (Resolve-Path -LiteralPath $Explicit).Path }
        throw "Eseguibile non trovato: $Explicit"
    }

    $sub = if ($Name -like '*-Node.exe') { 'node' } else { '' }
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\MeshAI\$sub\$Name"),
        (Join-Path $env:ProgramFiles "MeshAI\$sub\$Name"),
        (Join-Path $Root "dist\MeshAI-$(if ($sub) { 'Node' } else { 'Hub' })\$Name")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }
    throw "Non trovo $Name. Passa -Exe <percorso> (build: scripts\build_all.ps1)."
}

function Get-TaskArguments {
    param(
        [Parameter(Mandatory = $true)][string]$ExePath,
        [Parameter(Mandatory = $true)][string]$Role
    )

    $leaf = Split-Path -Leaf $ExePath
    # Il bundle del nodo (meshai/node_main.py) legge da se' --hub/--code e non
    # ha altri flag: nessun argomento, come il comando generato dall'app.
    if ($leaf -eq 'MeshAI-Node.exe') { return '' }
    if ($leaf -eq 'MeshAI-Hub.exe') { return '' }
    # CLI installata (pip/deb): sottocomandi reali di `meshai` (cap. 10.2).
    if ($Role -eq 'node') { return 'node' }
    return 'start --no-browser'
}

$lockFile = Join-Path ([System.IO.Path]::GetTempPath()) "meshai-service-$taskName.lock"
if (Test-Path -LiteralPath $lockFile) {
    $age = (Get-Date) - (Get-Item -LiteralPath $lockFile).LastWriteTime
    if ($age.TotalSeconds -lt 30) {
        Write-Host "!! un'altra istanza sta lavorando su ${taskName}: attendi e riprova"
        exit 1
    }
}
Set-Content -LiteralPath $lockFile -Value (Get-Date).ToString('o') -Encoding ASCII

try {
    switch ($Action) {
        'install' {
            $exePath = Find-MeshAIExe -Name $exeName -Root $repoRoot -Explicit $Exe
            if (-not $Arguments) { $Arguments = Get-TaskArguments -ExePath $exePath -Role $Role }
            if ($Hidden) { $Arguments = ("$Arguments --hidden").Trim() }

            $workDir = Split-Path -Parent $exePath
            Write-Host "==> registra task '$taskName'"
            Write-Host "    exe:  $exePath"
            Write-Host "    args: '$Arguments'"

            $action = New-ScheduledTaskAction -Execute $exePath -Argument $Arguments -WorkingDirectory $workDir
            $trigger = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
            $settings = New-ScheduledTaskSettingsSet `
                -AllowStartIfOnBatteries `
                -DontStopIfGoingOnBatteries `
                -StartWhenAvailable `
                -RestartCount 3 `
                -RestartInterval (New-TimeSpan -Minutes 1) `
                -ExecutionTimeLimit (New-TimeSpan -Days 3650) `
                -MultipleInstances IgnoreNew
            $principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Limited

            Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
                -Settings $settings -Principal $principal -Force `
                -Description "MeshAI $Role - avvio all'accesso (hub/nodo locale, nessun servizio di sistema)" | Out-Null

            Write-Host "==> OK: $taskName registrato (parte al prossimo accesso)"
            Write-Host "    avvio immediato: Start-ScheduledTask -TaskName '$taskName'"
        }

        'uninstall' {
            $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
            if (-not $task) {
                Write-Host "==> $taskName non registrato: nulla da fare"
                exit 0
            }
            Write-Host "==> ferma e rimuove '$taskName'"
            Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
            Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
            Write-Host "==> OK: $taskName rimosso (dati e modelli restano)"
        }

        'status' {
            $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
            if (-not $task) {
                Write-Host "$taskName : non registrato"
                exit 1
            }
            $info = Get-ScheduledTaskInfo -TaskName $taskName
            $action0 = $task.Actions | Select-Object -First 1
            Write-Host "$taskName : $($task.State)"
            Write-Host "  exe     : $($action0.Execute)"
            Write-Host "  args    : $($action0.Arguments)"
            Write-Host "  ultima  : $($info.LastRunTime) (codice $($info.LastTaskResult))"
            Write-Host "  prossima: $($info.NextRunTime)"
            if ($task.State -eq 'Disabled') { exit 1 }
        }
    }
}
catch {
    Write-Host "!! errore: $($_.Exception.Message)"
    Write-Host "   suggerimento: esegui come utente normale (niente admin) e verifica il percorso dell'eseguibile"
    exit 1
}
finally {
    Remove-Item -LiteralPath $lockFile -Force -ErrorAction SilentlyContinue
}

exit 0
