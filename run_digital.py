"""Fail-closed sequential digital verification. No radio access or credentials needed."""
from pathlib import Path
import argparse, hashlib, importlib.metadata, json, os, platform, subprocess, sys, time
ROOT=Path(__file__).resolve().parent
STAGES=['Baseline','Geometry','Capture and replay','LoRa PHY','Calibration and pairing','Map and rehearsal','Release checks']
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def signature(preset,seed):
    h=hashlib.sha256(str((preset,seed,sys.version,platform.platform())).encode())
    for package in ('numpy','scipy','lora-phy','matplotlib','pytest','playwright'):
        h.update(importlib.metadata.version(package).encode())
    for folder in ('dfsys','doa_app','digital','tests','firmware/lilygo_tx'):
        for p in sorted(Path(folder).rglob('*')):
            if ".pio" not in p.parts and p.suffix in ('.py','.html','.cpp','.h','.json','.ini') and '.pio' not in p.parts:
                h.update((str(p)+sha(p)).encode())
    for p in [Path(__file__),Path('df_config.json')]:
        if p.is_file(): h.update(sha(p).encode())
    return h.hexdigest()
def main():
    os.chdir(ROOT)
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--preset',choices=['smoke','full'],default='full')
    ap.add_argument('--seed',type=int,default=416)
    ap.add_argument('--resume',action='store_true')
    ap.add_argument('--until',type=int,choices=range(7),default=6)
    a=ap.parse_args()
    out=Path('results')/a.preset
    out.mkdir(exist_ok=True,parents=True)
    os.environ.update(OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MPLBACKEND='Agg',PYTHONUTF8='1',
                      DIGITAL_OUTPUT=str(out.resolve()),DF_PRESET=a.preset,DF_SEED=str(a.seed))
    sig=signature(a.preset,a.seed)
    resume=a.resume
    for i,name in enumerate(STAGES[:a.until+1]):
        receipt=out/f'M{i}.json'
        if resume and receipt.exists():
            r=json.loads(receipt.read_text())
            if r.get('signature')==sig and r['passed'] and all(Path(p).is_file() and sha(Path(p))==v for p,v in r['files'].items()):
                print(f'M{i} verified checkpoint',flush=True)
                continue
        resume=False
        for j in range(i,7):
            (out/f'M{j}.json').unlink(missing_ok=True)
        print(f'M{i} {name}',flush=True)
        log=out/f'M{i}.log'
        t=time.time()
        args=['-m','pytest','-q',f'digital/tests/test_m{i}.py']
        if i==0: args.append('tests/test_dfsys.py')
        if i==6: args=['-m','pytest','-q','tests','digital/tests']
        if i==6: os.environ.update(DF_PRESET="smoke", DIGITAL_OUTPUT=str((out/"m6").resolve()))
        with log.open('w',encoding='utf8') as f:
            result=subprocess.run([sys.executable,*args],stdout=f,stderr=subprocess.STDOUT)
        files=[log]+[p for p in (out/f'm{i}').rglob('*') if p.is_file()]
        rec=dict(name=name,signature=sig,passed=result.returncode==0,seconds=round(time.time()-t,2),
                 command='python '+' '.join(args),files={str(p):sha(p) for p in files})
        tmp=receipt.with_suffix('.tmp')
        tmp.write_text(json.dumps(rec,indent=2))
        tmp.replace(receipt)
        print(log.read_text(encoding='utf8')[-1300:],flush=True)
        if not rec['passed']:
            sys.exit(f'Stopped at M{i}. See {log}. Correct the failure and run with --resume.')
    print('Digital gates passed through M'+str(a.until)+'. Review performance separately. RF readiness is unverified.')
if __name__=='__main__': main()
