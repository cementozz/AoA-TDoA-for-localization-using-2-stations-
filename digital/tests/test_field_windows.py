"""Field regressions. Use synthetic data only."""
import json
import numpy as np
import pytest
from digital.prepare import manifest
from digital.stream import Server
from dfsys.station import Station, receiver_config
from doa_app.sources.base import TwoChannelSource


def test_status_expires():
    now = [0.]
    srv = Server(manifest(), lambda: now[0])
    def status(sid):
        srv.ingest(dict(status=dict(station=sid, session='first', running=True,
                                    config_version=srv.config_version)))
    status(1)
    status(2)
    srv.eng.refs[1] = dict(valid=True)
    srv.eng.cal = [[.2,.1,4]]*5
    now[0] += 4
    status(2)
    snap = srv.snapshot()
    assert set(snap['receivers']) == {2}
    assert not snap['references'] and not srv.eng.cal
    status(1)
    assert len(srv.snapshot()['receivers']) == 2


def test_api_reset_with_contiguous_numbers():
    cfg = Server(manifest()).cfg
    src = TwoChannelSource(receiver_config(cfg))
    st = Station(1, cfg, src)
    assert st.fs == 2e6 and st.fs_ch == 250000
    assert abs(st.chz.offsets[0]+175000) < 16
    for start in [0, 16384]:
        for ch in [0,1]:
            src.aligner.push(ch, start, np.zeros(16384, 'complex64'))
        assert st.process() == 16384
        if start == 0:
            previous = st.session
            src.aligner.reset()
    assert previous != st.session


def test_capture_only_timer(tmp_path,monkeypatch):
    import sys
    from dfsys import station
    from dfsys.central import make_server
    from doa_app.sources import rspduo_source
    from digital.record import replay

    class Input(TwoChannelSource):
        def start(self):
            self.running=True
            for ch in [0,1]:
                self.aligner.push(ch, 100, np.full(16384, ch+1j, dtype='complex64'))

        def stop(self):
            self.running=False

    monkeypatch.setattr(rspduo_source,'RSPduoSource',Input)
    monkeypatch.setattr(station,'_release_on_close',lambda src:None)
    http,key=make_server(Server(manifest()),'127.0.0.1',port=0)
    try:
        monkeypatch.setattr(sys,'argv',['station','--central',f'http://127.0.0.1:{http.server_port}',
            '--key='+key,'--require-lora','--id','1','--raw-only','--record',str(tmp_path),'--seconds','1'])
        station.main()
        path,=tmp_path.iterdir()
        (epoch,index,x),=list(replay(path))
        assert (epoch,index)==(0,100)
        assert np.all(x[0]==1j) and np.all(x[1]==1+1j)
        assert json.loads((path/'manifest.json').read_text())['sessions']['0']==path.name
    finally:
        http.shutdown()
        http.server_close()


def test_unequal_spacing():
    srv = Server(dict(manifest(), spacing=[.16,.155]))
    assert np.allclose(srv.eng.geo.a[:,0], [-.08,19.9225])
    with pytest.raises(ValueError):
        Server(dict(manifest(), spacing=[.16,0]))


def test_block_indices(tmp_path):
    from digital.record import Recorder, replay
    root = tmp_path/'rx1'
    with Recorder(root, {}) as r:
        for i in [3,11]:
            r.put(i,np.ones((2,8)))
    file = root/'manifest.json'
    meta = json.loads(file.read_text())
    meta['blocks'][1]['start'] += 1
    file.write_text(json.dumps(meta))
    with pytest.raises(ValueError):
        list(replay(root))
