@echo off
setlocal
cd /d "%~dp0" || (pause & exit /b 1)
set "PATH=%CD%\.venv\Scripts;%PATH%"
set "PYTHONUTF8=1"
set "OPENBLAS_NUM_THREADS=1"
set "OMP_NUM_THREADS=1"
if not exist ".venv\Scripts\python.exe" (
  echo Missing LoRa environment. See TOMORROW_START_HERE.md
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m tools.field 11
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo LoRa v1 operation failed. Review the error above.
pause
exit /b %RC%
