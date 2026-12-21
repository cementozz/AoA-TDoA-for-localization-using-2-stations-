"""
Simulated world for testing the two-station system without hardware.

Every effect the real system has to calibrate away is modelled:
  * per station: unknown inter-tuner phase offset that DRIFTS (random walk), an
    inter-tuner delay, a device clock with its own start time and rate error (ppm),
    the LO frequency error that comes with that clock, receiver noise
  * per transmitter: its own crystal frequency error, FSK packets with random data,
    exact propagation delays (sub-nanosecond) from the geometry
  * optional shared 24 MHz reference (both stations get the same ppm error)

The stations see the signals exactly like a real RSPduo stream: two channels at 2 MS/s,
delivered in USB-sized blocks with 32-bit firstSampleNum counters through the same
PairAligner / ring buffer as the real receiver.
"""

from __future__ import annotations

import math
import threading
import time

import numpy as np

from doa_app.sources.base import TwoChannelSource
from .config import C_LIGHT

FS = 2e6


class FSKTx:
    """A LilyGO sending FSK packets with random payload (as firmware mode 'k')."""

    def __init__(self, name, pos_en, freq_hz, period_s=1.0, bits=592, br=50e3, dev=50e3,
                 amp_at_30m=6.0, cfo_hz=0.0, t0=0.13, seed=1):
        self.name, self.pos = name, np.asarray(pos_en, float)
        self.freq, self.period, self.bits, self.br, self.dev = freq_hz, period_s, bits, br, dev
        self.amp30, self.cfo, self.t0 = amp_at_30m, cfo_hz, t0
        self.rng = np.random.default_rng(seed)
        self.packets = {}                       # k -> (t_start, cumulative phase at bit edges, bits)

    @property
    def duration(self):
        return self.bits / self.br

    def _packet(self, k):
        if k not in self.packets:
            b = self.rng.integers(0, 2, self.bits) * 2 - 1
            ph = np.concatenate([[0.0], np.cumsum(2 * np.pi * self.dev * b / self.br)])
            jitter = float(self.rng.uniform(-0.02, 0.02))
            self.packets[k] = (self.t0 + k * self.period + jitter, ph, b)
            if len(self.packets) > 64:
                self.packets.pop(min(self.packets))
        return self.packets[k]

    def emit(self, te: np.ndarray):
        """Complex baseband (modulation only) at emission times te; 0 outside packets."""
        out = np.zeros(te.shape, dtype=np.complex128)
        if len(te) == 0:
            return out
        k0 = int(math.floor((te.min() - self.t0) / self.period)) - 1
        k1 = int(math.floor((te.max() - self.t0) / self.period)) + 1
        for k in range(max(0, k0), k1 + 1):
            ts, ph, b = self._packet(k)
            m = (te >= ts) & (te < ts + self.duration)
            if not m.any():
                continue
            u = (te[m] - ts) * self.br
            i = np.minimum(u.astype(int), self.bits - 1)
            phase = ph[i] + 2 * np.pi * self.dev * b[i] * (u - i) / self.br
            out[m] = np.exp(1j * phase)
        return out


class SimStation:
    """Hidden truth of one receiver station."""

    def __init__(self, sid, pos_en, heading_deg, spacing_m=0.1724, invert=False,
                 phase_offset_deg=None, phase_walk_deg_per_s=3.0, ab_delay_ns=40.0,
                 clock_ppm=1.5, start_delay_s=0.0, seed=10):
        self.id, self.pos = sid, np.asarray(pos_en, float)
        self.heading, self.spacing, self.invert = heading_deg, spacing_m, invert
        rng = np.random.default_rng(seed)
        self.rng = rng
        self.phi0 = math.radians(phase_offset_deg if phase_offset_deg is not None else rng.uniform(-180, 180))
        self.walk = math.radians(phase_walk_deg_per_s)
        self.ab_delay = ab_delay_ns * 1e-9
        self.ppm = clock_ppm
        self.start_delay = start_delay_s              # device clock = 0 at this true time
        self.first_raw = int(rng.integers(0, 1 << 32))  # counter does not start at 0

    def antenna_positions(self):
        """ANT 1, ANT 2 positions (E, N). ANT 2 is to the right of the heading unless inverted."""
        h = math.radians(self.heading)
        right = np.array([math.cos(h), -math.sin(h)])     # 90 deg clockwise of the heading
        if self.invert:
            right = -right
        half = self.spacing / 2 * right
        return self.pos - half, self.pos + half


