@echo off
rem Double-click this file to start Cohere Transcriber.
rem Keep this window open while the app runs. Closing it stops the app.
setlocal
pushd "%~dp0.."
if not exist ".venv\Scripts\transcriber.exe" (
  echo.
  echo Cohere Transcriber is not installed yet.
  echo Run scripts\install-windows.bat once, then try again.
  echo.
  pause
  popd
  exit /b 1
)
".venv\Scripts\transcriber.exe" %*
set RC=%ERRORLEVEL%
popd
if not "%RC%"=="0" (
  echo.
  echo The app exited with code %RC%.
  pause
)
endlocal
