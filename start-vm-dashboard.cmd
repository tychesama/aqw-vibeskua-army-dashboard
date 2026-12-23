@echo off
setlocal
set "VIBESKUA_PROFILE=vm"
set "VIBESKUA_PHONE_IP="
if "%~1"=="" (
    echo Usage: %~nx0 VM_IP [PORT] [TRUSTED_HOST_IP] [logs^|no-logs]
    exit /b 2
)
set "VM_PORT=%~2"
if not defined VM_PORT set "VM_PORT=8088"
call "%~dp0start-dashboard.cmd" "%~1" "%VM_PORT%" "%~3" "%~4"
exit /b %errorlevel%
