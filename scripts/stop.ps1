# Hermes-Feishu 停止脚本（Windows）
# 终止 hermes-feishu 与 multica daemon 进程。
# 用法：powershell -ExecutionPolicy Bypass -File scripts\stop.ps1
[CmdletBinding()]
param()

$ErrorActionPreference = "Continue"

Write-Host "停止 hermes-feishu ..."
Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*hermes_feishu*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "  已终止 PID $($_.ProcessId)" }

Write-Host "停止 multica daemon ..."
Get-CimInstance Win32_Process -Filter "Name='multica.exe'" -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force; Write-Host "  已终止 PID $($_.ProcessId)" }

Write-Host "已停止。"
