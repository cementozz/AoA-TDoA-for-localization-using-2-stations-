import numpy as np
import pytest
from digital.record import Recorder,Windows,replay,segments
def test_windows(tmp_path):
    x=np.ones((2,8),complex)
    with Recorder(tmp_path/'iq',{}) as rec:
        w=Windows(rec,period=6,pre=1,post=1)
        for i in range(8):w.feed(8*i,x,i==2)
    assert [i for _,i,_ in replay(tmp_path/'iq')]==[8,16,24,32,40,48]
def test_capture(tmp_path,out):
    x=np.array([[2+1j]*32,[-3+7j]*32])
    p=tmp_path/'iq'
    with Recorder(p,dict(fs=2e6,station=1)) as rec:
        for index in [2**32-32,0,32,64+1032192,96,160]:
            rec.put(index,x)
    for size in (7,512):
        stream=list(segments(p,size))
        assert len(stream)==4 and np.array_equal(stream[0][1],np.tile(x,3))
    (out/'example_manifest.json').write_bytes((p/'manifest.json').read_bytes())
    f=p/'000001.iq'
    data=f.read_bytes()
    for broken in [data[:-1],bytes(len(data))]:
        f.write_bytes(broken)
        with pytest.raises(ValueError):list(replay(p))
    f.unlink()
    with pytest.raises(FileNotFoundError):list(replay(p))
def test_storage(tmp_path):
    with pytest.raises(IOError):
        with Recorder(tmp_path/'blocked',{},reserve=10**18) as rec:rec.put(0,np.ones((2,4)))
def test_old_session():
    from dfsys.central import Central
    from dfsys.config import load
    c=Central(load('__none__'),log_csv=False)
    def send(session):c.ingest({'status':dict(station=1,session=session)})
    send('old')
    c.chan_offset[1]=.8
    c.fused={'t':10}
    c.pending[1,'target']=[{}]
    send('new')
    assert c.fused is None and not c.pending and c.chan_offset[1] is None
    send('old')
    assert c.status[1]['session']=='new'
