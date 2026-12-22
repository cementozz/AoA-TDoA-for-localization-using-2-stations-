"""Bounded, asynchronous, two-channel complex64 IQ capture. No automatic RF actions."""
import hashlib,json,queue,threading,shutil
from pathlib import Path
from collections import deque
import numpy as np

class Recorder:
    def __init__(self,root,metadata,depth=48,reserve=100_000_000):
        self.root=Path(root)
        self.root.mkdir(parents=True,exist_ok=False)
        self.data=dict(metadata,format='<c8',order=['A','B'],scale=1,blocks=[],gaps=[],dropped=0,complete=False)
        self.reserve=reserve
        self.queue=queue.Queue(depth)
        self.error=None
        self.expected=None
        self.epoch=0
        self._save()
        self.worker=threading.Thread(target=self._write,daemon=True)
        self.worker.start()
    def _save(self):
        tmp=self.root/'manifest.tmp'
        tmp.write_text(json.dumps(self.data,indent=2),encoding='utf8')
        tmp.replace(self.root/'manifest.json')
    def put(self,index,x,trigger='continuous',reset=False):
        if x.ndim!=2 or x.shape[0]!=2 or not x.shape[1]: raise ValueError('expected 2xN complex IQ')
        if self.error: raise RuntimeError(self.error)
        raw=int(index)%(1<<32)
        if reset or self.expected is not None and raw!=self.expected%(1<<32):
            self.epoch+=1
            self.data['gaps'].append(dict(expected=self.expected,received=raw,epoch=self.epoch))
            self.expected=None
        start=self.expected if self.expected is not None else int(index)
        self.expected=start+x.shape[1]
        try:
            self.queue.put_nowait((start,raw,self.epoch,trigger,np.ascontiguousarray(x,dtype='<c8').copy()))
        except queue.Full:
            self.data['dropped']+=1
            self.expected=None
            self.epoch+=1
    def _write(self):
        while True:
            item=self.queue.get()
            if item is None:return
            if self.error:continue
            start,raw,epoch,trigger,x=item
            try:
                if shutil.disk_usage(self.root).free<self.reserve+x.nbytes:raise OSError('storage reserve reached')
                n=len(self.data['blocks'])
                name=f'{n:06d}.iq'
                buf=x.tobytes()
                if (self.root/name).write_bytes(buf)!=len(buf):raise OSError('short write')
                self.data['blocks'].append(dict(file=name,start=start,raw32=raw,epoch=epoch,trigger=trigger,
                    samples=x.shape[1],sha256=hashlib.sha256(buf).hexdigest()))
                if n%10==0:self._save()
            except Exception as exc:self.error=str(exc)
    def close(self):
        self.queue.put(None)
        self.worker.join()
        self.data.update(complete=bool(self.data['blocks']) and not self.error and not self.data['dropped'],error=self.error)
        self._save()
        if not self.data['complete']:raise IOError(self.error or ('recording queue overflow' if self.data['dropped'] else 'no IQ received'))
    def __enter__(self):return self
    def __exit__(self,t,value,tb):
        if t:self.error=str(value)
        self.close()

class Windows:
    """Continuous blocks around a trigger, plus unbiased periodic windows."""
    def __init__(self,recorder,pre=2,post=3,period=100):
        self.rec=recorder
        self.pre=deque(maxlen=pre)
        self.post,self.period=post,period
        self.left=self.count=0
    def feed(self,index,x,trigger):
        self.count+=1
        why='event' if trigger else 'periodic' if self.count%self.period==0 else None
        if why:
            for t,y in self.pre:self.rec.put(t,y,'pre')
            self.pre.clear()
            self.left=self.post+1
        if self.left:
            self.rec.put(index,x,why or 'post')
            self.left-=1
        else:self.pre.append((index,x.copy()))

def replay(root,chunk=None):
    root=Path(root)
    meta=json.loads((root/'manifest.json').read_text(encoding='utf8'))
    if not meta['complete'] or meta['dropped'] or not meta['blocks']:raise ValueError('incomplete recording')
    if meta['format']!='<c8' or meta['order']!=['A','B']:
        raise ValueError('unknown IQ format or channel order')
    previous=None
    for i,b in enumerate(meta['blocks']):
        if b['samples']<=0 or b['raw32']!=b['start']%(1<<32):
            raise ValueError(f'invalid index at block {i}')
        if previous and (b['epoch']<previous[0] or
                         b['epoch']==previous[0] and b['start']!=previous[1]):
            raise ValueError(f'unmarked discontinuity at block {i}')
        previous=b['epoch'],b['start']+b['samples']
        name=f'{i:06d}.iq'
        if b['file']!=name:raise ValueError('missing chunk')
        buf=(root/name).read_bytes()
        if len(buf)!=16*b['samples'] or hashlib.sha256(buf).hexdigest()!=b['sha256']:
            raise ValueError(f'corrupt IQ block {i}')
        x=np.frombuffer(buf,'<c8').reshape(2,-1)
        n=chunk or x.shape[1]
        for j in range(0,x.shape[1],n):
            yield b['epoch'],b['start']+j,x[:,j:j+n]

def segments(root,chunk=None):
    prev=None
    buf=[]
    for epoch,index,x in replay(root,chunk):
        if prev!=(epoch,index):
            if buf:yield start,np.concatenate(buf,axis=1)
            start=(epoch,index)
            buf=[]
        buf.append(x)
        prev=epoch,index+x.shape[1]
    if buf:yield start,np.concatenate(buf,axis=1)
