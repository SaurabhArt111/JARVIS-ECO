@echo off
cd /d "%~dp0"
if not exist .venv ( python -m venv .venv )
call .venv\Scripts\activate
pip install -r requirements.txt
set TRIES=0
:run
start "" /wait pythonw main.py
if errorlevel 1 (
  set /a TRIES+=1
  if %TRIES% LSS 5 (
    timeout /t 3 /nobreak >nul
    goto run
  )
)
