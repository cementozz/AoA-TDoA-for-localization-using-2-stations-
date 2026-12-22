"""Exercise actual V/s/o branches in a host harness. No device I/O.
Only the command parser is under test. Serial and radio hardware are absent.
"""
from pathlib import Path
import subprocess
import sys
import tempfile

source = (Path(__file__).parent/'lilygo_tx/src/main.cpp').read_text(encoding='utf8')
setup = source.split('void setup() {')[1].split('void loop()')[0]
assert setup.index('loadSettings();') < setup.index('setMode(MODE_OFF);')
assert 'transmit' not in setup.lower().replace('transmitter','')
body = source.split('static void handleSerial() {')[1]
parser = body[body.index("if(c=='V')"):body.index('switch (c)')]
stop = next(line for line in body.splitlines() if "case 'o':" in line)
status = next(line for line in body.splitlines() if "case 's':" in line)
cpp = r'''
#include <cstdio>
#include <cassert>
#include <string>
using namespace std;
enum Mode { MODE_OFF, MODE_LORA };
Mode g_mode=MODE_OFF;
unsigned roleV1,idV1,runV1,bootV1,seqV1;
unsigned status_calls=0;
constexpr int RADIOLIB_ERR_NONE=0;
struct SerialSink {
    void println(const char*) {}
    template<class... T> void printf(const char* fmt,T... args) {std::printf(fmt,args...);}
} Serial;
struct RadioSink {int setCRC(bool value){assert(value); return 0;}} radio;
void setMode(Mode m) {g_mode=m;}
bool configLoRa(){return true;}
unsigned esp_random(){return 123;}
void printStatus(){++status_calls;}
void command(string s){
    char c=s[0];
''' + parser + '\nswitch(c){\n'+stop+'\n'+status+r'''
}}
int main(){
    for(int id: {1,2,3,101}){
        unsigned role=id==101?2:1;
        command("V "+to_string(role)+" "+to_string(id)+" 42");
        assert(roleV1==role && idV1==id && runV1==42 && seqV1==0 && g_mode==MODE_LORA);
        command("s");
        assert(g_mode==MODE_LORA);
        command("o");
        assert(!roleV1 && g_mode==MODE_OFF);
    }
    assert(status_calls==4);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/'commands.cpp'
    path.write_text(cpp,encoding='utf8')
    exe=path.with_suffix('.exe')
    subprocess.run([sys.executable,'-m','ziglang','c++','-std=c++11',str(path),'-o',str(exe)],check=True)
    subprocess.run([str(exe)],check=True)
