"""Windows LoRa v1 launch menu. No flash or automatic serial writes."""
import getpass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import webbrowser
from ipaddress import ip_address

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT/'field.local.json'
PY = sys.executable
NAMES = ['CHECK_SYSTEM','RUN_DIGITAL_TESTS','RUN_FIELD_REHEARSAL',
         'OPEN_SIMULATION','PREPARE_FIELD_CONFIG','START_CENTRAL_LAPTOP',
         'START_RECEIVER_1','START_RECEIVER_2','START_BOTH_RECEIVERS_LOCAL',
         'CHECK_RECORDINGS','REPLAY_RECORDINGS','BUILD_LILYGO_FIRMWARE',
         'OPEN_SERIAL_MONITOR']


def run(*args, cwd=ROOT):
    subprocess.run([PY,*args], cwd=cwd, check=True)


def system_check():
    import serial.tools.list_ports
    import pyqtgraph, scipy, matplotlib, psutil, lora_phy, PyQt5
    from playwright.sync_api import sync_playwright
    from doa_app import sdrplay_api as api
    from doa_app.sources.rspduo_source import _load_ring_dll
    print(sys.version, PY)
    run('-m','pip','check')
    run('-m','platformio','--version')
    run('-m','ziglang','version')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv('DF_CHROMIUM'))
        print('Chromium', browser.version)
        browser.close()
    print('Free GB', round(shutil.disk_usage(ROOT).free/1e9,1))
    for p in serial.tools.list_ports.comports():
        print(p.device, p.description)
    ring = _load_ring_dll()
    if not ring or ring.ring_rec_size()!=24:
        raise RuntimeError('Missing or incompatible native DLL. See TOMORROW_START_HERE.md')
    print('Native callback samples per tuner',ring.ring_samples())
    lib = api.SDRplayAPI()
    lib.open()
    try:
        version = lib.version()
        print('SDRplay API',version)
        if version != api.SDRPLAY_API_VERSION_SUPPORTED:
            raise RuntimeError('Verify API layout before use')
        radios = [api.describe_device(d) for d in lib.get_devices()]
        for radio in radios:
            print(radio['model'],radio['serial'],radio['rspduo_modes_available'])
        print('Available dual tuners',sum(d['dual_tuner_capable'] for d in radios))
    finally:
        lib.close()


def profile():
    from digital.prepare import validate_live
    from digital.engine import Engine
    cfg = json.loads(PROFILE.read_text(encoding='utf-8-sig'))
    validate_live(cfg)
    Engine(cfg)
    print('Survey review required. Template values are examples.')
    print(json.dumps(cfg,indent=2))
    return cfg


def central():
    from dfsys.central import make_server
    from digital.stream import Server
    cfg = profile()
    if input('Type SURVEYED after verifying settings and timing mode: ') != 'SURVEYED':
        raise ValueError('Cancelled. Use 04 to edit the survey.')
    host = '0.0.0.0' if input('Trusted isolated LAN only. Type LAN for remote receivers, Enter for local: ')=='LAN' else '127.0.0.1'
    http,key = make_server(Server(cfg),host=host)
    url = f'http://127.0.0.1:{http.server_port}'
    print('Real LoRa v1',url,'bind',host,'temporary key',key,flush=True)
    try:
        webbrowser.open(url)
        while True:
            time.sleep(1)
    finally:
        http.shutdown()
        http.server_close()


def receivers(index):
    from dfsys.station import Link
    from digital.prepare import storage
    from doa_app.sources.rspduo_source import _load_ring_dll
    if not _load_ring_dll():
        raise RuntimeError('Native receiver DLL missing. Run 00.')
    both = index==8
    ids = [1,2] if both else [index-5]
    host = '127.0.0.1' if both else (input('Central IPv4 [127.0.0.1]: ').strip() or '127.0.0.1')
    if ip_address(host).version!=4:
        raise ValueError('Use the central laptop IPv4 address')
    port = int(input('Central port [8090]: ') or 8090)
    url = f'http://{host}:{port}'
    key = getpass.getpass('Temporary key from 05: ')
    cfg = Link(url,key,ids[0]).get_config()
    if not cfg.get('lora_v1'):
        raise ValueError('Use the v1 server from 05')
    print('Run',cfg['lora_v1']['run'],'carrier Hz',cfg['lora_v1']['frequency'])
    serials = [input(f'RX{sid} serial from 00 (required with two local radios): ').strip() for sid in ids]
    if both and (not all(serials) or serials[0].lower()==serials[1].lower()):
        raise ValueError('Use two distinct RSPduo serial numbers')
    root = Path(input('Private destination [recordings]: ').strip().strip('"') or 'recordings').resolve()
    root.mkdir(exist_ok=True,parents=True)
    seconds = int(input('Capture seconds [30], 0 until Ctrl+C: ') or 30)
    need = storage(seconds or 30)*len(ids)
    if shutil.disk_usage(root).free < need+200_000_000:
        raise OSError('Insufficient disk space. Choose another destination or a shorter capture.')
    raw = input('Enter for live processing + recording, RAW for capture only: ')=='RAW'
    for sid,serial in zip(ids,serials):
        args = ['--require-lora','--central',url,'--id',str(sid),'--record',str(root/f'RX{sid}')]
        if serial:
            args.extend(['--serial',serial])
        if seconds:
            args.extend(['--seconds',str(seconds)])
        if raw:
            args.append('--raw-only')
        if both:
            subprocess.Popen([PY,'-m','tools.field','child'],creationflags=subprocess.CREATE_NEW_CONSOLE,
                             env=dict(os.environ,FIELD_CHILD=json.dumps([args,key])))
        else:
            station(args,key)


