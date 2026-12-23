@echo off
setlocal
cd /d "%~dp0" || goto :failed
set "VIBESKUA_PID="
set "VIBESKUA_USERNAME="
if /I "%~1"=="phone" goto :setup
if /I "%~1"=="commands" goto :setup
set "DASH_HOST=127.0.0.1"
set "DASH_PORT=8765"
if not "%~1"=="" set "DASH_HOST=%~1"
if not "%~2"=="" set "DASH_PORT=%~2"
if not "%~3"=="" set "VIBESKUA_RESET_FROM=%~3"
if /I "%~4"=="logs" set "VIBESKUA_SHOW_LOGS=1"
if /I "%~4"=="no-logs" set "VIBESKUA_SHOW_LOGS=0"

:setup
if not exist ".venv\Scripts\python.exe" (
    echo Setting up the dashboard environment for this computer...
    where py >nul 2>&1
    if errorlevel 1 (
        python -m venv .venv || goto :failed
    ) else (
        py -3 -m venv .venv || goto :failed
    )
)

".venv\Scripts\python.exe" -c "import fastapi, uvicorn" >nul 2>&1
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :failed
)

if /I "%~1"=="phone" (
    ".venv\Scripts\python.exe" laptop_phone.py %2 %3 %4 %5
    if errorlevel 1 goto :failed
    exit /b 0
)
if /I "%~1"=="commands" (
    ".venv\Scripts\python.exe" command_mode.py %*
    if errorlevel 1 goto :failed
    exit /b 0
)

echo Open http://%DASH_HOST%:%DASH_PORT%/ once Uvicorn says it is running.
echo Leave this window open. Press Ctrl+C to stop only the dashboard.
".venv\Scripts\python.exe" -m uvicorn app:app --host "%DASH_HOST%" --port "%DASH_PORT%" --no-access-log --no-proxy-headers
if errorlevel 1 goto :failed
exit /b 0

:failed
echo.
echo Army Monitor did not start. Check the error above before closing this window.
pause
exit /b 1
