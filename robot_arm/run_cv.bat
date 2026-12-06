@echo off
rem Double-click to start webcam hand control of the simulated arm.
rem First run: creates .venv and installs packages (a few minutes). After that it starts right away.
cd /d "%~dp0"
set "PY="
py -3 --version >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python --version >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY goto nopython
%PY% launcher.py sim\run_cv.py %*
if errorlevel 1 pause
exit /b

:nopython
echo.
echo Python is not installed.
echo   1. Download Python from https://www.python.org/downloads/
echo   2. In the installer, check "Add python.exe to PATH"
echo   3. Double-click this file again
echo.
pause
exit /b 1
