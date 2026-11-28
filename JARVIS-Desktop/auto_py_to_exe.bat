@echo off
rem  Opens auto-py-to-exe with every JARVIS setting already filled in (icon, name, one file, no console, resources, the openwakeword fix).
rem  Just press "CONVERT .PY TO .EXE". The result is in the "output" folder auto-py-to-exe shows.
cd /d "%~dp0"
python -m pip install --upgrade auto-py-to-exe pyinstaller
python JARVIS.spec || goto :fail
auto-py-to-exe --config "%~dp0auto-py-to-exe.json"
exit /b 0
:fail
echo Could not write the auto-py-to-exe settings.
exit /b 1
