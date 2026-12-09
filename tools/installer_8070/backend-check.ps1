param(
    [Parameter(Mandatory = $true)][string]$InstallRoot,
    [switch]$StopBackend
)

$ErrorActionPreference = 'Stop'

try {
    $root = [IO.Path]::GetFullPath($InstallRoot)
    $python = Join-Path $root 'runtime\python.exe'
    $pythonw = Join-Path $root 'runtime\pythonw.exe'
    $entry = Join-Path $root 'iphone_batch\tunneld_entry.py'
    $ownerFile = Join-Path $root 'iphone_batch\.device-data\logs\tunneld-owner.json'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { exit 0 }

    function Get-InstalledPython {
        Get-Process -Name python, pythonw -ErrorAction SilentlyContinue | Where-Object {
            $_.Path -ieq $python -or $_.Path -ieq $pythonw
        }
    }

    function Get-OwnedTunnel {
        if (-not (Test-Path -LiteralPath $ownerFile -PathType Leaf)) { return }
        $owner = Get-Content -LiteralPath $ownerFile -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($owner.entry -ine $entry -or -not $owner.pid -or -not $owner.created) { return }
        $process = Get-Process -Id ([int]$owner.pid) -ErrorAction SilentlyContinue
        if ($null -eq $process -or $process.ProcessName -ine 'python') { return }
        if ($process.Path -and $process.Path -ine $python) { return }
        $created = ([DateTimeOffset]$process.StartTime).ToUnixTimeMilliseconds() / 1000.0
        if ([Math]::Abs($created - [double]$owner.created) -lt 1) { return $process }
    }

    function Test-BackendRunning {
        if ((Get-OwnedTunnel) -or (Get-InstalledPython)) { return $true }
        foreach ($exe in @($python, $pythonw)) {
            if (Test-Path -LiteralPath $exe -PathType Leaf) {
                try {
                    $file = [IO.File]::Open($exe, 'Open', 'ReadWrite', 'None')
                    $file.Dispose()
                } catch { return $true }
            }
        }
        return $false
    }

    if (-not (Test-BackendRunning)) { exit 0 }
    if (-not $StopBackend) { exit 1 }

    $tunnel = Get-OwnedTunnel
    foreach ($process in Get-InstalledPython) {
        if ($tunnel -and $process.Id -eq $tunnel.Id) { continue }
        $process.Refresh()
        if (-not $process.HasExited) {
            & "$env:SystemRoot\System32\taskkill.exe" /PID $process.Id /T /F | Out-Null
        }
    }

    if ($tunnel) {
        $listeners = & "$env:SystemRoot\System32\netstat.exe" -ano -p tcp
        $ownedListener = $listeners | Where-Object {
            $_ -match ('^\s*TCP\s+(?:127\.0\.0\.1|0\.0\.0\.0):49151\s+0\.0\.0\.0:0\s+\S+\s+' + $tunnel.Id + '\s*$')
        }
        if ($ownedListener -and (Get-OwnedTunnel)) {
            $request = [Net.HttpWebRequest]::Create('http://127.0.0.1:49151/shutdown')
            $request.Proxy = $null
            $request.Timeout = 2000
            try { $request.GetResponse().Dispose() } catch [Net.WebException] { }
        }
    }

    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        if (-not (Test-BackendRunning)) { exit 0 }
        Start-Sleep -Milliseconds 250
    } while ($timer.Elapsed.TotalSeconds -lt 12)
    exit 1
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 2
}