def station(args,key):
    from dfsys.station import main
    sys.argv=['dfsys.station',*args,'--key='+key]
    main()


def recording(sid=None):
    value=input(f'Paste session folder for RX{sid or " to verify"} (contains manifest.json): ').strip().strip('"')
    path=Path(value)
    meta=json.loads((path/'manifest.json').read_text(encoding='utf8'))
    if sid and meta['station']!=sid:
        raise ValueError('Wrong station order')
    return path,meta


def verify():
    from digital.record import replay
    path,m=recording()
    print('RX',m['station'],'complete',m['complete'],'gaps',len(m['gaps']),'drops',m['dropped'])
    n=sum(x.shape[1] for _,_,x in replay(path))
    print('Verified both channels, samples each',n,'seconds',n/m['sample_rate'])
    print('First device index',m['blocks'][0]['start'],'epochs',m['blocks'][-1]['epoch']+1)
    if m['gaps']:
        raise ValueError('Integrity OK but discontinuities present. Keep the data and repeat capture.')
    if input('Decode packet identities offline? [y/N] ').lower()=='y':
        from digital.stream import station_windows, config_for
        total=0
        for obs in station_windows(path,m['station'],config_for(m['lora_v1'],'inspect')):
            print(obs['key'],'CFO Hz',round(obs['cfo'],1),'phase rad',round(obs['phase'],3))
            total+=1
        print('Decoded packets',total)


def replay_pair():
    from digital.stream import paired_replay
    from digital.view import frame, export
    a,m=recording(1)
    b,n=recording(2)
    cfg=m['lora_v1']
    if not cfg or cfg!=n['lora_v1']:
        raise ValueError('Need matching original LoRa v1 profiles')
    through=input('Last matched target sequence at calibration (blank to inspect without finishing): ').strip()
    frames=[]
    for r in paired_replay([a,b],cfg,cal_through=int(through) if through else None):
        print(r['key'],r['quality'])
        frames.append(frame(cfg,r,f"Replay {len(frames)+1}"))
    out=ROOT/f'replay-{uuid.uuid4().hex}.local.html'
    export(out,frames)
    print('Private replay',out)
    webbrowser.open(out.as_uri())


def dispatch(index):
    print(f'LoRa v1   {index:02} {NAMES[index]}',flush=True)
    if index==0:
        system_check()
    elif index==1:
        run('run_digital.py')
        run('run_digital.py','--resume')
    elif index==2:
        run('-m','tools.field_rehearsal')
    elif index==3:
        run('-m','digital.view')
        webbrowser.open((ROOT/'rehearsal.local.html').as_uri())
    elif index==4:
        if not PROFILE.exists():
            run('-m','digital.prepare','--init','--seconds','30')
        print('Edit examples, save and close Notepad. See TOMORROW_START_HERE.md.')
        subprocess.run(['notepad.exe',str(PROFILE)],check=True)
        profile()
    elif index==5:
        central()
    elif index in (6,7,8):
        receivers(index)
    elif index==9:
        verify()
    elif index==10:
        replay_pair()
    elif index==11:
        run('-m','platformio','run','-c','digital.ini','-e','lora32_v21',cwd=ROOT/'firmware/lilygo_tx')
    elif index==12:
        from serial.tools.list_ports import comports
        ports={p.device:p.description for p in comports() if p.vid is not None}
        print('USB ports',ports)
        port=input('Confirmed LilyGO port (COM number including COM): ').strip().upper()
        if port not in ports:
            raise ValueError('No matching USB serial port. Check cable, bridge driver and model.')
        print('Opening serial may reset the board. V starts RF. s status, o stop. Ctrl+] exits.')
        run('-m','serial.tools.miniterm',port,'115200','--eol','LF','--echo')


if __name__=='__main__':
    os.chdir(ROOT)
    child=sys.argv[1]=='child'
    try:
        if child:
            print('LoRa v1 real receiver')
            station(*json.loads(os.environ.pop('FIELD_CHILD')))
        else:
            dispatch(int(sys.argv[1]))
    except KeyboardInterrupt:
        print('Stopped')
    except Exception as exc:
        print('ERROR:',exc,'\nSee TOMORROW_START_HERE.md troubleshooting.',file=sys.stderr)
        sys.exit(1)
    finally:
        if child:
            input('Press Enter to close.')
