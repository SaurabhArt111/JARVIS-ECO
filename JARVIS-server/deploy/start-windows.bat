@echo off
rem JARVIS Server on this Windows PC, reachable by the phone on the same Wi-Fi.
cd /d "%~dp0.."
where node >nul 2>nul || (echo Install Node.js 18 or newer from https://nodejs.org first. & pause & exit /b 1)
if not exist node_modules call npm install --omit=dev --no-audit --no-fund
rem Let the phone reach port 8787 on private networks (asks for admin once).
netsh advfirewall firewall show rule name="JARVIS Server" >nul 2>nul || powershell -Command "Start-Process netsh -Verb RunAs -ArgumentList 'advfirewall firewall add rule name=\"JARVIS Server\" dir=in action=allow protocol=TCP localport=8787 profile=private'"
node src/supervisor.js --interface lan %*
pause
