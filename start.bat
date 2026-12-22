@echo off
setlocal
cd /d "%~dp0"
title AI Studio
if not exist ".venv\Scripts\python.exe" goto install
if not exist "frontend\dist\index.html" goto install
goto start

:install
set "AI_STUDIO_NO_PAUSE=1"
call "%~dp0first-install.bat"
if errorlevel 1 (
    pause
    exit /b 1
)

:start
".venv\Scripts\python.exe" backend\launch.py %*
if errorlevel 1 (
    echo.
    echo   AI Studio stopped because of a problem. The message above says why.
    echo   If you just updated, run update.bat and try again.
    echo.
    pause
    exit /b 1
)