class World:
    def __init__(self, center_hz, stations, txs, snr_noise=1.0, shared_clock=False, seed=0,
                 multipath=None):
        self.fc = center_hz
        self.stations = stations
        self.txs = txs
        self.noise = snr_noise
        self.shared = shared_clock
        if shared_clock:
            for s in stations:
                s.ppm = stations[0].ppm
        self.rng = np.random.default_rng(seed)
        self.multipath = multipath or {}               # station id -> (extra_path_m, rel_amp)

    def samples(self, st: SimStation, n0: int, n: int) -> np.ndarray:
        """Device samples n0..n0+n of station st: (2, n) complex64 (ANT 1, ANT 2)."""
        eps = st.ppm * 1e-6
        nn = np.arange(n0, n0 + n, dtype=np.float64)
        t = (nn / FS) / (1 + eps) + st.start_delay         # true time of every sample
        out = np.zeros((2, n), dtype=np.complex128)
        ants = st.antenna_positions()
        # LO error of this receiver (derived from its 24 MHz clock)
        lo_rot = -2 * np.pi * self.fc * eps * (t - st.start_delay)
        for tx in self.txs:
            f_bb = tx.freq + tx.cfo - self.fc
            r_c = float(np.linalg.norm(tx.pos - st.pos))
            amp = tx.amp30 * 30.0 / max(r_c, 1.0)
            paths = [(0.0, 1.0)]
            if st.id in self.multipath:
                paths.append(self.multipath[st.id])
            for ai, ap in enumerate(ants):
                r = float(np.linalg.norm(tx.pos - ap))
                for extra, rel in paths:
                    tt = t - (ai == 1) * st.ab_delay
                    te = tt - (r + extra) / C_LIGHT
                    sig = tx.emit(te)
                    if not sig.any():
                        continue
                    ph = 2 * np.pi * f_bb * tt - 2 * np.pi * tx.freq * (r + extra) / C_LIGHT + lo_rot
                    out[ai] += amp * rel * sig * np.exp(1j * ph)
        # hidden inter-tuner phase offset (random walk) on ANT 2
        out[1] *= np.exp(1j * st.phi0)
        st.phi0 += st.walk * math.sqrt(n / FS) * float(st.rng.standard_normal())
        noise = (self.rng.standard_normal((2, n)) + 1j * self.rng.standard_normal((2, n))) \
            * math.sqrt(self.noise / 2)
        return (out + noise).astype(np.complex64)


class SimSource(TwoChannelSource):
    """Feeds one SimStation's samples through the normal aligner/ring path."""

    name = "Simulator (dfsys world)"
    BLOCK = 4096

    def __init__(self, cfg, world: World, st: SimStation, realtime=True):
        super().__init__(cfg, ring_seconds=4.0)
        self.world, self.st, self.realtime = world, st, realtime
        self.n = 0
        self._thr = None
        self.info = {"model": "Simulated RSPduo", "serial": f"SIM-{st.id}"}

    @property
    def sample_rate(self):
        return FS

    def start(self):
        self.running = True
        self.session_start = time.time()
        self.n = 0
        self.aligner.reset()
        if self.realtime:
            self._thr = threading.Thread(target=self._run, daemon=True)
            self._thr.start()

    def stop(self):
        self.running = False

    def step(self, n: int):
        """Generate the next n samples (n multiple of BLOCK)."""
        x = self.world.samples(self.st, self.n, n)
        for k in range(0, n, self.BLOCK):
            first = (self.st.first_raw + self.n + k) % (1 << 32)
            self.aligner.push(0, first, x[0, k:k + self.BLOCK])
            self.aligner.push(1, first, x[1, k:k + self.BLOCK])
        self.n += n

    def _run(self):
        t0 = time.perf_counter()
        chunk = self.BLOCK * 25                          # 51 ms
        while self.running:
            self.step(chunk)
            ahead = self.n / FS - (time.perf_counter() - t0)
            if ahead > 0:
                time.sleep(ahead)


def demo_world(cfg: dict, frame, target_en=(10.0, 35.0), shared_clock=False, seed=3):
    """A world matching the configuration (stations + beacons from cfg, target at target_en)."""
    rng = np.random.default_rng(seed)
    sts = []
    for i, s in enumerate(cfg["stations"]):
        e, n = frame.to_en(s["lat"], s["lon"])
        sts.append(SimStation(s["id"], (e, n), s["heading_deg"], s["spacing_m"], s.get("invert", False),
                              phase_offset_deg=float(rng.uniform(-180, 180)), ab_delay_ns=float(rng.uniform(-60, 60)),
                              clock_ppm=float(rng.uniform(-2, 2)), start_delay_s=0.0,
                              seed=seed * 10 + i))
    txs = []
    for i, b in enumerate(cfg["beacons"]):
        if b.get("enabled", True):
            txs.append(FSKTx(b["name"], frame.to_en(b["lat"], b["lon"]), b["freq_hz"], period_s=1.0,
                             cfo_hz=float(rng.uniform(-3000, 3000)), t0=0.1 + 0.37 * i, seed=seed * 100 + i))
    target = FSKTx("Target", target_en, cfg["target"]["freq_hz"], period_s=0.5,
                   cfo_hz=float(rng.uniform(-3000, 3000)), t0=0.31, seed=seed * 100 + 50)
    txs.append(target)
    return World(cfg["center_freq_hz"], sts, txs, shared_clock=shared_clock, seed=seed), target
