"""
Signal processing shared by the stations (Raspberry Pi) and the laptop. numpy only.

Station side
  Channelizer      : 2 MS/s two-antenna stream -> one 250 kS/s stream per transmitter
                     (overlap-save FFT filter bank, exact sample-index bookkeeping)
  PacketDetector   : energy detection per channel, cuts out each received packet
  measure_packet() : phase difference between the antennas, its slope over frequency,
                     coherence, SNR, and an IQ snippet for the TDoA correlation

Laptop side
  fine_delay()     : time difference of the SAME packet seen by two stations
                     (cross-ambiguity search over the frequency difference of the two
                     receivers + sub-sample delay from the cross-spectrum phase slope)
"""

from __future__ import annotations

import base64
import math
from collections import deque

import numpy as np

try:                            # scipy's FFT keeps complex64 and can use 2 cores (3-4x faster)
    import scipy.fft as _sfft

    def _fft(x, axis=-1):
        return _sfft.fft(x, axis=axis, workers=2)

    def _ifft(x, axis=-1):
        return _sfft.ifft(x, axis=axis, workers=2)
except ImportError:             # numpy fallback (works, but ~real time only on slow CPUs)
    _fft, _ifft = np.fft.fft, np.fft.ifft

DECIM = 8                       # 2 MS/s -> 250 kS/s per channel


