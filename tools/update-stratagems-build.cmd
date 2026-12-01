@echo off
setlocal
where py >nul 2>nul
if %errorlevel%==0 (
    py -3 "%~dp0stratagem_updater.py" %*
) else (
    python "%~dp0stratagem_updater.py" %*
)
exit /b %errorlevel%
