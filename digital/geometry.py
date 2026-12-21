"""Calibrated phase (radians), range difference (metres), positions (east,north)."""
import itertools
import numpy as np
from scipy import ndimage
C=299792458.
M_NS=C*1e-9
def wrap(x):
    return (x+np.pi)%(2*np.pi)-np.pi

class Array:
    def __init__(self,stations,headings=(0,0),spacing=.16,freq=869525000.,midpoint=False):
        self.s=np.array(stations,float)
        if self.s.shape!=(2,2) or np.linalg.norm(self.s[1]-self.s[0])<1: raise ValueError('station geometry')
        h=np.radians(headings)
        self.u=np.stack([np.cos(h),-np.sin(h)],axis=-1)
        self.d=np.broadcast_to(spacing,(2,))
        self.k=2*np.pi*freq*self.d/C
        self.a=self.s if midpoint else self.s-self.u*self.d[:,None]/2
        self.base=np.linalg.norm(self.a[1]-self.a[0])
        self.center=self.s.mean(0)
    def predict(self,p):
        p=np.asarray(p,float)
        v=p[...,None,:]-self.s
        r=np.linalg.norm(v,axis=-1)
        ph=np.where(r>1e-7,self.k*np.sum(v*self.u,axis=-1)/np.maximum(r,1e-7),np.nan)
        ranges=np.linalg.norm(p[...,None,:]-self.a,axis=-1)
        return wrap(ph),ranges[...,1]-ranges[...,0]
    def rays(self,ph):
        rays=[]
        for angle,k,u in zip(ph,self.k,self.u):
            choices=[]
            for n in range(-int(k/6.28)-1,int(k/6.28)+2):
                x=(wrap(angle)+2*np.pi*n)/k
                if abs(x)>1+1e-12: continue
                v=np.array([-u[1],u[0]])*np.sqrt(max(0,1-x*x))
                choices.extend((u*x+v,u*x-v))
            rays.append(choices)
        return rays
    def intersections(self,ph):
        points=[]
        for a,b in itertools.product(*self.rays(ph)):
            m=np.column_stack((a,-b))
            if abs(np.linalg.det(m))<1e-7: continue
            t,z=np.linalg.solve(m,self.s[1]-self.s[0])
            p=self.s[0]+t*a
            if min(t,z)>1e-6 and all(np.linalg.norm(p-q)>1e-5 for q in points): points.append(p)
        return points

class Grid:
    def __init__(self,geo,radius=90,step=2):
        self.g=geo
        self.step=step
        self.radius=radius
        n=int(np.ceil(radius/step))
        y,x=np.mgrid[-n:n+1,-n:n+1]*step
        self.xy=np.stack((x,y),axis=-1)+geo.center
        self.ph,self.dd=geo.predict(self.xy)
        self.mask=np.isfinite(self.ph).all(-1)&(np.hypot(x,y)<=radius)
        self.edge=self.mask&~ndimage.binary_erosion(self.mask)
    def solve(self,ph,sd,dd=None,st=6.,robust=False,detail=False):
        ph=np.asarray(ph)
        if ph.shape!=(2,) or not np.isfinite(ph).all() or np.any(np.asarray(sd)<=0) or not np.isfinite(sd).all():
            raise ValueError('need two valid phases and uncertainties')
        timing=dd is not None and np.isfinite(dd) and 0<st<np.inf and abs(dd)<=self.g.base+3*st
        z=wrap(self.ph-ph)/sd
        cost=(z*z).sum(-1)
        if timing:
            e=(self.dd-dd)/st
            cost+=5*np.log1p(e**2/4) if robust else e*e
        cost[~self.mask]=np.inf
        best=np.unravel_index(cost.argmin(),cost.shape)
        w=np.exp((cost[best]-cost)*.5)
        w/=w.sum()
        sort=np.sort(w[self.mask])[::-1]
        cut=sort[np.searchsorted(sort.cumsum(),.95)]
        hpd=w>=cut
        labels,n=ndimage.label(hpd,np.ones((3,3)))
        mass=np.bincount(labels.ravel(),weights=w.ravel())
        bounds=ndimage.find_objects(labels)
        regions=[]
        for i in np.argsort(-mass[1:])+1:
            sl=bounds[i-1]
            ix=labels[sl]==i
            sub=w[sl]*ix
            mode=self.xy[sl].reshape(-1,2)[sub.argmax()]
            regions.append(dict(xy=mode.tolist(),mass=float(mass[i]),area=int(ix.sum())*self.step**2))
        clipped=bool((hpd&self.edge).any())
        status='resolved'
        if cost[best]>16: status='conflict'
        elif clipped: status='boundary'
        elif regions[0]['mass']<.90: status='ambiguous'
        elif hpd.sum()*self.step**2>1200: status='diffuse'
        result=dict(regions=regions,area=int(hpd.sum())*self.step**2,quality=status,
                    timing=bool(timing),best=self.xy[best].tolist() if status=='resolved' else None,
                    clipped=clipped,cost=float(cost[best]),step=self.step)
        if detail:
            result['cells']=np.column_stack((self.xy[hpd],w[hpd]/w.max())).round(5).tolist()
        return result
    def refine(self,ph,sd,dd=None,st=6.,step=.5):
        # Global refinement on a uniform mesh keeps all modes and equal cell area.
        coarse=self.solve(ph,sd,dd,st)
        fine=Grid(self.g,self.radius,step).solve(ph,sd,dd,st,detail=True)
        fine['coarse_area']=coarse['area']
        return fine
