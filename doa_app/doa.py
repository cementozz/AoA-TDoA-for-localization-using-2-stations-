"""
Direction-of-Arrival mathematics for a two-element array.

Geometry and sign convention
----------------------------
            broadside (0 deg)
                  ^      transmitter at angle theta
                  |     /
                  |    /
                  |   /
                  | theta
     ANT 1 o------+------o ANT 2      (spacing d, ANT 1 -> RSPduo Tuner 1,
     (ref)        <--d-->               ANT 2 -> RSPduo Tuner 2)

theta = 0 deg   : transmitter straight in front (perpendicular to the baseline)
theta > 0       : transmitter on the ANT 2 side
theta = +/-90   : transmitter in line with the antennas (end-fire)

A plane wave from angle theta reaches ANT 2 earlier than ANT 1 by
dt = d*sin(theta)/c. In complex baseband this is a phase lead of

        dphi_geo = k * d * sin(theta),   k = 2*pi/lambda

With d = lambda/2:  dphi_geo = pi * sin(theta)  ->  theta = arcsin(dphi / pi).

The measured phase also contains the unknown hardware offset of the two tuners
(LO phase, cable lengths, filters):

        dphi_meas = dphi_geo + phi_hw

The 0-degree calibration measures phi_hw with the transmitter at broadside
(dphi_geo = 0) and subtracts it:  dphi = wrap(dphi_meas - phi_hw).

Why lambda/2:  dphi spans exactly (-pi, +pi] for theta in (-90, +90), so the angle is
unambiguous. Larger spacing creates grating lobes (ambiguous angles); smaller
spacing reduces the phase slope and therefore the accuracy.
Limitation: a two-element linear array cannot tell front from back - a
transmitter at theta behind the array gives the same phase as one in front.
"""

from __future__ import annotations

from collections import deque

import numpy as np

C_LIGHT = 299_792_458.0


def angle_candidates(theta_deg: float) -> tuple[float, float]:
    """
    The two directions in the horizontal plane that give the same phase difference.
    Bearings are measured from broadside-front (0 deg), positive toward ANT 2:
        front candidate = theta            (in front of the baseline, -90..+90)
        back candidate  = 180 - theta      (mirror image behind the baseline)
    e.g. +30 -> (+30, +150),  -30 -> (-30, -150),  0 -> (0, 180),  +90 -> (+90, +90)
    """
    back = 180.0 - theta_deg
    back = (back + 180.0) % 360.0 - 180.0          # wrap to (-180, 180]
    if back == -180.0:
        back = 180.0
    return float(theta_deg), float(back)


def number_of_candidates(spacing_m: float, freq_hz: float) -> int:
    """
    How many distinct directions in the front half-plane give the same measured phase.
    1 for d <= lambda/2; with larger spacing, dphi + 2*pi*n can also be valid (grating lobes).
    """
    return int(np.floor(2 * spacing_m / (C_LIGHT / freq_hz))) + 1 if spacing_m > C_LIGHT / freq_hz / 2 else 1


def wrap(phi):
    """Wrap angle(s) in radians to (-pi, pi]."""
    return np.angle(np.exp(1j * np.asarray(phi)))


def wavenumber(freq_hz: float) -> float:
    return 2 * np.pi * freq_hz / C_LIGHT


def phase_to_angle(dphi_rad: float, freq_hz: float, spacing_m: float) -> tuple[float, bool]:
    """Calibrated phase difference -> angle (deg). Returns (angle, clipped)."""
    s = dphi_rad / (wavenumber(freq_hz) * spacing_m)
    clipped = abs(s) > 1.0
    return float(np.degrees(np.arcsin(np.clip(s, -1.0, 1.0)))), clipped


def angle_to_phase(theta_deg: float, freq_hz: float, spacing_m: float) -> float:
    return float(wavenumber(freq_hz) * spacing_m * np.sin(np.radians(theta_deg)))


