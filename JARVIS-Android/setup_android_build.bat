@echo off
REM ============================================================================================================
REM  JARVIS Android - build setup on Windows (only needed to BUILD the app; the phone itself needs nothing).
REM  Installs JDK 17 (if missing) and builds a debug APK with the Gradle wrapper. The Android SDK comes from
REM  Android Studio: install it once (winget id Google.AndroidStudio) and open this folder so it downloads the SDK.
REM  The voice models (wake word, offline speech, voice) are downloaded by the app itself - no C/C++ setup needed.
REM ============================================================================================================
setlocal EnableExtensions
cd /d "%~dp0"
where java >nul 2>nul
if errorlevel 1 (
  where winget >nul 2>nul || ( echo Install JDK 17 ^(e.g. Microsoft Build of OpenJDK^) and run this again. & pause & exit /b 1 )
  echo Installing JDK 17...
  winget install -e --id Microsoft.OpenJDK.17 --accept-package-agreements --accept-source-agreements --silent
  echo Close this window and run setup_android_build.bat again so Java is on PATH.
  pause & exit /b 0
)
if not defined ANDROID_HOME if exist "%LOCALAPPDATA%\Android\Sdk" set ANDROID_HOME=%LOCALAPPDATA%\Android\Sdk
if not defined ANDROID_HOME (
  echo The Android SDK wasn't found. Install Android Studio ^(winget install -e --id Google.AndroidStudio^), open it once,
  echo let it install the SDK, then run this again.
  pause & exit /b 1
)
if not exist local.properties (echo sdk.dir=%ANDROID_HOME:\=\\%> local.properties)
if not exist .env if exist .env.example copy .env.example .env >nul
call gradlew.bat assembleDebug || ( echo Build failed - see above. & pause & exit /b 1 )
echo.
echo APK: app\build\outputs\apk\debug\  - copy it to the phone and install, or: adb install -r app\build\outputs\apk\debug\app-debug.apk
pause
