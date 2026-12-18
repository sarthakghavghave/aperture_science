@echo off
cd /d "%~dp0"

set "VENV_PY=%~dp0glados\.venv\Scripts\python.exe"
if not exist "%VENV_PY%" (
    echo [Error]: Virtual environment Python not found at "%VENV_PY%".
    pause
    exit /b 1
)

"%VENV_PY%" -m glados
if errorlevel 1 (
    echo.
    echo [GLaDOS exited with an error. Press any key to close...]
    pause >nul
)