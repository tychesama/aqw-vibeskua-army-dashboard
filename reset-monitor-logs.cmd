@echo off
setlocal
cd /d "%~dp0" || exit /b 1
echo This clears Army Monitor's captured script log history and total.
echo VibeSkua scripts, logs, and game counters are not changed.
choice /C YN /N /M "Reset the dashboard log history? [Y/N] "
if not errorlevel 1 exit /b 1
if errorlevel 2 exit /b 0
type nul > .reset-logs
if errorlevel 1 (
    echo Could not write the reset request.
) else (
    echo Reset requested. It will be applied on the next collection pass.
)
pause
