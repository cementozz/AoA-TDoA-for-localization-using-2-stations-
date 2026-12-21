import numpy as np
import pytest,os
from digital.geometry import Array,Grid,M_NS,wrap
@pytest.mark.parametrize('y,p,q,t1,t2',[(0,[10,20],[10,-20],0,0),(10,[10,20],[10/3,-20/3],-27.414,53.759),(10,[10,9],[12,10.8],-11.354,-27.034)])
def test_pair(y,p,q,t1,t2):
    g=Array([[0,0],[20,y]],midpoint=True)
    ph,d=g.predict(p)
    ph2,d2=g.predict(q)
    assert np.allclose(ph,ph2) and len(g.intersections(ph))==2
    assert abs(d/M_NS-t1)<.01 and abs(d2/M_NS-t2)<.01
    r=Grid(g,50,1).refine(ph,.06,d,6,step=.5)
    assert abs(r['area']-r['coarse_area'])<max(10,r['area']*.3)
    if not y:
        assert r['best'] is None and abs(r['regions'][0]['mass']-r['regions'][1]['mass'])<1e-6
    if t1==-27.414: assert np.allclose(r['best'],p)
def test_sign_bounds():
    g=Array([[0,0],[20,10]])
    p=[10,20]
    a,d=g.predict(p)
    assert Array(g.s[::-1]).predict(p)[1]==pytest.approx(-d)
    assert np.isnan(g.predict(g.s[0])[0][0])
    assert np.allclose(Array(g.s,[360,360]).predict(p)[0],a)
    assert np.allclose(Array(g.s,[180,180]).predict(p)[0],-a)
    assert not g.intersections([np.pi,0])
    assert not Grid(g).solve(a,.1,200,1)['timing']
    assert np.isclose(g.predict([20,0])[0][0],g.k[0])
    with pytest.raises(ValueError): Grid(g).solve([0],.1)
def test_campaign(out):
    from digital.campaign import run
    run(out,int(os.getenv('DF_SEED',416)),os.getenv('DF_PRESET')=='full')
    assert (out/'validation.csv').stat().st_size>100
