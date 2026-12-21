@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" run_digital.py --resume %*
if errorlevel 1 pause
