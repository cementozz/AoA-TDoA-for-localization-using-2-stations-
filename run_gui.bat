@echo off
rem Start the DoA GUI (RSPduo selected by default)
cd /d "%~dp0"
".venv\Scripts\python.exe" -m doa_app %*
if errorlevel 1 pause
