import json
import numpy as np
import pytest
from digital.engine import profile, Engine, observe
from digital.trial import demo,replay_demo,windows,stress
from digital.references import ReferenceFit

def test_identity():
    cfg=profile()
    e=Engine(cfg)
    a,b=[observe(x,n,s,1,cfg) for s,n,x in windows(cfg,1)]
    def edit(m,**kw):return dict(m,key={**m['key'],**kw})
    for m in [a,a,edit(b,tx=2),edit(b,seq=1),edit(b,run=41),edit(b,boot=7),edit(b,role=2)]:
        assert e.accept(m) is None and not e.refs
    e.accept(b)
    assert set(e.refs)=={1} and len(e.fit.rows)==1
    e.accept(a);e.accept(b)
    assert len(e.fit.rows)==1
    for m in [a,b]: e.accept(dict(edit(m,boot=8),index=m['index']+250000))
    for m in [a,b]: e.accept(dict(edit(m,seq=10),index=m['index']+500000))
    assert len(e.fit.rows)==2
    assert e.epoch(1,2) and not e.fit.rows and not e.pending
    assert not e.epoch(1,1)
    with pytest.raises(ValueError): Engine(profile(beacons=[(1,3,4),(1,5,6)]))
def test_reference_disagreement():
    for n in (1,2,3):
        f=ReferenceFit()
        for t in range(12):
            i=t%n
            f.put(t,i,[.2,-.3],350*t+7+90*(i==1))
        r=f.predict(11.5)
        if n==2:assert r is None
        else:
            assert r['offset']==pytest.approx(4032)
            assert 1 not in r['ids']
        assert f.predict(15) is None
def test_atomic():
    e=Engine(profile())
    e.cal=[[.2,.3,4]]*4+[[.1,.7,300]]
    with pytest.raises(ValueError):e.finish_calibration()
    assert e.bias is None
    e.cal=[[.1,-.2,20]]*5
    e.finish_calibration()
    assert np.allclose(e.bias,[.1,-.2,20])
    e.reset()
    assert e.bias is None
def test_loop(tmp_path,out):
    ev=demo(folder=tmp_path)
    assert ev==replay_demo(profile(),tmp_path,311)
    assert all(r['best'] is None for r in ev[:3])
    assert all(np.linalg.norm(np.subtract(r['best'],[10,20]))<=2 for r in ev[3:])
    assert abs(ev[-1]['drift_ppm']-1.1)<.03
    cfg=profile();cfg['limit_ns']=10
    cfg['beacons']=cfg['beacons'][::-1]
    degraded=replay_demo(cfg,tmp_path,1536)
    assert not degraded[-1]['timing'] and degraded[-1]['best'] is None
    (out/'events.json').write_text(json.dumps([{k:v for k,v in r.items() if k!='cells'} for r in ev],indent=2))
def test_reflections(out):
    rows=stress(out)
    assert len(rows)==27
    assert all(r['accepted'] and abs(r['full_ns'])<10 for r in rows if r['case']=='clean')
    assert all(not r['accepted'] for r in rows if r['case']=='late')
    # Single blocked paths can pass CRC and coherence. Keep this failure visible.
    assert all(abs(r['full_ns'])>250 for r in rows if r['case']=='blocked')

def test_phase_only_with_unstable_delay():
    from digital.prepare import manifest
    for enabled in (False,True):
        cfg=manifest()
        cfg['timing_enabled']=enabled
        engine=Engine(cfg)
        engine.cal=[[.1,-.2,v] for v in [-50,50]*3]
        if enabled:
            with pytest.raises(ValueError,match='timing'):
                engine.finish_calibration()
            assert engine.bias is None and engine.cfg['calibration'] is not None
        else:
            engine.finish_calibration()
            assert np.allclose(engine.bias[:2],[.1,-.2])
            assert not engine.cfg['timing_enabled']
        engine.reset()
        engine.cal=[[v,-.2,0] for v in [-.5,.5]*3]
        with pytest.raises(ValueError,match='phase'):
            engine.finish_calibration()
        assert engine.bias is None

def test_field_profile_must_declare_calibration_and_timing():
    from digital.prepare import manifest, validate_live
    cfg=manifest()
    validate_live(cfg)
    for change in [dict(calibration=None),dict(timing_enabled='false')]:
        with pytest.raises(ValueError):validate_live(dict(cfg,**change))
    with pytest.raises(ValueError):validate_live(profile())

def test_stale_calibration_cannot_be_committed():
    from digital.prepare import manifest
    from digital.stream import Server
    srv=Server(manifest(),clock=lambda:10)
    srv.eng.cal=[[.2,.1,4]]*6
    srv.eng.result={'quality':'calibrating'}
    srv.last=6
    with pytest.raises(ValueError,match='fresh'):srv.command('finish')
    assert srv.eng.bias is None
    srv.last=10
    srv.command('finish')
    assert srv.eng.bias is not None
