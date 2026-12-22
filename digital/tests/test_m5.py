import shutil,time,platform,json,os
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from scipy.signal import resample_poly
from playwright.sync_api import sync_playwright
from dfsys.central import make_server
from dfsys.station import Link
from digital.stream import Server,station_windows,config_for
from digital.record import Recorder
from digital.engine import profile,observe
from digital.phy import synth,Key
from digital.trial import windows
from digital.view import export,examples
def raw(k):
    rng=np.random.default_rng(11)
    x=resample_poly(synth(k,cfo=180,phase=.6,snr=35),8,1,axis=1)
    x=x*np.exp(-2j*np.pi*175e3*np.arange(x.shape[1])/2e6)
    x=np.pad(x,((0,0),(150000,105000)))
    return (x+.001*(rng.normal(size=x.shape)+1j*rng.normal(size=x.shape))).astype('complex64')

def test_adc(tmp_path):
    d=config_for(profile(),1)
    root=tmp_path/'station'
    k=Key(1,1,42,2,10)
    with Recorder(root,dict(station=1,sample_rate=2e6,frequency=d['center_freq_hz'],lora_v1=profile())) as rec:
        x=raw(k)
        for j in range(0,x.shape[1],61440):rec.put(j,x[:,j:j+61440])
    a=list(station_windows(root,1,d,4096))
    assert a==list(station_windows(root,1,d,32768)) and len(a)==1
    assert Key(**a[0]['key'])==k and abs(a[0]['phase']-.6)<.01
    assert abs(a[0]['index']+a[0]['sample']-(150000/8+800+2560))<.01

def test_rehearsal(out):
    import psutil
    proc=psutil.Process()
    srv=Server(profile())
    delays=[];pending=[];rss=[];n=120 if os.getenv('DF_PRESET')=='full' else 14
    start=time.perf_counter()
    for s,i,x in windows(profile(),n):
        a=time.perf_counter()
        m=observe(x,i,s,'test',profile())
        srv.ingest({'meas':[dict(m,config_version=srv.config_version)]})
        delays.append(1000*(time.perf_counter()-a))
        pending.append(len(srv.eng.pending))
        rss.append(proc.memory_info().rss/1e6)
    seconds=time.perf_counter()-start
    assert srv.count==n//2 and max(pending)==1 and not pending[-1]
    result=dict(host=platform.platform(),architecture=platform.machine(),cpu_count=os.cpu_count(),
       mode='250 kS/s scheduled windows, two receivers, synthesis included in throughput. No disk, ADC or networking.',
       observations=2*n,virtual_s=n/2,wall_s=seconds,observation_rate_hz=2*n/seconds,pairs=srv.count,
       paired_target_attempts=n//2,missing_pairs=n//2-srv.count,peak_pending=max(pending),rss_max_MB=max(rss),
       rss_change_MB=rss[-1]-rss[0],processing_p95_ms=float(np.percentile(delays,95)))
    (out/'benchmark.json').write_text(json.dumps(result,indent=2))

def test_browser(out,tmp_path):
    frames=examples()
    html=(out/'map.html').resolve()
    export(html,frames)
    clock=[0.]
    srv=Server(profile(),lambda:clock[0])
    http,key=make_server(srv,'127.0.0.1',port=0)
    url=f'http://127.0.0.1:{http.server_port}'
    link=Link(url,key,1)
    errors=[]
    try:
        cfg=link.get_config()
        assert 'token' not in cfg and cfg['station_id']==1
        with sync_playwright() as pw:
            browser=pw.chromium.launch(executable_path=os.getenv('DF_CHROMIUM'),args=['--no-sandbox'])
            page=browser.new_page(viewport={'width':1200,'height':980})
            page.set_default_timeout(5000)
            page.on('pageerror',lambda err:errors.append(str(err)))
            page.goto(html.as_uri())
            assert page.locator('#status').inner_text()=='resolved'
            page.locator('#truth').check()
            page.locator('#next').click()
            assert page.locator('#regions .line').count()==2 and page.locator('#fix').inner_text()=='No unique fix'
            page.screenshot(path=str(tmp_path/'screen.png'))
            for text in ['Phase only','references expired','awaiting references','resolved']:
                page.locator('#next').click()
                assert text in page.locator('aside').inner_text()
            page.goto(url)
            page.locator('#key').fill(key)
            page.locator('#connect').click()
            page.get_by_text('awaiting references',exact=True).wait_for()
            batch=[]
            for s,n,x in windows(profile(),10):
                batch.append(dict(observe(x,n,s,'first',profile()),config_version=srv.config_version))
            link.send({'meas':batch})
            page.get_by_text('resolved',exact=True).wait_for()
            assert srv.count==5
            for sid in (1,2):
                link.send({'status':dict(station=sid,session='first',running=True,rate=2e6,
                    counts={'v1':10},gaps=0,config_version=srv.config_version)})
            page.get_by_text('Online',exact=False).first.wait_for()
            for item in ['Matched targets','raw phase / CFO','Coherence / SNR','2.00 MS/s']:
                assert item in page.locator('aside').inner_text()
            # Keep the stations online while target data ages out.
            clock[0]+=2
            for sid in (1,2):
                srv.ingest({'status':dict(station=sid,session='first',running=True,rate=2e6,
                    counts={'v1':10},gaps=0,config_version=srv.config_version)})
            clock[0]+=2
            page.get_by_text('stale target',exact=True).wait_for()
            clock[0]+=2
            page.get_by_text('Offline',exact=True).first.wait_for()
            assert 'raw phase / CFO' not in page.locator('aside').inner_text()
            link.send({'status':dict(station=1,session='again',config_version=srv.config_version)})
            page.get_by_text('awaiting references',exact=True).wait_for()
            assert page.locator('#fix').inner_text()=='No unique fix' and not errors
            browser.close()
    finally:http.shutdown();http.server_close()
