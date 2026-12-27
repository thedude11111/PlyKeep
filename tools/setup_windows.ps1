#Requires -Version 5.1
<#
.SYNOPSIS
Install PlyKeep into this project's private Python environment.
.EXAMPLE
.\tools\setup_windows.ps1
.EXAMPLE
.\tools\setup_windows.ps1 -Stockfish
.EXAMPLE
.\tools\setup_windows.ps1 -Stockfish -ArchivePath 'C:\Downloads\stockfish-windows-x86-64-universal.zip'
#>
[CmdletBinding()]
param(
    [switch]$Stockfish,
    [string]$ArchivePath
)

$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'This installer requires Windows.' }
$root = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $root '.venv'
$python = Join-Path $venv 'Scripts\python.exe'
$requirements = Join-Path $root 'requirements.txt'
$phoneRequirements = Join-Path $root 'deploy\requirements-phone.txt'
# Piped Windows output otherwise uses the ANSI code page. An unrepresentable
# folder name can make pip abort while rendering its installation progress.
$pythonOptions = @('-I','-X','utf8')

if ($PSBoundParameters.ContainsKey('ArchivePath')) {
    if (-not $Stockfish) { throw 'Use -Stockfish with -ArchivePath.' }
    if ([string]::IsNullOrWhiteSpace($ArchivePath) -or
        -not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) {
        throw 'The supplied Stockfish archive must be a local ZIP file.'
    }
    $ArchivePath = (Get-Item -LiteralPath $ArchivePath).FullName
}
if ($Stockfish) {
    $arch = $env:PROCESSOR_ARCHITEW6432
    if (-not $arch) { $arch = $env:PROCESSOR_ARCHITECTURE }
    if ($arch -ne 'AMD64') {
        throw 'The optional Stockfish package requires x64 Windows. Run again without -Stockfish.'
    }
}

function Find-LedgerPython {
    # Only use installed interpreters. Listing avoids prompting for new downloads.
    $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($launcher) {
        $installed = & $launcher.Source -0p
        foreach ($minor in 13, 14, 12, 11) {
            foreach ($line in $installed) {
                if ($line -match "3\.$minor(?![0-9t]).*?\s([A-Za-z]:\\.+\\python\.exe)\s*$") {
                    $candidate = $Matches[1]
                    if (Test-Path -LiteralPath $candidate -PathType Leaf) { return $candidate }
                }
            }
        }
    }
    $fallback = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($fallback -and $fallback.Source -notlike '*\Microsoft\WindowsApps\python.exe') {
        return $fallback.Source
    }
    throw 'Install CPython 3.11 to 3.14 with the Windows Python launcher, then rerun setup.'
}

if (Test-Path -LiteralPath $venv) {
    if ((Get-Item -LiteralPath $venv -Force).LinkType) {
        throw 'The project .venv is a link. Setup will not change another environment.'
    }
} else {
    $base = Find-LedgerPython
    & $base @pythonOptions -c "import sys; sys.exit(not (sys.implementation.name == 'cpython' and (3,11) <= sys.version_info < (3,15)))"
    if ($LASTEXITCODE) { throw 'Use a standard CPython 3.11 to 3.14 installation.' }
    Write-Host "Creating $venv with $base"
    & $base @pythonOptions -m venv $venv
    if ($LASTEXITCODE) { throw 'Python could not create the virtual environment.' }
}

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'The existing .venv is incomplete. Setup will not replace it.'
}
# Refuse a misplaced or non-virtual interpreter before installing anything.
$check = @'
import os, sys, sysconfig
if (sys.implementation.name != 'cpython' or not ((3,11) <= sys.version_info < (3,15))
        or sys.base_prefix == sys.prefix or not os.path.samefile(sys.prefix, sys.argv[1])):
    sys.exit('Expected a local CPython 3.11 to 3.14 virtual environment.')
print(sysconfig.get_platform())
'@
$platform = & $python @pythonOptions -c $check $venv
if ($LASTEXITCODE) { throw 'The existing .venv cannot be used. No packages were installed.' }

# uv may have built an otherwise valid environment without pip.
& $python @pythonOptions -c "import importlib.util, sys; sys.exit(importlib.util.find_spec('pip') is None)"
if ($LASTEXITCODE) {
    & $python @pythonOptions -m ensurepip
    if ($LASTEXITCODE) { throw 'Failed to initialize pip inside .venv.' }
}
$pipOptions = $pythonOptions + @('-m','pip','--isolated','--require-virtualenv','--disable-pip-version-check','--no-input')
& $python @pipOptions install -r $requirements
if ($LASTEXITCODE) { throw 'Package installation failed. Check your connection and retry.' }
if ($platform -in 'win-amd64','win-arm64') {
    & $python @pipOptions install --only-binary=:all: --require-hashes -r $phoneRequirements
    if ($LASTEXITCODE) { throw 'Phone receiver package installation failed. Check your connection and retry.' }
    & $python @pythonOptions -c 'import cryptography.x509, segno'
    if ($LASTEXITCODE) { throw 'A phone receiver package could not be loaded.' }
} else {
    Write-Warning 'The phone receiver requires 64-bit Windows Python. Desktop USB capture remains available.'
}
& $python @pipOptions check
if ($LASTEXITCODE) { throw 'Package checks failed inside .venv.' }
& $python @pythonOptions -c 'import chess, chess.engine, chess.pgn, fastapi, serial, sqlite3, uvicorn'
if ($LASTEXITCODE) { throw 'A required package could not be loaded.' }

if ($Stockfish) {
    $installer = Join-Path $PSScriptRoot 'install_stockfish.py'
    if ($ArchivePath) {
        & $python @pythonOptions $installer --archive $ArchivePath
    } else {
        & $python @pythonOptions $installer --download
    }
    if ($LASTEXITCODE) { throw 'Stockfish setup failed. The recorder can still run without it.' }
}
Write-Host 'PlyKeep is ready. Double-click Open PlyKeep.cmd in the project folder.'
