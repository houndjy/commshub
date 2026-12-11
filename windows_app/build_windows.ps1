# CommsHub — Windows .exe Build Script (PowerShell)
# Run from the repository root on Windows 10/11 (x64):
#   powershell -ExecutionPolicy Bypass -File .\windows_app\build_windows.ps1

$ErrorActionPreference = "Stop"
$RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RootDir

Write-Host "[1/4] Building Frontend (React + Vite)..." -ForegroundColor Cyan
Set-Location (Join-Path $RootDir "frontend")
if (-not (Test-Path "node_modules")) {
    npm ci
}
npm run build
Set-Location $RootDir

Write-Host "[2/4] Preparing Python 3.11 Virtual Environment..." -ForegroundColor Cyan
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
$Pip = Join-Path $RootDir ".venv\Scripts\pip.exe"
$PyInstaller = Join-Path $RootDir ".venv\Scripts\pyinstaller.exe"

& $Pip install --upgrade pip
& $Pip install -r backend\requirements-windows.txt pyinstaller

Write-Host "[3/4] Bundling CommsHub.exe via PyInstaller..." -ForegroundColor Cyan
& $PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --name "CommsHub" `
    --distpath "windows_app\dist" `
    --workpath "windows_app\build" `
    --specpath "windows_app\build" `
    --paths "backend" `
    --add-data "frontend\dist;frontend\dist" `
    --add-data "backend;backend" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan.on" `
    --hidden-import "rtmidi" `
    --hidden-import "mido.backends.rtmidi" `
    --hidden-import "scipy.signal" `
    --hidden-import "faster_whisper" `
    windows_app\launcher.py

Write-Host "[4/4] Done! Output: $RootDir\windows_app\dist\CommsHub\CommsHub.exe" -ForegroundColor Green
