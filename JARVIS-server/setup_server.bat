@echo off
REM JARVIS Server - one-time setup on Windows: Node.js LTS (if missing) + npm packages. Then: npm start
setlocal
cd /d "%~dp0"
where node >nul 2>nul
if errorlevel 1 (
  where winget >nul 2>nul || ( echo Install Node.js 18+ from https://nodejs.org and run this again. & pause & exit /b 1 )
  echo Installing Node.js LTS...
  winget install -e --id OpenJS.NodeJS.LTS --accept-package-agreements --accept-source-agreements --silent
  echo Close this window and run setup_server.bat again so the new Node.js is on PATH.
  pause & exit /b 0
)
node -e "process.exit(+process.versions.node.split('.')[0] >= 18 ? 0 : 1)" || ( echo Node.js 18 or newer is needed. & pause & exit /b 1 )
call npm install || ( echo npm install failed. & pause & exit /b 1 )
if not exist ".env" if exist ".env.example" copy ".env.example" ".env" >nul
echo.
echo Done. Start the server with:  npm start   (it prints the admin address and first-run password)
pause
