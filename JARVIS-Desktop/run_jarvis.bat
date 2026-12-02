@echo off
rem  Runs JARVIS from source. Jarvis restarts itself after a crash or a freeze (Backend/core/Watchdog.py), so no loop is needed here.
cd /d "%~dp0"
if not exist .venv ( python -m venv .venv )
call .venv\Scripts\activate
pip install -r requirements.txt
start "" pythonw main.py
