@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creating virtual environment...
    where py >nul 2>nul && (py -m venv .venv && goto :venv_ok)
    where python >nul 2>nul && (python -m venv .venv && goto :venv_ok)
    echo ERROR: Python not found. Install Python 3.10+
    pause
    exit /b 1
)

:venv_ok
.venv\Scripts\python -c "import fastapi, uvicorn" 2>nul
if errorlevel 1 (
    echo [2/2] Installing dependencies...
    .venv\Scripts\python -m pip install -q fastapi uvicorn nb-cli nonebot2 openai httpx Pillow python-dotenv nonebot-plugin-apscheduler nonebot-plugin-localstore nonebot-adapter-onebot
)

.venv\Scripts\python launcher.py
pause
