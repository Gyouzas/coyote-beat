@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [setup] first run: creating virtualenv and installing deps...
    python -m venv .venv
    if errorlevel 1 goto err
    ".venv\Scripts\python.exe" -m pip install -q --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
    if errorlevel 1 goto err
)

start "" ".venv\Scripts\pythonw.exe" app.py %*
exit /b 0

:err
echo.
echo Setup failed. Install Python 3.9+ and check "Add python.exe to PATH".
pause
exit /b 1