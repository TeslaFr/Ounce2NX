@echo off
setlocal
cd /d "%~dp0"
if not exist "share\ounce2nx\payload\python\python.exe" (
  echo Extract these diagnostic files into the existing Ounce2NX folder first.
  pause
  exit /b 1
)
"share\ounce2nx\payload\python\python.exe" -I -X utf8 "engine\diagnose.py" "."
echo.
pause
