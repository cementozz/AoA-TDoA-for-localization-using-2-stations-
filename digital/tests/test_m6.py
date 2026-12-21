import json
import pytest
from run_digital import verified,sha,journal
from digital.prepare import manifest,storage
from digital.engine import Engine
from digital.stream import config_for
from dfsys.station import channel_plan

def test_evidence(tmp_path):
    receipt=tmp_path/'M0.json'
    log=tmp_path/'M0.log'
    log.write_text('success')
    r=dict(signature='test',passed=True,seconds=1,files={str(log):sha(log)})
    receipt.write_text(json.dumps(r))
    assert verified(receipt,'test') and not verified(receipt,'changed')
    journal(tmp_path,416)
    assert 'PASS' in (tmp_path/'RUN.md').read_text('utf8')
    log.write_text('changed')
    assert not verified(receipt,'test')
    receipt.write_text('{')
    assert not verified(receipt,'test')
    r.update(passed=False)
    receipt.write_text(json.dumps(r))
    journal(tmp_path,416)
    assert 'FAIL' in (tmp_path/'RUN.md').read_text('utf8')
def test_field():
    assert storage(30)==960000000
    with pytest.raises(ValueError):storage(-1)
    cfg=manifest()
    assert not cfg['timing_enabled']
    e=Engine(cfg)
    d=config_for(cfg,1)
    assert len(channel_plan(d))==1
    assert d['center_freq_hz']-channel_plan(d)[0]['freq_hz']==175000
    e.cal=[[.2,.3,10]]*5
    e.finish_calibration()
    assert e.cfg['calibration'] is None
    e.reset()
    assert e.cfg['calibration']==[6,14] and e.bias is None
    with pytest.raises(ValueError):Engine(dict(cfg,stations=[[1,2],[1,2]]))
