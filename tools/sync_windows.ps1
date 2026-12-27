#Requires -Version 5.1
<#
.SYNOPSIS
Copy a configured PlyKeep Pi to this Windows library through a temporary SSH tunnel.
.DESCRIPTION
First verify the Pi's SSH fingerprint independently, then connect manually from
PowerShell with ssh -F none boardadmin@dgt.local, substituting your own login
and hostname. Use a default OpenSSH key or the Windows SSH agent. See docs/pi.md.
The helper needs no stored address, password, custom SSH config or elevated rights.
.EXAMPLE
.\tools\sync_windows.ps1 -Recorder boardadmin@dgt.local
#>
[CmdletBinding()]
param([string]$Recorder)

$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
$ssh = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh.exe'
$port = 8766

function Test-LedgerAddress([string]$Address) {
    # Every forwarded argument is passed to OpenSSH literally, without a shell.
    if ($Address -cnotmatch '\A[A-Za-z_][A-Za-z0-9_-]{0,31}@([A-Za-z0-9.-]{1,253})\z') {
        return $false
    }
    $server = $Matches[1]
    if ($server -cmatch '\A[0-9.]+\z') {
        $ip = $null
        return [ipaddress]::TryParse($server, [ref]$ip) -and $ip.ToString() -ceq $server
    }
    foreach ($label in $server.Split('.')) {
        if ($label -cnotmatch '\A[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\z') {
            return $false
        }
    }
    return $true
}

function Get-LedgerListener {
    Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object LocalPort -EQ $port
}

function Invoke-LedgerSync {
    if (@(Get-LedgerListener).Count) {
        throw "Port $port is already in use. Check for an open tunnel and close it before syncing."
    }

    # Keep SSH attached to this console. Use the returned process handle for
    # cleanup, never the name or process ID of a listener found on the system.
    $options = @(
        '-F','none','-N','-n','-T','-a','-q',
        '-o','BatchMode=yes','-o','PreferredAuthentications=publickey',
        '-o','StrictHostKeyChecking=yes','-o','CheckHostIP=no','-o','UpdateHostKeys=no',
        '-o','ExitOnForwardFailure=yes','-o','ConnectTimeout=10',
        '-o','ServerAliveInterval=15','-o','ServerAliveCountMax=2',
        '-L',"127.0.0.1:$($port):127.0.0.1:8765",$Recorder
    )
    $start = New-Object System.Diagnostics.ProcessStartInfo
    $start.FileName = $ssh
    $start.Arguments = $options -join ' '
    $start.UseShellExecute = $false
    Write-Host 'Connecting to your recorder...'
    $tunnel = [System.Diagnostics.Process]::Start($start)
    try {
        $timer = [System.Diagnostics.Stopwatch]::StartNew()
        do {
            if ($tunnel.WaitForExit(150)) {
                throw "SSH failed. Check Wi-Fi and the address. Verify the Pi fingerprint and test key login with ssh -F none $Recorder in PowerShell. Use the Windows SSH agent if your key needs a passphrase."
            }
            if ($timer.Elapsed.TotalSeconds -gt 20) {
                throw 'Timed out connecting to the recorder. Check that the Pi is on your network.'
            }
            $listeners = @(Get-LedgerListener)
        } until ($listeners.Count)
        if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -cne '127.0.0.1' -or
            $listeners[0].OwningProcess -ne $tunnel.Id -or $tunnel.HasExited) {
            throw 'Cannot verify the local SSH connection. No transfer started.'
        }

        Write-Host 'Copying and checking the archive...'
        $report = & $python -E -s -m dgtledger pull --port $port
        if ($LASTEXITCODE -ne 0) {
            throw 'Sync failed. Check that PlyKeep is running on the Pi and try again.'
        }
        $report = ($report -join [Environment]::NewLine) | ConvertFrom-Json
        if ($report.archive -cnotmatch '\Abridge-[a-f0-9]{64}\.sqlite3\z') {
            throw 'No archive confirmation received. Check Games before retrying.'
        }
        Write-Host "Verified archive saved in .data\archives\$($report.archive)"
        Write-Host "Finished games added    $($report.imported)"
        Write-Host "Already in Games        $($report.skipped)"
        if ($report.capacity_warning) {
            Write-Warning $report.capacity_warning
        }
        if ($report.conflicts) {
            Write-Warning "$($report.conflicts) copies differ. This can include your local edits. Both versions are preserved."
            $report.differences | Select-Object -First 12 | ForEach-Object {
                Write-Host ("  Desktop game #{0}  {1}" -f $_.id, ($_.categories -join ', '))
            }
            if ($report.conflicts -gt 12) {
                Write-Host 'Showing the first 12. Pull in the dashboard for the complete list.'
            }
        }
        if ($report.active) {
            Write-Warning 'An open game is in the archive. Finish it on the Pi and sync again to add it to Games.'
        }
        Write-Host 'Double-click Open PlyKeep.cmd and choose Games.'
    } finally {
        try {
            if (-not $tunnel.HasExited) {
                $tunnel.Kill()
                if (-not $tunnel.WaitForExit(3000)) { throw "Check that SSH released port $port." }
            }
        } finally {
            $tunnel.Dispose()
        }
    }
}

try {
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw 'Prepare this project with tools\setup_windows.ps1 in PowerShell first.'
    }
    if (-not (Test-Path -LiteralPath $ssh -PathType Leaf)) {
        throw 'This helper requires the Windows OpenSSH Client optional feature.'
    }
    Write-Host 'PlyKeep | Copy finished games from the Pi'
    if (-not $Recorder) {
        Write-Host 'Use the same login and host you verified during Pi setup. Leave blank to cancel.'
        $Recorder = Read-Host 'Pi login and host (example boardadmin@dgt.local)'
        if (-not $Recorder) { Write-Host 'Cancelled.'; return }
    }
    if (-not (Test-LedgerAddress $Recorder)) {
        throw 'Enter the Pi login and hostname or IPv4 address, for example boardadmin@dgt.local.'
    }
    Push-Location -LiteralPath $project
    try { Invoke-LedgerSync } finally { Pop-Location }
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
