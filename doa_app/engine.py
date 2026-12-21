"""
DoAEngine - glues the modules together (used by both the GUI and the CLI):

   source (RSPduo / simulator)  ->  aligned ring buffer
        -> dsp.analyze_block()  ->  BlockResult (phase difference, SNR, coherence)
        -> Calibrator (while calibrating)  ->  calibration.json
        -> DoAEstimator  ->  angle of arrival
"""

from __future__ import annotations

import threading
import time
from collections import deque

import numpy as np

from .calibration import CalibrationData, Calibrator
from .dsp import analyze_block
from .doa import DoAEstimator, PacketTracker
from .sources import make_source


class DoAEngine:
    def __init__(self, cfg):
        self.cfg = cfg
        self.source = None
        self.estimator = DoAEstimator(cfg)
        self.calibration: CalibrationData | None = None
        self.calibrator: Calibrator | None = None
        self.cal_confirmed = False          # user confirmed / recalibrated in this session
        self.last_total = 0
        self.history = deque(maxlen=600)    # (t, angle, dphi_cal, snr, coherence)
        self.last_result = None
        self.last_estimate = None
        self.events: list[str] = []
        self.event_log = deque(maxlen=60)   # recent events kept for the phone page
        self.last_estimate_time = None
        self.tracker = PacketTracker(cfg)   # groups valid blocks into packets
        self.packet_count = 0
        self.last_valid_time = None
        self.lock = threading.RLock()       # guards estimator / calibrator / results
        self._worker = None
        self._worker_run = False
        self._new_res, self._new_est = None, None
        try:
            self.calibration = CalibrationData.load()
            if self.calibration:
                self.estimator.set_calibration(np.radians(self.calibration.phase_offset_deg),
                                               self.calibration.amp_ratio)
                self._event(f"Loaded calibration from {self.calibration.created} "
                            f"(offset {self.calibration.phase_offset_deg:+.1f} deg)")
        except Exception as e:
            self._event(f"Could not load calibration: {e}")

    def _event(self, msg: str):
        line = time.strftime("%H:%M:%S ") + msg
        with self.lock:
            self.events.append(line)
            self.event_log.append(line)

    def pop_events(self) -> list[str]:
        with self.lock:
            ev, self.events = self.events, []
        if self.source:
            src = self.source.pop_messages()          # already time-stamped
            with self.lock:
                self.event_log.extend(src)
            ev = src + ev
        return ev

    # ------------------------------------------------------------------ #
    def start(self, threaded: bool = False):
        """
        Start the source. With threaded=True (used by the GUI) all signal processing
        runs in a background thread and the GUI only collects results with poll(),
        so the interface stays responsive regardless of the processing load.
        """
        self.source = make_source(self.cfg)
        self.source.start()
        self.estimator.reset()
        self.tracker.reset()
        self.packet_count = 0
        self.last_total = 0
        self.cal_confirmed = False
        self._new_res, self._new_est = None, None
        if threaded:
            self._worker_run = True
            self._worker = threading.Thread(target=self._work, name="DoA-DSP", daemon=True)
            self._worker.start()

    def stop(self):
        self._worker_run = False
        if self._worker is not None:
            self._worker.join(timeout=2.0)
            self._worker = None
        if self.source:
            self.source.stop()

    def _work(self):
        while self._worker_run:
            try:
                res, est = self.step()
            except Exception as e:                 # keep the thread alive, report the error
                self._event(f"processing error: {e}")
                time.sleep(0.2)
                continue
            if res is None:
                time.sleep(0.01)
                continue
            with self.lock:
                self._new_res = res            # (packet estimates are published inside step())

    def poll(self):
        """GUI side: newest (BlockResult, estimate) since the last poll (either may be None)."""
        with self.lock:
            res, est = self._new_res, self._new_est
            self._new_res, self._new_est = None, None
        return res, est

    @property
    def running(self) -> bool:
        return bool(self.source and self.source.running)

    # ------------------------------------------------------------------ #
    MAX_BLOCKS_PER_STEP = 12   # if processing falls behind, skip ahead instead of lagging

    def step(self):
        """
        Process ALL complete new blocks since the last call (consecutive, non-overlapping),
        so that short beacon bursts are never missed.
        Returns (last BlockResult|None, last valid estimate of this step|None).
        """
        if not self.running:
            return None, None
        ring = self.source.ring
        n = int(self.cfg.block_samples)
        if ring.total - self.last_total > n * self.MAX_BLOCKS_PER_STEP:
            self.last_total = ring.total - n * self.MAX_BLOCKS_PER_STEP
        last_res, last_est = None, None
        fs = self.source.sample_rate
        target = ring.total            # only process what is there NOW, so results are not held back
        while self.last_total + n <= target:
            x, self.last_total = ring.read_from(self.last_total, n)
            if x is None:
                break
            res = analyze_block(x, fs, self.cfg)               # heavy part: no lock held
            last_res = res
            if res.valid:
                self.last_valid_time = time.time()
            # Blocks -> packets: one packet (or CW burst) = one measurement.
            pkt = self.tracker.feed(res, self.last_total / fs)
            if pkt is None:
                continue
            with self.lock:
                if self.calibrator is not None:
                    self.calibrator.feed_packet(pkt)
                est = self.estimator.update_packet(pkt)
                last_est = est
                last_res_valid = res
                self.last_estimate = est
                self.last_estimate_time = time.time()
                self._new_est = est           # publish every packet immediately (GUI poll)
                self.packet_count += 1
                self.history.append((time.time(), est["angle_deg"], est["angle_inst_deg"],
                                     est["snr_db"], est["coherence"]))
        with self.lock:
            if self.calibrator is not None and self.calibrator.done:
                self._finish_calibration()
        if last_est is not None:
            last_res = last_res_valid        # show the spectrum that produced the estimate
        if last_res is not None:
            self.last_result = last_res
        return last_res, last_est

    # ------------------------------------------------------------------ #
    def start_calibration(self, reference_angle_deg: float = 0.0):
        if not self.running:
            raise RuntimeError("Start the receiver first.")
        with self.lock:
            self.calibrator = Calibrator.for_packets(self.cfg, reference_angle_deg)
        self._event(f"Calibration started at reference {reference_angle_deg:+.1f} deg: collecting "
                    f"{self.cfg.calibration_packets} packets - keep the transmitter still and the path clear")

    def cancel_calibration(self):
        with self.lock:
            self.calibrator = None
        self._event("Calibration cancelled")

    def _finish_calibration(self):
        cal = self.calibrator
        self.calibrator = None
        try:
            data = cal.finish(self.source)
        except RuntimeError as e:
            self._event(str(e))
            self.last_cal_error = str(e)
            return
        data.save()
        self.calibration = data
        self.estimator.set_calibration(np.radians(data.phase_offset_deg), data.amp_ratio)
        self.cal_confirmed = True
        self._event(f"Calibration saved: offset {data.phase_offset_deg:+.2f} deg, "
                    f"spread {data.circular_std_deg:.1f} deg, gain ratio {data.amp_ratio:.3f}, "
                    f"{data.n_blocks} {cal.unit} ({cal.n_outliers} rejected as outliers)")

    def clear_calibration(self):
        with self.lock:
            self.calibration = None
            self.estimator.clear_calibration()
        self._event("Calibration cleared (raw phase difference is used)")

    def confirm_calibration(self):
        self.cal_confirmed = True
        self._event("Saved calibration confirmed for this session")

    # ------------------------------------------------------------------ #
    def snapshot(self, history_s: float = 120.0) -> dict:
        """
        JSON-safe summary of the current state (used by the phone / web interface).
        Safe to call from any thread.
        """
        now = time.time()
        level, text = self.calibration_status()
        cal = self.calibrator
        with self.lock:
            est = self.last_estimate
            est_t = self.last_estimate_time
            hist = [(t, a, ai) for t, a, ai, _, _ in self.history if now - t <= history_s]
            log = list(self.event_log)[-25:]
        src = self.source
        running = self.running
        out = {
            "time": now,
            "running": running,
            "source": self.cfg.source,
            "device": dict(src.info) if (src is not None and running) else {},
            "packets": self.packet_count,
            "last_packet_age_s": None if self.last_valid_time is None else now - self.last_valid_time,
            "cal": {"level": level, "text": text,
                    "busy": cal is not None,
                    "progress": float(cal.progress) if cal is not None else None,
                    "count": int(cal.count) if cal is not None else None,
                    "need": int(cal.need) if cal is not None else None,
                    "offset_deg": None if self.calibration is None else float(self.calibration.phase_offset_deg)},
            "settings": {"tx_freq_mhz": self.cfg.tx_freq_hz / 1e6,
                         "spacing_mm": self.cfg.spacing_m * 1000,
                         "avg_packets": int(self.cfg.avg_packets),
                         "invert": bool(self.cfg.invert_angle),
                         "sim_angle_deg": float(self.cfg.sim_angle_deg)},
            "est": None,
            "history": [[round(t - now, 2), round(float(a), 2), round(float(ai), 2)] for t, a, ai in hist],
            "log": log,
        }
        if est is not None and running:
            n_used, n_win = int(est["n_used"]), int(est["n_window"])
            agree = n_used >= max(2, (n_win + 1) // 2)
            spread = float(est["spread_deg"])
            if not agree and n_win >= 3:
                quality = "unreliable"
            elif spread <= 10 and agree:
                quality = "good"
            else:
                quality = "fair"
            c1, c2 = est["candidates_deg"]
            out["est"] = {
                "angle_deg": float(est["angle_deg"]),
                "candidates_deg": [float(c1), float(c2)],
                "angle_inst_deg": float(est["angle_inst_deg"]),
                "spread_deg": spread,
                "n_used": n_used, "n_window": n_win,
                "snr_db": float(est["snr_db"]),
                "coherence": float(est["coherence"]),
                "music_peak_deg": float(est["music_peak_deg"]),
                "dphi_cal_deg": float(est["dphi_cal_deg"]),
                "clipped": bool(est["clipped"]),
                "quality": quality,
                "endfire": abs(float(est["angle_deg"])) > 70,
                "age_s": None if est_t is None else now - est_t,
            }
        return out

    def calibration_status(self) -> tuple[str, str]:
        """(level, text) with level in {'none','ok','warn','busy'}."""
        cal = self.calibrator
        if cal is not None:
            return "busy", f"Calibrating... {cal.count}/{cal.need} {cal.unit} received " \
                           f"(keep the transmitter still and the path clear)"
        if self.calibration is None:
            return "none", "NOT CALIBRATED - angles include the unknown hardware phase offset"
        c = self.calibration
        stale = (self.source is not None and self.source.session_start
                 and c.created_epoch < self.source.session_start and not self.cal_confirmed)
        if stale:
            # Measured on this RSPduo: the inter-tuner phase offset changes by up to ~150 deg
            # at every stream start, so a calibration from an earlier start is not valid.
            return "warn", ("CALIBRATE NOW - the RSPduo's phase offset changes at every Start, "
                            "so the saved calibration does not fit this run. Put the LilyGO at 0° "
                            "and press Calibrate.")
        warns = [w for w in c.warnings(self.cfg, self.source) if "previous stream session" not in w]
        age_min = (time.time() - c.created_epoch) / 60
        base = (f"offset {c.phase_offset_deg:+.1f}° (spread {c.circular_std_deg:.1f}°), "
                f"made {age_min:.0f} min ago")
        if age_min > self.cfg.calibration_max_age_min:
            warns.append(f"older than {self.cfg.calibration_max_age_min:.0f} min - the offset drifts, "
                         "recalibrate")
        if warns:
            return "warn", base + "  |  " + "; ".join(warns)
        return "ok", base
