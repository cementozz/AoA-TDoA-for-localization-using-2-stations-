"""Experimental SF7, BW125, CR4/5, explicit header, private 0x12 profile.
Input is a dual-channel packet window at 250 kS/s including noise before/after.
"""
import struct
from dataclasses import dataclass
from functools import lru_cache
import numpy as np
from scipy import signal,ndimage
from lora_phy import LoRaTransmitter,LoRaReceiver
from lora_phy.common import chirp,calc_sym_num
from .geometry import wrap
FS=250000
N=256
SFD=10*N
START=12*N+64
COUNT=calc_sym_num(True,16,1,True,7,False)
LENGTH=START+COUNT*N
UP=chirp(True,7,125e3,FS)
WIRE=struct.Struct('>BBHIII')
@dataclass(frozen=True)
class Key:
    role:int
    tx:int
    run:int
    boot:int
    seq:int
    def pack(self):
        return WIRE.pack(1,self.role,self.tx,self.run,self.boot,self.seq)
    @classmethod
    def parse(cls,b,run,registry):
        if len(b)!=16: raise ValueError('length')
        version,role,tx,r,boot,seq=WIRE.unpack(b)
        if version!=1 or r!=run or role not in (1,2) or registry.get(tx)!=role: raise ValueError('identity')
        return cls(role,tx,r,boot,seq)

@lru_cache(maxsize=48)
def template(key):
    tx=LoRaTransmitter(7,125e3,FS,coding_rate=1,preamble_len=8)
    # Version 0.3.0 allocates CR 4/8 padding even at CR 4/5, and defaults
    # to public sync. Keep only the declared 4/5 symbols and set 0x12.
    symbols=tx.encode(np.frombuffer(key.pack(),dtype=np.uint8).copy())[:COUNT]
    iq=tx.modulate(symbols)
    for i,k in enumerate((8,16)):
        iq[(8+i)*N:(9+i)*N]=chirp(True,7,125e3,FS,start_freq_offset=k)
    return iq
PREFIX=template(Key(1,1,1,1,1))[:START]

def synth(key,delay=0.,cfo=0.,phase=0.,ppm=0.,snr=30,seed=0,echoes=(),direct=1.,gain=1.,clip=None):
    """Delay in samples at SFD. Echo tuples are excess ns, complex A gain, B-A phase.
    SNR refers to unit direct power at the channelized sample rate.
    """
    ref=template(key)
    t=np.arange(LENGTH+2048)
    def path(ns):
        idx=(t-800-SFD-delay-ns*FS/1e9)/(1+ppm*1e-6)+SFD
        return ndimage.map_coordinates(ref,[idx],order=5,mode='constant')
    a=direct*path(0)
    b=a*np.exp(1j*phase)
    for ns,amp,angle in echoes:
        z=amp*path(ns)
        a=a+z
        b=b+z*np.exp(1j*angle)
    x=np.stack([a,b*gain])*np.exp(2j*np.pi*cfo*t/FS)
    rng=np.random.default_rng(seed)
    x+=10**(-snr/20)/np.sqrt(2)*(rng.normal(size=x.shape)+1j*rng.normal(size=x.shape))
    if clip:x=np.clip(x.real,-clip,clip)+1j*np.clip(x.imag,-clip,clip)
    return x.astype('complex64')

def _peak(c):
    k=np.argmax(c)
    if k==0 or k==len(c)-1:return float(k)
    return float(k+.5*(c[k-1]-c[k+1])/(c[k-1]-2*c[k]+c[k+1]+1e-18))

