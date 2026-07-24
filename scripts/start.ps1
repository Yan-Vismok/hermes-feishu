# Hermes-Feishu 启动脚本（Windows）
# 启动 multica daemon 与 hermes-feishu 服务。
# 用法：powershell -ExecutionPolicy Bypass -File scripts\start.ps1
[CmdletBinding()]
param(
    [string]$MulticaBin = $env:MULTICA_BIN,
    [string]$WorkingDir = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"
Set-Location $WorkingDir

# 确保 .env 已配置
if (-not (Test-Path ".env")) {
    Write-Warning "未找到 .env，请参考 .env.example 创建并填写真实密钥。"
}

# 启动 multica daemon（后台）
if ($MulticaBin) {
    Write-Host "启动 multica daemon ($MulticaBin) ..."
    Start-Process -FilePath $MulticaBin -ArgumentList "daemon" -WindowStyle Hidden
} else {
    Write-Warning "未设置 MULTICA_BIN，跳过 multica daemon 启动。"
}

# 启动 hermes-feishu（前台）
Write-Host "启动 hermes-feishu ..."
python -m hermes_feishu
