<#
.SYNOPSIS
  Start the Hermes-Feishu bridge (and optionally the Multica daemon).

.DESCRIPTION
  Launches `python -m hermes_feishu` in the background and, when requested,
  ensures the Multica daemon is running via `multica daemon`.
#>
[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [switch]$WithMulticaDaemon
)

$ErrorActionPreference = "Stop"
Set-Location $ProjectRoot

# Ensure a virtualenv exists (create + install deps on first run).
$venv = Join-Path $ProjectRoot ".venv"
if (-not (Test-Path $venv)) {
    Write-Host "Creating virtualenv at $venv ..."
    python -m venv $venv
    & (Join-Path $venv "Scripts\python.exe") -m pip install -r requirements.txt
}
$python = Join-Path $venv "Scripts\python.exe"

if ($WithMulticaDaemon) {
    Write-Host "Starting Multica daemon ..."
    Start-Process -FilePath "multica" -ArgumentList "daemon" -WindowStyle Hidden
}

Write-Host "Starting Hermes-Feishu bridge ..."
Start-Process -FilePath $python -ArgumentList "-m", "hermes_feishu" -WorkingDirectory $ProjectRoot -WindowStyle Hidden
Write-Host "Bridge started."