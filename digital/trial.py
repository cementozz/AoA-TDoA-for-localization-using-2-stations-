"""Scheduled LoRa windows with independent receiver sample clocks."""
import numpy as np
from .geometry import M_NS
from .phy import FS,Key,synth,receive
from .engine import Engine,observe,profile
from .record import Recorder,segments
from .campaign import save
def windows(cfg,n=12,seed=47,truth=(10,20)):
    gen=Engine(cfg)
    b=cfg['beacons']
    for j in range(n):
        isref=j%2==0
        tx,x,y=b[(j//2)%len(b)] if isref else (cfg['target'],*truth)
        key=Key(1 if isref else 2,tx,cfg['run'],293+tx,j//2)
        phase,d=gen.geo.predict([x,y])
        for i in (0,1):
            ppm=(-.41,.69)[i]
            time=1+j*.5
            fractional=ppm*1e-6*time*FS+i*d/M_NS*FS*1e-9
            index=int(time*FS)+i*174390+round(fractional)
            iq=synth(key,fractional-round(fractional),(-925,1350)[i],phase[i]+(.3,-.8)[i]+time*.001,ppm,36,seed+2*j+i)
            yield i+1,index,iq
def demo(cfg=None,n=14,folder=None):
    cfg=cfg or profile()
    eng=Engine(cfg)
    rec=[]
    if folder:
        rec=[Recorder(folder/str(i),dict(station=i,fs=FS,mode='synthetic packet windows')) for i in (1,2)]
    events=[]
    try:
        for s,start,x in windows(cfg,n):
            if rec:rec[s-1].put(start,x,'scheduled')
            m=observe(x,start,s,1,cfg)
            r=eng.accept(m)
            if r:events.append(r)
    finally:
        for f in rec:f.close()
    return events
def replay_demo(cfg,folder,chunk):
    engine=Engine(cfg)
    out=[]
    trains=[segments(folder/str(i),chunk) for i in (1,2)]
    for pair in zip(*trains,strict=True):
        for s,((_,start),x) in enumerate(pair,1):
            r=engine.accept(observe(x,start,s,1,cfg))
            if r:out.append(r)
    return out
def stress(out):
    from .engine import trusted
    from .phy import SFD
    from dfsys.dsp import fine_delay
    from scipy.signal import correlate
    rows=[]
    for name,direct,amp,delay in [('clean',1,0,0),('weak',1,.25,100),('blocked',0,1,300),
        ('late',1,1.3,18000)]+[('echo',1,.8,k) for k in [10,50,100,300,1000]]:
        for j in range(3):
            key=Key(2,101,42,17,j)
            b=synth(key,phase=.25,snr=33,seed=j+70,direct=direct,echoes=[(delay,amp*np.exp(1j*j*1.8),-1.3)])
            a=synth(key,phase=.25,snr=33,seed=j)
            corr=abs(correlate(b[0],a[0],mode='full',method='fft'))
            coarse=(int(corr.argmax())-len(a[0])+1)*1e9/FS
            base=fine_delay(a[0],b[0],FS,max_cfo_hz=40)
            r=dict(case=name,trial=j,delay=delay,coarse_ns=coarse,legacy_ns=base['lag_s']*1e9 if base else '',
                   decoded=0,accepted=0,preamble_ns='',full_ns='',phase_error_rad='',fit_error='')
            try:
                m=receive(b,42,{101:2})
                r.update(decoded=1,accepted=int(trusted(m)),preamble_ns=(m['preamble']-800-SFD)*1e9/FS,
                    full_ns=(m['sample']-800-SFD)*1e9/FS,phase_error_rad=m['phase']-.25,fit_error=m['residual'])
            except ValueError:pass
            rows.append(r)
    save(out/'multipath.csv',rows)
    return rows
