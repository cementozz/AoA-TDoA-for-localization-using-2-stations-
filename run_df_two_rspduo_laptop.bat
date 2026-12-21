@echo off
rem Both RSPduos on THIS laptop (no Raspberry Pi): laptop program + station 1 + station 2,
rem each in its own window. Station 1 = RSPduo S/N DEVICE_A, station 2 = S/N DEVICE_B
rem (change the serials below if you swap the units between the two antenna positions).
cd /d "%~dp0"
set PY=.venv\Scripts\python.exe
set /p "S1=Enter S1: "
set /p "S2=Enter S2: "
%PY% -c "from dfsys import config as c; cfg=c.load(); c.ensure_token(cfg); c.save(cfg)"
for /f "usebackq delims=" %%k in (`%PY% -c "import json;print(json.load(open('df_config.json'))['token'])"`) do set KEY=%%k
for /f "usebackq delims=" %%p in (`%PY% -c "import json;print(json.load(open('df_config.json'))['port'])"`) do set PORT=%%p
start "DF laptop (map)" %PY% -m dfsys.central --port %PORT%
timeout /t 3 /nobreak >nul
start "DF station 1 (RSPduo %S1%)" %PY% -m dfsys.station --central http://127.0.0.1:%PORT% --key %KEY% --id 1 --serial %S1%
timeout /t 4 /nobreak >nul
start "DF station 2 (RSPduo %S2%)" %PY% -m dfsys.station --central http://127.0.0.1:%PORT% --key %KEY% --id 2 --serial %S2%
timeout /t 2 /nobreak >nul
start "" "http://localhost:%PORT%/?k=%KEY%"
echo Started. Close the three windows to stop.
