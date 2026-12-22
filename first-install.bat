@echo off
setlocal
cd /d "%~dp0"
title AI Studio - Install
echo.
echo   Installing AI Studio. This takes a few minutes.
echo.

rem --- Python 3.11 or newer ---
set "PYTHON="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 set "PYTHON=py -3"
if defined PYTHON goto python_ok
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1
if not errorlevel 1 set "PYTHON=python"
if defined PYTHON goto python_ok
echo   [X] Python 3.11 or newer is needed. To get it, run this, then open a new window:
echo         winget install Python.Python.3.13
goto failed
:python_ok

rem --- Node.js 22.12 or newer ---
node -e "const [a,b]=process.versions.node.split('.').map(Number); process.exit(a>22||(a===22&&b>=12)?0:1)" >nul 2>&1
if errorlevel 1 (
    echo   [X] Node.js 22.12 or newer is needed. To get it, run this, then open a new window:
    echo         winget install OpenJS.NodeJS.LTS
    goto failed
)

echo   [1/3] Setting up Python packages
if not exist ".venv\Scripts\python.exe" %PYTHON% -m venv .venv
if errorlevel 1 goto failed
".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r backend\requirements.txt
if errorlevel 1 goto failed

echo   [2/3] Setting up interface packages
call npm --prefix frontend ci --no-audit --no-fund --loglevel=error
if errorlevel 1 goto failed

echo   [3/3] Building the interface
call npm --prefix frontend run build --silent
if errorlevel 1 goto failed

echo.
echo   Done. Double-click start.bat to open AI Studio.
echo.
if not defined AI_STUDIO_NO_PAUSE pause
exit /b 0

:failed
echo.
echo   The install didn't finish. The message above says why.
echo.
if not defined AI_STUDIO_NO_PAUSE pause
exit /b 1
