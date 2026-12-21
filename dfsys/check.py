"""
Readiness check - run it on the laptop and on each Raspberry Pi before a test session.

    python -m dfsys.check                                      (laptop or Pi: software + RSPduo)
    python -m dfsys.check --stream 10                          (+ stream 10 s with the DF settings)
    python3 -m dfsys.check --central http://<laptop>:8090 --key <key>   (Pi: + network to the laptop)

Every line ends in OK / WARN / FAIL with what to do about it.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = []


def report(ok, what, detail=""):
    tag = {True: "OK  ", None: "WARN", False: "FAIL"}[ok]
    RESULTS.append(ok)
    print(f"[{tag}] {what}" + (f" - {detail}" if detail else ""), flush=True)


def main():
    ap = argparse.ArgumentParser(description="DF system readiness check")
    ap.add_argument("--central", help="laptop URL (on a Pi), e.g. http://192.168.1.10:8090")
    ap.add_argument("--key", help="access key shown by the laptop")
    ap.add_argument("--stream", type=float, default=0, help="also stream the RSPduo for N seconds")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    sys.path.insert(0, ROOT)
    print(f"DF readiness check on {platform.node()} ({platform.system()} {platform.machine()}, "
          f"Python {platform.python_version()})")

    # ---- Python ---------------------------------------------------------- #
    if sys.version_info < (3, 9):
        report(False, "Python version", "need 3.9 or newer")
    else:
        report(True, "Python version")
    try:
        import numpy
        report(True, "numpy", numpy.__version__)
    except ImportError:
        report(False, "numpy", "install: pip install numpy   (Pi: sudo apt install python3-numpy)")
        return finish()

    # ---- our code --------------------------------------------------------- #
    try:
        from dfsys import config as dfc, dsp, station  # noqa: F401
        report(True, "dfsys code")
    except Exception as e:
        report(False, "dfsys code", f"{e} - copy the whole DoA folder")
        return finish()

    # ---- native stream buffer -------------------------------------------- #
    win = sys.platform.startswith("win")
    lib = os.path.join(ROOT, "native", "rspduo_ring.dll" if win else "rspduo_ring.so")
    from doa_app.sources.rspduo_source import _load_ring_dll
    if _load_ring_dll() is not None:
        report(True, "native stream buffer", os.path.basename(lib))
    else:
        report(False, "native stream buffer", f"{lib} missing or not loadable - "
               + ("run native/build.ps1" if win else "run: sh native/build_linux.sh"))

    # ---- SDRplay API + RSPduo -------------------------------------------- #
    from doa_app import sdrplay_api as sa
    api = None
    try:
        api = sa.SDRplayAPI()
        api.open()
        report(True, "SDRplay API", f"version {api.version():.2f}")
    except Exception as e:
        hint = ("install SDRplay API 3.15 for Windows" if win else
                "install the SDRplay API for Linux ARM64 and run: sudo systemctl start sdrplay")
        report(False, "SDRplay API", f"{e} - {hint}")
    duos = []
    if api is not None:
        try:
            import ctypes as C
            api.lib.sdrplay_api_LockDeviceApi()
            arr = (sa.DeviceT * sa.SDRPLAY_MAX_DEVICES)()
            n = C.c_uint(0)
            api.check(api.lib.sdrplay_api_GetDevices(arr, C.byref(n), sa.SDRPLAY_MAX_DEVICES), "GetDevices")
            api.lib.sdrplay_api_UnlockDeviceApi()
            devs = [sa.describe_device(arr[i]) for i in range(n.value)]
            duos = [d for d in devs if "duo" in str(d.get("model", "")).lower()]
            if duos:
                report(True, "RSPduo found", ", ".join(f"S/N {d.get('serial')}" for d in duos))
            elif devs:
                report(False, "RSPduo found", "only " + ", ".join(d.get("model", "?") for d in devs))
            else:
                report(False, "RSPduo found", "no SDRplay device - check the USB cable / power")
        except Exception as e:
            report(False, "RSPduo found", str(e))
        finally:
            try:
                api.close()
            except Exception:
                pass

    # ---- network to the laptop -------------------------------------------- #
    cfg = None
    if args.central:
        try:
            req = urllib.request.Request(args.central.rstrip("/") + "/api/station_config?id=1",
                                         headers={"X-DoA-Key": args.key or ""})
            direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # no proxy
            with direct.open(req, timeout=5) as r:
                cfg = json.loads(r.read())
            report(True, "laptop reachable", f"{args.central}, plan {cfg['center_freq_hz']/1e6:.3f} MHz")
        except urllib.error.HTTPError as e:
            report(False, "laptop reachable", f"HTTP {e.code} - wrong --key?")
        except Exception as e:
            hint = ("THIS laptop blocks Python from the network: allow python.exe in your antivirus/firewall "
                    "(or turn off its network protection / VPN briefly)" if "10013" in str(e) else
                    "same Wi-Fi? main laptop program running? its firewall allows Python on this network?")
            report(False, "laptop reachable", f"{e} - {hint}")
    if cfg is None:
        from dfsys import config as dfc
        cfg = dfc.load()
        errs = dfc.validate(cfg)
        bfreq = ", ".join("%.3f" % (b["freq_hz"] / 1e6) for b in cfg["beacons"])
        report(not errs, "frequency plan (df_config.json)", "; ".join(errs) or
               f"centre {cfg['center_freq_hz']/1e6:.3f} MHz, target {cfg['target']['freq_hz']/1e6:.3f}, "
               f"beacon {bfreq}")
        if any(abs(s["lat"] - 0.0001) < 1e-9 for s in cfg["stations"]):
            report(None, "station coordinates", "still the placeholders - enter the real ones on the map page")

    # ---- live stream test --------------------------------------------------- #
    if args.stream > 0 and duos:
        stream_test(cfg, args.stream)
    finish()


def stream_test(cfg, seconds):
    from doa_app.sources.rspduo_source import RSPduoSource
    from dfsys.station import Station, receiver_config
    print(f"Streaming {seconds:.0f} s with the DF settings (centre {cfg['center_freq_hz']/1e6:.3f} MHz, "
          f"BW {cfg['bw_khz']} kHz, gain reduction {cfg['gain_reduction_db']} dB)...")
    src = RSPduoSource(receiver_config(cfg))
    try:
        src.start()
    except Exception as e:
        report(False, "RSPduo dual-tuner stream", str(e))
        return
    st = Station(0, cfg, src)
    t0 = time.time()
    try:
        while time.time() - t0 < seconds:
            st.process()
            time.sleep(0.02)
    finally:
        src.stop()
    for m in src.pop_messages():
        print("      " + m)
    rate = src.measured_rate
    report(rate > 1.9e6, "sample rate", f"{rate/1e6:.3f} MS/s per tuner (need 2.000)")
    report(st.gaps == 0, "no dropped samples", f"{st.gaps} gaps" + ("" if st.gaps == 0 else
           " - CPU too slow or USB problem"))
    report(not any(src.overload), "no ADC overload", "" if not any(src.overload) else
           "transmitter too close - raise gain_reduction_db")
    got = {c["name"]: st.counts[c["key"]] for c in st.chans}
    for name, n in got.items():
        report(True if n else None, f"packets from {name}", f"{n} in {seconds:.0f} s"
               + ("" if n else " - is it on, flashed with the right preset (B/T) and in range?"))
    for k, m in st.last_meas.items():
        print(f"      last {k}: SNR {m['snr_db']:.1f} dB, coherence {m['coh']:.3f}, "
              f"phase {m['dphi']*57.2958:+.1f} deg, tuner delay {-m['slope']/6.2832e-9:+.1f} ns")


def finish():
    bad = sum(1 for r in RESULTS if r is False)
    warn = sum(1 for r in RESULTS if r is None)
    print(f"\n{'READY' if not bad else 'NOT READY'}: {bad} failed, {warn} warnings")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
