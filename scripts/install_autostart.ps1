<#
.SYNOPSIS
  Install a Windows scheduled task to autostart the Hermes-Feishu bridge at logon.

.DESCRIPTION
  Registers a Task Scheduler task that runs scripts\start.ps1 at user logon,
  so the bridge (and Multica daemon) come back up after a reboot.
#>
[CmdletBinding()]
param(
    [string]$TaskName = "HermesFeishuBridge",
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"

$startScript = Join-Path $PSScriptRoot "start.ps1"
if (-not (Test-Path $startScript)) {
    throw "start.ps1 not found at $startScript"
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -ExecutionPolicy Bypass -File `"$startScript`" -WithMulticaDaemon" `
    -WorkingDirectory $ProjectRoot

$trigger = New-ScheduledTaskTrigger -AtLogOn

$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
Write-Host "Scheduled task '$TaskName' registered (runs at logon)."
Write-Host "Remove with: Unregister-ScheduledTask -TaskName '$TaskName' -Confirm:`$false"