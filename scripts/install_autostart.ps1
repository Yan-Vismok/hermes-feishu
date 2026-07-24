# Hermes-Feishu 开机自启安装脚本（Windows）
# 通过任务计划程序注册开机（登录时）自启任务。
# 用法：powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1
[CmdletBinding()]
param(
    [string]$TaskName = "HermesFeishu",
    [string]$WorkingDir = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"

$startScript = Join-Path $WorkingDir "scripts\start.ps1"

$action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-ExecutionPolicy Bypass -File `"$startScript`"" `
    -WorkingDirectory $WorkingDir

$trigger = New-ScheduledTaskTrigger -AtLogOn

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable

$principal = New-ScheduledTaskPrincipal `
    -UserId $env:USERNAME `
    -LogonType Interactive

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Force | Out-Null

Write-Host "已注册开机自启任务：$TaskName"
Write-Host "卸载：Unregister-ScheduledTask -TaskName $TaskName -Confirm:`$false"
