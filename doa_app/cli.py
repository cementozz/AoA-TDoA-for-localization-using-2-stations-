"""
Headless command-line front end (useful for logging or when no display is available).

    python -m doa_app.cli                    # print the angle continuously
    python -m doa_app.cli --calibrate        # 0-degree calibration, then keep printing
    python -m doa_app.cli --calibrate --ref 30   # calibrate with the TX at +30 deg
    python -m doa_app.cli --simulator --seconds 10
    python -m doa_app.cli --csv log.csv      # also log every estimate to CSV
"""

from __future__ import annotations

import argparse
import csv
import time

from .config import Config
from .engine import DoAEngine


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--simulator", action="store_true")
    ap.add_argument("--calibrate", action="store_true", help="run the calibration first")
    ap.add_argument("--ref", type=float, default=0.0, help="reference angle during calibration (deg)")
    ap.add_argument("--seconds", type=float, default=0, help="stop after N seconds (0 = run until Ctrl+C)")
    ap.add_argument("--csv", help="write estimates to this CSV file")
    args = ap.parse_args()

    cfg = Config.load()
    if args.simulator:
        cfg.source = "simulator"
    eng = DoAEngine(cfg)
    eng.start()
    for e in eng.pop_events():
        print(e)
    writer = None
    fh = None
    if args.csv:
        fh = open(args.csv, "w", newline="")
        writer = csv.writer(fh)
        writer.writerow(["time", "angle_deg", "dphi_raw_deg", "dphi_cal_deg", "snr_db", "coherence"])
    if args.calibrate:
        input(f"Place the transmitter at {args.ref:+.1f} deg and press Enter to calibrate...")
        eng.start_calibration(args.ref)

    t0 = time.time()
    try:
        while args.seconds <= 0 or time.time() - t0 < args.seconds:
            res, est = eng.step()
            for e in eng.pop_events():
                print(e)
            if est is not None:
                c1, c2 = est["candidates_deg"]
                print(f"AoA candidates: front {c1:+6.1f} / back {c2:+6.1f} deg | dphi raw {est['dphi_raw_deg']:+7.1f} "
                      f"cal {est['dphi_cal_deg']:+7.1f} | SNR {est['snr_db']:5.1f} dB | "
                      f"coh {est['coherence']:.3f}")
                if writer:
                    writer.writerow([f"{time.time():.3f}", f"{est['angle_deg']:.3f}", f"{est['dphi_raw_deg']:.3f}",
                                     f"{est['dphi_cal_deg']:.3f}", f"{est['snr_db']:.2f}", f"{est['coherence']:.4f}"])
            time.sleep(1.0 / cfg.update_rate_hz)
    except KeyboardInterrupt:
        pass
    finally:
        eng.stop()
        if fh:
            fh.close()
        print(eng.calibration_status()[1])


if __name__ == "__main__":
    main()
