"""Supplement to the report. Run from the repo root with python -m docs.report.burst_study.

Paired, measurement-level Monte Carlo. A persistent Gaussian component models
a repeatable bias at each position. This deliberately simple stress test is not
a propagation simulator. No waveform or calibration faults are simulated.
"""
from pathlib import Path
import csv
import numpy as np
from digital.geometry import Grid, M_NS, wrap
from digital.campaign import draw,layout

def run():
    base=Path(__file__).resolve().parent
    with (base.parents[1]/'results/full/m1/screen.csv').open() as f:
        row=next(x for x in csv.DictReader(f) if x['id']=='14')
    geo=layout(float(row['baseline']),float(row['inclination']))
    grid=Grid(geo,96,1)
    positions,_=draw(12,31927)
    n=len(positions)
    ph,dd=geo.predict(positions)
    rng=np.random.default_rng(31928)
    independent=rng.normal(size=(n,8,3))
    common=rng.normal(size=(n,1,3))
    sd=np.array([np.deg2rad(10),np.deg2rad(10),20*M_NS])
    rows=[]
    for rho in [0,.75]:
        noise=(np.sqrt(rho)*common+np.sqrt(1-rho)*independent)*sd
        for k,assumed in [(1,0),(8,0)]+([(8,rho)] if rho else []):
            uncertainty=sd*np.sqrt(assumed+(1-assumed)/k)
            meas=wrap(ph+np.angle(np.exp(1j*noise[:,:k,:2]).mean(axis=1)))
            dist=dd+noise[:,:k,2].mean(axis=1)
            success=wrong=inside=0
            for p,a,d in zip(positions,meas,dist):
                r=grid.solve(a,uncertainty[:2],d,uncertainty[2],detail=True)
                if r['best'] is not None:
                    if np.linalg.norm(p-r['best'])<=10:success+=1
                    else:wrong+=1
                inside+=int(np.any(np.all(np.isclose(np.array(r['cells'])[:,:2],np.rint(p)),axis=1)))
            rows.append(dict(rho=rho,packets=k,assumed=assumed,n=n,within10=success,wrong=wrong,
                             withheld=n-success-wrong,covered=inside))
            print(rows[-1],flush=True)
    with (base/'burst_study.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0],lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
if __name__=='__main__':run()
