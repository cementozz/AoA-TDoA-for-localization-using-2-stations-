@echo off
rem Laptop: DF central processing + web map.  Add --simulate to test without hardware.
cd /d "%~dp0"
".venv\Scripts\python.exe" -m dfsys.central %*
pause
