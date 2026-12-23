@echo off
call "%~dp0start-dashboard.cmd" phone %*
exit /b %errorlevel%
