"""LoRa-only adapter for dfsys. The separate FSK server stays unchanged."""
import copy,json,queue,threading,time,uuid
from types import SimpleNamespace
from pathlib import Path
from itertools import zip_longest
from dfsys import config
from dfsys.station import Station
from .record import replay
from .engine import Engine,profile

class Sender:
    def __init__(self,callback):
        self.q=queue.Queue(maxsize=32)
        self.dropped=0
        self.callback=callback
        self.done=threading.Event()
        self.worker=threading.Thread(target=self.run,daemon=True)
        self.worker.start()
    def send(self,payload):
        if 'status' in payload:payload['status']['network_drops']=self.dropped
        try:self.q.put_nowait((time.monotonic(),payload))
        except queue.Full:self.dropped+=1
    def run(self):
        while not self.done.is_set():
            try:t,p=self.q.get(timeout=.1)
            except queue.Empty:continue
            if time.monotonic()-t>1:self.dropped+=1
            else:self.callback(p)
    def close(self):
        self.done.set()
        self.worker.join(timeout=6)

def config_for(cfg,version):
    d=config.load('__defaults_only__')
    d.update(lora_v1=copy.deepcopy(cfg),center_freq_hz=cfg['frequency']+175000,
             channel_bw_hz=180000,config_version=version)
    return d

def station_windows(path,sid,cfg,chunk=65536):
    meta=json.loads((Path(path)/'manifest.json').read_text())
    if (meta.get('station')!=sid or meta.get('sample_rate')!=2e6 or
        meta.get('frequency')!=cfg['center_freq_hz'] or
        json.dumps(meta.get('lora_v1'),sort_keys=True)!=json.dumps(cfg['lora_v1'],sort_keys=True)):
        raise ValueError("capture and profile disagree")
    prev=None
    for epoch,n,x in replay(path,chunk):
        if prev!=(epoch,n):
            st=Station(sid,cfg,SimpleNamespace(sample_rate=2e6))
            st.session=f'replay-{sid}-{epoch}'
        for start,ys in st.chz.push(x,n):
            for t,z in st.det[0].push(ys[0],start):st._packet(0,t,z)
        yield from st.take_outbox()
        prev=(epoch,n+x.shape[1])

def paired_replay(paths,cfg,chunk=65536,cal_through=None):
    d=config_for(cfg,'replay')
    streams=[station_windows(p,sid,d,chunk) for sid,p in enumerate(paths,1)]
    eng=Engine(copy.deepcopy(cfg))
    committed=False
    for pair in zip_longest(*streams):
        for m in pair:
            if m:
                r=eng.accept(m)
                if r:
                    if cal_through is not None and r.get('quality')=='calibrating' and r['key']['seq']==cal_through:
                        if committed:raise ValueError('ambiguous calibration sequence across epochs')
                        eng.finish_calibration()
                        committed=True
                    yield r
    if cal_through is not None and not committed:
        raise ValueError('Calibration sequence missing or invalid. Review matched target keys.')

class Server:
    page='lora.html'
    stop_request_t=-1e12
    queue_len=0
    def __init__(self,cfg,clock=time.monotonic):
        self.clock=clock
        self.config_version=uuid.uuid4().hex
        self.cfg=config_for(cfg,self.config_version)
        self.eng=Engine(copy.deepcopy(cfg))
        self.lock=threading.RLock()
        self.health={}
        self.heartbeat={}
        self.notice=''
        self.last=-1e12
        self.count=0
    def _event(self,msg):self.notice=msg
    def _expire(self,now):
        lost=[sid for sid,t in self.heartbeat.items() if now-t>3]
        if lost:
            for sid in lost:
                self.health.pop(sid,None)
                del self.heartbeat[sid]
            self.eng.reset()
            self.last=-1e12
            self.notice='Receiver timeout. Repeat target calibration.'

    def ingest(self,body,recv_time=None):
        with self.lock:
            now=self.clock() if recv_time is None else recv_time
            self._expire(now)
            st=body.get('status')
            if st and st.get('config_version')==self.config_version and st['station'] in (1,2):
                if self.eng.epoch(st['station'],st['session']):
                    sid=st['station']
                    self.heartbeat[sid]=now
                    self.health[sid]={k:st.get(k) for k in ('counts','gaps','network_drops','running','overload',
                        'rate','last_key','last_rejection','diag','session')}
                    if st.get('running') is False:
                        self.eng.reset()
            for m in body.get('meas',[]):
                if m.get('config_version')!=self.config_version or m.get('iq_skip'):continue
                if (m.get('station'),m.get('epoch')) in self.eng.retired:continue
                if any(rx.get('running') is False for rx in self.health.values()):continue
                r=self.eng.accept(m)
                if r:
                    self.last=now
                    self.count+=1
    def snapshot(self):
        from .view import frame
        with self.lock:
            self._expire(self.clock())
            r=self.eng.result
            if self.clock()-self.last>3 and 'key' in r:r=dict(quality='stale target')
            data=frame(self.eng.cfg,r)
            data.update(receivers=self.health,notice=self.notice,pairs=self.count,queue=self.queue_len,
                        references=self.eng.refs)
            return data
    def command(self,cmd,value=None):
        with self.lock:
            self._expire(self.clock())
            if cmd=='finish':
                if self.clock()-self.last>3 or self.eng.result.get('quality')!='calibrating':
                    raise ValueError('Wait for a fresh matched calibration target packet')
                self.eng.finish_calibration()
                self.notice=''
                return 'Corrections committed'
            if cmd=='stop':
                self.stop_request_t=self.clock()
                self.eng.reset()
                return 'Stop requested'
            raise ValueError('unknown command')
