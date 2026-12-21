@echo off
rem Start the DoA GUI with the built-in simulator (no hardware needed)
cd /d "%~dp0"
".venv\Scripts\python.exe" -m doa_app --simulator
if errorlevel 1 pause