def receive(x,run,registry,max_cfo=4500):
    if x.shape[0]!=2 or x.shape[1]<LENGTH:raise ValueError('short IQ')
    a,b=x
    end=len(a)-LENGTH
    # Estimate fractional CFO from repetitions. Resolve integer ambiguity
    # by correlating the full sync pattern, including the downchirps.
    corr=signal.correlate(a[N:]*a[:-N].conj(),np.ones(N*6),mode='valid')[:end+1]
    base=np.angle(corr[np.argmax(abs(corr))])*FS/(2*np.pi*N)
    idx=np.arange(len(a))
    peak=-1.
    for k in range(-int(max_cfo*N/FS)-1,int(max_cfo*N/FS)+2):
        f=base+k*FS/N
        if abs(f)>max_cfo:continue
        y=a*np.exp(-2j*np.pi*f*idx/FS)
        c=abs(signal.correlate(y,PREFIX,mode='valid',method='fft')[:end+1])
        if c.max()>peak:
            peak=c.max()
            t0=_peak(c)
            freq=f
            peaks=c
    if peak<=0:raise ValueError('sync')
    start=round(t0)
    y=a[start:start+LENGTH]*np.exp(-2j*np.pi*freq*np.arange(LENGTH)/FS)
    quality=peak/(np.linalg.norm(y[:START])*np.sqrt(START)+1e-15)
    if quality<.42:raise ValueError('sync confidence')
    symbols=np.argmax(abs(np.fft.fft((y[START:].reshape(-1,N)*UP.conj())[:,::2],axis=1)),axis=1).astype('uint16')
    rx=LoRaReceiver(869525000.,7,125e3,FS,preamble_len=8)
    try:
        # lora-phy 0.3.0 only logs bad header checksums in decode().
        if rx._parse_header(symbols[:8]) != (True,16,1,True):
            raise ValueError('unexpected header')
        raw,crc=rx.decode(symbols)
    except Exception as e:raise ValueError('header') from e
    if len(raw)!=18 or crc is None or tuple(raw[-2:])!=tuple(crc):raise ValueError('CRC')
    key=Key.parse(raw[:-2].tobytes(),run,registry)
    # SF7 puts only the last CRC nibble in the last seven-codeword block.
    # Preserve its five coded bits. The remaining six codewords are padding
    # (lora-phy uses ones, other encoders can use zeros). Reconstruct only
    # those unknown bits from the observed bins after CRC and ID validation.
    ref=template(key).copy()
    final_crc=int(raw[-1]) >> 4
    for i,observed in enumerate(symbols[-5:]):
        binary=(int(observed)-1)%128
        gray=binary^(binary>>1)
        bit=6-((i-1)%7)
        expected=(final_crc>>i)&1 if i<4 else final_crc.bit_count()%2
        gray=(gray & ~(1<<bit)) | (expected<<bit)
        binary=0
        while gray:
            binary^=gray
            gray>>=1
        j=LENGTH-(5-i)*N
        ref[j:j+N]=chirp(True,7,125e3,FS,start_freq_offset=(binary+1)%128)
    # Joint least squares for fractional delay, sampling-rate skew,
    # residual carrier phase and frequency around the first downchirp.
    n=np.arange(LENGTH)
    rel=(n-SFD)/LENGTH
    shift=t0-start
    skew=0.
    y0=y
    for _ in range(3):
        model=ndimage.map_coordinates(ref,[n-shift-skew*rel],order=3)
        deriv=np.fft.ifft(np.fft.fft(model)*(2j*np.pi*np.fft.fftfreq(LENGTH)))
        amp=np.vdot(model,y0)/LENGTH
        matrix=np.column_stack((-deriv,-rel*deriv,1j*model,1j*rel*model))
        err=y0/(amp+1e-16)-model
        delta=np.linalg.lstsq(np.vstack((matrix[8:-8].real,matrix[8:-8].imag)),
                            np.r_[err[8:-8].real,err[8:-8].imag],rcond=None)[0]
        shift+=delta[0]
        skew+=delta[1]
        y0=y0*np.exp(-1j*rel*delta[3])
        freq+=delta[3]*FS/(2*np.pi*LENGTH)
    if abs(shift)>1.5 or abs(skew)>2:raise ValueError('unstable fit')
    va=a[start:start+LENGTH]
    vb=b[start:start+LENGTH]
    prod=vb*va.conj()
    blocks=np.angle([z.sum() for z in np.array_split(prod,32)])
    mu=np.angle(prod.sum())
    phase=wrap(mu+np.median(wrap(blocks-mu)))
    coh=abs(prod.sum())/max(np.linalg.norm(va)*np.linalg.norm(vb),1e-12)
    sidelobes=peaks[abs(np.arange(len(peaks))-start)>4]
    residual=np.linalg.norm(y0[8:-8]-amp*model[8:-8])/np.linalg.norm(y0[8:-8])
    return dict(key=key,sample=start+shift+SFD,preamble=t0+SFD,phase=float(phase),
        phase_sd=float(np.std(wrap(blocks-phase))),cfo=float(freq),ppm=float(skew/LENGTH*1e6),
        coherence=float(coh),peak_ratio=float(sidelobes.max(initial=0)/peak),
        score=float(quality),residual=float(residual))
