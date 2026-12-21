"""
Zero-degree (broadside) calibration.

Procedure
---------
1. Place the transmitter at the reference position - normally broadside, i.e.
   on the perpendicular bisector of the antenna baseline, equally far from both
   antennas (theta = 0 deg). A different known angle can also be used.
2. Press "Calibrate" (GUI) or run ``python -m doa_app.cli --calibrate``.
3. For ``calibration_seconds`` the valid (SNR- and coherence-gated) blocks are
   accumulated as unit phasors. Their circular mean gives
        phi_hw  = arg( sum_n R12_n/|R12_n| )  -  k*d*sin(theta_ref)
   and the gain ratio  g = sqrt(sum R22 / sum R11).
   The circular standard deviation  sqrt(-2 ln |mean phasor|)  is reported as the
   calibration quality.
4. The result is written to ``calibration/calibration.json`` together with the
   settings it is valid for (frequency, gains, spacing, device serial, time).
   It is loaded automatically on the next start.

Important (RSPduo specific): the inter-tuner phase offset comes from the two
independent LO synthesisers. It is constant while the stream runs, but it may be
different after a re-tune, a gain-state change or a restart of the stream. The
saved calibration is therefore loaded and applied, but flagged "from a previous
session" until you confirm it (put the transmitter at 0 deg: the display must
read ~0 deg) or recalibrate. See README, section "Calibration".
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass

import numpy as np

from .config import CALIBRATION_PATH
from .doa import angle_to_phase, robust_circular_mean


@dataclass
class CalibrationData:
    phase_offset_deg: float
    amp_ratio: float
    reference_angle_deg: float
    circular_std_deg: float
    n_blocks: int
    tx_freq_hz: float
    center_freq_hz: float
    gain_reduction_db: int
    lna_state: int
    spacing_m: float
    invert_angle: bool
    device_model: str
    device_serial: str
    created: str
    created_epoch: float

    def save(self, path: str = CALIBRATION_PATH):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2)

    @classmethod
    def load(cls, path: str = CALIBRATION_PATH) -> "CalibrationData | None":
        if not os.path.isfile(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return cls(**d)

    def warnings(self, cfg, source) -> list[str]:
        """Reasons why this calibration might not be valid for the current run."""
        w = []
        if abs(self.tx_freq_hz - cfg.tx_freq_hz) > 1e3 or abs(self.center_freq_hz - cfg.center_freq_hz) > 1e3:
            w.append("frequency changed since calibration")
        if self.gain_reduction_db != cfg.gain_reduction_db or self.lna_state != cfg.lna_state:
            w.append("gain settings changed since calibration")
        if abs(self.spacing_m - cfg.spacing_m) > 1e-4:
            w.append("antenna spacing changed")
        if bool(self.invert_angle) != bool(cfg.invert_angle):
            w.append("angle sign convention changed")
        serial = source.info.get("serial") if source else None
        if serial and self.device_serial and serial != self.device_serial:
            w.append("different SDR device")
        if source is not None and source.session_start and self.created_epoch < source.session_start:
            w.append("from a previous stream session - verify at 0 deg or recalibrate")
        return w


class Calibrator:
    """Accumulates block results during a calibration run."""

    def __init__(self, cfg, reference_angle_deg: float = 0.0, duration_s: float | None = None):
        self.cfg = cfg
        self.ref = float(reference_angle_deg)
        self.duration = float(duration_s if duration_s is not None else cfg.calibration_seconds)
        self.t0 = time.time()
        self.unit_phasors: list[complex] = []
        self.weights: list[float] = []
        self.sum_r11 = 0.0
        self.sum_r22 = 0.0
        self.rejected = 0
        # packet mode (used by the GUI/engine): finish after `need` packets
        self.packet_mode = False
        self.need = cfg.calibration_min_blocks
        self.timeout = 3 * self.duration
        self.unit = "blocks"
        self.n_outliers = 0

    @classmethod
    def for_packets(cls, cfg, reference_angle_deg: float = 0.0) -> "Calibrator":
        """Packet-level calibration: one measurement per received packet, outliers rejected."""
        c = cls(cfg, reference_angle_deg, duration_s=0.0)
        c.packet_mode = True
        c.need = int(cfg.calibration_packets)
        c.timeout = float(cfg.calibration_timeout_s)
        c.unit = "packets"
        return c

    @property
    def count(self) -> int:
        return len(self.unit_phasors)

    @property
    def progress(self) -> float:
        if self.packet_mode:
            return min(1.0, self.count / max(1, self.need))
        return min(1.0, (time.time() - self.t0) / max(self.duration, 1e-9))

    def feed(self, res):
        """Block mode: one valid BlockResult = one measurement."""
        if res.valid:
            self.unit_phasors.append(res.r12 / abs(res.r12))
            self.weights.append(1.0)
            self.sum_r11 += res.r11
            self.sum_r22 += res.r22
        else:
            self.rejected += 1

    def feed_packet(self, pkt):
        """Packet mode: one finished Packet = one measurement (weighted by its quality)."""
        self.unit_phasors.append(pkt.phasor)
        self.weights.append(pkt.coherence * pkt.n_blocks)
        self.sum_r11 += pkt.r11n
        self.sum_r22 += pkt.r22n

    @property
    def done(self) -> bool:
        """Finished when enough measurements were collected (and, in block mode, the
        minimum time has passed), or after the time-out (finish() then reports why)."""
        elapsed = time.time() - self.t0
        if elapsed >= self.timeout:
            return True
        return elapsed >= self.duration and self.count >= self.need

    def finish(self, source=None) -> CalibrationData:
        cfg = self.cfg
        n = self.count
        if n < self.need:
            raise RuntimeError(
                f"Calibration failed: only {n} valid {self.unit} (need {self.need}) within "
                f"{self.timeout:.0f} s - check that the transmitter is on, the SNR is above "
                f"{cfg.min_snr_db:.0f} dB and the signal is not overloading.")
        z = np.array(self.unit_phasors)
        w = np.array(self.weights, dtype=float)
        if self.packet_mode:
            # reject packets disturbed by people walking past, then average the rest
            phase, circ_std, keep = robust_circular_mean(z, w, cfg.outlier_deg)
            self.n_outliers = int(np.count_nonzero(~keep))
            if np.count_nonzero(keep) < max(3, (n + 1) // 2):
                raise RuntimeError(
                    f"Calibration REJECTED: only {np.count_nonzero(keep)} of {n} packets agree within "
                    f"+/-{cfg.outlier_deg:.0f} deg. The phase is jumping between packets - usually people "
                    "moving near the antennas or the transmitter. Raise antennas and LilyGO above head "
                    "height, keep the path clear, and try again.")
            mean = np.exp(1j * phase)
        else:
            mean = np.mean(z)
            R = float(abs(mean))
            circ_std = float(np.degrees(np.sqrt(max(0.0, -2.0 * np.log(max(R, 1e-12))))))
        if circ_std > cfg.calibration_max_std_deg:
            raise RuntimeError(
                f"Calibration REJECTED: the phase difference was not stable (spread {circ_std:.0f} deg, "
                f"limit {cfg.calibration_max_std_deg:.0f} deg over {n} {self.unit}). Causes: the transmitter "
                "moved, reflections (people/metal moving nearby), or packets from another transmitter. "
                "Keep the LilyGO still, 2-3 m away in line of sight, and try again.")
        # expected geometric phase at the reference angle (respecting the sign convention)
        ref_natural = -self.ref if cfg.invert_angle else self.ref
        geo = angle_to_phase(ref_natural, cfg.tx_freq_hz, cfg.spacing_m)
        phi_hw = float(np.angle(mean * np.exp(-1j * geo)))
        info = source.info if source else {}
        return CalibrationData(
            phase_offset_deg=float(np.degrees(phi_hw)),
            amp_ratio=float(np.sqrt(self.sum_r22 / self.sum_r11)) if self.sum_r11 > 0 else 1.0,
            reference_angle_deg=self.ref,
            circular_std_deg=circ_std,
            n_blocks=n,
            tx_freq_hz=cfg.tx_freq_hz,
            center_freq_hz=cfg.center_freq_hz,
            gain_reduction_db=int(cfg.gain_reduction_db),
            lna_state=int(cfg.lna_state),
            spacing_m=cfg.spacing_m,
            invert_angle=bool(cfg.invert_angle),
            device_model=str(info.get("model", "")),
            device_serial=str(info.get("serial", "")),
            created=time.strftime("%Y-%m-%d %H:%M:%S"),
            created_epoch=time.time(),
        )
