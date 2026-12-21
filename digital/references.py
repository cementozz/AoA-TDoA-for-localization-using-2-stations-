"""Fixed one-reference-slot per second stress test. No target truth in the clock fit."""
from collections import deque
import numpy as np
from .geometry import wrap,M_NS

class ReferenceFit:
    def __init__(self):
        self.rows=deque(maxlen=24)
    def put(self,t,key,phase,offset_ns):
        if np.isfinite([t,*phase,offset_ns]).all():
            self.rows.append((t,key,np.asarray(phase),offset_ns))
    def predict(self,t):
        rows=sorted([v for v in self.rows if 0<=t-v[0]<12],key=lambda x:x[0])
        if len(rows)<4 or t-rows[-1][0]>2.6: return None
        x=np.array([r[0]-t for r in rows])
        ids=np.array([r[1] for r in rows])
        y=np.array([r[3] for r in rows])
        ph=np.array([r[2] for r in rows])
        if np.ptp(x)<1: return None
        # Median slopes within a reference remove its constant offset.
        a,b=np.triu_indices(len(x),1)
        keep=(ids[a]==ids[b])&(x[b]-x[a]>.2)
        if not keep.any():return None
        slope=np.median((y[b[keep]]-y[a[keep]])/(x[b[keep]]-x[a[keep]]))
        pred=y-slope*x
        valid=np.zeros(len(x),bool)
        for key in set(ids):
            group=ids==key
            if x[group].max()>=-3.6 and group.sum()>=2:valid|=group
        if valid.sum()<3:return None
        keys=sorted(set(ids[valid]))
        med=np.array([np.median(pred[ids==k]) for k in keys])
        pc=np.array([np.angle(np.exp(1j*ph[ids==k]).mean(0)) for k in keys])
        if len(keys)==2 and (np.ptp(med)>55 or abs(wrap(pc[0]-pc[1])).max()>.55):return None
        if len(keys)>=3:
            delta=np.abs(wrap(pc[:,None]-pc)).max(-1)
            votes=((abs(med[:,None]-med)<55)&(delta<.55)).sum(1)
            if max(votes)<2:return None
            valid &= np.isin(ids,np.array(keys)[votes>=2])
        valid &= abs(pred-np.median(pred[valid]))<60
        if valid.sum()<3 or t-max(x[valid]+t)>3.6:return None
        A=np.column_stack((np.ones(valid.sum()),x[valid]))
        beta=np.linalg.lstsq(A,y[valid],rcond=None)[0]
        residual=y[valid]-A@beta
        phase=np.angle(np.mean(np.exp(1j*ph[valid]),0))
        spread=np.sqrt(np.mean(wrap(ph[valid]-phase)**2,0))
        if max(spread)>.45:return None
        sigma=max(5.,np.std(residual)*np.sqrt(1+np.linalg.pinv(A.T@A)[0,0]))
        return dict(offset=float(beta[0]),drift=float(beta[1]),phase=phase,sigma=float(sigma),
                    spread=spread,age=float(-max(x[valid])),ids=list(map(int,sorted(set(ids[valid])))))

def experiment(out,seed,full):
    from .campaign import layout,save,score
    geo=layout(40,37)
    rows=[]
    for run in range(10 if full else 2):
        rng=np.random.default_rng(seed+41+run)
        survey=rng.normal(0,.3,(3,2))
        t=np.arange(60)
        loss=rng.random((60,3))<.08
        noise=rng.normal(size=(60,3,3))
        clock=1000+900*t+np.sin(t/4)*10
        hw=np.array([.32,-.46])+np.column_stack((.003*t,-.004*t))
        for style in ['diverse','nearby']:
            beacons=np.array([[0,35],[-25,-17],[34,-23]] if style=='diverse' else [[0,35],[2,32],[4,35]])+rng.normal(0,1,(3,2))
            ph,d=geo.predict(beacons)
            pp,dd=geo.predict(beacons+survey)
            for keys in [[0],[1],[2],[0,1],[0,1,2]]:
                fit=ReferenceFit()
                errs=[];ages=[];hits=0;recovery=None
                for k in t:
                    j=keys[k%len(keys)]
                    blocked=20<=k<30 and (j==0 or style=='nearby')
                    bias=(j==0 and 39<=k<51)
                    if not blocked and not loss[k,j]:
                        hits+=1
                        fit.put(k,j+1,wrap(ph[j]-pp[j]+hw[k]+noise[k,j,:2]*.04+bias*.8),
                            clock[k]+(d[j]-dd[j])/M_NS+noise[k,j,2]*9+3*j+bias*125)
                    v=fit.predict(k+.4)
                    if v and k>=10:
                        errs.append([v['offset']-clock[k]-360,*wrap(v['phase']-hw[k])])
                        ages.append(v['age'])
                        if k>=30 and recovery is None:recovery=k-30
                x=np.array(errs).reshape(-1,3)
                rows.append(dict(run=run,layout=style,ids='+'.join(str(j+1) for j in keys),
                    sent=60,matched=hits,valid=len(x),attempts=50,age_s=np.mean(ages),recovery_s=recovery,
                    phase_rmse_deg=np.degrees(np.mean(x[:,1:]**2)**.5),timing_bias_ns=np.mean(x[:,0]),
                    timing_rmse_ns=np.mean(x[:,0]**2)**.5))
    save(out/'beacon_comparison.csv',rows)
