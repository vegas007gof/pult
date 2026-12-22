param(
    [string]$Python = ".\.venv\Scripts\python.exe"
)

$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --console `
    --hide-console hide-early `
    --name Pult `
    --distpath dist `
    --workpath build `
    --specpath build `
    run_pult.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

Compress-Archive -Path "dist\Pult\*" -DestinationPath "dist\Pult-win64.zip" -Force
Write-Host "Done: dist\Pult\Pult.exe and dist\Pult-win64.zip"
