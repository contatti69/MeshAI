<#
.SYNOPSIS
    Build PyInstaller di MeshAI per Windows (hub + nodo), archivio e checksum.

.DESCRIPTION
    Esegue in ordine:
      1. scripts\release_check.py (se non si passa -SkipCheck);
      2. PyInstaller one-folder per hub e nodo (hub.spec, node.spec);
      3. PyInstaller one-file per l'eseguibile unico (portable.spec): è la
         variante manuale della release, un solo .exe senza Python né cartelle;
      4. archivio zip dei bundle in dist\ (se non si passa -NoArchive);
      5. dist\SHA256SUMS con l'hash di ogni artefatto.

    Output tipico:
      dist\MeshAI-Hub\                             bundle hub
      dist\MeshAI-Node\                            bundle nodo
      dist\MeshAI-Hub-<ver>-windows-x64.zip        archivio del bundle
      dist\MeshAI-Node-<ver>-windows-x64.zip
      dist\MeshAI-<ver>-windows-x64-standalone.exe eseguibile unico (manuale)
      dist\SHA256SUMS

    L'installer (packaging\windows\installer.iss) e lo zip portable
    (packaging\windows\portable.ps1) usano i bundle in dist\.
    Compatibile con Windows PowerShell 5.1+ e PowerShell 7+.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build_all.ps1

.EXAMPLE
    pwsh -File scripts\build_all.ps1 -Clean -SkipCheck
#>
[CmdletBinding()]
param(
    # Versione degli archivi; default: meshai\__init__.py.
    [string]$Version = '',
    # Interprete Python (default: python, poi py -3).
    [string]$Python = '',
    # Rimuove build\ e dist\ prima di iniziare.
    [switch]$Clean,
    [switch]$SkipHub,
    [switch]$SkipNode,
    [switch]$SkipStandalone,
    [switch]$SkipCheck,
    [switch]$NoArchive
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
Set-Location -LiteralPath $RepoRoot

function Get-MeshAIVersion {
    param([Parameter(Mandatory = $true)][string]$Root)
    $init = Join-Path $Root 'meshai\__init__.py'
    if (-not (Test-Path -LiteralPath $init)) { throw "File non trovato: $init" }
    $match = Select-String -LiteralPath $init -Pattern '__version__\s*=\s*"([^"]+)"' | Select-Object -First 1
    if (-not $match) { throw "Versione non trovata in $init" }
    return $match.Matches[0].Groups[1].Value
}

function Write-Checksums {
    param([Parameter(Mandatory = $true)][string]$DistDir)
    $files = @(Get-ChildItem -LiteralPath $DistDir -File |
        Where-Object { $_.Name -ne 'SHA256SUMS' } | Sort-Object Name)
    if ($files.Count -eq 0) {
        Write-Host '!! nessun artefatto in dist\: SHA256SUMS non creato'
        return
    }
    $lines = foreach ($file in $files) {
        $hash = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLower()
        "$hash  $($file.Name)"
    }
    $path = Join-Path $DistDir 'SHA256SUMS'
    # UTF8 senza BOM: leggibile da sha256sum/Get-FileHash su ogni OS.
    [System.IO.File]::WriteAllLines($path, $lines, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "==> checksum: $path ($($files.Count) file)"
}

# --- contesto ---------------------------------------------------------------
$Version = if ($Version) { $Version } else { Get-MeshAIVersion -Root $RepoRoot }
if ($Version -notmatch '^\d+\.\d+\.\d+') { throw "Versione non semver: '$Version'" }

$pyExe = 'python'
$pyPrefix = @()
if ($Python) {
    $pyExe = if (Test-Path -LiteralPath $Python) { (Resolve-Path -LiteralPath $Python).Path } else { $Python }
}
elseif (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { $pyExe = 'py'; $pyPrefix = @('-3') }
    else { throw 'Python non trovato: installa Python 3.11+ oppure passa -Python <percorso>' }
}

# x64 e' l'unica architettura Windows dell'MVP (cap. 14.1).
$PlatformTag = 'windows-x64'

Write-Host "==> MeshAI $Version - $PlatformTag - $RepoRoot"

if ($Clean) {
    Write-Host '==> pulizia build\ e dist\'
    foreach ($dir in @('build', 'dist')) {
        $full = Join-Path $RepoRoot $dir
        if (Test-Path -LiteralPath $full) { Remove-Item -LiteralPath $full -Recurse -Force }
    }
}

function Invoke-Native {
    # Esegue un comando esterno senza trasformare lo stderr in errore terminante.
    # PyInstaller scrive avvisi su stderr (es. "Hidden import tzdata not found"):
    # con $ErrorActionPreference = 'Stop' e lo stderr rediretto (CI, log su file)
    # PowerShell li convertirebbe in errori e la build fallirebbe anche con exit
    # code 0. Conta solo l'exit code del processo.
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [string]$Label = ''
    )
    $previous = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $FilePath @Arguments 2>&1 | ForEach-Object {
            if ($_ -is [System.Management.Automation.ErrorRecord]) {
                Write-Host ("{0}" -f $_) -ForegroundColor DarkYellow
            }
            else {
                Write-Host ("{0}" -f $_)
            }
        }
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $previous
    }
    if ($code -ne 0) {
        if ($Label) { throw "comando fallito (exit ${code}): $Label" }
        throw "comando fallito (exit ${code}): $FilePath"
    }
}

