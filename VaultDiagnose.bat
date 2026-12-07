@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0CodexConfigVault.ps1" -Diagnose
set "AgentCRKitExit=%ERRORLEVEL%"
pause
exit /b %AgentCRKitExit%
