@echo off
rem Phone-only mode: no desktop window. Control everything from the phone.
rem Add --simulator to test without the RSPduo.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m doa_app.remote %*
pause
