"""
Guided accuracy test ("Test guide").

Tells the person running a lab test exactly when to MOVE the transmitter and when to
WAIT, collects a fixed number of packets at every known angle and writes the results
to a CSV file on the PC:

    0 deg  : calibrate (transmitter straight in front of the array)
    +15, +30, ... +max, -15, -30, ... -max : measure
    0 deg  : drift check (does it still read 0 at the end?)

Phases of one step
    start_rx     receiver is off -> press Start
    move         MOVE the transmitter to the target angle, then press "It's in place"
    calibrating  WAIT - calibration packets are being collected (first step only)
    settle       WAIT - a few seconds so the person can step back and stand still
    measure      WAIT - collecting packets, nobody moves
    done         all steps finished, summary + CSV

If the receiver is stopped during a test the RSPduo phase offset is lost, so the guide
asks for a re-calibration at 0 deg before it continues with the step it was on.

update() only reads the engine and is safe to call from any thread; the commands
(start / next / redo / skip / stop) must run in the thread that owns the engine
(the Qt main thread in the GUI), because "next" may start a calibration.
"""

from __future__ import annotations

import csv
import math
import os
import statistics
import threading
import time

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_DIR = os.path.join(ROOT_DIR, "measurements")

NO_PACKET_WARN_S = 6.0


def make_plan(step_deg: float, max_deg: float, check_zero: bool = True) -> list[dict]:
    steps = [{"angle": 0.0, "kind": "calibrate"}]
    k = 1
    pos = []
    while step_deg * k <= max_deg + 1e-9:
        pos.append(round(step_deg * k, 1))
        k += 1
    steps += [{"angle": a, "kind": "measure"} for a in pos]
    steps += [{"angle": -a, "kind": "measure"} for a in pos]
    if check_zero:
        steps.append({"angle": 0.0, "kind": "check"})
    return steps


def position_hint(angle_deg: float, distance_m: float) -> dict:
    """Where to put the transmitter: forward from the array centre and sideways (+ = ANT 2 side)."""
    t = math.radians(angle_deg)
    return {"deg": angle_deg, "forward_m": round(distance_m * math.cos(t), 2),
            "side_m": round(distance_m * math.sin(t), 2)}


def _fmt(a: float) -> str:
    if abs(a) < 0.5:
        return "0°"
    return f"{'+' if a >= 0 else '−'}{abs(a):.0f}°"


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return round(v, 3) + 0.0          # + 0.0 turns -0.0 into 0.0
    return v


