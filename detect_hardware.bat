@echo off
rem Identify the SDRplay model and check Dual-Tuner (two-antenna) capability
cd /d "%~dp0"
".venv\Scripts\python.exe" tools\detect_hardware.py
pause
