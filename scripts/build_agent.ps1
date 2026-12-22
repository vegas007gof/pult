$ErrorActionPreference = "Stop"

$root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $root

python -m PyInstaller `
  --noconfirm `
  --clean `
  --onedir `
  --console `
  --hide-console hide-early `
  --name PultAgent `
  --distpath server\downloads `
  --workpath build-final `
  --specpath build-final `
  agent\agent.py

Compress-Archive `
  -Path server\downloads\PultAgent\* `
  -DestinationPath server\downloads\PultAgent-win64.zip `
  -Force

Write-Host "Готово: server\downloads\PultAgent-win64.zip"
