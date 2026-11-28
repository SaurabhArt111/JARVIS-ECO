@echo off
rem  Builds dist\JARVIS.exe (one file, no console window).  Run it from this folder:   build_exe.bat
rem  Uses the Python that is active (your .venv if you activated it).  Takes several minutes.
rem  Everything (icon, name "JARVIS", version info, what is left out) is in JARVIS.spec - auto-py-to-exe users: build_with_auto_py_to_exe.bat
cd /d "%~dp0"

python -m pip install --upgrade pyinstaller
if errorlevel 1 goto :fail

rem  The local AI engine (llama.cpp), Whisper (whisper.cpp), the wake word models and the AI models are NOT bundled: Jarvis downloads them
rem  on demand into %%LOCALAPPDATA%%\Jarvis\Components, so the .exe stays small. Your settings / keys (JarvisData\config.env) are never packed.
python -m PyInstaller --noconfirm --clean JARVIS.spec
if errorlevel 1 goto :fail

echo.
echo  Done:  %~dp0dist\JARVIS.exe
echo  Windows shows it as "JARVIS" (Task Manager, taskbar, file properties). Your data stays in %%LOCALAPPDATA%%\Jarvis.
exit /b 0

:fail
echo.
echo  The build failed - the lines above say why. Make sure this is the Python you run Jarvis with (pip install -r requirements.txt).
exit /b 1
