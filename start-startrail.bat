@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo.
echo  =========================================================
echo   StarTrail - Flight Recorder, Starmap ^& GPWS Co-Pilot
echo   Unofficial ^& independent project (not endorsed by RSI)
echo  =========================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3.11+ not found on PATH.
    echo Install Python from https://www.python.org/downloads/ and check "Add python.exe to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [SETUP] Creating local Python virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
    echo [SETUP] Installing dependencies...
    .venv\Scripts\python.exe -m pip install --upgrade pip >nul
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies.
        pause
        exit /b 1
    )
)

echo [LAUNCH] Starting StarTrail on http://127.0.0.1:8420 ...
.venv\Scripts\python.exe -m startrail %*
pause