def _clamp(v, lo, hi, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    if v != v:
        return default
    return max(lo, min(hi, v))


class TestGuide:
    __test__ = False                 # not a pytest test class

    def __init__(self, engine, cfg, calibrate_fn=None, set_sim_fn=None, out_dir: str | None = None):
        self.eng = engine
        self.cfg = cfg
        self.calibrate_fn = calibrate_fn or (lambda ref: engine.start_calibration(ref))
        self.set_sim_fn = set_sim_fn or (lambda a: setattr(cfg, "sim_angle_deg", float(a)))
        self.out_dir = out_dir or DEFAULT_OUT_DIR
        self.lock = threading.RLock()
        self._reset()

    def _reset(self):
        self.active = False
        self.phase = "off"
        self.plan: list[dict] = []
        self.idx = 0
        self.opts = {"step_deg": 15.0, "max_deg": 60.0, "packets": 10, "settle_s": 5.0,
                     "distance_m": 2.0, "label": ""}
        self.results: list[dict] = []
        self.t_phase = 0.0
        self.t_measure = 0.0
        self.samples: list[tuple] = []
        self.cal_t0 = 0.0
        self.cal_source = None         # engine.source object the calibration belongs to
        self.recal = False             # receiver restarted -> calibrate again before going on
        self.note = ""                 # last result / error, shown under the instruction
        self.file = None
        self.packets_file = None
        self.attempt = 0
        self.summary = None

    # ------------------------------------------------------------------ #
    # commands (run in the engine-owner thread)
    # ------------------------------------------------------------------ #
    def start(self, opts=None) -> str:
        opts = opts if isinstance(opts, dict) else {}
        with self.lock:
            self._reset()
            o = self.opts
            o["step_deg"] = _clamp(opts.get("step_deg"), 5, 45, 15.0)
            o["max_deg"] = _clamp(opts.get("max_deg"), o["step_deg"], 90, 60.0)
            o["packets"] = int(_clamp(opts.get("packets"), 3, 50, 10))
            o["settle_s"] = _clamp(opts.get("settle_s"), 0, 30, 5.0)
            o["distance_m"] = _clamp(opts.get("distance_m"), 0.3, 20, 2.0)
            o["label"] = str(opts.get("label") or "")[:60].replace("\n", " ")
            self.plan = make_plan(o["step_deg"], o["max_deg"], True)
            self.active = True
            os.makedirs(self.out_dir, exist_ok=True)
            stamp = time.strftime("%Y%m%d_%H%M%S")
            self.file = os.path.join(self.out_dir, f"test_{stamp}.csv")
            self.packets_file = os.path.join(self.out_dir, f"test_{stamp}_packets.csv")
            with open(self.packets_file, "w", newline="") as f:
                csv.writer(f).writerow(["time", "step", "true_deg", "attempt", "angle_packet_deg",
                                        "angle_avg_deg", "snr_db", "coherence"])
            self._write_results()
            self._enter("move" if self.eng.running else "start_rx")
        self.eng._event(f"Test guide started: {len(self.plan)} steps, ±{o['max_deg']:.0f}° in "
                        f"{o['step_deg']:.0f}° steps, {o['packets']} packets each -> {self.file}")
        return f"test started - {len(self.plan)} steps"

    def next(self, _=None) -> str:
        """'It's in place' pressed."""
        with self.lock:
            if not self.active:
                raise RuntimeError("no test running")
            if self.phase == "start_rx":
                raise RuntimeError("press Start first")
            if self.phase != "move":
                raise RuntimeError("wait - the current step is not finished yet")
            step = self.plan[self.idx]
            target = 0.0 if self.recal else step["angle"]
            if self.cfg.source == "simulator":
                self.set_sim_fn(target)          # the simulator "moves" the transmitter itself
            if self.recal or step["kind"] == "calibrate":
                self.cal_t0 = time.time()
                self.calibrate_fn(0.0)           # raises -> shown on the phone
                self._enter("calibrating")
                return "calibrating at 0° - keep still"
            self.attempt += 1
            self._enter("settle")
            return "step back and keep still"

    def redo(self, _=None) -> str:
        """Measure the previous step again (or restart the current one)."""
        with self.lock:
            if not self.active and self.phase != "done":
                raise RuntimeError("no test running")
            if self.phase in ("settle", "measure", "calibrating"):
                if self.phase == "calibrating" and self.eng.calibrator is not None:
                    self.eng.cancel_calibration()
                self._enter("move" if self.eng.running else "start_rx")
                return "step restarted"
            if self.idx == 0 and self.phase != "done":
                raise RuntimeError("nothing to redo yet")
            # go back one measured step
            if self.phase == "done":
                self.idx = len(self.plan) - 1
                self.active = True
            else:
                self.idx -= 1
            step = self.plan[self.idx]
            if step["kind"] == "calibrate":
                self.cal_source = None
            self.results = [r for r in self.results if r["step"] != self.idx + 1]
            self._write_results()
            self.summary = None
            self._enter("move" if self.eng.running else "start_rx")
            return f"redo step {self.idx + 1} ({_fmt(step['angle'])})"

    def skip(self, _=None) -> str:
        with self.lock:
            if not self.active:
                raise RuntimeError("no test running")
            if self.plan[self.idx]["kind"] == "calibrate" and not self.recal:
                raise RuntimeError("the calibration step cannot be skipped")
            if self.recal:
                raise RuntimeError("re-calibrate first (the receiver was restarted)")
            if self.phase == "done":
                raise RuntimeError("the test is finished")
            self.note = f"Skipped {_fmt(self.plan[self.idx]['angle'])}"
            self._advance()
            return "step skipped"

    def stop(self, _=None) -> str:
        with self.lock:
            was = self.active
            if self.phase == "calibrating" and self.eng.calibrator is not None:
                self.eng.cancel_calibration()
            self.active = False
            self.phase = "off"
            f = self.file
        if was:
            self.eng._event(f"Test guide stopped. Results: {f}")
        return "test stopped" + (f" - saved {os.path.basename(f)}" if was and f else "")

    # ------------------------------------------------------------------ #
    # state machine (any thread)
    # ------------------------------------------------------------------ #
    def _enter(self, phase):
        self.phase = phase
        self.t_phase = time.time()
        if phase == "measure":
            self.t_measure = self.t_phase
            self.samples = []

    def _advance(self):
        self.idx += 1
        self.attempt = 0
        if self.idx >= len(self.plan):
            self.idx = len(self.plan) - 1
            self.summary = self._summarise()
            self._enter("done")
            self.active = False
            s = self.summary
            self.eng._event("Test guide finished: " + (
                f"RMS error {s['rms_deg']:.1f}°, max {s['max_abs_deg']:.1f}°"
                if s.get("rms_deg") is not None else "no measurements")
                + (f", drift at the end {s['drift_deg']:+.1f}°" if s.get("drift_deg") is not None else "")
                + f" -> {self.file}")
        else:
            self._enter("move" if self.eng.running else "start_rx")

    def update(self):
        with self.lock:
            if not self.active:
                return
            eng = self.eng
            now = time.time()
            running = eng.running
            if not running:
                if self.phase != "start_rx":
                    if self.cal_source is not None:
                        self.recal = True
                        self.note = "Receiver stopped - the RSPduo phase offset is lost. " \
                                    "After Start you must calibrate at 0° again."
                    self._enter("start_rx")
                return
            if self.cal_source is not None and eng.source is not self.cal_source and not self.recal:
                self.recal = True               # restarted outside our view
                self.note = "Receiver was restarted - calibrate again at 0°."
                if self.phase != "calibrating":
                    self._enter("move")
            if self.phase == "start_rx":
                self._enter("move")
                return
            if self.phase == "calibrating":
                if eng.calibrator is not None:
                    return
                cal = eng.calibration
                if cal is not None and cal.created_epoch >= self.cal_t0 - 1:
                    self.cal_source = eng.source
                    row = {"step": self.idx + 1, "kind": "calibrate" if not self.recal else "recalibrate",
                           "true_deg": 0.0, "measured_deg": None, "error_deg": None, "std_deg": None,
                           "n": int(cal.n_blocks), "cal_offset_deg": float(cal.phase_offset_deg),
                           "cal_spread_deg": float(cal.circular_std_deg), "time": time.strftime("%H:%M:%S")}
                    self.results.append(row)
                    self._write_results()
                    if self.recal:
                        self.recal = False
                        self.note = (f"Re-calibrated (offset {cal.phase_offset_deg:+.1f}°). "
                                     "Now continue with this step.")
                        self._enter("move")
                    else:
                        self.note = (f"Calibrated: offset {cal.phase_offset_deg:+.1f}°, "
                                     f"spread {cal.circular_std_deg:.1f}°")
                        self._advance()
                else:
                    err = getattr(eng, "last_cal_error", "") or "calibration was cancelled"
                    self.note = f"Calibration failed: {err}. Press 'It's in place' to try again."
                    self._enter("move")
                return
            if self.phase == "settle":
                if now - self.t_phase >= self.opts["settle_s"]:
                    self._enter("measure")
                return
            if self.phase == "measure":
                with eng.lock:
                    new = [h for h in eng.history if h[0] > self.t_measure]
                self.samples = new
                if len(new) >= self.opts["packets"]:
                    self._finish_step(new[: self.opts["packets"]])

    def _finish_step(self, samples):
        step = self.plan[self.idx]
        inst = [float(h[2]) for h in samples]
        med = statistics.median(inst) + 0.0
        mean = statistics.fmean(inst)
        std = statistics.pstdev(inst) if len(inst) > 1 else 0.0
        row = {"step": self.idx + 1, "kind": step["kind"], "true_deg": step["angle"],
               "measured_deg": round(med, 2), "error_deg": round(med - step["angle"], 2),
               "mean_deg": round(mean, 2), "std_deg": round(std, 2), "n": len(inst),
               "avg_window_deg": round(float(samples[-1][1]), 2),
               "snr_db": round(statistics.fmean(float(h[3]) for h in samples), 1),
               "coherence": round(statistics.fmean(float(h[4]) for h in samples), 3),
               "cal_offset_deg": None if self.eng.calibration is None
               else float(self.eng.calibration.phase_offset_deg),
               "time": time.strftime("%H:%M:%S")}
        self.results.append(row)
        try:
            with open(self.packets_file, "a", newline="") as f:
                w = csv.writer(f)
                for h in samples:
                    w.writerow([time.strftime("%H:%M:%S", time.localtime(h[0])), self.idx + 1,
                                step["angle"], self.attempt, round(float(h[2]), 2), round(float(h[1]), 2),
                                round(float(h[3]), 1), round(float(h[4]), 3)])
        except OSError:
            pass
        self._write_results()
        self.note = (f"{_fmt(step['angle'])}: measured {med:+.1f}° (error {med - step['angle']:+.1f}°, "
                     f"±{std:.1f}°)")
        if std > 10:
            self.note += " - very noisy, consider Redo"
        self.eng._event(f"Test step {self.idx + 1}: true {step['angle']:+.0f}°, measured {med:+.1f}° "
                        f"(±{std:.1f}°, {len(inst)} packets)")
        self._advance()

    def _summarise(self) -> dict:
        meas = [r for r in self.results if r["kind"] == "measure" and r["error_deg"] is not None]
        errs = [r["error_deg"] for r in meas]
        check = [r for r in self.results if r["kind"] == "check"]
        inner = [r["error_deg"] for r in meas if abs(r["true_deg"]) <= 45]
        return {
            "n": len(errs),
            "rms_deg": round(math.sqrt(sum(e * e for e in errs) / len(errs)), 2) if errs else None,
            "max_abs_deg": round(max(abs(e) for e in errs), 2) if errs else None,
            "rms_45_deg": round(math.sqrt(sum(e * e for e in inner) / len(inner)), 2) if inner else None,
            "drift_deg": check[-1]["error_deg"] if check else None,
        }

    def _write_results(self):
        if not self.file:
            return
        cols = ["step", "kind", "true_deg", "measured_deg", "error_deg", "mean_deg", "std_deg", "n",
                "avg_window_deg", "snr_db", "coherence", "cal_offset_deg", "cal_spread_deg", "time"]
        try:
            with open(self.file, "w", newline="") as f:
                w = csv.writer(f)
                w.writerow(["# DoA test", time.strftime("%Y-%m-%d %H:%M"), f"label={self.opts['label']}",
                            f"source={self.cfg.source}", f"freq_MHz={self.cfg.tx_freq_hz / 1e6:.3f}",
                            f"spacing_mm={self.cfg.spacing_m * 1000:.1f}",
                            f"distance_m={self.opts['distance_m']}", f"packets={self.opts['packets']}"])
                w.writerow(cols)
                for r in self.results:
                    w.writerow([_cell(r.get(c)) for c in cols])
        except OSError:
            pass

    # ------------------------------------------------------------------ #
    def state(self) -> dict:
        with self.lock:
            out = {"active": self.active, "phase": self.phase, "opts": dict(self.opts),
                   "results": [dict(r) for r in self.results], "summary": self.summary,
                   "file": self.file, "note": self.note}
            if self.phase == "off" or not self.plan:
                return out
            step = self.plan[self.idx]
            target = 0.0 if self.recal else step["angle"]
            now = time.time()
            out.update({
                "step": self.idx + 1, "n_steps": len(self.plan), "kind": step["kind"], "recal": self.recal,
                "target_deg": target, "where": position_hint(target, self.opts["distance_m"]),
                "plan": [{"deg": s["angle"], "kind": s["kind"],
                          "done": any(r["step"] == i + 1 for r in self.results)}
                         for i, s in enumerate(self.plan)],
            })
            action, title, detail, progress, count, need, countdown = "wait", "", "", None, None, None, None
            if self.phase == "start_rx":
                action = "start"
                title = "Press Start"
                detail = "The receiver is off." + (" After Start you will re-calibrate at 0°." if self.recal else "")
            elif self.phase == "move":
                action = "move"
                if self.recal:
                    title = "MOVE the transmitter to 0°"
                    detail = "Re-calibration needed (receiver restarted). Put it straight in front, " \
                             "then press \"It's in place\"."
                elif step["kind"] == "calibrate":
                    title = "MOVE the transmitter to 0°"
                    detail = "Straight in front of the array (same distance to both antennas). " \
                             "Press \"It's in place\" - the guide calibrates there."
                else:
                    title = f"MOVE the transmitter to {_fmt(target)}"
                    detail = ("Back to 0° to check for drift. " if step["kind"] == "check" else "") + \
                             "Put it in place, then press \"It's in place\"."
            elif self.phase == "calibrating":
                cal = self.eng.calibrator
                count = int(cal.count) if cal is not None else None
                need = int(cal.need) if cal is not None else None
                progress = float(cal.progress) if cal is not None else 1.0
                title = "WAIT - calibrating"
                detail = "Step away from the antennas and keep still."
            elif self.phase == "settle":
                countdown = max(0.0, self.opts["settle_s"] - (now - self.t_phase))
                progress = 0.0
                title = f"WAIT - step back ({countdown:.0f} s)"
                detail = "Walk away from the antennas and the transmitter, then stand still. " \
                         "Measuring starts automatically."
            elif self.phase == "measure":
                count, need = len(self.samples), self.opts["packets"]
                progress = min(1.0, count / need)
                title = f"WAIT - measuring {count}/{need}"
                detail = "Don't move anything. Nobody walks between the antennas and the transmitter."
            elif self.phase == "done":
                action = "done"
                title = "Test finished"
                detail = "Results saved on the PC."
            stalled = None
            if self.phase in ("calibrating", "measure") and self.eng.running:
                ref = max(self.t_phase, self.eng.last_estimate_time or 0)   # last PACKET
                if now - ref > NO_PACKET_WARN_S:
                    stalled = round(now - ref)
            out.update({"action": action, "title": title, "detail": detail, "progress": progress,
                        "count": count, "need": need, "countdown_s": countdown, "stalled_s": stalled})
            return out


def guide_handlers(guide: TestGuide) -> dict:
    return {"guide_start": guide.start, "guide_next": guide.next, "guide_redo": guide.redo,
            "guide_skip": guide.skip, "guide_stop": guide.stop}
