"""Two synthetic real-time callback streams. Uses the DLL, no SDR or transmitters."""
import ctypes as C
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import threading
import time

import numpy as np
from digital.prepare import manifest
from digital.stream import config_for
from digital.record import Recorder,replay
from dfsys.station import Station,receiver_config
from doa_app import sdrplay_api as api
from doa_app.sources.rspduo_source import RSPduoSource,_load_ring_dll


def check(sid,folder):
    cfg=config_for(manifest(),'synthetic')
    src=RSPduoSource(receiver_config(cfg))
    ring=src._ring=_load_ring_dll()
    ring.ring_reset()
    callbacks=[api.StreamCallback_t(C.cast(fn,C.c_void_p).value) for fn in (ring.streamA,ring.streamB)]
    st=Station(sid,cfg,src)
    st.raw_only=True
    thread=threading.Thread(target=src._native_worker,daemon=True)
    thread.start()
    base=2**32-2000000
    size=20000
    total=60000000
    a=(C.c_short*size)(*([123]*size))
    b=(C.c_short*size)(*([-456]*size))
    params=api.StreamCbParamsT()
    path=Path(folder)/str(sid)
    with Recorder(path,dict(station=sid,sample_rate=2e6,mode='synthetic')) as st.recorder:
        start=time.perf_counter()
        for i in range(0,total,size):
            params.firstSampleNum=base+i
            for cb,x,y in zip(callbacks,[a,b],[b,a]):
                cb(x,y,C.byref(params),size,0,None)
            st.process()
            time.sleep(max(0,start+(i+size)/2e6-time.perf_counter()))
        while st.pos<total and time.perf_counter()-start<35:
            st.process()
            time.sleep(.005)
        src._stop_evt.set()
        thread.join(2)
    elapsed=time.perf_counter()-start
    meta=json.loads((path/'manifest.json').read_text())
    assert meta['complete'] and not meta['gaps'] and not meta['dropped']
    count=0
    for epoch,index,x in replay(path):
        assert not epoch and index==base+count
        assert np.all(x[0]==(123-456j)/32768) and np.all(x[1]==(-456+123j)/32768)
        count+=x.shape[1]
    assert count==total and st.gaps==0
    return dict(station=sid,samples=count,write_s=round(elapsed,3),blocks=len(meta['blocks']),gaps=st.gaps)


if __name__=='__main__':
    if shutil.disk_usage('.').free<2_500_000_000:
        raise OSError('Need 2.5 GB temporary space')
    with TemporaryDirectory(dir='.') as tmp, ProcessPoolExecutor(2) as pool:
        for report in pool.map(check,(1,2),(tmp,tmp)):
            print(report)
