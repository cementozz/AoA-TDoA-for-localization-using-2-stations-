"""
Receiver station - runs on each Raspberry Pi (one RSPduo, two antennas).

    python3 -m dfsys.station --central http://<laptop-ip>:8090 --key <access key> --id 1
    python3 -m dfsys.station ... --simulate        (no RSPduo: built-in simulated world)

What it does, continuously:
  1. streams both RSPduo tuners at 2 MS/s (Dual-Tuner mode, AGC off, fixed gain)
  2. splits the band into one 250 kS/s channel per transmitter (beacons + target)
  3. detects every packet and measures
       - the phase difference ANT 2 vs ANT 1 and its slope over frequency  -> AoA
       - the packet's start on the RSPduo's own sample clock + a short IQ snippet
                                                                         -> TDoA
       - SNR, coherence, power ratio                                    -> quality
  4. sends these measurements (not raw IQ) to the laptop over the Wi-Fi network

The frequency plan and the station's settings come from the laptop (GET /api/station_config).
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
import threading
import time
import urllib.request
from collections import deque

import numpy as np

from .dsp import DECIM, Channelizer, PacketDetector, measure_packet, pack_iq

# The laptop is on the local network: never go through a system/university proxy.
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def channel_plan(cfg: dict) -> list[dict]:
    if cfg.get("lora_v1"):
        return [dict(key="v1",name="Scheduled LoRa",freq_hz=cfg["lora_v1"]["frequency"])]
    chans = [{"key": f"beacon:{i}", "name": b["name"], "freq_hz": b["freq_hz"]}
             for i, b in enumerate(cfg["beacons"]) if b.get("enabled", True)]
    chans.append({"key": "target", "name": cfg["target"]["name"], "freq_hz": cfg["target"]["freq_hz"]})
    return chans


def receiver_config(cfg: dict, serial: str = ""):
    """doa_app Config for the RSPduo source, from the system configuration."""
    from doa_app.config import Config
    c = Config()
    c.source = "rspduo"
    c.device_serial = serial                    # "" = the first free RSPduo
    c.tx_freq_hz = cfg["center_freq_hz"]
    c.tone_offset_hz = 0.0                      # tune exactly to the centre frequency
    c.adc_rate_hz = cfg["adc_rate_hz"]
    c.if_khz = cfg["if_khz"]
    c.bw_khz = cfg["bw_khz"]
    c.gain_reduction_db = cfg["gain_reduction_db"]
    c.lna_state = cfg["lna_state"]
    c.decimation = 1
    c.block_samples = 1 << 16
    return c


class Station:
    def __init__(self, sid: int, cfg: dict, source, sender=None, clock=time.time):
        self.id = sid
        self.cfg = cfg
        self.src = source
        self.sender = sender or (lambda batch: None)
        self.clock = clock
        self.fs = float(source.sample_rate)
        self.chans = channel_plan(cfg)
        offs = [c["freq_hz"] - cfg["center_freq_hz"] for c in self.chans]
        self.chz = Channelizer(self.fs, offs, cfg["channel_bw_hz"])
        self.fs_ch = self.chz.fs_out
        self.det = [PacketDetector(self.fs_ch, cfg["detect_snr_db"]) for _ in self.chans]
        self.pos = 0                                 # next ring index to read
        self.expect_dev = None                       # next device sample expected
        self.session = uuid.uuid4().hex
        self.recorder = None
        self.counts = {c["key"]: 0 for c in self.chans}
        self.last_meas = {}
        self.outbox: deque = deque(maxlen=400)
        self.gaps = 0
        self.ring_skips = 0                          # diagnostics: where are samples lost?
        self.skipped = 0
        self.cont = None                             # continuous sample index fed to the filters
        self.dev_offset = 0                          # RSPduo sample number - continuous index
        self._last_dropped = 0
        self._last_reset = source.aligner.stats.get("resets", 0) if hasattr(source, "aligner") else 0
        self.raw_only = False
        self.label_fixes = 0                         # time-label jumps that were NOT data loss
        self.lock = threading.Lock()
        self._run = False

    # ------------------------------------------------------------------ #
    def process(self, max_samples: int = 1 << 20) -> int:
        """Process everything new in the ring buffer. Returns samples processed."""
        ring = self.src.ring
        done = 0
        while done < max_samples:
            avail = ring.total - self.pos
            if avail < 8192:
                break
            n = min(avail, 1 << 17)
            x, newpos = ring.read_from(self.pos, n)
            if x is None:
                break
            start_ring = newpos - n
            if start_ring > self.pos:                 # ring buffer overflowed: we were too slow
                self.ring_skips += 1
                self.skipped += start_ring - self.pos
            dev = ring.dev_sample(start_ring)
            if dev is None:
                self.pos = newpos
                continue
            # split at time-base discontinuities (dropped samples)
            dev_end = ring.dev_sample(newpos - 1)
            length = (ring.contiguous_length(start_ring, n) if hasattr(ring, "contiguous_length")
                      else self._contiguous(ring, start_ring, n) if dev_end is not None and dev_end-dev != n-1 else n)
            if length < n:
                n = length
                x = x[:, :n]
                newpos = start_ring + n
            dropped = int(self.src.aligner.stats.get("dropped", 0))
            resets = self.src.aligner.stats.get("resets", 0)
            really_lost = (start_ring > self.pos or dropped != self._last_dropped or
                           (self.cont is not None and resets != self._last_reset))
            self._last_reset = resets
            self._last_dropped = dropped
            if self.cont is None:
                self.cont = dev
            elif really_lost or dev != self.expect_dev:
                self.session = uuid.uuid4().hex
                with self.lock:
                    self.outbox.clear()
                self._restart(f"uncertain stream continuity at {dev}, opening new epoch")
                self.cont = dev
            if self.recorder:
                self.recorder.put(dev,x,reset=really_lost)
                self.recorder.data.setdefault("sessions", {})[str(self.recorder.epoch)] = self.session
            self.dev_offset = dev - self.cont
            self.expect_dev = dev + n
            self.pos = newpos
            done += n
            if self.raw_only:
                self.cont += n
                continue
            for out_start, chans in self.chz.push(x, self.cont):
                for k, y in enumerate(chans):
                    for p_start, pk in self.det[k].push(y, out_start):
                        self._packet(k, p_start, pk)
            self.cont += n
        return done

    def _contiguous(self, ring, start, n):
        lo, hi = 1, n
        d0 = ring.dev_sample(start)
        while lo < hi:                          # largest m with a contiguous time base
            m = (lo + hi + 1) // 2
            if ring.dev_sample(start + m - 1) - d0 == m - 1:
                lo = m
            else:
                hi = m - 1
        return lo

    def _restart(self, why):
        self.chz.reset()
        for d in self.det:
            d.reset()
        # the RSPduo starts tuner A and B a moment apart and resets its buffers once:
        # gaps in the first 1.5 s after Start are normal and not reported
        started = getattr(self.src, "session_start", None)
        if started is not None and time.time() - started < 1.5:
            return
        self.gaps += 1
        self.src.log(why)

    def _packet(self, k, out_start, x):
        ch = self.chans[k]
        floor = self.det[k].floor or 1e-12
        if self.cfg.get("lora_v1"):
            from digital.engine import observe
            try:
                m=observe(x,out_start,self.id,self.session,self.cfg["lora_v1"])
            except ValueError as exc:
                self.counts["rejected"]=self.counts.get("rejected",0)+1
                self.last_meas["rejected"]=str(exc)
                return
            m.update(config_version=self.cfg["config_version"],
                     snr_db=float(10*np.log10(max(float(np.mean(abs(x[0])**2))/floor,1e-12))))
            self.counts["v1"]+=1
            self.last_meas["v1"]=m
            with self.lock:
                self.outbox.append(m)
            return
        m = measure_packet(x, self.fs_ch, floor)
        if m["snr_db"] < self.cfg["detect_snr_db"] - 2:
            return
        z = x[0] + x[1] * np.exp(-1j * m["dphi"]) / max(m["amp_ratio"], 1e-3)    # coherent sum
        iq, scale = pack_iq(z)
        dev_index = int(out_start) * DECIM + self.dev_offset     # on the RSPduo sample clock
        # age relative to the NEWEST received sample (not the processed one), so a slow
        # Raspberry Pi does not shift the packet's wall-clock time
        ring = self.src.ring
        now_dev = ring.dev_sample(ring.total - 1) or self.expect_dev or dev_index
        host_time = self.clock() - (now_dev - dev_index) / self.fs
        meas = {"station": self.id, "session": self.session, "channel": ch["key"],
                "freq_hz": ch["freq_hz"], "dev_index": dev_index, "fs": self.fs, "decim": DECIM,
                "host_time": host_time, "dur_s": x.shape[1] / self.fs_ch, "iq": iq, "iq_scale": scale,
                **m}
        self.counts[ch["key"]] += 1
        self.last_meas[ch["key"]] = {kk: v for kk, v in meas.items() if kk not in ("iq",)}
        with self.lock:
            self.outbox.append(meas)

    def take_outbox(self) -> list:
        with self.lock:
            out = list(self.outbox)
            self.outbox.clear()
        return out

    def status(self) -> dict:
        src = self.src
        return {"station": self.id, "session": self.session, "running": bool(src.running),
                "model": src.info.get("model"), "serial": src.info.get("serial"),
                "overload": list(getattr(src, "overload", [False, False])),
                "rate": float(getattr(src, "measured_rate", 0.0) or 0.0), "gaps": self.gaps,
                "diag": {"ring_skips": self.ring_skips, "skipped": self.skipped,
                         "api_gaps": src.aligner.stats.get("gaps"), "ab_dropped": src.aligner.stats.get("dropped"),
                         "backlog_s": (src.ring.total - self.pos) / self.fs, "label_fixes": self.label_fixes,
                         "gap_log": list(src.aligner.gap_log)[-6:]},
                "last_key": self.last_meas.get("v1", {}).get("key"),
                "last_rejection": self.last_meas.get("rejected"),
                "counts": dict(self.counts),"config_version": self.cfg.get("config_version"),
                "floor_db": [None if d.floor is None else 10 * np.log10(d.floor) for d in self.det],
                "log": src.pop_messages()[-10:], "sent_at": self.clock()}

    # ------------------------------------------------------------------ #
    def run(self, send_every=0.2, status_every=1.0):
        """Real-time loop (thread)."""
        self._run = True
        t_send = t_stat = 0.0
        while self._run:
            n = self.process(max_samples=1 << 18)
            # always yield briefly: the thread draining the RSPduo needs the Python GIL too,
            # otherwise its buffers overrun and samples are lost
            time.sleep(0.004)
            now = time.time()
            if now - t_send >= send_every:
                batch = self.take_outbox()
                if batch:
                    self.sender({"meas": batch, "sent_at": self.clock()})
                t_send = now
            if now - t_stat >= status_every:
                self.sender({"status": self.status(), "sent_at": self.clock()})
                t_stat = now
            if n == 0:
                time.sleep(0.01)
            if self.restart_check():
                return

    restart_check = staticmethod(lambda: False)

    def stop(self):
        self._run = False


# --------------------------------------------------------------------------- #
# HTTP link to the laptop
# --------------------------------------------------------------------------- #
class Link:
    def __init__(self, base: str, key: str, sid: int):
        self.base = base.rstrip("/")
        self.key = key
        self.sid = sid
        self.fail = 0
        self.backlog: deque = deque(maxlen=200)
        self.version = None              # laptop configuration version in use
        self.latest_version = None       # newest version reported by the laptop
        self.stop_requested = False      # "Stop stations" pressed on the map page

    def _req(self, path, body=None, timeout=5.0):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method="POST" if body is not None else "GET",
                                     headers={"X-DoA-Key": self.key, "Content-Type": "application/json"})
        with DIRECT.open(req, timeout=timeout) as r:
            return json.loads(r.read())

    def get_config(self) -> dict:
        return self._req(f"/api/station_config?id={self.sid}")

    def send(self, payload: dict):
        self.backlog.append(payload)
        while self.backlog:
            try:
                r = self._req("/api/station", self.backlog[0])
                self.backlog.popleft()
                self.fail = 0
                self.latest_version = r.get("config_version", self.latest_version)
                if r.get("stop"):
                    self.stop_requested = True
            except Exception as e:
                self.fail += 1
                if self.fail in (1, 10) or self.fail % 100 == 0:
                    print(f"[station {self.sid}] cannot reach the laptop ({e}) - retrying", flush=True)
                return


def main():
    ap = argparse.ArgumentParser(description="DoA/TDoA receiver station (Raspberry Pi + RSPduo)")
    ap.add_argument("--central", required=True, help="laptop URL, e.g. http://192.168.1.10:8090")
    ap.add_argument("--key", help="temporary key (omit to enter interactively)")
    ap.add_argument("--id", type=int, required=True, help="station number (1 or 2)")
    ap.add_argument("--simulate", action="store_true", help="no RSPduo: use the simulated world")
    ap.add_argument("--serial", default="", help="use the RSPduo with this serial number "
                    "(needed when two RSPduos are on the same computer)")
    ap.add_argument("--record",help="private capture root for paired complex64 IQ")
    ap.add_argument("--seconds", type=int, help="stop cleanly after this many seconds of streaming")
    ap.add_argument("--raw-only", action="store_true", help="record without live DSP")
    ap.add_argument("--require-lora", action="store_true", help="refuse legacy server profiles")
    args = ap.parse_args()
    if args.seconds is not None and not 1 <= args.seconds <= 86400:
        ap.error("seconds must be 1..86400")
    if args.raw_only and not args.record:
        ap.error("--raw-only needs --record")
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    import getpass
    link = Link(args.central, args.key or getpass.getpass("Station key: "), args.id)
    while True:                                   # (re)start whenever the laptop's settings change
        while True:
            try:
                cfg = link.get_config()
                break
            except Exception as e:
                print(f"waiting for the laptop at {args.central} ({e})", flush=True)
                time.sleep(3)
        if args.require_lora and not cfg.get("lora_v1"):
            raise SystemExit("Wrong central server. Start LoRa v1 with launcher 05.")
        link.version = link.latest_version = cfg.get("config_version")
        if args.simulate and cfg.get("lora_v1"):
            raise SystemExit("Use python -m digital.view for the LoRa simulation")
        if args.simulate:
            from . import sim
            from .config import LocalFrame
            frame = LocalFrame.for_config(cfg)
            world, _ = sim.demo_world(cfg, frame)
            st = [s for s in world.stations if s.id == args.id][0]
            src = sim.SimSource(receiver_config(cfg), world, st, realtime=True)
        else:
            from doa_app.sources.rspduo_source import RSPduoSource
            src = RSPduoSource(receiver_config(cfg, args.serial))
        station = Station(args.id, cfg, src, sender=link.send)
        worker=None
        if cfg.get("lora_v1"):
            from digital.stream import Sender
            link.backlog=deque(maxlen=1)
            worker=Sender(link.send)
            station.sender=worker.send
        station.raw_only = args.raw_only
        station.restart_check = lambda: (link.latest_version != link.version or link.stop_requested
                                         or time.monotonic() >= deadline)
        _release_on_close(src)
        try:
            src.start()
        except Exception as e:
            if worker: worker.close()
            print(f"station {args.id}: cannot start the receiver: {e} - retrying in 5 s", flush=True)
            time.sleep(5)
            continue
        print(f"station {args.id}: {src.info.get('model')} S/N {src.info.get('serial')} streaming "
              f"{cfg['center_freq_hz']/1e6:.3f} MHz, sending to {args.central}", flush=True)
        for m in src.pop_messages():
            print(m, flush=True)
        try:
            if args.record:
                from pathlib import Path
                from digital.record import Recorder
                station.recorder=Recorder(Path(args.record)/station.session,dict(station=args.id,
                  serial=src.info.get("serial"),sample_rate=station.fs,frequency=cfg["center_freq_hz"],
                  gain=cfg["gain_reduction_db"],calibration_id=station.session,geometry_version=link.version,
                  lora_v1=cfg.get("lora_v1"),timebase="device samples before channelizer",decim=1,filter_delay=0))
                print("Recording", station.recorder.root, flush=True)
            deadline = time.monotonic() + (args.seconds or float("inf"))
            station.run()
            if time.monotonic() >= deadline:
                return
        except KeyboardInterrupt:
            return
        finally:
            try:
                src.stop()
            finally:
                if worker: worker.close()
                if station.recorder:
                    station.recorder.close()
                    print("Recording closed. Check manifest and gaps with 09.")
        if link.stop_requested:
            print(f"station {args.id}: stopped from the laptop - RSPduo released", flush=True)
            return
        print(f"station {args.id}: settings changed on the laptop - restarting", flush=True)


def _release_on_close(src):
    """
    Windows: closing the console window kills the program; without a proper Uninit the
    SDRplay service keeps the RSPduo locked until the service is restarted. Catch the
    close/Ctrl+C/logoff events and release the device first.
    """
    if not sys.platform.startswith("win"):
        import signal
        signal.signal(signal.SIGTERM, lambda *a: (src.stop(), sys.exit(0)))
        return
    import ctypes

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)
    def handler(event):
        if event == 0:
            return False  # let KeyboardInterrupt drain the recorder on the main thread
        try:
            if src.running:
                src.stop()
        except Exception:
            pass
        return event != 0                    # Ctrl+C (0): let Python raise KeyboardInterrupt
    _release_on_close.keep = handler         # keep the callback alive
    ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True)


if __name__ == "__main__":
    main()
