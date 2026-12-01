@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
    py -3 stratagem_updater.py %*
) else (
    python stratagem_updater.py %*
)

set "code=%errorlevel%"
if not "%code%"=="0" if "%~1"=="" pause
exit /b %code%
