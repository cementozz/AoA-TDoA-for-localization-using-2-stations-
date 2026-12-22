"""Local-only two-station rehearsal. Run python -m tools.field_rehearsal.

No device or RF access. Generates ~720 MB temporary IQ per case, deleted
after verified replay. Use the working directory for temporary storage.
"""
import json
import shutil
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from scipy.signal import resample_poly
from digital.stream import Server, paired_replay
from digital.prepare import manifest, validate_live
from digital.trial import windows
from digital.record import Recorder
from dfsys.central import make_server
from dfsys.station import Link, Station, receiver_config
from doa_app.sources.base import TwoChannelSource


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def exercise(count, timing):
    cfg = manifest()
    cfg['beacons'] = cfg['beacons'][:count]
    cfg['timing_enabled'] = timing
    validate_live(cfg)
    server = Server(cfg)
    rng = np.random.default_rng(67)
    with TemporaryDirectory(dir='.') as tmp, ExitStack() as stack:
        http, key = make_server(server, '127.0.0.1', port=0)
        stack.callback(http.server_close)
        stack.callback(http.shutdown)
        stations, paths, received = [], [], []
        for sid in (1, 2):
            link = Link(f'http://127.0.0.1:{http.server_port}', key, sid)
            c = link.get_config()
            src = TwoChannelSource(receiver_config(c))
            src.running = True
            st = Station(sid, c, src, sender=link.send)
            path = Path(tmp)/str(sid)
            paths.append(path)
            st.recorder = stack.enter_context(Recorder(path, dict(
                station=sid, sample_rate=st.fs, frequency=c['center_freq_hz'],
                lora_v1=c['lora_v1'])))
            stations.append(st)
        starts = [0, 174390*8]
        prev = [0, 0]
        calibration = windows(cfg, 24, truth=cfg['calibration'])
        validation = windows(cfg, 24, truth=(10, 20))
        for j, (cal, test) in enumerate(zip(calibration, validation, strict=True)):
            sid, n, x = cal if j < 36 else test
            st = stations[sid-1]
            begin = prev[sid-1] or starts[sid-1]+1800000
            end = starts[sid-1]+(j//2)*1000000+2200000
            prev[sid-1] = end
            z = resample_poly(x, 8, 1, axis=1)
            z *= np.exp(-2j*np.pi*175000*np.arange(z.shape[1])/2e6)
            raw = rng.standard_normal((2,end-begin)).astype('complex64')*.002
            raw[:, 8*n-begin:8*n-begin+z.shape[1]] += z
            for i in range(0, raw.shape[1], 65536):
                for ch in (0, 1):
                    st.src.aligner.push(ch, begin+i, raw[ch,i:i+65536])
                st.process()
            st.sender(dict(status=st.status(), meas=st.take_outbox()))
            if j % 4 == 3:
                limit = time.monotonic()+3
                while True:
                    state = link._req('/api/state')
                    if state['pairs'] == j//4+1:
                        break
                    require(time.monotonic()<limit, 'Target pair missing')
                    time.sleep(.02)
                received.append(state)
            if j == 35:
                require(state.get('count')==6, 'Expected six calibration pairs')
                require(link._req('/api/cmd',dict(cmd='finish'))['ok'], 'Calibration failed')
        stack.close()
        for st,path in zip(stations,paths):
            meta = json.loads((path/'manifest.json').read_text())
            require(meta['complete'] and not meta['gaps'] and not meta['dropped'], 'Capture fault')
            require(st.counts['v1']==24 and not st.gaps, 'Station packet loss')
        events = list(paired_replay(paths, cfg, chunk=15643, cal_through=8))
        require(len(events)==12, 'Replay missed targets')
        require(events==list(paired_replay(paths,cfg,chunk=65536,cal_through=8)),
                'Changed replay chunk size changed results')
        for event,live in zip(events,received,strict=True):
            for field in ('key','quality','best','tdoa_ns','timing','regions'):
                require(event.get(field)==live.get(field), f'Replay mismatch in {field}')
        for event in events[-3:]:
            require(event['timing']==timing, 'Unexpected timing mode')
            if timing:
                require(event['best']==[10.,20.], 'Unexpected synthetic fix')
            else:
                require(event['quality']=='ambiguous' and event['best'] is None, 'Mirror ambiguity lost')
        return dict(beacons=count, timing_enabled=timing, packets_per_rx=24,
                    matched_targets=12, calibration_pairs=6, validation_pairs=3,
                    final_status=events[-1]['quality'], last_position_m=events[-1]['best'],
                    replay_agrees=True, gap_count=0)


if __name__ == '__main__':
    require(shutil.disk_usage('.').free>=1_200_000_000, 'Need 1.2 GB free temporary space')
    for settings in [(1, True), (2, True), (2, False)]:
        print(json.dumps(exercise(*settings)), flush=True)
