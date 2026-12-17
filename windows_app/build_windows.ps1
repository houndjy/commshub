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
$Python = Join-Path $RootDir ".venv\Scripts\python.exe"
$PyInstaller = Join-Path $RootDir ".venv\Scripts\pyinstaller.exe"

& $Python -m pip install --upgrade pip
& $Python -m pip install -r (Join-Path $RootDir "backend\requirements-windows.txt") pyinstaller

Write-Host "[3/4] Bundling CommsHub.exe via PyInstaller..." -ForegroundColor Cyan
$FrontendDist = Join-Path $RootDir "frontend\dist"
$BackendDir = Join-Path $RootDir "backend"
$DistDir = Join-Path $RootDir "windows_app\dist"
$WorkDir = Join-Path $RootDir "windows_app\build"
$LauncherPy = Join-Path $RootDir "windows_app\launcher.py"

& $PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --name "CommsHub" `
    --distpath "$DistDir" `
    --workpath "$WorkDir" `
    --specpath "$WorkDir" `
    --paths "$BackendDir" `
    --add-data "$FrontendDist;frontend\dist" `
    --add-data "$BackendDir;backend" `
    --collect-data "faster_whisper" `
    --collect-all "sounddevice" `
    --collect-submodules "webview" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan.on" `
    --hidden-import "rtmidi" `
    --hidden-import "mido.backends.rtmidi" `
    --hidden-import "scipy.signal" `
    --hidden-import "faster_whisper" `
    "$LauncherPy"

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

Write-Host "[4/4] Done! Output: $DistDir\CommsHub\CommsHub.exe" -ForegroundColor Green
