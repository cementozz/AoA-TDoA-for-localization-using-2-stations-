"""Create a local manifest and compute continuous capture storage."""
import argparse,json
from pathlib import Path
from .engine import profile

def storage(seconds):
    if not 0<seconds<=86400:raise ValueError("seconds outside (0,86400]")
    return 2*2_000_000*8*seconds

def manifest():
    d=profile()
    d.update(timing_enabled=False,calibration=[6,14])
    return d

def validate_live(cfg):
    """The synthetic profile may skip target calibration. A live profile must specify it."""
    if not isinstance(cfg.get('timing_enabled'),bool):
        raise ValueError("Set timing_enabled to JSON true or false, without quotes")
    if cfg.get('calibration') is None:
        raise ValueError("Provide a surveyed calibration target [east, north] in metres")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--seconds',default=30,type=int)
    p.add_argument('--init',action='store_true')
    a=p.parse_args()
    gb=storage(a.seconds)/1e9
    print(f'{gb:.3f} GB per station, {2*gb:.3f} GB total before overhead')
    if a.init:
        with Path('field.local.json').open('x') as f:json.dump(manifest(),f,indent=2)
        print('Example only. Replace geometry, calibration point, frequency, run ID and measured uncertainties.')
if __name__=='__main__':main()
