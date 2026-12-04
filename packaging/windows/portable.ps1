<#
.SYNOPSIS
    Crea lo zip portable di MeshAI per Windows.

.DESCRIPTION
    Impacchetta i bundle PyInstaller (dist\MeshAI-Hub, dist\MeshAI-Node) in
    dist\MeshAI-<versione>-windows-<arch>-portable.zip, con un "Leggimi.txt"
    generato al volo (nessun file extra nel repository).

    Layout dello zip:
        MeshAI-<versione>-windows-x64\
            MeshAI-Hub.exe  _internal\...
            node\MeshAI-Node.exe  _internal\...
            Leggimi.txt

    Prerequisito: scripts\build_all.ps1 gia' eseguito (dist\ presente).
    Compatibile con Windows PowerShell 5.1+ e PowerShell 7+.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File packaging\windows\portable.ps1

.EXAMPLE
    pwsh -File packaging\windows\portable.ps1 -Version 0.2.0 -UpdateChecksums
#>
[CmdletBinding()]
param(
    # Versione dell'artefatto; se vuota si legge da meshai\__init__.py.
    [string]$Version = '',
    # Cartella dist alternativa (default: <repo>\dist).
    [string]$DistDir = '',
    # Aggiorna dist\SHA256SUMS con l'hash dello zip creato.
    [switch]$UpdateChecksums,
    # Sovrascrive uno zip gia' esistente.
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path

function Get-MeshAIVersion {
    param([Parameter(Mandatory = $true)][string]$Root)
    $init = Join-Path $Root 'meshai\__init__.py'
    if (-not (Test-Path -LiteralPath $init)) {
        throw "File non trovato: $init"
    }
    $match = Select-String -LiteralPath $init -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
    if (-not $match) {
        throw "Versione non trovata in $init"
    }
    return $match.Matches[0].Groups[1].Value
}

function Get-ByteSize {
    param([Parameter(Mandatory = $true)][string]$Path)
    $sum = (Get-ChildItem -LiteralPath $Path -Recurse -File | Measure-Object -Property Length -Sum).Sum
    if (-not $sum) { return 0 }
    return [int64]$sum
}

if (-not $Version) { $Version = Get-MeshAIVersion -Root $RepoRoot }
if ($Version -notmatch '^\d+\.\d+\.\d+') { throw "Versione non semver: '$Version'" }

if (-not $DistDir) { $DistDir = Join-Path $RepoRoot 'dist' }
$DistDir = (Resolve-Path -LiteralPath $DistDir -ErrorAction SilentlyContinue)
if (-not $DistDir) { throw "Cartella dist assente: esegui prima scripts\build_all.ps1" }
$DistDir = $DistDir.Path

$hubDir = Join-Path $DistDir 'MeshAI-Hub'
$nodeDir = Join-Path $DistDir 'MeshAI-Node'
if (-not (Test-Path -LiteralPath $hubDir)) {
    throw "Manca ${hubDir}: esegui prima scripts\build_all.ps1"
}

# x64 e' l'unica architettura Windows supportata nell'MVP (cap. 14.1).
$arch = 'x64'
$name = "MeshAI-$Version-windows-$arch"
$stagingRoot = Join-Path $RepoRoot 'build\portable'
$stage = Join-Path $stagingRoot $name
$zip = Join-Path $DistDir "$name-portable.zip"

if (Test-Path -LiteralPath $zip) {
    if (-not $Force) { throw "Esiste gia' $zip (usa -Force per sovrascrivere)" }
    Remove-Item -LiteralPath $zip -Force
}
if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
New-Item -ItemType Directory -Path $stage -Force | Out-Null

Write-Host "==> copia hub in $stage"
Copy-Item -Path (Join-Path $hubDir '*') -Destination $stage -Recurse -Force

if (Test-Path -LiteralPath $nodeDir) {
    Write-Host "==> copia nodo in $stage\node"
    $stageNode = Join-Path $stage 'node'
    New-Item -ItemType Directory -Path $stageNode -Force | Out-Null
    Copy-Item -Path (Join-Path $nodeDir '*') -Destination $stageNode -Recurse -Force
}
else {
    Write-Host "!! nodo non trovato ($nodeDir): lo zip conterra' solo il hub"
}

$readme = @"
MeshAI $Version - versione portable per Windows ($arch)
=========================================================

Avvio
-----
1. Doppio clic su MeshAI-Hub.exe (nessuna installazione, nessun admin).
2. Il hub apre la GUI nel browser su http://127.0.0.1:8788
3. Per aggiungere un altro PC: MeshAI-Hub.exe mostra il codice di
   accoppiamento; sul secondo PC usa node\MeshAI-Node.exe.

Dove stanno i dati
------------------
Config     %APPDATA%\MeshAI\config.toml
Dati/DB    %LOCALAPPDATA%\MeshAI\
Modelli    %USERPROFILE%\MeshAI\models  (modificabile in Impostazioni)
Log        %LOCALAPPDATA%\MeshAI\logs\

Disinstallazione
----------------
Elimina questa cartella. I dati in AppData e i modelli NON vengono toccati:
cancellali a mano solo se non ti servono.

Note
----
- Build non firmata: SmartScreen puo' chiedere una conferma al primo avvio.
- Nessuna telemetria, nessun account, nessun contatto con Internet in
  modalita' lan.
"@
# newline CRLF per Notepad
$readme = $readme -replace "`r?`n", "`r`n"
[System.IO.File]::WriteAllText(
    (Join-Path $stage 'Leggimi.txt'),
    $readme,
    (New-Object System.Text.UTF8Encoding($false))
)

Write-Host "==> compressione in $zip"
Compress-Archive -Path $stage -DestinationPath $zip -CompressionLevel Optimal -Force

$hash = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash.ToLower()
$sizeMb = [math]::Round((Get-Item -LiteralPath $zip).Length / 1MB, 1)

if ($UpdateChecksums) {
    $sumsPath = Join-Path $DistDir 'SHA256SUMS'
    $lines = @()
    if (Test-Path -LiteralPath $sumsPath) {
        $lines = @(Get-Content -LiteralPath $sumsPath |
            Where-Object { $_ -and ($_ -notmatch [regex]::Escape((Split-Path -Leaf $zip))) })
    }
    $lines += "$hash  $(Split-Path -Leaf $zip)"
    [System.IO.File]::WriteAllLines($sumsPath, $lines, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "==> aggiornato $sumsPath"
}

Write-Host ''
Write-Host "Portable pronto: $zip"
Write-Host ("  dimensione {0} MB - contenuto {1:N1} MB - sha256 {2}" -f $sizeMb, ((Get-ByteSize -Path $stage) / 1MB), $hash)
Write-Host "  verifica: Get-FileHash -Algorithm SHA256 '$zip'"
