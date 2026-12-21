@echo off
cd /d "%~dp0"
set /p "CENTRAL=Central URL including port: "
set /p "KEY=Temporary station key: "
set /p "SID=Station ID (1 or 2): "
".venv\Scripts\python.exe" -m dfsys.station --central "%CENTRAL%" --key "%KEY%" --id "%SID%"
pause
