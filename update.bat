@echo off
setlocal
cd /d "%~dp0"
title AI Studio - Update
echo.
echo   Getting the newest version of AI Studio.
echo   Close AI Studio first if it is open.
echo.
git --version >nul 2>&1
if errorlevel 1 (
    echo   [X] Git is needed to update. To get it, run this, then open a new window:
    echo         winget install Git.Git
    pause
    exit /b 1
)
git pull --ff-only
if errorlevel 1 (
    echo.
    echo   The update didn't work. The message above says why. Nothing was changed.
    pause
    exit /b 1
)
rem This must stay on one line: git may have just replaced this file.
call "%~dp0first-install.bat" & exit /b
