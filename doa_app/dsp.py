"""
Signal processing: from two aligned IQ streams to a phase difference.

Processing chain for every block of N samples (per channel)
-----------------------------------------------------------
1. Split the block into M segments of ``fft_size`` samples, apply a Hann window
   and FFT each segment (Welch-style cross-spectral estimation).
2. Locate the transmitter: the strongest bin of the summed power spectrum
   inside +/- ``search_span_hz`` around the expected tone offset. (The LilyGO
   crystal can be off by several kHz at 868 MHz, so we search instead of assume.)
3. Noise floor = median power of the neighbouring bins (signal bins excluded).
4. Gating: only segments whose in-band SNR exceeds ``min_snr_db`` are used.
   This rejects the "off" periods of the beacon and interference bursts.
5. Cross-spectrum over the signal band:
        R12 = sum_k X2[k] * conj(X1[k])     (channel B relative to channel A)
        R11 = sum_k |X1[k]|^2 ,  R22 = sum_k |X2[k]|^2
   The narrow-band array model gives  X2 = g * exp(j*dphi) * X1 + noise, so
        dphi = arg(R12)                      <- measured phase difference
        coherence = |R12| / sqrt(R11*R22)    <- quality (1 = one clean source)
   Working on the band-limited cross-spectrum is equivalent to band-pass filtering
   both channels and then correlating them, but it rejects everything outside the
   signal band (noise, other ISM users) and handles CW and LoRa chirps alike.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class BlockResult:
    valid: bool
    freqs_raw: np.ndarray               # baseband frequency axis (Hz), natural FFT order
    pow_a: np.ndarray                   # channel A mean power spectrum (linear, natural order)
    pow_b: np.ndarray                   # channel B mean power spectrum (linear, natural order)
    peak_freq_hz: float = 0.0           # baseband frequency of the detected tone
    snr_db: float = -np.inf
    r11: float = 0.0
    r22: float = 0.0
    r12: complex = 0j
    coherence: float = 0.0
    dphi_rad: float = 0.0               # raw (uncalibrated) phase difference B-A
    amp_ratio: float = 1.0              # |B|/|A|
    n_valid_segments: int = 0
    n_segments: int = 0
    segment_phasors: np.ndarray = field(default_factory=lambda: np.zeros(0, complex))
    reason: str = ""

    # Display helpers (computed only when the GUI asks for them) -----------
    @property
    def freqs(self) -> np.ndarray:
        """Frequency axis in ascending order (fftshifted)."""
        return np.fft.fftshift(self.freqs_raw)

    @property
    def spec_a_db(self) -> np.ndarray:
        return 10 * np.log10(np.fft.fftshift(self.pow_a) + 1e-20)

    @property
    def spec_b_db(self) -> np.ndarray:
        return 10 * np.log10(np.fft.fftshift(self.pow_b) + 1e-20)


_win_cache: dict[int, tuple[np.ndarray, float]] = {}


def _window(n: int):
    if n not in _win_cache:
        w = np.hanning(n).astype(np.float32)
        _win_cache[n] = (w, float(np.sum(w)) ** 2)
    return _win_cache[n]


_freq_cache: dict[tuple[int, float], np.ndarray] = {}


def _freqs(nfft: int, fs: float) -> np.ndarray:
    key = (nfft, fs)
    if key not in _freq_cache:
        _freq_cache[key] = np.fft.fftfreq(nfft, 1.0 / fs)
    return _freq_cache[key]


def analyze_block(x: np.ndarray, fs: float, cfg) -> BlockResult:
    """
    x: complex array of shape (2, N). Returns the cross-spectral estimate.

    Works in natural FFT bin order (no fftshift); the shifted spectra for the GUI are
    produced lazily by BlockResult only when they are displayed.
    """
    nfft = int(cfg.fft_size)
    m = x.shape[1] // nfft
    if m < 1:
        raise ValueError("block shorter than fft_size")
    w, wnorm = _window(nfft)
    seg = x[:, : m * nfft].reshape(2, m, nfft) * w
    X = np.fft.fft(seg, axis=-1)                                     # (2, m, nfft)
    freqs = _freqs(nfft, fs)
    bin_hz = fs / nfft

    pa = X[0].real ** 2 + X[0].imag ** 2                             # (m, nfft)
    pb = X[1].real ** 2 + X[1].imag ** 2
    psum = pa + pb
    pavg = psum.mean(axis=0)

    res = BlockResult(False, freqs, pa.mean(axis=0) / wnorm, pb.mean(axis=0) / wnorm, n_segments=m)

    # ---- 2. find the transmitter tone ---------------------------------- #
    search = np.abs(freqs - cfg.tone_offset_hz) <= cfg.search_span_hz
    if not np.any(search):
        res.reason = "search window outside the sampled band"
        return res
    idx = np.flatnonzero(search)
    half_bw_bins = max(2, int(np.ceil(cfg.signal_bw_hz / 2 / bin_hz)))
    if half_bw_bins <= 4:
        # narrow-band (CW): the strongest bin is the carrier
        k0 = idx[np.argmax(pavg[idx])]
    else:
        # wide-band (LoRa chirps, flat ~125 kHz spectrum): the strongest single bin is
        # random inside the band, so find the centre of the window of width signal_bw
        # that holds the most energy (circular sliding-window sum via cumsum).
        h = half_bw_bins
        ext = np.concatenate([pavg[-h:], pavg, pavg[:h + 1]])
        cs = np.concatenate([[0.0], np.cumsum(ext)])
        k = idx
        energy = cs[k + 2 * h + 1] - cs[k]
        k0 = idx[np.argmax(energy)]
    res.peak_freq_hz = float(freqs[k0])

    # ---- 3. noise floor ------------------------------------------------- #
    band = (k0 + np.arange(-half_bw_bins, half_bw_bins + 1)) % nfft
    guard_hz = (half_bw_bins + 3 + max(1, half_bw_bins // 5)) * bin_hz   # skip the signal's skirts
    df = np.abs(freqs - freqs[k0])
    neigh = (df > guard_hz) & (np.abs(freqs - cfg.tone_offset_hz) <= cfg.search_span_hz + 2 * cfg.signal_bw_hz + 50e3)
    if np.count_nonzero(neigh) < 16:
        neigh = df > guard_hz
    noise_per_bin = float(np.median(pavg[neigh]))
    if noise_per_bin <= 0:
        noise_per_bin = 1e-20

    # ---- 4. per-segment SNR gating -------------------------------------- #
    seg_band_pow = psum[:, band].sum(axis=1)                          # (m,)
    noise_band = noise_per_bin * len(band)
    seg_snr = 10 * np.log10(np.maximum(seg_band_pow - noise_band, 1e-30) / noise_band)
    good = seg_snr >= cfg.min_snr_db
    res.n_valid_segments = int(np.count_nonzero(good))
    if res.n_valid_segments == 0:
        res.snr_db = float(np.max(seg_snr))
        res.reason = f"no signal above {cfg.min_snr_db:.0f} dB SNR"
        return res
    res.snr_db = float(np.mean(seg_snr[good]))

    # ---- 5. cross-spectrum over the signal band ------------------------- #
    Xa = X[0][good][:, band]
    Xb = X[1][good][:, band]
    cross = Xb * np.conj(Xa)                                          # (mv, nb)
    per_seg = cross.sum(axis=1)
    r12 = complex(per_seg.sum())
    r11 = float(np.sum(np.abs(Xa) ** 2))
    r22 = float(np.sum(np.abs(Xb) ** 2))

    res.r11, res.r22, res.r12 = r11, r22, r12
    res.coherence = float(abs(r12) / np.sqrt(r11 * r22)) if r11 > 0 and r22 > 0 else 0.0
    res.dphi_rad = float(np.angle(r12))
    res.amp_ratio = float(np.sqrt(r22 / r11)) if r11 > 0 else 1.0
    nrm = np.sqrt((np.abs(Xa) ** 2).sum(axis=1) * (np.abs(Xb) ** 2).sum(axis=1))
    res.segment_phasors = per_seg / np.maximum(nrm, 1e-30)
    if res.coherence < cfg.min_coherence:
        res.reason = f"low coherence {res.coherence:.2f} (multipath / interference?)"
        return res
    res.valid = True
    return res