def steering(thetas_deg: np.ndarray, freq_hz: float, spacing_m: float) -> np.ndarray:
    """Array steering vectors a(theta) = [1, exp(j k d sin theta)], shape (2, n)."""
    ph = wavenumber(freq_hz) * spacing_m * np.sin(np.radians(thetas_deg))
    return np.vstack([np.ones_like(ph), np.exp(1j * ph)])


def spatial_spectrum(r11: float, r22: float, r12: complex, freq_hz: float, spacing_m: float,
                     thetas_deg: np.ndarray | None = None):
    """
    Bartlett (delay-and-sum) and MUSIC pseudo-spectra from the calibrated 2x2
    covariance matrix  R = [[R11, R12*], [R12, R22]]  (R[i,j] = E{x_i x_j*}).

    For two antennas and one transmitter, MUSIC and the phase interferometer give
    the same direction; the plot is mainly a visual check of how sharp/clean the
    estimate is. Returned in dB, normalised to 0 dB peak.
    """
    if thetas_deg is None:
        thetas_deg = np.linspace(-90, 90, 361)
    R = np.array([[r11, np.conj(r12)], [r12, r22]], dtype=complex)
    R /= max(np.trace(R).real, 1e-30)
    A = steering(thetas_deg, freq_hz, spacing_m)
    bart = np.real(np.einsum("in,ij,jn->n", A.conj(), R, A))
    w, V = np.linalg.eigh(R)
    en = V[:, [0]]                                    # noise subspace (smallest eigenvalue)
    music = 1.0 / np.maximum(np.abs(en.conj().T @ A).ravel() ** 2, 1e-12)
    bart_db = 10 * np.log10(np.maximum(bart, 1e-12) / max(bart.max(), 1e-12))
    music_db = 10 * np.log10(music / music.max())
    return thetas_deg, bart_db, music_db


