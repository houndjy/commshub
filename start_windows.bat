@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [CommsHub] Creating Python virtual environment...
    python -m venv .venv
    .venv\Scripts\pip.exe install --upgrade pip
    .venv\Scripts\pip.exe install -r backend\requirements-windows.txt
)

if not exist "frontend\dist\index.html" (
    echo [CommsHub] Building frontend...
    pushd frontend
    call npm install
    call npm run build
    popd
)

echo [CommsHub] Starting Windows Operator App on http://127.0.0.1:8765 ...
.venv\Scripts\python.exe windows_app\launcher.py
endlocal
