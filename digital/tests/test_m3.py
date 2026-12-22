import json,shutil,subprocess,sys,importlib.util
import numpy as np
import pytest
from digital.phy import Key,receive,synth,template,COUNT,LENGTH,N,START,FS,SFD
TEST=Key(2,101,42,0x12345678,125)
REG={1:1,2:1,101:2}
def test_wire(tmp_path,out):
    ref=bytes.fromhex('01 02 00 65 00 00 00 2A 12 34 56 78 00 00 00 7D')
    assert TEST.pack()==ref and Key.parse(ref,42,REG)==TEST
    for b in [ref[1:],b'\x02'+ref[1:],ref[:1]+b'\x01'+ref[2:]]:
        with pytest.raises(ValueError): Key.parse(b,42,REG)
    with pytest.raises(ValueError): Key.parse(ref,43,REG)
    compiler=shutil.which('g++') or shutil.which('clang++')
    cmd=[compiler] if compiler else [sys.executable,'-m','ziglang','c++']
    assert compiler or importlib.util.find_spec('ziglang'), 'Install g++, clang++ or ziglang'
    file=tmp_path/'test.cpp'
    file.write_text("""#include "localize.h"
#include <cstdio>
int main(){uint8_t x[16];serializeFix(x,2,101,42,0x12345678,125);for(auto b:x) printf("%02x",b);}
""")
    exe=tmp_path/'test.exe'
    subprocess.run([*cmd,'-std=c++11','-Ifirmware/lilygo_tx/include',str(file),'-o',str(exe)],check=True)
    assert subprocess.check_output([str(exe)]).decode()==ref.hex()
    (out/'packet.txt').write_text(ref.hex(' '))
def test_css(out):
    assert COUNT==38 and LENGTH==12864
    rows=[]
    for i,(cfo,ppm) in enumerate([(-3800,-5),(0,0),(1350,3),(4000,5)]):
        key=Key(1,1,42,33,i) if i%2 else TEST
        delay=-.33+.19*i
        m=receive(synth(key,delay,cfo,.72,ppm,32,i),42,REG)
        assert m.pop('key')==key and abs(m['phase']-.72)<.02
        assert abs(m['cfo']-cfo)<1 and abs(m['ppm']-ppm)<1
        m['timing_error_ns']=(m['sample']-800-SFD-delay)*1e9/FS
        assert abs(m['timing_error_ns'])<30
        rows.append(m)
    (out/'css.json').write_text(json.dumps(rows,indent=2))
def test_independent_encoder():
    from tools.check_waveform import main
    main()


def test_rejection():
    x=synth(TEST)
    x[:,800+START+10*N:800+START+23*N]=0
    with pytest.raises(ValueError):receive(x,42,REG)
    with pytest.raises(ValueError):receive(synth(TEST,direct=0),42,REG)