# --------------------------------------------------------------------------- #
# Channelizer
# --------------------------------------------------------------------------- #
class Channelizer:
    """
    Overlap-save FFT channelizer. Input sample i (absolute index of the 2 MS/s stream)
    maps to output sample i // DECIM of every channel exactly; output channel k is the
    input mixed down by offsets[k] (nearest FFT bin), low-pass filtered to +-bw/2 and
    decimated by DECIM.
    """

    def __init__(self, fs: float, offsets_hz: list[float], bw_hz: float, nfft: int = 1 << 16,
                 overlap: int = 1 << 12):
        assert nfft % DECIM == 0 and overlap % (2 * DECIM) == 0
        self.fs, self.nfft, self.ov = fs, nfft, overlap
        self.hop = nfft - overlap
        self.m = nfft // DECIM                                   # output bins per channel
        self.fs_out = fs / DECIM
        df = fs / nfft
        self.bins = [int(round(o / df)) for o in offsets_hz]
        self.offsets = [b * df for b in self.bins]               # exact (bin-centred) offsets
        f = np.fft.fftfreq(self.m, 1.0 / self.fs_out)             # baseband freqs of the output
        # flat passband to bw/2, raised-cosine roll-off over 15 kHz
        edge, roll = bw_hz / 2.0, 15e3
        a = np.clip((np.abs(f) - edge) / roll, 0.0, 1.0)
        self.win = (0.5 * (1 + np.cos(np.pi * a))).astype(np.float32)
        self.buf = np.zeros((2, 0), dtype=np.complex64)
        self.buf_start = None                                    # input index of buf[:, 0]

    def reset(self):
        self.buf = np.zeros((2, 0), dtype=np.complex64)
        self.buf_start = None

    def push(self, x: np.ndarray, start: int):
        """
        x: (2, n) complex64 input starting at absolute input index ``start`` (contiguous
        with the previous push unless reset). Returns list of (out_start, [ch0 (2,k), ...])
        where out_start is the absolute OUTPUT index (= input index / DECIM).
        """
        if self.buf_start is None:
            s = start + (-start) % DECIM                          # keep blocks DECIM-aligned
            x = x[:, s - start:]
            self.buf_start = s
        elif start != self.buf_start + self.buf.shape[1]:
            raise ValueError("channelizer input is not contiguous - call reset()")
        self.buf = np.concatenate([self.buf, x], axis=1) if self.buf.size else x.copy()
        out = []
        half = self.ov // 2
        rel = np.fft.fftfreq(self.m, 1.0 / self.m).round().astype(int)
        while self.buf.shape[1] >= self.nfft:
            blk = self.buf[:, :self.nfft]
            n0 = self.buf_start
            X = _fft(blk, axis=1)
            chans = []
            for k0 in self.bins:
                idx = (k0 + rel) % self.nfft
                Y = X[:, idx] * self.win
                y = _ifft(Y, axis=1) * np.float32(self.m / self.nfft)
                # bin selection = mixing referenced to the block start -> make the mixer
                # phase continuous across blocks (absolute index reference)
                y *= np.exp(-2j * np.pi * k0 * (n0 % self.nfft) / self.nfft)
                chans.append(y[:, half // DECIM: (self.nfft - half) // DECIM].astype(np.complex64))
            out.append(((n0 + half) // DECIM, chans))
            self.buf = self.buf[:, self.hop:]
            self.buf_start += self.hop
        return out


# --------------------------------------------------------------------------- #
# Packet detection
# --------------------------------------------------------------------------- #
class PacketDetector:
    """Energy detector on one channel (both antennas). Emits (start_idx, (2, n) samples)."""

    BLK = 125                      # 0.5 ms at 250 kS/s

    def __init__(self, fs: float, snr_db: float = 8.0, preroll_s: float = 0.002,
                 hang_s: float = 0.002, min_len_s: float = 0.003, max_len_s: float = 0.5):
        self.fs = fs
        self.thr = 10 ** (snr_db / 10.0)
        self.pre = int(preroll_s * fs)
        self.hang = max(1, int(hang_s * fs / self.BLK))
        self.min_len = int(min_len_s * fs)
        self.max_len = int(max_len_s * fs)
        self.noise = np.empty(4000, dtype=np.float64)          # ring of quiet block powers (2 s)
        self.n_noise = 0
        self.floor = None
        self.buf = np.zeros((2, 0), dtype=np.complex64)        # pre-roll + active packet + unscanned
        self.buf_start = None
        self.scan = 0                                          # next block to examine (buf index)
        self.active = None                                     # buf index where the packet starts
        self.quiet = 0

    def reset(self):
        self.__init__(self.fs, 10 * math.log10(self.thr), self.pre / self.fs,
                      self.hang * self.BLK / self.fs, self.min_len / self.fs, self.max_len / self.fs)

    def _add_noise(self, vals):
        for v in vals[-len(self.noise):]:
            self.noise[self.n_noise % len(self.noise)] = v
            self.n_noise += 1

    def push(self, y: np.ndarray, start: int):
        if self.buf_start is None or start != self.buf_start + self.buf.shape[1]:
            self.buf, self.buf_start, self.scan, self.active, self.quiet = y, start, 0, None, 0
        else:
            self.buf = np.concatenate([self.buf, y], axis=1)
        out = []
        B = self.BLK
        nb = (self.buf.shape[1] - self.scan) // B
        if nb <= 0:
            return out
        seg = self.buf[:, self.scan:self.scan + nb * B]
        p = (seg.real ** 2 + seg.imag ** 2).sum(axis=0).reshape(nb, B).mean(axis=1)
        if self.floor is None:                                 # learn the noise floor first
            self._add_noise(p)
            self.scan += nb * B
            if self.n_noise >= 40:
                self.floor = float(np.percentile(self.noise[:min(self.n_noise, len(self.noise))], 30))
            self._trim()
            return out
        thr = self.floor * self.thr
        loud = p > thr
        quiet_vals = []
        for i in range(nb):                                    # scalar state machine (cheap)
            pos = self.scan + i * B
            if self.active is None:
                if loud[i]:
                    self.active = max(0, pos - self.pre)
                    self.quiet = 0
                else:
                    quiet_vals.append(p[i])
            else:
                self.quiet = 0 if loud[i] else self.quiet + 1
                end = pos + B
                if self.quiet >= self.hang or end - self.active >= self.max_len:
                    if end - self.active >= self.min_len + self.pre:
                        out.append((self.buf_start + self.active, self.buf[:, self.active:end].copy()))
                    self.active = None
        self.scan += nb * B
        if quiet_vals:
            self._add_noise(np.asarray(quiet_vals))
            self.floor = float(np.percentile(self.noise[:min(self.n_noise, len(self.noise))], 30))
        self._trim()
        return out

    def _trim(self):
        """Drop samples that can no longer belong to a packet (keep the pre-roll)."""
        keep = self.active if self.active is not None else max(0, self.scan - self.pre)
        if keep > 0:
            self.buf = self.buf[:, keep:]
            self.buf_start += keep
            self.scan -= keep
            if self.active is not None:
                self.active -= keep


# --------------------------------------------------------------------------- #
# Per-packet measurement
# --------------------------------------------------------------------------- #
def measure_packet(x: np.ndarray, fs: float, floor: float, nfft: int = 256) -> dict:
    """
    x: (2, n) channel samples of one packet (antenna A, antenna B).
    Returns phase difference arg(B * conj(A)) at the channel centre, its slope over
    frequency (rad/Hz, = -2*pi * delay of B relative to A), coherence, SNR, power ratio.
    """
    a, b = x[0].astype(np.complex128), x[1].astype(np.complex128)
    pw = np.abs(a) ** 2 + np.abs(b) ** 2
    # only samples where the packet is actually on
    on = pw > max(floor, 1e-30) * 4.0
    if on.sum() < 32:
        on = np.ones_like(pw, dtype=bool)
    r12 = np.sum(b[on] * np.conj(a[on]))
    r11 = np.sum(np.abs(a[on]) ** 2)
    r22 = np.sum(np.abs(b[on]) ** 2)
    coh = float(abs(r12) / math.sqrt(r11 * r22)) if r11 > 0 and r22 > 0 else 0.0
    snr = float(np.mean(pw[on]) / max(floor, 1e-30) - 1.0)
    # cross-spectrum vs frequency (Welch) -> phase slope across the band
    nseg = int(on.sum()) // nfft
    slope, slope_std = 0.0, None
    if nseg >= 2:
        sel = np.flatnonzero(on)[: nseg * nfft]
        A = np.fft.fft(a[sel].reshape(nseg, nfft) * np.hanning(nfft), axis=1)
        B = np.fft.fft(b[sel].reshape(nseg, nfft) * np.hanning(nfft), axis=1)
        S = (B * np.conj(A)).sum(axis=0)
        P = (np.abs(A) ** 2 + np.abs(B) ** 2).sum(axis=0)
        f = np.fft.fftfreq(nfft, 1.0 / fs)
        use = P > np.median(P) * 0.5
        if use.sum() >= 8:
            ph0 = np.angle(r12)
            ph = np.angle(S[use] * np.exp(-1j * ph0))          # relative to the centre phase
            w = np.abs(S[use])
            ff = f[use]
            fm = np.sum(w * ff) / np.sum(w)
            den = np.sum(w * (ff - fm) ** 2)
            if den > 0:
                slope = float(np.sum(w * (ff - fm) * ph) / den)
                res = ph - np.sum(w * ph) / np.sum(w) - slope * (ff - fm)
                sig_ph = math.sqrt(np.sum(w * res ** 2) / np.sum(w))
                slope_std = float(sig_ph / math.sqrt(np.sum((ff - fm) ** 2)))
    return {"dphi": float(np.angle(r12)), "coh": coh,
            "snr_db": float(10 * math.log10(max(snr, 1e-6))),
            "amp_ratio": float(math.sqrt(r22 / r11)) if r11 > 0 else 1.0,
            "slope": slope, "slope_std": slope_std, "n_on": int(on.sum())}


def pack_iq(z: np.ndarray) -> tuple[str, float]:
    """complex -> base64 interleaved int16 (scale returned separately)."""
    m = float(np.max(np.abs(np.concatenate([z.real, z.imag])))) or 1.0
    s = 32000.0 / m
    q = np.empty(2 * len(z), dtype="<i2")
    q[0::2] = np.round(z.real * s)
    q[1::2] = np.round(z.imag * s)
    return base64.b64encode(q.tobytes()).decode("ascii"), 1.0 / s


def unpack_iq(data: str, scale: float) -> np.ndarray:
    q = np.frombuffer(base64.b64decode(data), dtype="<i2").astype(np.float32)
    return ((q[0::2] + 1j * q[1::2]) * scale).astype(np.complex64)


# --------------------------------------------------------------------------- #
# TDoA: delay of the same packet between two stations
# --------------------------------------------------------------------------- #
def fine_delay(x1: np.ndarray, x2: np.ndarray, fs: float, max_cfo_hz: float = 4000.0,
               cfo_guess: float | None = None, max_lag_s: float = 0.004) -> dict | None:
    """
    Find lag L (seconds) and frequency difference df such that
        x2[n] ~ x1[n - L*fs] * exp(j 2 pi df n / fs)
    i.e. the packet reaches station 2's snippet L seconds later than station 1's snippet.

    1. coarse: cross-correlation peak over a grid of df (cross-ambiguity function)
    2. fine  : sub-sample lag from the slope of the cross-spectrum phase, df refined from
               the phase rotation of the aligned product
    """
    n = min(len(x1), len(x2))
    if n < 64:
        return None
    x1 = x1.astype(np.complex128)
    x2 = x2.astype(np.complex128)
    N = 1 << int(math.ceil(math.log2(len(x1) + len(x2))))
    X1c = np.conj(np.fft.fft(x1, N))
    T = max(len(x1), len(x2)) / fs
    step = 0.35 / T
    if cfo_guess is None:
        grid = np.arange(-max_cfo_hz, max_cfo_hz + step, step)
    else:
        grid = np.arange(cfo_guess - 8 * step, cfo_guess + 8 * step + step, step)
    t2 = np.arange(len(x2)) / fs
    max_lag = int(max_lag_s * fs)
    best = (-1.0, 0, 0.0)
    for df in grid:
        c = np.fft.ifft(np.fft.fft(x2 * np.exp(-2j * np.pi * df * t2), N) * X1c)
        # c[k] = sum x2[n+k] conj(x1[n]); lags -max..+max
        mag = np.abs(np.concatenate([c[-max_lag:], c[:max_lag + 1]]))
        k = int(np.argmax(mag))
        if mag[k] > best[0]:
            best = (float(mag[k]), k - max_lag, float(df))
    peak, lag, df = best
    if peak <= 0:
        return None
    # refine df: phase rotation of the aligned product over time
    a1, a2 = _overlap(x1, x2, lag)
    if len(a1) < 32:
        return None
    t = np.arange(len(a1)) / fs
    # refine df twice: weighted linear fit of the phase of the aligned product over time,
    # using only the parts where the packet is present (empty parts have random phase)
    for _ in range(2):
        prod = a2 * np.conj(a1) * np.exp(-2j * np.pi * df * t)
        nparts = 8
        sums = np.array([p.sum() for p in np.array_split(prod, nparts)])
        tc = np.array([np.mean(tp) for tp in np.array_split(t, nparts)])
        w = np.abs(sums)
        use = w > 0.2 * w.max()
        if use.sum() < 2:
            break
        ph = np.unwrap(np.angle(sums[use]))
        df += float(np.polyfit(tc[use], ph, 1, w=w[use])[0] / (2 * np.pi))
    prod = a2 * np.conj(a1) * np.exp(-2j * np.pi * df * t)
    rho = float(abs(prod.sum()) / math.sqrt(np.sum(np.abs(a1) ** 2) * np.sum(np.abs(a2) ** 2)))
    # sub-sample lag: cross-spectrum phase slope of the aligned, CFO-corrected signals,
    # restricted to the time where the packet is on (noise-only samples only add noise)
    b2 = a2 * np.exp(-2j * np.pi * df * t)
    env = np.convolve(np.abs(a1) ** 2 + np.abs(b2) ** 2, np.ones(64) / 64, mode="same")
    on = np.flatnonzero(env > 0.25 * env.max())
    if len(on) >= 64:
        a1, b2 = a1[on[0]:on[-1] + 1], b2[on[0]:on[-1] + 1]
    nf = 1 << int(math.floor(math.log2(len(a1))))
    nf = min(nf, 4096)
    nseg = len(a1) // nf
    if nseg == 0:
        return None
    A1 = np.fft.fft(a1[: nseg * nf].reshape(nseg, nf), axis=1)
    A2 = np.fft.fft(b2[: nseg * nf].reshape(nseg, nf), axis=1)
    S = (A2 * np.conj(A1)).sum(axis=0)
    f = np.fft.fftfreq(nf, 1.0 / fs)
    w = np.abs(S) ** 2                                     # ~ SNR weighting of each bin's phase
    use = w > np.max(w) * 0.01
    ph0 = np.angle(S[use].sum())
    ph = np.angle(S[use] * np.exp(-1j * ph0))
    ww, ff = w[use], f[use]
    fm = np.sum(ww * ff) / np.sum(ww)
    den = np.sum(ww * (ff - fm) ** 2)
    if den <= 0:
        return None
    slope = np.sum(ww * (ff - fm) * ph) / den              # rad/Hz = -2 pi delta
    delta = -slope / (2 * np.pi)
    # quality: residual phase scatter -> delay standard deviation
    res = ph - slope * (ff - fm)
    res -= np.sum(ww * res) / np.sum(ww)
    sig_ph = math.sqrt(np.sum(ww * res ** 2) / np.sum(ww))
    sig_delay = sig_ph / (2 * np.pi * math.sqrt(den / np.sum(ww)) * math.sqrt(use.sum()))
    return {"lag_s": lag / fs + float(delta), "cfo_hz": df, "rho": rho, "sigma_s": float(sig_delay),
            "peak": peak}


def _overlap(x1, x2, lag):
    """Aligned parts: x2[n + lag] with x1[n]."""
    if lag >= 0:
        n = min(len(x1), len(x2) - lag)
        return x1[:n], x2[lag:lag + n]
    n = min(len(x1) + lag, len(x2))
    return x1[-lag:-lag + n], x2[:n]
