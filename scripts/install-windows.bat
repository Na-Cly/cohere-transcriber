@echo off
rem Double-click this file to install Cohere Transcriber on Windows.
rem It calls install-windows.ps1 with the execution policy bypassed, so it works
rem on a default Windows install where PowerShell scripts are blocked.
setlocal
title Cohere Transcriber - installer
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-windows.ps1" %*
set RC=%ERRORLEVEL%
if not "%RC%"=="0" (
  echo.
  echo The installer stopped with code %RC%. The reason is printed above.
  pause
)
endlocal
