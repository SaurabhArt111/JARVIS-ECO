@echo off
rem  Runs JARVIS from source. Jarvis restarts itself after a crash or a freeze (Backend/core/Watchdog.py), so no loop is needed here.
cd /d "%~dp0"
if not exist .venv ( python -m venv .venv )
call .venv\Scripts\activate
pip install -r requirements.txt
rem  v5.9.4: start as JARVIS.exe (a copy of the .venv's pythonw launcher), so Task Manager shows JARVIS, not pythonw.exe
if not exist .venv\Scripts\JARVIS.exe copy /y .venv\Scripts\pythonw.exe .venv\Scripts\JARVIS.exe >nul
if exist .venv\Scripts\JARVIS.exe ( start "" .venv\Scripts\JARVIS.exe main.py ) else ( start "" pythonw main.py )