Write-Host "==> verifica toolchain Python"
Invoke-Native -FilePath $pyExe -Arguments ($pyPrefix + @(
    '-c', "import PyInstaller, sys; print('PyInstaller', PyInstaller.__version__, '| Python', sys.version.split()[0])"
)) -Label 'verifica PyInstaller (pip install -e ".[dev]")'

if (-not $SkipCheck) {
    Write-Host '==> release_check.py'
    Invoke-Native -FilePath $pyExe -Arguments ($pyPrefix + @(
        (Join-Path $RepoRoot 'scripts\release_check.py')
    )) -Label 'release_check.py (usa -SkipCheck per ignorare)'
}

function Invoke-Spec {
    param(
        [Parameter(Mandatory = $true)][string]$Spec,
        [Parameter(Mandatory = $true)][string]$Label
    )
    if (-not (Test-Path -LiteralPath $Spec)) { throw "Spec non trovato: $Spec" }
    Write-Host "==> PyInstaller: $Label"
    Invoke-Native -FilePath $pyExe -Arguments ($pyPrefix + @(
        '-m', 'PyInstaller', '--clean', '--noconfirm', '--log-level', 'INFO', $Spec
    )) -Label "PyInstaller $Label"
}

$specDir = Join-Path $RepoRoot 'packaging\pyinstaller'
if (-not $SkipHub)  { Invoke-Spec -Spec (Join-Path $specDir 'hub.spec')  -Label 'MeshAI-Hub' }
if (-not $SkipNode) { Invoke-Spec -Spec (Join-Path $specDir 'node.spec') -Label 'MeshAI-Node' }

$dist = Join-Path $RepoRoot 'dist'
if (-not (Test-Path -LiteralPath $dist)) { New-Item -ItemType Directory -Path $dist -Force | Out-Null }

# --- eseguibile unico (variante manuale della release) ----------------------
# portable.spec produce dist\MeshAI.exe (o dist\MeshAI su POSIX): un solo file
# con interprete, dipendenze e GUI, senza installazione. Qui lo rinomina con la
# versione e la piattaforma, così l'artefatto è pronto per la release.
if (-not $SkipStandalone) {
    Invoke-Spec -Spec (Join-Path $specDir 'portable.spec') -Label 'MeshAI (eseguibile unico)'
    $built = Join-Path $dist 'MeshAI.exe'
    $extension = '.exe'
    if (-not (Test-Path -LiteralPath $built)) {
        $built = Join-Path $dist 'MeshAI'
        $extension = ''
    }
    if (Test-Path -LiteralPath $built) {
        $standalone = Join-Path $dist ("MeshAI-{0}-{1}-standalone{2}" -f $Version, $PlatformTag, $extension)
        if (Test-Path -LiteralPath $standalone) { Remove-Item -LiteralPath $standalone -Force }
        Move-Item -LiteralPath $built -Destination $standalone
        $sizeMb = [math]::Round((Get-Item -LiteralPath $standalone).Length / 1MB, 1)
        Write-Host "==> eseguibile unico: $standalone ($sizeMb MB)"
    }
    else {
        Write-Host '!! eseguibile unico non trovato: build PyInstaller incompleta'
    }
}

if (-not $NoArchive) {
    foreach ($bundle in @('MeshAI-Hub', 'MeshAI-Node')) {
        $source = Join-Path $dist $bundle
        if (-not (Test-Path -LiteralPath $source)) {
            Write-Host "!! bundle assente, salto l'archivio: $source"
            continue
        }
        $zip = Join-Path $dist ("{0}-{1}-{2}.zip" -f $bundle, $Version, $PlatformTag)
        if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
        Write-Host "==> archivio: $zip"
        Compress-Archive -Path $source -DestinationPath $zip -CompressionLevel Optimal
    }
}

Write-Checksums -DistDir $dist

Write-Host ''
Write-Host "Build completata: MeshAI $Version ($PlatformTag)"
Write-Host "  bundle    : dist\MeshAI-Hub, dist\MeshAI-Node"
Write-Host "  standalone: dist\MeshAI-$Version-$PlatformTag-standalone.exe (eseguibile unico)"
Write-Host "  checksum  : dist\SHA256SUMS"
Write-Host '  installer : packaging\windows\installer.iss (ISCC)'
Write-Host '  portable  : packaging\windows\portable.ps1'
