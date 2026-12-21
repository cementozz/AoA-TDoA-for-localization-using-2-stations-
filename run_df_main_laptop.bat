@echo off
rem MAIN laptop: map + calibration/fusion + station 1 (RSPduo S/N DEVICE_A on this laptop).
rem Station 2 runs on the second laptop (run_df_station.bat there).
cd /d "%~dp0"
set PY=.venv\Scripts\python.exe
set /p "S1=Enter S1: "
%PY% -c "from dfsys import config as c; cfg=c.load(); c.ensure_token(cfg); c.save(cfg)"
for /f "usebackq delims=" %%k in (`%PY% -c "import json;print(json.load(open('df_config.json'))['token'])"`) do set KEY=%%k
for /f "usebackq delims=" %%p in (`%PY% -c "import json;print(json.load(open('df_config.json'))['port'])"`) do set PORT=%%p
start "DF laptop (map)" %PY% -m dfsys.central --port %PORT%
timeout /t 3 /nobreak >nul
start "DF station 1 (RSPduo %S1%)" %PY% -m dfsys.station --central http://127.0.0.1:%PORT% --key %KEY% --id 1 --serial %S1%
timeout /t 2 /nobreak >nul
start "" "http://localhost:%PORT%/?k=%KEY%"
echo.
echo On the SECOND laptop, put these two values into run_df_station.bat:
%PY% -c "from doa_app.remote import lan_addresses; print('   LAPTOP_IP = ' + ', '.join(lan_addresses()) + '   (use the one on the shared Wi-Fi)')"
echo    KEY       = %KEY%
echo.
pause
