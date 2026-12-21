import sys,platform,json,importlib.metadata
from dfsys import config as c
from dfsys.station import receiver_config
def test_profiles(out):
    cfg=c.load()
    default=c.load('__none__')
    assert len(cfg['stations'])==2 and len(default['stations'])==2
    assert default['use_tdoa'] and receiver_config(cfg).decimation==1
    # The local profile is user-editable. Do not export location, key or serial.
    data=dict(saved_tdoa=cfg['use_tdoa'],default_tdoa=default['use_tdoa'],
              front_only=[s['front_only'] for s in cfg['stations']],
              python=sys.version,host=platform.system(),versions={p:importlib.metadata.version(p)
              for p in ['pytest','numpy','scipy','lora-phy','matplotlib','playwright']})
    (out/'profiles.json').write_text(json.dumps(data,indent=2))
