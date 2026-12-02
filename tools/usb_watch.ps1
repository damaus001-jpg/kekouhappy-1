# USB 持续监看：记录 iPhone / 集线器的出现与消失，并同步 Kernel-PnP 相关事件。
# 日志输出到 iphone_batch\.device-data\usb-watch\
$ErrorActionPreference = 'SilentlyContinue'
$dir = Join-Path $PSScriptRoot '..\iphone_batch\.device-data\usb-watch'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$watchLog = Join-Path $dir 'usb-watch.log'
$eventLog = Join-Path $dir 'usb-events.log'

function Write-Log($file, $line) {
    $line = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss.fff') + ' | ' + $line
    Add-Content -Path $file -Value $line -Encoding UTF8
}

function Get-UsbSnapshot {
    Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -match 'VID_05AC|VID_1A86|VID_1A2C|VID_04CA' } |
        ForEach-Object { '{0} | {1}' -f $_.InstanceId, $_.FriendlyName } |
        Sort-Object -Unique
}

Write-Log $watchLog 'watch-start'
Write-Log $eventLog 'watch-start'
$last = Get-UsbSnapshot
$lastEventRecordId = 0
$tick = 0

while ($true) {
    Start-Sleep -Seconds 2
    $tick++

    $now = Get-UsbSnapshot
    if (($now -join "`n") -ne ($last -join "`n")) {
        $lastSet = @{}
        foreach ($line in $last) { if ($line) { $lastSet[$line] = $true } }
        $nowSet = @{}
        foreach ($line in $now) { if ($line) { $nowSet[$line] = $true } }
        foreach ($line in $lastSet.Keys) {
            if (-not $nowSet.ContainsKey($line)) { Write-Log $watchLog ('REMOVE | ' + $line) }
        }
        foreach ($line in $nowSet.Keys) {
            if (-not $lastSet.ContainsKey($line)) { Write-Log $watchLog ('ADD    | ' + $line) }
        }
        $last = $now
    }

    if ($tick % 5 -eq 0) {
        try {
            $events = Get-WinEvent -FilterHashtable @{LogName='System';ProviderName='Microsoft-Windows-Kernel-PnP'} -MaxEvents 60 -ErrorAction Stop |
                Where-Object {
                    $_.RecordId -gt $lastEventRecordId -and
                    $_.Id -in 219, 225, 400, 410, 430 -and
                    $_.Message -match 'VID_05AC|VID_1A86|VID_1A2C|USB\\ROOT_HUB'
                }
            foreach ($e in ($events | Sort-Object RecordId)) {
                $msg = ($e.Message -replace "\r?\n", ' ')
                Write-Log $eventLog ('Kernel-PnP ' + $e.Id + ' | ' + $e.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss.fff') + ' | ' + $msg)
                if ($e.RecordId -gt $lastEventRecordId) { $lastEventRecordId = $e.RecordId }
            }
        }
        catch {}
    }
}
