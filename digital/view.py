"""Offline map, raw replay and opt-in laboratory server."""
import json,argparse,time
from pathlib import Path
import numpy as np
from .engine import Engine,profile
from .geometry import M_NS
from .stream import Server,paired_replay

def frame(cfg,r,name='Live',truth=None):
    g=Engine(cfg).geo
    data=dict(name=name,stations=cfg['stations'],phase_centers=g.a.tolist(),beacons=cfg['beacons'],
              frequency=cfg['frequency'],truth=truth,**r)
    if 'phase' in r:
        data['rays']=[[x.tolist() for x in v] for v in g.rays(r['phase'])]
        data['intersections']=[x.tolist() for x in g.intersections(r['phase'])]
    return data

def examples():
    from .trial import demo
    cfg=profile()
    events=demo(cfg,n=10)
    frames=[frame(cfg,events[-1],'01   Hybrid fix',[10,20])]
    for y,timing,label in [(0,True,'02   Mirror tie'),(10,False,'03   Weak timing')]:
        c=profile(stations=((0,0),(20,y)))
        e=Engine(c)
        ph,d=e.geo.predict([10,20])
        r=e.grid.solve(ph,.08,d if timing else None,6,detail=True)
        r.update(phase=ph.tolist(),tdoa_ns=float(d/M_NS),sigma_ns=20 if timing else 150)
        frames.append(frame(c,r,label,[10,20]))
    frames.extend([frame(cfg,dict(quality='references expired'),'04   Beacon loss'),
        frame(cfg,dict(quality='awaiting references'),'05   Receiver restart'),
        frame(cfg,events[-2],'06   Recovery',[10,20])])
    return frames

def export(dest,frames):
    page=Path(__file__).resolve().parents[1]/'dfsys/web/lora.html'
    text=page.read_text(encoding='utf8')
    if not frames:raise ValueError('No matched targets. Check antenna pairing, IDs and packet decoding.')
    data=json.dumps(frames,allow_nan=False,separators=(',',':')).replace('<',r'\u003c')
    Path(dest).write_text(text.replace('const frames=null','const frames='+data),encoding='utf8')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--profile',type=Path)
    p.add_argument('--out',default='rehearsal.local.html')
    p.add_argument('--cal-through',type=int,help='last matched calibration target sequence in a single boot replay')
    m=p.add_mutually_exclusive_group()
    m.add_argument('--listen',metavar='BIND_IP')
    m.add_argument('--replay',nargs=2,metavar=('RX1','RX2'))
    a=p.parse_args()
    if (a.listen or a.replay) and not a.profile:p.error('Supply a reviewed --profile')
    if a.profile:cfg=json.loads(a.profile.read_text(encoding='utf8'))
    if a.listen:
        from .prepare import validate_live
        try:validate_live(cfg)
        except ValueError as exc:p.error(str(exc))
        from dfsys.central import make_server
        http,key=make_server(Server(cfg),host=a.listen)
        print(f'Private network only. Port {http.server_port}, station key {key}',flush=True)
        try:
            while True:time.sleep(1)
        except KeyboardInterrupt:http.shutdown();http.server_close()
    elif a.replay:
        export(a.out,[frame(cfg,r,f'Replay {i+1}') for i,r in enumerate(paired_replay(a.replay,cfg,cal_through=a.cal_through))])
    else:export(a.out,examples())
if __name__=='__main__':main()
