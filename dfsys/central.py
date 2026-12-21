"""
Central processing - runs on the laptop.

    python -m dfsys.central                 # web map at http://localhost:8090/?k=<key>
    python -m dfsys.central --simulate      # + two simulated stations inside this program

Receives packet measurements from the two Raspberry Pi stations and does the system-level
work:

CALIBRATION (from the fixed reference beacon, known coordinates; runs continuously)
  * phase  : per station, phi_hw = measured phase - k*d*sin(beacon angle). The RSPduo's
             inter-tuner phase drifts, so this is re-estimated from every beacon packet.
             The phase slope over frequency (inter-tuner delay) transfers the offset from
             the beacon frequency to the target frequency.
  * timing : the same beacon packet reaches both stations; its arrival-time difference on
             the two (independent) RSPduo clocks minus the geometric difference from the
             known coordinates = clock offset between the stations. A straight-line fit over
             the last minute gives offset + relative drift (ppm).
  * heading: with >= 2 beacons the array headings can be solved too (estimate_heading).

TRACKING (target)
  * AoA    : calibrated phase -> angle -> two bearing candidates per station (front/back)
  * TDoA   : the same target packet at both stations, corrected by the clock model
             -> range difference  d2 - d1 = c * TDoA
  * fusion : weighted least squares of both bearings + TDoA -> position + 95 % ellipse
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import numpy as np

from . import config as dfc
from .config import C_LIGHT, LocalFrame, bearing_deg, wrap180, wrap_pi
from .dsp import fine_delay, unpack_iq
from .fusion import localize

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
LOG_DIR = os.path.join(dfc.ROOT, "measurements")


def circ_mean(ph):
    z = np.mean(np.exp(1j * np.asarray(ph)))
    return float(np.angle(z)), float(abs(z))


def circ_std(ph):
    _, r = circ_mean(ph)
    return float(math.sqrt(max(0.0, -2 * math.log(max(r, 1e-12)))))


class Central:
    def __init__(self, cfg: dict, clock=time.time, log_csv: bool = True):
        self.cfg = cfg
        self.clock = clock
        self.lock = threading.RLock()
        self.stage = "calibration"
        self.events: deque = deque(maxlen=80)
        self.config_version = 1
        self.stop_request_t = -1e9
        self.log_csv = log_csv
        self.csv_path = None
        self._apply_config()
        self._event("Central started - stage 1: CALIBRATION (beacon on, target off or anywhere)")

    # ------------------------------------------------------------------ #
    def _apply_config(self):
        cfg = self.cfg
        self.frame = LocalFrame.for_config(cfg)
        self.st_pos = {s["id"]: self.frame.to_en(s["lat"], s["lon"]) for s in cfg["stations"]}
        self.st_cfg = {s["id"]: s for s in cfg["stations"]}
        self.beacons = {f"beacon:{i}": dict(b, pos=self.frame.to_en(b["lat"], b["lon"]))
                        for i, b in enumerate(cfg["beacons"]) if b.get("enabled", True)}
        self.f_ref = next(iter(self.beacons.values()))["freq_hz"] if self.beacons else cfg["target"]["freq_hz"]
        self.status = {sid: None for sid in self.st_pos}
        self.retired = {s: set() for s in self.st_pos}
        self.pending = {}                                   # (sid, chan) -> deque of meas
        self.phase = {sid: deque(maxlen=60) for sid in self.st_pos}     # beacon phase samples
        self.heading_corr = {sid: 0.0 for sid in self.st_pos}
        self.tgt = {sid: deque(maxlen=50) for sid in self.st_pos}      # calibrated target packets
        old = getattr(self, "chan_offset", {})
        self.chan_offset = {sid: old.get(sid) for sid in self.st_pos}    # beacon->target frequency offset
        self.chan_offset_info = {sid: getattr(self, "chan_offset_info", {}).get(sid) for sid in self.st_pos}
        self.timing = deque(maxlen=400)                     # beacon pair clock-offset samples
        self.timing_sessions = None
        self.cfo_track = deque(maxlen=30)
        self.tdoa_hist: deque = deque(maxlen=50)
        self.fused = None
        self.track: deque = deque(maxlen=200)
        self.beacon_checks: deque = deque(maxlen=50)
        self.counts = {"pairs_beacon": 0, "pairs_target": 0, "rejected_pairs": 0}

    def _event(self, msg):
        self.events.append(time.strftime("%H:%M:%S ") + msg)

    def update_config(self, new: dict) -> list[str]:
        cand = dfc.load("__none__")
        dfc.merge(cand, self.cfg)
        dfc.merge(cand, new)
        for key in ("stations", "beacons"):                 # lists are replaced, not merged
            if key in new:
                cand[key] = new[key]
        errs = dfc.validate(cand)
        if errs:
            return errs
        with self.lock:
            self.cfg = cand
            self.config_version += 1
            self._apply_config()
            self.stage = "calibration"
            self._event("Configuration changed - stations restart, calibration starts again")
        return []

    # ------------------------------------------------------------------ #
    # input from the stations
    # ------------------------------------------------------------------ #
    def ingest(self, payload: dict, recv_time: float | None = None) -> dict:
        recv = self.clock() if recv_time is None else recv_time
        sent = float(payload.get("sent_at", recv))
        with self.lock:
            if "status" in payload:
                st = payload["status"]
                sid = st.get("station")
                if sid in self.status:
                    old = self.status[sid]
                    if st.get("session") in self.retired[sid]:
                        return {"ok": False,"error":"retired session"}
                    st["recv"] = recv
                    if old and old.get("session") != st.get("session"):
                        self._event(f"Station {sid} restarted - its phase/clock calibration starts again")
                        self.retired[sid].add(old.get("session"))
                        self.command("reset_calibration")
                        self.phase[sid].clear()
                        self.tgt[sid].clear()
                    for line in st.get("log", []):
                        self._event(f"[S{sid}] {line[9:] if len(line) > 9 else line}")
                    self.status[sid] = st
            for m in payload.get("meas", []):
                if m.get("station") not in self.st_pos:
                    continue
                current=self.status[m["station"]]
                if current and m.get("session")!=current.get("session"):
                    continue
                m["t"] = recv - (sent - float(m["host_time"]))       # on the laptop clock
                self._meas(m)
        return {"ok": True, "config_version": self.config_version,
                "stop": self.clock() - self.stop_request_t < 15}

    def _raw_log(self, m):
        """Every packet measurement (without IQ) -> measurements/raw_<date>_<time>.csv, for analysis."""
        if not self.log_csv:
            return
        if getattr(self, "raw_path", None) is None:
            os.makedirs(LOG_DIR, exist_ok=True)
            self.raw_path = os.path.join(LOG_DIR, time.strftime("raw_%Y%m%d_%H%M%S.csv"))
            with open(self.raw_path, "w", newline="") as f:
                csv.writer(f).writerow(["t", "station", "session", "channel", "dev_index", "dphi_deg", "slope_ns",
                                        "coh", "snr_db", "amp_ratio", "dur_ms", "stage"])
        try:
            with open(self.raw_path, "a", newline="") as f:
                csv.writer(f).writerow([round(m["t"], 3), m["station"], m["session"], m["channel"], m["dev_index"],
                                        round(math.degrees(m["dphi"]), 2), round(-m["slope"] / (2 * math.pi) * 1e9, 2),
                                        round(m["coh"], 4), round(m["snr_db"], 2), round(m.get("amp_ratio", 1.0), 4),
                                        round(m["dur_s"] * 1000, 2), self.stage])
        except OSError:
            pass

    def _meas(self, m):
        sid, ch = m["station"], m["channel"]
        self._raw_log(m)
        if ch in self.beacons:
            self._beacon_phase(m)
        elif ch == "target":
            self._target_phase(m)
        if m.get("iq_skip") or (ch == "target" and not self.cfg.get("use_tdoa")):
            if ch == "target":
                self._fuse_throttled()   # TDoA off: no pairing work for target packets (saves CPU)
            return
        # pairing: the same transmission seen by the other station
        q = self.pending.setdefault((sid, ch), deque(maxlen=40))
        q.append(m)
        other = [s for s in self.st_pos if s != sid]
        for o in other:
            oq = self.pending.get((o, ch))
            if not oq:
                continue
            cands = [om for om in oq if not om.get("paired") and abs(om["t"] - m["t"]) < 0.7]
            if not cands:
                continue
            best = self._match(m, cands, o < sid)
            if best:
                om, r = best
                om["paired"] = m["paired"] = True
                a, b = (om, m) if o < sid else (m, om)
                self._pair(ch, a, b, r)
        for q in self.pending.values():
            while q and m["t"] - q[0]["t"] > 15:
                q.popleft()
        if ch == "target":
            self._fuse_throttled()

    def _fuse_throttled(self, min_interval_s: float = 0.5):
        """A position at most twice per second: fusing on every packet could not keep up live."""
        now = time.time()
        if now - getattr(self, "_last_fuse", 0.0) >= min_interval_s:
            self._last_fuse = now
            self._fuse()

    # ------------------------------------------------------------------ #
    # phase calibration (per station, per beacon packet)
    # ------------------------------------------------------------------ #
    def _kd(self, sid, f):
        return 2 * math.pi * f * self.st_cfg[sid]["spacing_m"] / C_LIGHT

    def _array_angle(self, sid, to_en, extra_heading=0.0):
        s = self.st_cfg[sid]
        a = wrap180(bearing_deg(self.st_pos[sid], to_en) - s["heading_deg"] - extra_heading)
        return -a if s.get("invert") else a

    def _beacon_phase(self, m):
        sid = m["station"]
        if m["coh"] < 0.7:
            return
        b = self.beacons[m["channel"]]
        alpha = self._array_angle(sid, b["pos"], self.heading_corr[sid])
        geo = self._kd(sid, b["freq_hz"]) * math.sin(math.radians(alpha))
        self.phase[sid].append({"t": m["t"], "ch": m["channel"], "f": b["freq_hz"], "dphi": m["dphi"],
                                "slope": m["slope"], "phi0": wrap_pi(m["dphi"] - geo), "snr": m["snr_db"]})
        if self.cfg.get("estimate_heading") and len(self.beacons) >= 2:
            self._solve_heading(sid)

    def _phase_model(self, sid, t=None):
        """(phi0 at f_ref, slope rad/Hz, phase std rad, n, age s) from the recent beacon packets."""
        P = list(self.phase[sid])
        if not P:
            return None
        t = self.clock() if t is None else t
        k = int(self.cfg["phase_track_packets"])
        recent = P[-k * max(1, len(self.beacons)):]
        slope = float(np.median([p["slope"] for p in recent]))
        ph = [wrap_pi(p["phi0"] - slope * (p["f"] - self.f_ref)) for p in recent]
        mu, _ = circ_mean(ph)
        return {"phi0": mu, "slope": slope, "std": circ_std(ph), "n": len(recent),
                "age": t - recent[-1]["t"]}

    def _solve_heading(self, sid):
        P = list(self.phase[sid])[-30:]
        if len({p["ch"] for p in P}) < 2:
            return
        best = None
        for dh in np.arange(-25, 25.01, 0.25):
            ph = []
            for p in P:
                b = self.beacons[p["ch"]]
                alpha = self._array_angle(sid, b["pos"], dh)
                geo = self._kd(sid, p["f"]) * math.sin(math.radians(alpha))
                ph.append(wrap_pi(p["dphi"] - geo - p["slope"] * (p["f"] - self.f_ref)))
            s = circ_std(ph)
            if best is None or s < best[0]:
                best = (s, dh)
        self.heading_corr[sid] = float(best[1])

    # ------------------------------------------------------------------ #
    # target AoA
    # ------------------------------------------------------------------ #
    def _target_phase(self, m):
        sid = m["station"]
        pm = self._phase_model(sid, m["t"])
        if pm is None or pm["age"] > 10 or m["coh"] < 0.6:
            return
        f = m["freq_hz"]
        rel = wrap_pi(m["dphi"] - pm["phi0"])            # target phase relative to the beacon-tracked offset
        if self.chan_offset.get(sid) is not None:
            # measured with the target next to the beacon: the receiver's phase difference between
            # the beacon and the target frequency (the per-packet slope estimate proved unreliable)
            cal = wrap_pi(rel - self.chan_offset[sid])
        else:
            cal = wrap_pi(rel - pm["slope"] * (f - self.f_ref))
        self.tgt[sid].append({"t": m["t"], "cal": cal, "rel": rel, "kd": self._kd(sid, f), "snr": m["snr_db"],
                              "cal_std": pm["std"]})

    def calibrate_target_channel(self, seconds: float = 20.0) -> str:
        """
        Target standing right next to the beacon: measure, per station, the phase difference the
        receiver adds between the beacon and the target frequency, and subtract it from now on.
        """
        now = self.clock()
        out = []
        prepared = {}
        for sid in self.st_pos:
            T = [x for x in self.tgt[sid] if now - x["t"] < seconds]
            if len(T) < 5:
                raise RuntimeError(f"station {sid}: only {len(T)} target packets in the last {seconds:.0f} s "
                                   "- is the target on and the beacon calibration running?")
            b = next(iter(self.beacons.values()))
            alpha = self._array_angle(sid, b["pos"], self.heading_corr[sid])
            geo = T[-1]["kd"] * math.sin(math.radians(alpha))
            d = [wrap_pi(x["rel"] - geo) for x in T]
            mu, _ = circ_mean(d)
            sd = math.degrees(circ_std(d))
            if sd > 30:
                raise RuntimeError(f"station {sid}: target phase too unstable ({sd:.0f} deg) - keep everyone away "
                                   "and try again")
            prepared[sid] = (mu, {"deg": math.degrees(mu), "spread_deg": sd, "n": len(T)})
            out.append(f"S{sid} {math.degrees(mu):+.0f} deg (spread {sd:.0f} deg, {len(T)} packets)")
        for sid, (mu, info) in prepared.items():
            self.chan_offset[sid], self.chan_offset_info[sid] = mu, info
            self.tgt[sid].clear()                             # old bearings used the old correction
        msg = "Target channel calibrated: " + ", ".join(out)
        self._event(msg)
        return msg

    def bearing(self, sid, now=None):
        now = self.clock() if now is None else now
        T = [x for x in self.tgt[sid] if now - x["t"] < 4.0][-int(self.cfg["target_avg_packets"]):]
        if not T:
            return None
        mu, _ = circ_mean([x["cal"] for x in T])
        kd = T[-1]["kd"]
        u = mu / kd
        clipped = abs(u) > 1
        u = max(-1.0, min(1.0, u))
        theta = math.degrees(math.asin(u))
        s = self.st_cfg[sid]
        if s.get("invert"):
            theta = -theta
        h = s["heading_deg"] + self.heading_corr[sid]
        sig_ph = math.hypot(circ_std([x["cal"] for x in T]) / math.sqrt(len(T)) if len(T) > 1 else 0.15,
                            T[-1]["cal_std"] / math.sqrt(max(1, self.cfg["phase_track_packets"])))
        cosv = max(math.cos(math.radians(theta)), 0.2)
        sig = max(self.cfg["sigma_bearing_floor_deg"], math.degrees(sig_ph / (kd * cosv)))
        return {"theta": theta, "front": (h + theta) % 360, "back": (h + 180 - theta) % 360,
                "sigma": sig, "n": len(T), "clipped": clipped, "age": now - T[-1]["t"],
                "snr": float(np.mean([x["snr"] for x in T]))}

    # ------------------------------------------------------------------ #
    # pairs: timing (beacon) and TDoA (target)
    # ------------------------------------------------------------------ #
    def _delay(self, m1, m2):
        cfo_guess = float(np.median(self.cfo_track)) if len(self.cfo_track) >= 3 else None
        x1 = unpack_iq(m1["iq"], m1["iq_scale"])
        x2 = unpack_iq(m2["iq"], m2["iq_scale"])
        return fine_delay(x1, x2, m1["fs"] / m1["decim"], self.cfg["max_rel_cfo_hz"], cfo_guess)

    def _match(self, m, cands, other_is_first):
        """
        Which packet of the other station is the SAME transmission as m?
        * clock model known: the RSPduo sample times must agree to within the geometry (+1 ms)
        * otherwise: the waveforms must correlate (every packet has a random payload)
        Wi-Fi delays do not matter: the laptop-clock time only pre-selects candidates (+-0.7 s).
        """
        tm = self.timing_model()
        if tm is not None and (m["session"], cands[0]["session"]) in (self.timing_sessions,
                                                                     tuple(reversed(self.timing_sessions or ()))):
            best = None
            for om in cands:
                m1, m2 = (om, m) if other_is_first else (m, om)
                T1, T2 = m1["dev_index"] / m1["fs"], m2["dev_index"] / m2["fs"]
                err = abs((T2 - T1) - self.timing_model(T1)["offset"])
                if err < 0.003 and (best is None or err < best[0]):
                    best = (err, om)
            if best is not None:
                m1, m2 = (best[1], m) if other_is_first else (m, best[1])
                r = self._delay(m1, m2)
                if r is not None and r["rho"] >= 0.3:
                    return best[1], r
            # no consistent partner: fall through to waveform matching
        best = None
        for om in sorted(cands, key=lambda x: abs(x["t"] - m["t"]))[:3]:
            m1, m2 = (om, m) if other_is_first else (m, om)
            r = self._delay(m1, m2)
            if r is not None and r["rho"] >= 0.5 and (best is None or r["rho"] > best[1]["rho"]):
                best = (om, r)
        return best

    def _pair(self, ch, m1, m2, r):
        """m1 from the lower station id (station '1'), m2 from the other; r = fine_delay result."""
        if r is None or r["rho"] < 0.3:
            self.counts["rejected_pairs"] += 1
            return
        T1 = m1["dev_index"] / m1["fs"]
        T2 = m2["dev_index"] / m2["fs"]
        dT = (T2 - T1) + r["lag_s"]
        s1, s2 = m1["station"], m2["station"]
        sess = (m1["session"], m2["session"])
        if ch in self.beacons:
            if self.timing_sessions != sess:
                self.timing.clear()
                self.cfo_track.clear()
                self.timing_sessions = sess
            b = self.beacons[ch]["pos"]
            geo = (math.dist(b, self.st_pos[s2]) - math.dist(b, self.st_pos[s1])) / C_LIGHT
            self.timing.append({"t": m1["t"], "T1": T1, "off": dT - geo, "rho": r["rho"], "cfo": r["cfo_hz"],
                                "sig": r["sigma_s"], "ch": ch})
            self.cfo_track.append(r["cfo_hz"])
            self.counts["pairs_beacon"] += 1
        elif ch == "target":
            tm = self.timing_model(T1)
            self.counts["pairs_target"] += 1
            if tm is None:
                return
            dd = C_LIGHT * (dT - tm["offset"])
            sig = max(self.cfg["sigma_tdoa_floor_m"], C_LIGHT * math.hypot(tm["sigma"], r["sigma_s"]))
            base = math.dist(self.st_pos[s1], self.st_pos[s2])
            if abs(dd) > base + 3 * sig:                    # physically impossible -> mismatch
                self.counts["rejected_pairs"] += 1
                return
            self.tdoa_hist.append({"t": m1["t"], "dd": dd, "sigma": sig, "rho": r["rho"], "s1": s1, "s2": s2})

    def timing_model(self, T1=None):
        pts = [p for p in self.timing if self.clock() - p["t"] < self.cfg["timing_window_s"]]
        if len(pts) < 3:
            return None
        t = np.array([p["T1"] for p in pts])
        y = np.array([p["off"] for p in pts])
        t0 = t.mean()
        keep = np.ones(len(t), bool)
        for _ in range(3):
            A = np.vstack([np.ones(keep.sum()), t[keep] - t0]).T
            coef, *_ = np.linalg.lstsq(A, y[keep], rcond=None)
            res = y - (coef[0] + coef[1] * (t - t0))
            mad = np.median(np.abs(res[keep])) * 1.4826 + 1e-10
            keep = np.abs(res) < max(4 * mad, 5e-9)
            if keep.sum() < 3:
                return None
        sig = float(np.std(res[keep], ddof=min(2, keep.sum() - 1)) if keep.sum() > 2 else mad)
        Tq = t[-1] if T1 is None else T1
        return {"offset": float(coef[0] + coef[1] * (Tq - t0)), "ppm": float(coef[1] * 1e6),
                "sigma": max(sig, 1e-10), "n": int(keep.sum()), "outliers": int((~keep).sum()),
                "cfo_hz": float(np.median(self.cfo_track)) if self.cfo_track else None}

    # ------------------------------------------------------------------ #
    # fusion
    # ------------------------------------------------------------------ #
    def _fuse(self):
        now = self.clock()
        obs = []
        for sid in self.st_pos:
            b = self.bearing(sid, now)
            if b is not None and b["age"] < 4:
                obs.append({"id": sid, "front_deg": b["front"], "back_deg": b["back"], "sigma_deg": b["sigma"],
                            "front_only": self.st_cfg[sid].get("front_only", False)})
        td = None
        if self.cfg.get("use_tdoa") and self.tdoa_hist and now - self.tdoa_hist[-1]["t"] < 3:
            T = [x for x in self.tdoa_hist if now - x["t"] < 3][-3:]
            dd = float(np.median([x["dd"] for x in T]))
            td = {"s1": T[-1]["s1"], "s2": T[-1]["s2"], "dd_m": dd,
                  "sigma_m": float(np.median([x["sigma"] for x in T])) / math.sqrt(len(T))}
        cen = np.mean(list(self.st_pos.values()), axis=0)
        res = localize(self.st_pos, obs, td, center=tuple(cen), radius=self.cfg["search_radius_m"])
        if res is None:
            return
        lat, lon = self.frame.to_ll(res["e"], res["n"])
        res.update({"lat": lat, "lon": lon, "t": now, "obs": obs, "tdoa": td,
                    "method": " + ".join((["AoA x%d" % len(obs)] if obs else []) + (["TDoA"] if td else []))})
        tr = self.cfg.get("truth", {})
        if tr.get("enabled"):
            te = self.frame.to_en(tr["lat"], tr["lon"])
            res["truth_err_m"] = math.dist(te, (res["e"], res["n"]))
            res["truth_bearing_err"] = {o["id"]: wrap180(o["front_deg"] - bearing_deg(self.st_pos[o["id"]], te))
                                        for o in obs}
            if td:
                s1, s2 = self.st_pos[td["s1"]], self.st_pos[td["s2"]]
                res["truth_dd_err_m"] = td["dd_m"] - (math.dist(te, s2) - math.dist(te, s1))
        self.fused = res
        if self.stage == "tracking":
            self.track.append({"lat": lat, "lon": lon, "t": now})
            self._csv(res)

    def _csv(self, r):
        if not self.log_csv:
            return
        if self.csv_path is None:
            os.makedirs(LOG_DIR, exist_ok=True)
            self.csv_path = os.path.join(LOG_DIR, time.strftime("df_%Y%m%d_%H%M%S.csv"))
            with open(self.csv_path, "w", newline="") as f:
                csv.writer(f).writerow(["time", "lat", "lon", "east_m", "north_m", "ellipse_a_m", "ellipse_b_m",
                                        "ellipse_az_deg", "method", "bearing_1", "bearing_2", "dd_m",
                                        "truth_err_m", "truth_dd_err_m"])
        b = {o["id"]: round(o["front_deg"], 2) for o in r["obs"]}
        ids = sorted(self.st_pos)
        try:
            with open(self.csv_path, "a", newline="") as f:
                csv.writer(f).writerow([time.strftime("%H:%M:%S"), round(r["lat"], 7), round(r["lon"], 7),
                                        round(r["e"], 2), round(r["n"], 2), round(r["ellipse"]["a_m"], 2),
                                        round(r["ellipse"]["b_m"], 2), round(r["ellipse"]["az_deg"], 1),
                                        r["method"], b.get(ids[0], ""), b.get(ids[1], "") if len(ids) > 1 else "",
                                        "" if not r["tdoa"] else round(r["tdoa"]["dd_m"], 2),
                                        "" if "truth_err_m" not in r else round(r["truth_err_m"], 2),
                                        "" if "truth_dd_err_m" not in r else round(r["truth_dd_err_m"], 2)])
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    # readiness + snapshot
    # ------------------------------------------------------------------ #
    def calibration_report(self) -> dict:
        now = self.clock()
        out = {"stations": {}, "timing": None, "ready": True, "problems": []}
        for sid in self.st_pos:
            st = self.status[sid]
            pm = self._phase_model(sid, now)
            info = {"online": bool(st and now - st["recv"] < 5), "phase": None}
            if pm:
                drift = None
                P = list(self.phase[sid])[-20:]
                if len(P) >= 6:
                    tt = np.array([p["t"] for p in P])
                    ph = np.unwrap([p["phi0"] - pm["slope"] * (p["f"] - self.f_ref) for p in P])
                    drift = float(np.degrees(np.polyfit(tt - tt[0], ph, 1)[0]))
                info["phase"] = {"offset_deg": math.degrees(pm["phi0"]), "std_deg": math.degrees(pm["std"]),
                                 "delay_ns": -pm["slope"] / (2 * math.pi) * 1e9, "n": pm["n"],
                                 "age_s": pm["age"], "drift_deg_s": drift,
                                 "heading_corr_deg": self.heading_corr[sid],
                                 "target_offset": self.chan_offset_info.get(sid)}
            out["stations"][sid] = info
            if not info["online"]:
                out["ready"] = False
                out["problems"].append(f"Station {sid} is not sending")
            elif pm is None or pm["n"] < 3 or pm["age"] > 5:
                out["ready"] = False
                out["problems"].append(f"Station {sid}: no recent beacon packets")
            elif math.degrees(pm["std"]) > 20:
                out["ready"] = False
                out["problems"].append(f"Station {sid}: beacon phase unstable ({math.degrees(pm['std']):.0f}° spread) "
                                       "- reflections or people moving")
        tm = self.timing_model()
        out["timing"] = None if tm is None else {"sigma_ns": tm["sigma"] * 1e9, "ppm": tm["ppm"], "n": tm["n"],
                                                 "outliers": tm["outliers"], "cfo_hz": tm["cfo_hz"],
                                                 "sigma_m": tm["sigma"] * C_LIGHT}
        if self.cfg.get("use_tdoa"):
            if tm is None:
                out["ready"] = False
                out["problems"].append("Clock offset not known yet (needs >= 3 beacon packets at BOTH stations)")
        return out

    def snapshot(self) -> dict:
        with self.lock:
            now = self.clock()
            cal = self.calibration_report()
            st = []
            for s in self.cfg["stations"]:
                sid = s["id"]
                e, n = self.st_pos[sid]
                status = self.status[sid] or {}
                st.append({**{k: v for k, v in s.items()}, "e": e, "n": n,
                           "online": cal["stations"][sid]["online"], "status": {k: v for k, v in status.items()
                                                                                if k != "log"},
                           "cal": cal["stations"][sid]["phase"], "bearing": self.bearing(sid, now)})
            beacons = [dict(b, key=k) for k, b in self.beacons.items()]
            truth = self.cfg.get("truth", {})
            return {"time": now, "stage": self.stage, "ready": cal["ready"], "problems": cal["problems"],
                    "timing": cal["timing"], "stations": st, "beacons": beacons, "target": self.cfg["target"],
                    "fused": self.fused if (self.fused and now - self.fused["t"] < 8) else None,
                    "track": list(self.track)[-100:], "truth": truth,
                    "tdoa": self.tdoa_hist[-1] if self.tdoa_hist and now - self.tdoa_hist[-1]["t"] < 5 else None,
                    "counts": self.counts, "log": list(self.events)[-30:], "config": self.cfg,
                    "config_errors": dfc.validate(self.cfg), "origin": [self.frame.lat0, self.frame.lon0],
                    "csv": self.csv_path, "config_version": self.config_version,
                    "queue": getattr(self, "queue_len", 0)}

    def command(self, cmd: str, value=None) -> str:
        with self.lock:
            if cmd == "stage":
                if value not in ("calibration", "tracking"):
                    raise ValueError("stage must be calibration or tracking")
                if value == "tracking" and not self.calibration_report()["ready"]:
                    return "tracking blocked until calibration is ready"
                self.stage = value
                self._event(f"Stage: {value.upper()}")
                return f"stage = {value}"
            if cmd == "reset_calibration":
                for sid in self.st_pos:
                    self.phase[sid].clear()
                    self.tgt[sid].clear()
                    self.heading_corr[sid] = 0.0
                self.pending.clear()
                self.tdoa_hist.clear()
                self.fused=None
                self.timing_sessions=None
                self.chan_offset={sid:None for sid in self.st_pos}
                self.chan_offset_info=self.chan_offset.copy()
                self.timing.clear()
                self.cfo_track.clear()
                self.stage = "calibration"
                self._event("Calibration reset")
                return "calibration reset"
            if cmd == "calibrate_target":
                return self.calibrate_target_channel()
            if cmd == "clear_target_cal":
                self.chan_offset = {sid: None for sid in self.st_pos}
                self.chan_offset_info = {sid: None for sid in self.st_pos}
                self._event("Target channel calibration cleared")
                return "target channel calibration cleared"
            if cmd == "clear_track":
                self.track.clear()
                return "track cleared"
            if cmd == "stop_stations":
                self.stop_request_t = self.clock()
                self._event("Stop requested - the stations release their RSPduos and exit")
                return "stations are stopping (RSPduos released)"
            raise ValueError(f"unknown command {cmd!r}")


# --------------------------------------------------------------------------- #
# HTTP server
# --------------------------------------------------------------------------- #
def make_server(central: Central, host="0.0.0.0", port=None):
    from doa_app.remote import _HTTPServer, _clean, _json_default
    import secrets as _s

    token = dfc.ensure_token(central.cfg, None)
    import queue as _q
    work: _q.Queue = _q.Queue(maxsize=2000)

    def worker():
        while True:
            body, t_recv = work.get()
            central.queue_len = work.qsize()
            try:
                if work.qsize() > 50:                    # far behind: keep status + phases, skip pairing
                    body = dict(body)
                    body["meas"] = [dict(m, iq_skip=True) for m in body.get("meas", [])]
                central.ingest(body, t_recv)
            except Exception as e:                       # never let one bad payload stop processing
                central._event(f"processing error: {e}")

    threading.Thread(target=worker, name="DF-ingest", daemon=True).start()

    class H(BaseHTTPRequestHandler):
        server_version = "DF/1.0"

        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(_clean(obj), allow_nan=False, default=_json_default).encode())

        def _auth(self, qs):
            key = self.headers.get("X-DoA-Key") or (qs.get("k") or [""])[0]
            if _s.compare_digest(key.encode(), token.encode()):
                return True
            self._json(403, {"ok": False, "error": "wrong or missing access key"})
            return False

        def _body(self, limit=8 << 20):
            n = min(int(self.headers.get("Content-Length") or 0), limit)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if u.path in ("/", "/index.html", "/map"):
                try:
                    with open(os.path.join(WEB_DIR, getattr(central,"page","map.html")), "rb") as f:
                        return self._send(200, f.read(), "text/html; charset=utf-8")
                except OSError:
                    return self._json(404, {"ok": False})
            if not self._auth(qs):
                return
            if u.path == "/api/state":
                return self._json(200, central.snapshot())
            if u.path == "/api/station_config":
                sid = int((qs.get("id") or ["0"])[0])
                cfg = dict(central.cfg)
                cfg.pop("token", None)
                cfg["station_id"] = sid
                cfg["config_version"] = central.config_version
                return self._json(200, cfg)
            self._json(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            if not self._auth(qs):
                return
            try:
                body = self._body()
                if u.path == "/api/station":
                    # answer at once and process in the background: a slow answer would stall the
                    # station (it waits for this reply) and make it lose samples
                    work.put((body, central.clock()))
                    return self._json(200, {"ok": True, "config_version": central.config_version,
                                            "stop": central.clock() - central.stop_request_t < 15})
                if u.path == "/api/config" and getattr(central,"page",None):
                    return self._json(403, {"error":"Restart with reviewed profile"})
                if u.path == "/api/config":
                    errs = central.update_config(body)
                    if errs:
                        return self._json(400, {"ok": False, "error": "; ".join(errs)})
                    dfc.save(central.cfg)
                    return self._json(200, {"ok": True, "message": "saved - stations restart with the new settings"})
                if u.path == "/api/cmd":
                    return self._json(200, {"ok": True, "message": central.command(body.get("cmd"), body.get("value"))})
                self._json(404, {"ok": False, "error": "not found"})
            except Exception as e:
                self._json(400, {"ok": False, "error": str(e)})

    port = central.cfg["port"] if port is None else port
    httpd = None
    for p in (port, port + 1, port + 2, 0):
        try:
            httpd = _HTTPServer((host, p), H)
            break
        except OSError:
            continue
    th = threading.Thread(target=httpd.serve_forever, daemon=True)
    th.start()
    return httpd, token


def main():
    ap = argparse.ArgumentParser(description="DF central processing + web map (laptop)")
    ap.add_argument("--simulate", action="store_true", help="also run two simulated stations")
    ap.add_argument("--port", type=int)
    args = ap.parse_args()
    import sys
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass
    cfg = dfc.load()
    if not os.path.isfile(dfc.CONFIG_PATH):
        dfc.save(cfg)
    dfc.ensure_token(cfg)
    central = Central(cfg)
    httpd, token = make_server(central, port=args.port)
    port = httpd.server_address[1]
    from doa_app.remote import lan_addresses
    print("DF central running. Open the map:")
    for ip in ["localhost"] + lan_addresses():
        print(f"   http://{ip}:{port}/?k={token}")
    print(f"Start each Raspberry Pi with:\n   python3 -m dfsys.station --central http://{lan_addresses()[0]}:{port} "
          f"--key {token} --id 1   (and --id 2)")
    sims = []
    if args.simulate:
        from . import sim
        from .station import Station, receiver_config
        world, target = sim.demo_world(cfg, central.frame)
        central.cfg["truth"] = {"enabled": True, "lat": central.frame.to_ll(*target.pos)[0],
                                "lon": central.frame.to_ll(*target.pos)[1]}
        for s in world.stations:
            src = sim.SimSource(receiver_config(cfg), world, s, realtime=True)
            stn = Station(s.id, cfg, src, sender=lambda p: central.ingest(p))
            src.start()
            threading.Thread(target=stn.run, daemon=True).start()
            sims.append((src, stn))
        print("Simulation: two stations, beacon(s) and a target are running inside this program.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for src, stn in sims:
            stn.stop()
            src.stop()
        httpd.shutdown()


if __name__ == "__main__":
    main()
