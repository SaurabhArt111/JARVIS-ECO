@echo off
REM ============================================================================================================
REM  JARVIS Desktop - one-time setup (Windows 10/11)
REM  Installs what Jarvis needs that pip can't: Python 3.13 (if missing) and the Microsoft Visual C++ runtime
REM  (used by onnxruntime, sherpa-onnx and PyAudio's compiled parts), then a .venv with requirements.txt.
REM  Safe to run again: it skips what is already there. Uses winget (built into Windows 11 / App Installer).
REM ============================================================================================================
setlocal EnableExtensions
cd /d "%~dp0"
title JARVIS Desktop setup

echo.
echo [1/5] Checking winget...
where winget >nul 2>nul
if errorlevel 1 (
  echo   winget was not found. Install "App Installer" from the Microsoft Store, or install Python 3.13 and the
  echo   "Microsoft Visual C++ Redistributable 2015-2022 (x64)" yourself, then run this again.
  set NOWINGET=1
)

echo [2/5] Checking Python 3.13...
set PY=
py -3.13 -c "import sys" >nul 2>nul && set PY=py -3.13
if not defined PY (
  python -c "import sys; raise SystemExit(0 if sys.version_info[:2] in ((3,11),(3,12),(3,13)) else 1)" >nul 2>nul && set PY=python
)
if not defined PY (
  if defined NOWINGET ( echo   Python 3.11-3.13 is needed. & goto :fail )
  echo   Installing Python 3.13...
  winget install -e --id Python.Python.3.13 --accept-package-agreements --accept-source-agreements --silent
  set PY=py -3.13
)
%PY% --version || goto :fail

echo [3/5] Microsoft Visual C++ runtime (onnxruntime / sherpa-onnx / PyAudio)...
if not defined NOWINGET (
  winget install -e --id Microsoft.VCRedist.2015+.x64 --accept-package-agreements --accept-source-agreements --silent >nul 2>nul
  echo   done ^(already installed is fine^)
)

echo [4/5] Creating .venv and installing packages (a few minutes the first time)...
if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv || goto :fail
".venv\Scripts\python.exe" -m pip install --upgrade pip wheel setuptools || goto :fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :fail
".venv\Scripts\python.exe" -m pip install pytest >nul

echo [5/5] Checking the important parts...
".venv\Scripts\python.exe" -c "import PyQt5, websockets, cryptography, onnxruntime, sherpa_onnx; print('  core OK')" || goto :fail
".venv\Scripts\python.exe" -c "import pyaudio; print('  microphone (PyAudio) OK')" || echo   PyAudio failed - the microphone won't work. Re-run, or: .venv\Scripts\pip install PyAudio
".venv\Scripts\python.exe" -c "from winrt.windows.devices.geolocation import Geolocator; print('  Windows location OK')" || echo   Windows location package missing - the map will use your city instead.

if not exist ".env" if exist ".env.example" copy ".env.example" ".env" >nul && echo   Created .env from .env.example - add your API keys there.
echo.
echo Setup finished. Start Jarvis with run_jarvis.bat
echo Tip: turn on Settings ^> Privacy ^& security ^> Location so the map shows where this PC really is.
pause
exit /b 0

:fail
echo.
echo Setup stopped - see the message above. Fix it and run setup_desktop.bat again.
pause
exit /b 1
