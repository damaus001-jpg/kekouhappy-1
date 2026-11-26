# 手机群控 · 设备掉线防护（USB 省电修复）
# 目的：多台 iPhone 同时接入时，Windows 的 USB 省电设置会在设备空闲时
#       挂起 USB 端口，恢复失败会导致手机掉线、端口重置失败。本脚本关闭
#       这些省电设置，减少所有设备掉线的可能。
# 影响：只修改系统 USB 电源设置，不删除任何数据、不修改手机。
#       完成后建议重启电脑，使设置完全生效。

if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host '需要管理员权限，正在请求提权（请在弹窗中点“是”）…'
    Start-Process powershell -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File',('"' + $MyInvocation.MyCommand.Path + '"')
    exit
}

Write-Host ''
Write-Host '=================================================='
Write-Host '  手机群控 · 设备掉线防护（USB 省电修复）'
Write-Host '=================================================='
Write-Host '正在做什么：'
Write-Host '  1. 关闭电源计划中的“USB 选择性挂起”（交流+直流）；'
Write-Host '  2. 关闭电源计划中的“USB 3 链路电源管理”；'
Write-Host '  3. 关闭电源计划中的“PCI Express 链接状态电源管理”；'
Write-Host '  4. 禁用本机所有 USB 集线器的选择性挂起。'
Write-Host ''
Write-Host '目的：防止多台 iPhone 在空闲时被系统挂起 USB 端口，'
Write-Host '       避免端口恢复失败造成的设备掉线。'
Write-Host '影响：电脑空闲时省电略降，不影响正常使用；'
Write-Host '       不删除任何数据、不修改手机。'
Write-Host ''

$usbGroup = '2a737441-1930-4402-8d77-b2bebba308a3'
$usbSelectiveSuspend = '48e6b7a6-50f5-4782-a5d4-53bb8f07e226'
$usb3LinkPower = 'd4e98f31-5ffe-4ce1-be31-1b38b384c009'
$pcieGroup = '501a4d13-42af-4429-9fd1-a8218c268e20'
$pcieLinkState = 'ee12f906-d277-404b-b6da-e5fa1a576df5'

Write-Host '[1/4] 关闭“USB 选择性挂起”（交流+直流）…'
powercfg /SETACVALUEINDEX SCHEME_CURRENT $usbGroup $usbSelectiveSuspend 0 | Out-Null
powercfg /SETDCVALUEINDEX SCHEME_CURRENT $usbGroup $usbSelectiveSuspend 0 | Out-Null
Write-Host '      完成。'

Write-Host '[2/4] 关闭“USB 3 链路电源管理”…'
powercfg /SETACVALUEINDEX SCHEME_CURRENT $usbGroup $usb3LinkPower 0 | Out-Null
powercfg /SETDCVALUEINDEX SCHEME_CURRENT $usbGroup $usb3LinkPower 0 | Out-Null
Write-Host '      完成。'

Write-Host '[3/4] 关闭“PCI Express 链接状态电源管理”…'
powercfg /SETACVALUEINDEX SCHEME_CURRENT $pcieGroup $pcieLinkState 0 | Out-Null
powercfg /SETDCVALUEINDEX SCHEME_CURRENT $pcieGroup $pcieLinkState 0 | Out-Null
powercfg /SETACTIVE SCHEME_CURRENT | Out-Null
Write-Host '      完成。'

Write-Host '[4/4] 禁用所有 USB 集线器的选择性挂起…'
$hubCount = 0
$seen = @{}
Get-PnpDevice -PresentOnly -Class USB -ErrorAction SilentlyContinue | ForEach-Object {
    $device = $_
    $ids = (Get-PnpDeviceProperty -InstanceId $device.InstanceId -KeyName 'DEVPKEY_Device_CompatibleIds' -ErrorAction SilentlyContinue).Data
    if ($ids -and ($ids -match 'USB20_HUB|USB30_HUB')) {
        $key = 'HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Enum\' + $device.InstanceId + '\Device Parameters'
        if (-not $seen.ContainsKey($key)) {
            $seen[$key] = $true
            reg.exe add $key /v SelectiveSuspendEnabled /t REG_DWORD /d 0 /f | Out-Null
            reg.exe add $key /v EnableSelectiveSuspend /t REG_DWORD /d 0 /f | Out-Null
            $hubCount++
            Write-Host ('      已处理集线器：' + $device.FriendlyName)
        }
    }
}
Write-Host ('      共处理 ' + $hubCount + ' 个集线器。')

Write-Host ''
Write-Host '=================================================='
Write-Host '全部完成。'
Write-Host '提示：'
Write-Host '  1. 建议重启电脑，让以上设置完全生效；'
Write-Host '  2. 设备较多时，建议把集线器插到 USB 3.0 口（蓝色口）；'
Write-Host '  3. 若之后仍有设备掉线，请在任务列表或工作台中反馈。'
Write-Host '=================================================='
Write-Host ''
Read-Host '按回车键关闭本窗口'