class DoAEstimator:
    """
    Stateful estimator: applies calibration, smooths the complex phasor and turns
    the phase difference into an angle.

    Smoothing is done on the normalised complex cross-correlation (a phasor), NOT
    on the angle, so it is immune to +/-180 deg wrapping.
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.cal_phase = 0.0        # phi_hw (rad)
        self.cal_amp = 1.0          # |B|/|A| hardware gain ratio
        self.calibrated = False
        self.ema = None             # smoothed complex phasor (uncalibrated)
        self.last = None
        self.packets: deque = deque(maxlen=64)   # recent packets (packet-level mode)

    def set_calibration(self, phase_rad: float, amp_ratio: float):
        self.cal_phase = float(phase_rad)
        self.cal_amp = float(amp_ratio) if amp_ratio > 0 else 1.0
        self.calibrated = True
        self.ema = None

    def clear_calibration(self):
        self.cal_phase, self.cal_amp, self.calibrated = 0.0, 1.0, False
        self.ema = None

    def reset(self):
        self.ema = None
        self.packets.clear()

    def update(self, res) -> dict | None:
        """Feed one BlockResult. Returns a dict with the estimate, or None if invalid."""
        cfg = self.cfg
        if not res.valid:
            return None
        z = res.r12 / np.sqrt(res.r11 * res.r22)
        a = float(np.clip(cfg.smoothing, 0.01, 1.0))
        self.ema = z if self.ema is None else (1 - a) * self.ema + a * z

        sign = -1.0 if cfg.invert_angle else 1.0
        raw = float(np.angle(res.r12))
        raw_s = float(np.angle(self.ema))
        dphi = float(wrap(raw - self.cal_phase))
        dphi_s = float(wrap(raw_s - self.cal_phase))
        theta_inst, _ = phase_to_angle(dphi, cfg.tx_freq_hz, cfg.spacing_m)
        theta, clipped = phase_to_angle(dphi_s, cfg.tx_freq_hz, cfg.spacing_m)

        # calibrated covariance -> spatial spectrum
        r12c = res.r12 * np.exp(-1j * self.cal_phase) / self.cal_amp
        r22c = res.r22 / self.cal_amp ** 2
        thetas, bart, music = spatial_spectrum(res.r11, r22c, r12c, cfg.tx_freq_hz, cfg.spacing_m)
        if cfg.invert_angle:
            bart, music = bart[::-1], music[::-1]

        out = {
            "angle_deg": sign * theta,
            "candidates_deg": angle_candidates(sign * theta),
            "angle_inst_deg": sign * theta_inst,
            "music_peak_deg": float(thetas[np.argmax(music)]),
            "dphi_raw_deg": float(np.degrees(raw)),
            "dphi_cal_deg": float(np.degrees(dphi_s)),
            "dphi_cal_inst_deg": float(np.degrees(dphi)),
            "coherence": res.coherence,
            "smoothed_coherence": float(abs(self.ema)),
            "snr_db": res.snr_db,
            "amp_ratio": res.amp_ratio,
            "clipped": clipped,
            "thetas": thetas,
            "bartlett_db": bart,
            "music_db": music,
        }
        self.last = out
        return out

    # ------------------------------------------------------------------ #
    # Packet-level estimation (robust against moving people / multipath)
    # ------------------------------------------------------------------ #
    def update_packet(self, pkt: "Packet") -> dict:
        """
        Add one finished packet and return a robust estimate over the last
        ``cfg.avg_packets`` packets (outlier packets are rejected).
        """
        cfg = self.cfg
        self.packets.append(pkt)
        now = pkt.t_end
        recent = [p for p in self.packets if now - p.t_end <= cfg.packet_max_age_s]
        recent = recent[-max(1, int(cfg.avg_packets)):]

        z = np.array([p.phasor for p in recent]) * np.exp(-1j * self.cal_phase)   # calibrated
        w = np.array([p.coherence * p.n_blocks for p in recent])
        mean_phase, std_deg, keep = robust_circular_mean(z, w, cfg.outlier_deg)

        sign = -1.0 if cfg.invert_angle else 1.0
        theta, clipped = phase_to_angle(mean_phase, cfg.tx_freq_hz, cfg.spacing_m)
        last_phase = float(np.angle(z[-1]))
        theta_last, _ = phase_to_angle(last_phase, cfg.tx_freq_hz, cfg.spacing_m)
        # phase spread -> angle spread (d theta = d phi / (k d cos theta))
        kd = wavenumber(cfg.tx_freq_hz) * cfg.spacing_m
        spread_deg = float(np.degrees(np.radians(std_deg) / (kd * max(np.cos(np.radians(theta)), 0.15))))

        # spatial spectrum from the averaged, calibrated covariance of the kept packets
        kp = [p for p, k in zip(recent, keep) if k]
        r11 = sum(p.r11n for p in kp)
        r22 = sum(p.r22n for p in kp) / self.cal_amp ** 2
        r12 = sum(p.r12n for p in kp) * np.exp(-1j * self.cal_phase) / self.cal_amp
        thetas, bart, music = spatial_spectrum(r11, r22, r12, cfg.tx_freq_hz, cfg.spacing_m)
        if cfg.invert_angle:
            bart, music = bart[::-1], music[::-1]

        self.ema = complex(np.exp(1j * (mean_phase + self.cal_phase)))   # for the phasor plot
        front, back = angle_candidates(sign * theta)
        out = {
            "angle_deg": sign * theta,
            # A 2-element array measures only sin(theta): the transmitter lies on a cone around
            # the antenna axis -> in the horizontal plane there are exactly TWO candidates,
            # mirror images in front of and behind the baseline (no more for d <= lambda/2).
            "candidates_deg": (front, back),
            "angle_inst_deg": sign * theta_last,            # newest packet alone
            "spread_deg": spread_deg,                       # +/- reliability of angle_deg
            "n_used": int(np.count_nonzero(keep)),
            "n_window": len(recent),
            "music_peak_deg": float(thetas[np.argmax(music)]),
            "dphi_raw_deg": float(np.degrees(np.angle(pkt.phasor))),
            "dphi_cal_deg": float(np.degrees(mean_phase)),
            "dphi_cal_inst_deg": float(np.degrees(last_phase)),
            "phase_std_deg": std_deg,
            "coherence": pkt.coherence,
            "smoothed_coherence": float(abs(np.average(z[keep], weights=w[keep]))) if keep.any() else 0.0,
            "snr_db": pkt.snr_db,
            "amp_ratio": pkt.amp_ratio,
            "clipped": clipped,
            "thetas": thetas,
            "bartlett_db": bart,
            "music_db": music,
            "packet_phasors": z,                            # calibrated, for the phasor diagram
            "packet_keep": keep,
        }
        self.last = out
        return out


# ---------------------------------------------------------------------- #
# Packets and robust statistics
# ---------------------------------------------------------------------- #
class Packet:
    """All valid blocks of one transmitted packet, combined into one measurement."""

    def __init__(self, t: float):
        self.t_start = self.t_end = t
        self.sum_z = 0j            # sum of per-block normalised phasors
        self.r11n = self.r22n = 0.0
        self.r12n = 0j             # trace-normalised covariance sums
        self.n_blocks = 0
        self.snr_sum = 0.0
        self.coh_sum = 0.0

    def add(self, res, t: float):
        nrm = np.sqrt(res.r11 * res.r22)
        self.sum_z += res.r12 / nrm
        tr = res.r11 + res.r22
        self.r11n += res.r11 / tr
        self.r22n += res.r22 / tr
        self.r12n += res.r12 / tr
        self.n_blocks += 1
        self.snr_sum += res.snr_db
        self.coh_sum += res.coherence
        self.t_end = t

    @property
    def phasor(self) -> complex:
        return complex(self.sum_z / abs(self.sum_z)) if abs(self.sum_z) > 0 else 1 + 0j

    @property
    def coherence(self) -> float:
        """|mean of block phasors| - also drops if the phase changes DURING the packet."""
        return float(abs(self.sum_z) / self.n_blocks) if self.n_blocks else 0.0

    @property
    def snr_db(self) -> float:
        return self.snr_sum / max(1, self.n_blocks)

    @property
    def amp_ratio(self) -> float:
        return float(np.sqrt(self.r22n / self.r11n)) if self.r11n > 0 else 1.0


class PacketTracker:
    """
    Groups consecutive valid blocks into packets. A packet ends when no valid block
    has been seen for ``cfg.packet_gap_s`` seconds (measured in sample time).
    """

    def __init__(self, cfg):
        self.cfg = cfg
        self.cur: Packet | None = None

    def reset(self):
        self.cur = None

    def feed(self, res, t: float) -> Packet | None:
        """t = time of the block (s, sample clock). Returns a finished packet or None."""
        done = None
        if self.cur is not None and t - self.cur.t_end > self.cfg.packet_gap_s:
            done = self._finish()
        if res.valid:
            if self.cur is None:
                self.cur = Packet(t)
            self.cur.add(res, t)
        return done

    def _finish(self) -> Packet | None:
        p, self.cur = self.cur, None
        if p is not None and p.n_blocks >= self.cfg.packet_min_blocks:
            return p
        return None


def robust_circular_mean(z: np.ndarray, w: np.ndarray | None = None, outlier_deg: float = 40.0):
    """
    Robust mean direction of phasors z (unit or not).
      1. circular median: the sample whose summed |angular distance| to all others is smallest
      2. keep samples within +/-outlier_deg of the median
      3. weighted circular mean and circular standard deviation of the kept samples
    Returns (mean_phase_rad, circ_std_deg, keep_mask).
    """
    z = np.asarray(z, dtype=complex)
    if w is None:
        w = np.ones(len(z))
    ph = np.angle(z)
    d = np.abs(np.angle(np.exp(1j * (ph[:, None] - ph[None, :]))))
    med = ph[np.argmin((d * w[None, :]).sum(axis=1))]
    keep = np.abs(np.angle(np.exp(1j * (ph - med)))) <= np.radians(outlier_deg)
    u = np.exp(1j * ph[keep])
    m = np.sum(w[keep] * u) / np.sum(w[keep])
    R = float(abs(m))
    std = float(np.degrees(np.sqrt(max(0.0, -2.0 * np.log(max(R, 1e-12))))))
    return float(np.angle(m)), std, keep
