@echo off
setlocal
cd /d "%~dp0"
if not exist "python\python.exe" (
  echo Extract these diagnostic files into the existing Ounce2NX folder first.
  pause
  exit /b 1
)
"python\python.exe" -I -X utf8 "scripts\windows\diagnose.py"
echo.
pause
