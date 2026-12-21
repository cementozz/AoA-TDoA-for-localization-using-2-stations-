"""Paired measurement-level campaign. Model inputs are separate from the scorer."""
import csv,json,os
from pathlib import Path
import numpy as np
from .geometry import Array,Grid,M_NS,wrap

def save(file,rows):
    with open(file,'w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)

def draw(n,seed):
    rng=np.random.default_rng(seed)
    b,s,_=np.indices((3,36,n)).reshape(3,-1)
    r=rng.uniform(np.array([5,25,50])[b],np.array([25,50,80])[b])
    a=np.radians((s+rng.random(len(s)))*10)
    return np.stack([r*np.sin(a),r*np.cos(a)],1),rng.normal(size=(len(a),3))

def layout(L,theta,h=0,spacing=.16):
    t=np.radians(theta)
    v=np.array([np.cos(t),np.sin(t)])*L/2
    return Array([-v,v],[h,-h],spacing)
def stats(e):
    valid=np.isfinite(e)
    ok=e<=10
    v=e[valid]
    rate=ok.mean()
    z=1.96
    n=len(e)
    a=rate+z*z/(2*n)
    b=z*np.sqrt((rate*(1-rate)+z*z/(4*n))/n)
    return dict(n=n,success=round(rate,5),lo=round((a-b)/(1+z*z/n),5),hi=round((a+b)/(1+z*z/n),5),
      withheld=round(1-valid.mean(),5),wrong=int((valid&~ok).sum()),rmse=round(np.mean(v*v)**.5,3) if v.size else '',
      p95=round(np.percentile(v,95),3) if v.size else '',median=round(np.median(v),3) if v.size else '')

def score(g,p,e,sigma=20,ps=10,step=3,inject=None):
    grid=Grid(g,96,step)
    ph,d=(g if inject is None else inject).predict(p)
    errors=[];areas=[];inside=[];amb=0
    for xy,a,r,z in zip(p,ph,d,e):
        result=grid.solve(a+z[:2]*np.radians(ps),np.radians(ps),r+z[2]*M_NS*sigma if sigma else None,(sigma or 20)*M_NS,detail=True)
        areas.append(result['area'])
        near=np.rint((xy-g.center)/step)*step+g.center
        cells=np.asarray(result['cells'])
        inside.append(np.any(np.all(np.isclose(cells[:,:2],near),1)))
        amb+=result['quality']=='ambiguous'
        errors.append(np.linalg.norm(xy-result['best']) if result['best'] else np.inf)
    errors=np.array(errors)
    return dict(**stats(errors),mean_area=round(np.mean(areas),2),coverage95=round(np.mean(inside),4),ambiguous=amb),errors

def compare(g,p,e):
    from dfsys.fusion import localize
    rows=[]
    for xy,z in zip(p,e):
        a,r=g.predict(xy)
        ph=wrap(a+np.radians(10)*z[:2])
        dd=r+z[2]*20*M_NS
        choices=[q for q in g.intersections(ph) if np.linalg.norm(q-g.center)<=96]
        cand=choices[0] if len(choices)==1 else None
        # Approximate angular contribution to the timing residual with local Jacobians.
        ranked=[]
        for q in choices:
            fp,fd=g.predict(q+.01*np.eye(2))
            J=wrap(fp-ph).T/.01
            slope=(fd-g.predict(q)[1])/.01
            spread=np.hypot(20*M_NS,np.linalg.norm(slope@np.linalg.pinv(J))*np.radians(10))
            ranked.append((abs(dd-g.predict(q)[1])/spread,q))
        ranked.sort(key=lambda v:v[0])
        top=ranked[0][1] if ranked and ranked[0][0]<3 and (len(ranked)==1 or ranked[1][0]**2-ranked[0][0]**2>5.89) else None
        obs=[]
        for i,ray in enumerate(g.rays(ph)):
            if ray:
                angle=np.degrees(np.arctan2(*ray[0]))
                obs.append(dict(id=i,front_deg=angle,back_deg=0,sigma_deg=5,front_only=True))
        fit=localize(dict(enumerate(g.s)),obs,center=tuple(g.center),radius=96) if len(obs)==2 else None
        base=np.array([fit['e'],fit['n']]) if fit else None
        rows.append([np.linalg.norm(q-xy) if q is not None else np.inf for q in [base,cand,top]])
    return [dict(method=m,**stats(np.array(rows)[:,i])) for i,m in enumerate(['front WLS','rays','ranked rays'])]

def run(out,seed,full):
    import matplotlib.pyplot as plt
    rng=np.random.default_rng(seed)
    p,e=draw(2 if full else 1,seed)
    configs=[(11.15,16.1,0,.1724)]
    for length in ([10,20,30,40,50,60] if full else [30,60]):
        a=rng.uniform(12,80)
        configs.extend([(length,0,0,.16),(length,a,0,.16),(length,a,35,.16)])
    if full:
        configs.extend([(rng.uniform(10,60),rng.uniform(-85,85),0,rng.uniform(.08,.17)) for _ in range(10)])
    screen=[]
    for i,v in enumerate(configs):
        m,_=score(layout(*v),p,e)
        screen.append(dict(id=i,baseline=v[0],inclination=v[1],heading1=v[2],spacing=v[3],**m))
    save(out/'screen.csv',screen)
    ids=[max([row for row in screen if bool(row['heading1'])==rot],key=lambda x:x['success'])['id'] for rot in (False,True)]
    n=100 if full else 1
    p,e=draw(n,seed+10000)
    rows=[];sectors=[];sweep=[];bench=[]
    fig,axes=plt.subplots(2,2,figsize=(11,8),layout='constrained')
    for j,i in enumerate(ids):
        g=layout(*configs[i])
        results=[]
        for sigma in [0,20]:
            m,err=score(g,p,e,sigma)
            results.append(err)
            rows.append(dict(id=i,method='hybrid' if sigma else 'phase',**m))
        good=(err<=10).reshape(3,36,n).mean(-1)
        for b,k in np.ndindex(3,36):
            sectors.append(dict(id=i,band=b,from_deg=10*k,n=n,success=good[b,k],usable=int(good[b,k]>=.9)))
        both=np.isfinite(results).all(0)
        rows[-1].update()
        bench.extend([dict(id=i,**rec) for rec in compare(g,p[::n],e[::n])])
        for sig,phase in [(5,10),(10,10),(20,10),(50,10),(100,10),(200,10),(500,10),(20,2),(20,30)]:
            met,ee=score(g,p[::n],e[::n],sig,phase)
            sweep.append(dict(id=i,timing_ns=sig,phase_deg=phase,**met))
        disturbed=Array(g.s+[[.7,-.3],[-.8,.4]],[configs[i][2]+5,-configs[i][2]-3],g.d)
        for bias in [-50,50]:
            z=e[::n].copy()
            z[:,2]+=bias/20
            met,_=score(g,p[::n],z,inject=disturbed)
            sweep.append(dict(id=i,timing_ns=20,phase_deg='survey+heading, bias %d ns'%bias,**met))
        ax=axes[0,j]
        im=ax.imshow(good,aspect='auto',origin='lower',vmin=0,vmax=1,cmap='viridis',extent=(0,360,0,3))
        ax.set(yticks=[.5,1.5,2.5],yticklabels=['5–25 m','25–50 m','50–80 m'],xlabel='Azimuth from north (°)',
            title=f'Layout {i}   /   '+('rotated pairs' if j else 'north-facing pairs'))
        fig.colorbar(im,ax=ax,shrink=.6)
        ax=axes[1,j]
        subset=[r for r in sweep if r['id']==i and r['phase_deg']==10]
        ax.semilogx([r['timing_ns'] for r in subset],[100*r['success'] for r in subset],'-o',color='#087e81')
        ax.set(xlabel='Residual timing sigma (ns)',ylabel='Success (%)',ylim=(0,100),title='Timing sensitivity at 10° phase noise')
        ax.grid(alpha=.2)
        rows[-1]['common']=int(both.sum())
        rows[-1]['worse']=int(((err>results[0])&both).sum())
        rows[-2].update(common='',worse='')
    fig.suptitle('Two-station simulation   |   Single accepted fix within 10 m',fontsize=15)
    fig.savefig(out/'coverage.png',dpi=150);plt.close(fig)
    for name,values in [('validation',rows),('sectors',sectors),('timing',sweep),('legacy_subset',bench)]:
        save(out/(name+'.csv'),values)
    (out/'design.json').write_text(json.dumps(dict(seed=seed,heldout=seed+10000,selected=ids,
        range_edges=[5,25,50,80],reference='10 deg independent Gaussian phase, 20 ns Gaussian timing, 3 m grid, 96 m search radius',
        per_sector_per_band=n,screen_per_sector=2 if full else 1,ci='Wilson nominal 95%, stratified draws',sweep_per_sector_per_band=1),indent=2))
    from .references import experiment
    experiment(out,seed,full)
