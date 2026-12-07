@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0CodexHealthCheck.ps1"
set "AgentCRKitExit=%ERRORLEVEL%"
pause
exit /b %AgentCRKitExit%
