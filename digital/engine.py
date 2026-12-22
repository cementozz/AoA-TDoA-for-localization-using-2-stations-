"""Single-channel LoRa v1 measurements. Shared by replay and experimental online mode."""
from collections import OrderedDict,deque
from dataclasses import asdict
import math
import numpy as np
from .geometry import Array,Grid,M_NS,wrap
from .phy import FS,Key,receive
from .references import ReferenceFit

def profile(stations=((0,0),(20,10)),beacons=((1,5,30),(2,-15,8)),run=42,headings=(0,0),spacing=.16):
    return dict(stations=stations,beacons=beacons,run=run,headings=headings,spacing=spacing,
        target=101,frequency=869525000.,sigma_ns=20,phase_deg=7,limit_ns=50,calibration=None)

def observe(iq,start,station,epoch,config):
    registry={int(row[0]):1 for row in config['beacons']}
    registry[config['target']]=2
    m=receive(iq,config['run'],registry)
    m['key']=asdict(m['key'])
    m.update(station=station,epoch=epoch,index=int(start))
    return m

def trusted(m):
    return (m['residual']<.26 and m['score']>.75 and m['peak_ratio']<.88
            and m['phase_sd']<.17 and m['coherence']>.83)

class Engine:
    def __init__(self,cfg):
        self.cfg=cfg
        spacing=np.asarray(cfg['spacing'],dtype=float)
        if spacing.shape not in ((),(2,)) or not np.isfinite(spacing).all() or np.any(spacing<=0):
            raise ValueError('Specify one positive spacing or [RX1, RX2] metres')
        if type(cfg['run']) is not int or len(cfg['beacons'])>3 or not all(0<cfg[f] and math.isfinite(cfg[f]) for f in ('phase_deg','sigma_ns','limit_ns','frequency')):
            raise ValueError('invalid geometry or uncertainty')
        if not 0<cfg['run']<=(2**32-1) or not all(isinstance(i,int) and 0<i<=65535 for i in [cfg['target']]+[v[0] for v in cfg['beacons']]):
            raise ValueError('invalid identities')
        self.cal_point=cfg.get('calibration')
        self.beacons={k:(x,y) for k,x,y in cfg['beacons']}
        if len(self.beacons)!=len(cfg['beacons']) or not self.beacons or cfg['target'] in self.beacons:
            raise ValueError('beacon IDs')
        self.geo=Array(cfg['stations'],cfg['headings'],cfg['spacing'],cfg['frequency'])
        if not np.isfinite(self.geo.s).all() or self.geo.u.shape!=(2,2) or not np.isfinite(self.geo.u).all():
            raise ValueError('invalid stations')
        for p in list(self.beacons.values())+([] if self.cal_point is None else [self.cal_point]):
            if len(p)!=2 or not np.isfinite(self.geo.predict(p)[0]).all():raise ValueError('invalid survey')
        self.grid=Grid(self.geo,96,1)
        self.epochs={}
        self.retired=set()
        self.seen=OrderedDict()
        self.latest={}
        self.oldboot=set()
        self.reset()
    def reset(self):
        self.cfg['calibration']=self.cal_point
        self.pending=OrderedDict()
        self.fit=ReferenceFit()
        self.bias=None
        self.cal=[]
        self.cal_last=None
        self.refs={}
        self.result={'quality':'awaiting references'}
        self.last_time=-np.inf
    def epoch(self,s,e):
        if (s,e) in self.retired:return False
        if s in self.epochs and self.epochs[s]!=e:
            self.retired.add((s,self.epochs[s]))
            self.reset()
        self.epochs[s]=e
        return True
    def accept(self,m):
        k=Key(**m['key'])
        s=m['station']
        if (s not in (1,2) or k.run!=self.cfg['run'] or
            k.role!=(1 if k.tx in self.beacons else 2 if k.tx==self.cfg['target'] else None)
            or (k.tx,k.boot) in self.oldboot or k in self.seen):return None
        if not self.epoch(s,m['epoch']):return None
        old=self.latest.get(k.tx)
        if old is not None and old[0]==k.boot and k.seq<=old[1]:return None
        p=self.pending.setdefault(k,{})
        if s in p:return None
        p[s]=m
        while len(self.pending)>128:self.pending.popitem(last=False)
        if len(p)!=2:return None
        self.pending.pop(k)
        if old is not None and old[0]!=k.boot:self.oldboot.add((k.tx,old[0]))
        self.latest[k.tx]=(k.boot,k.seq)
        self.seen[k]=1
        if len(self.seen)>1024:self.seen.popitem(last=False)
        a,b=p[1],p[2]
        t=(a['index']+a['sample'])/FS
        obs=((b['index']-a['index'])+(b['sample']-a['sample']))*1e9/FS
        if t<=self.last_time:return None
        self.last_time=t
        phase=np.array([a['phase'],b['phase']])
        if k.role==1:
            ph,d=self.geo.predict(self.beacons[k.tx])
            self.refs[k.tx]=dict(time=t,valid=all(map(trusted,(a,b))),offset=obs-d/M_NS,
                              phase=wrap(phase-ph).tolist())
            if self.refs[k.tx]['valid']:self.fit.put(t,k.tx,wrap(phase-ph),obs-d/M_NS)
            return None
        meta=dict(key=asdict(k),epoch=[str(a['epoch']),str(b['epoch'])],sample_time=t,
                  diagnostics=[{f:r.get(f) for f in ('index','sample','snr_db','phase','score','cfo','coherence','residual','phase_sd','ppm','peak_ratio')} for r in (a,b)])
        v=self.fit.predict(t)
        if not v or not all(map(trusted,(a,b))):
            self.result=dict(meta,quality='reference unavailable' if not v else 'signal rejected',best=None)
            return self.result
        phase=wrap(phase-v['phase'])
        ns=obs-v['offset']
        if self.cfg.get('calibration') is not None:
            ph,d=self.geo.predict(self.cfg['calibration'])
            if self.cal_last and (t-self.cal_last[0]>3 or self.cal_last[1]!=k.boot):
                self.cal.clear()
            self.cal_last=(t,k.boot)
            self.cal.append([*wrap(phase-ph),ns-d/M_NS])
            self.result=dict(meta,quality='calibrating',count=len(self.cal))
            return self.result
        if self.bias is not None:
            phase=wrap(phase-self.bias[:2])
            ns-=self.bias[2]
        st=math.hypot(self.cfg['sigma_ns'],v['sigma'])
        sd=np.hypot(np.radians(self.cfg['phase_deg']),v['spread'])
        dd=ns*M_NS if self.cfg.get('timing_enabled',True) and st<=self.cfg['limit_ns'] else None
        result=self.grid.solve(phase,sd,dd,st*M_NS,detail=True)
        result['timing_reason']=('used' if result['timing'] else
            'disabled in profile' if not self.cfg.get('timing_enabled',True) else
            'timing uncertainty' if dd is None else 'outside physical bound')
        result.update(meta,phase=phase.tolist(),tdoa_ns=float(ns),sigma_ns=st,
            reference_ids=v['ids'],age=v['age'],drift_ppm=v['drift']/1000)
        self.result=result
        return result
    def finish_calibration(self):
        if len(self.cal)<5:raise ValueError('need five calibration pairs')
        z=np.asarray(self.cal[-20:])
        ph=np.angle(np.mean(np.exp(1j*z[:,:2]),axis=0))
        if not np.isfinite(z).all():
            raise ValueError('non-finite calibration readings')
        if np.std(wrap(z[:,:2]-ph),axis=0).max()>.25:
            raise ValueError('unstable phase calibration (spread above 0.25 rad)')
        # In phase-only mode retain median delay for diagnostics. The solver
        # excludes timing until a new timing-enabled session is calibrated.
        if self.cfg.get('timing_enabled',True) and np.std(z[:,2])>35:
            raise ValueError('unstable timing calibration (spread above 35 ns)')
        self.bias=np.r_[ph,np.median(z[:,2])]
        self.cal.clear()
        self.cfg['calibration']=None
        self.result={'quality':'ready'}
