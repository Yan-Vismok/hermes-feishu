<#
.SYNOPSIS
  Stop the Hermes-Feishu bridge process.

.DESCRIPTION
  Finds and stops running `hermes_feishu` python processes.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

$procs = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
    Where-Object { $_.CommandLine -like "*hermes_feishu*" }

if (-not $procs) {
    Write-Host "No running Hermes-Feishu bridge found."
    return
}

foreach ($p in $procs) {
    Write-Host "Stopping PID $($p.ProcessId) ..."
    Stop-Process -Id $p.ProcessId -Force
}
Write-Host "Bridge stopped."