"""
Unit tests for the DoA math, the DSP chain, calibration and the stream aligner.
Run:  .venv\\Scripts\\python -m pytest -q
"""

import ctypes
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from doa_app import sdrplay_api as sa                      # noqa: E402
from doa_app.calibration import Calibrator                 # noqa: E402
from doa_app.config import Config                          # noqa: E402
from doa_app.doa import (DoAEstimator, angle_to_phase,     # noqa: E402
                         phase_to_angle, spatial_spectrum)
from doa_app.dsp import analyze_block                      # noqa: E402
from doa_app.sources.aligner import PairAligner, RingBuffer2  # noqa: E402

FS = 2e6


def make_cfg(**kw):
    """CW test config (the LoRa tests override signal_bw_hz)."""
    cfg = Config()
    cfg.smoothing = 1.0
    cfg.signal_bw_hz = 2e3
    for k, v in kw.items():
        setattr(cfg, k, v)
    return cfg


def synth_lora(cfg, theta_deg, hw_deg=-121.0, snr_db=10.0, n=65536, f_err=-7300.0, seed=0, on_fraction=1.0):
    """LoRa SF7/BW125 up-chirps with pseudo-random symbol values (per-sample SNR = snr_db)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n) / FS
    bw, ts = 125e3, 128 / 125e3
    sym = np.floor(t / ts).astype(np.int64)
    shift = rng.integers(0, 128, sym.max() + 1)[sym] / 128.0
    frac = (t / ts - sym + shift) % 1.0
    f_inst = cfg.tone_offset_hz + f_err + (frac - 0.5) * bw
    ph = np.cumsum(2 * np.pi * f_inst / FS)
    s = 10 ** (snr_db / 20) * np.exp(1j * ph) * (t < on_fraction * n / FS)
    geo = angle_to_phase(theta_deg, cfg.tx_freq_hz, cfg.spacing_m)
    noise = lambda: (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2)
    a = s + noise()
    b = 1.07 * s * np.exp(1j * (geo + np.radians(hw_deg))) + noise()
    return np.vstack([a, b]).astype(np.complex64)


@pytest.mark.parametrize("theta", [-65, -15, 0, 40, 75])
def test_lora_packets_angle_after_calibration(theta):
    cfg = Config()                     # defaults = LoRa BW125 (150 kHz band, 150 kHz offset)
    cfg.smoothing = 1.0
    assert cfg.signal_bw_hz == 150e3
    cal = Calibrator(cfg, 0.0, duration_s=0)
    for seed in range(12):
        cal.feed(analyze_block(synth_lora(cfg, 0.0, seed=seed), FS, cfg))
    data = cal.finish()
    assert data.phase_offset_deg == pytest.approx(-121.0, abs=1.0)
    est = DoAEstimator(cfg)
    est.set_calibration(np.radians(data.phase_offset_deg), data.amp_ratio)
    res = analyze_block(synth_lora(cfg, theta, seed=50), FS, cfg)
    assert res.valid, res.reason
    # band centre found despite the flat chirp spectrum and the crystal error
    assert res.peak_freq_hz == pytest.approx(cfg.tone_offset_hz - 7300.0, abs=6e3)
    out = est.update(res)
    assert out["angle_deg"] == pytest.approx(theta, abs=1.5)


def test_lora_packet_gating_partial_block():
    cfg = Config()
    res = analyze_block(synth_lora(cfg, 20, on_fraction=0.4), FS, cfg)
    assert res.valid
    assert 0 < res.n_valid_segments < res.n_segments
    expected = angle_to_phase(20, cfg.tx_freq_hz, cfg.spacing_m) + np.radians(-121.0)
    assert abs(np.degrees(np.angle(np.exp(1j * (res.dphi_rad - expected))))) < 2.0


def synth(cfg, theta_deg, hw_deg=73.0, snr_db=20.0, n=65536, gain_b=0.9, f_err=1234.0, seed=0, burst=None):
    rng = np.random.default_rng(seed)
    t = np.arange(n) / FS
    f = cfg.tone_offset_hz + f_err
    s = 10 ** (snr_db / 20) * np.exp(1j * (2 * np.pi * f * t + 0.3))
    if burst is not None:
        s = s * burst(t)
    geo = angle_to_phase(theta_deg, cfg.tx_freq_hz, cfg.spacing_m)
    noise = lambda: (rng.standard_normal(n) + 1j * rng.standard_normal(n)) / np.sqrt(2)
    a = s + noise()
    b = gain_b * s * np.exp(1j * (geo + np.radians(hw_deg))) + noise()
    return np.vstack([a, b]).astype(np.complex64)


# ----------------------------------------------------------------- math
@pytest.mark.parametrize("theta", [-80, -45, -10, 0, 7.5, 30, 60, 85])
def test_phase_angle_roundtrip(theta):
    cfg = make_cfg()
    ph = angle_to_phase(theta, cfg.tx_freq_hz, cfg.spacing_m)
    ang, clipped = phase_to_angle(ph, cfg.tx_freq_hz, cfg.spacing_m)
    assert not clipped
    assert ang == pytest.approx(theta, abs=1e-9)


def test_half_wavelength_gives_pi_sin_theta():
    cfg = make_cfg()
    assert cfg.spacing_m == pytest.approx(299_792_458.0 / cfg.tx_freq_hz / 2)
    assert angle_to_phase(90, cfg.tx_freq_hz, cfg.spacing_m) == pytest.approx(np.pi)
    assert angle_to_phase(30, cfg.tx_freq_hz, cfg.spacing_m) == pytest.approx(np.pi * 0.5)


# ----------------------------------------------------------------- dsp
@pytest.mark.parametrize("theta", [-60, -20, 0, 25, 70])
def test_dsp_measures_geometric_plus_hw_phase(theta):
    cfg = make_cfg()
    res = analyze_block(synth(cfg, theta), FS, cfg)
    assert res.valid, res.reason
    expected = angle_to_phase(theta, cfg.tx_freq_hz, cfg.spacing_m) + np.radians(73.0)
    err = np.angle(np.exp(1j * (res.dphi_rad - expected)))
    assert abs(np.degrees(err)) < 1.0
    assert res.coherence > 0.95
    assert res.amp_ratio == pytest.approx(0.9, rel=0.05)
    assert res.peak_freq_hz == pytest.approx(cfg.tone_offset_hz + 1234.0, abs=FS / cfg.fft_size)


def test_dsp_rejects_noise_only():
    cfg = make_cfg()
    res = analyze_block(synth(cfg, 0, snr_db=-60), FS, cfg)
    assert not res.valid


def test_dsp_burst_gating_uses_only_on_segments():
    cfg = make_cfg()
    # signal present only in the first 30 % of the block
    x = synth(cfg, 40, burst=lambda t: (t < 0.3 * 65536 / FS).astype(float))
    res = analyze_block(x, FS, cfg)
    assert res.valid
    assert 0 < res.n_valid_segments < res.n_segments
    expected = angle_to_phase(40, cfg.tx_freq_hz, cfg.spacing_m) + np.radians(73.0)
    assert abs(np.degrees(np.angle(np.exp(1j * (res.dphi_rad - expected))))) < 2.0


# ----------------------------------------------------------------- calibration
def _calibrate(cfg, ref=0.0, hw=73.0):
    cal = Calibrator(cfg, ref, duration_s=0)
    for seed in range(12):
        cal.feed(analyze_block(synth(cfg, ref, hw_deg=hw, seed=seed), FS, cfg))
    return cal.finish()


@pytest.mark.parametrize("ref", [0.0, 30.0])
def test_calibration_recovers_angles(ref):
    cfg = make_cfg()
    data = _calibrate(cfg, ref)
    assert data.phase_offset_deg == pytest.approx(73.0, abs=1.0)
    est = DoAEstimator(cfg)
    est.set_calibration(np.radians(data.phase_offset_deg), data.amp_ratio)
    for theta in (-70, -30, 0, 15, 45, 75):
        out = est.update(analyze_block(synth(cfg, theta, seed=100 + theta), FS, cfg))
        est.reset()
        assert out["angle_deg"] == pytest.approx(theta, abs=1.5)
        assert out["music_peak_deg"] == pytest.approx(theta, abs=1.5)


def test_invert_angle():
    cfg = make_cfg(invert_angle=True)
    data = _calibrate(cfg)
    est = DoAEstimator(cfg)
    est.set_calibration(np.radians(data.phase_offset_deg), data.amp_ratio)
    out = est.update(analyze_block(synth(cfg, 35), FS, cfg))
    assert out["angle_deg"] == pytest.approx(-35, abs=1.5)


def test_uncalibrated_is_biased():
    """Shows WHY calibration is needed: a 73 deg hardware offset gives a wrong angle."""
    cfg = make_cfg()
    est = DoAEstimator(cfg)
    out = est.update(analyze_block(synth(cfg, 0), FS, cfg))
    assert abs(out["angle_deg"]) > 20


def test_spatial_spectrum_peak():
    cfg = make_cfg()
    ph = angle_to_phase(-25, cfg.tx_freq_hz, cfg.spacing_m)
    r12 = np.exp(1j * ph)
    th, bart, music = spatial_spectrum(1.01, 1.01, r12, cfg.tx_freq_hz, cfg.spacing_m)
    assert th[np.argmax(music)] == pytest.approx(-25, abs=0.6)
    assert th[np.argmax(bart)] == pytest.approx(-25, abs=3)


# ----------------------------------------------------------------- aligner
def test_aligner_pairs_by_sample_number_with_wrap():
    ring = RingBuffer2(100000)
    al = PairAligner(ring)
    total = 20000
    start = (1 << 32) - 7000                    # counter wraps in the middle
    a = np.arange(total).astype(np.complex64)
    b = (np.arange(total) + 1j * np.arange(total)).astype(np.complex64)
    # A in blocks of 1500, B in blocks of 2300 and B starts 120 samples later
    for i in range(0, total, 1500):
        al.push(0, (start + i) % (1 << 32), a[i:i + 1500])
    for i in range(120, total, 2300):
        al.push(1, (start + i) % (1 << 32), b[i:i + 2300])
    n = ring.filled
    assert n == total - 120
    x = ring.latest(n)
    assert np.array_equal(x[0].real, x[1].real)  # same sample index in both channels
    assert al.stats["dropped"] == 120


# ----------------------------------------------------------------- front/back candidates
def test_angle_candidates_and_their_phase_is_identical():
    from doa_app.doa import angle_candidates, number_of_candidates
    cfg = make_cfg()
    assert angle_candidates(30) == (30, 150)
    assert angle_candidates(-30) == (-30, -150)
    assert angle_candidates(0) == (0, 180)
    assert angle_candidates(90) == (90, 90)
    # both candidates produce exactly the same measured phase difference
    for th in (-70, -20, 0, 35, 80):
        f, b = angle_candidates(th)
        assert angle_to_phase(f, cfg.tx_freq_hz, cfg.spacing_m) == pytest.approx(
            angle_to_phase(b, cfg.tx_freq_hz, cfg.spacing_m), abs=1e-9)
    assert number_of_candidates(cfg.spacing_m, cfg.tx_freq_hz) == 1       # lambda/2: no grating lobes
    assert number_of_candidates(0.165, cfg.tx_freq_hz) == 1
    assert number_of_candidates(0.40, cfg.tx_freq_hz) > 1                 # d > lambda/2: ambiguous


# ----------------------------------------------------------------- packet level (robust)
from doa_app.doa import PacketTracker, robust_circular_mean  # noqa: E402


def test_robust_circular_mean_rejects_outliers_and_wraps():
    good = np.radians([170, 175, -178, 178, 172])          # around 175 deg (crosses +/-180)
    bad = np.radians([20, -90])                             # "someone walked past"
    z = np.exp(1j * np.concatenate([good, bad]))
    ph, std, keep = robust_circular_mean(z, None, outlier_deg=40)
    assert keep.tolist() == [True] * 5 + [False] * 2
    assert np.degrees(np.angle(np.exp(1j * (ph - np.radians(175.4))))) == pytest.approx(0, abs=1.0)
    assert std < 6


def _packet_stream(cfg, theta, hw_deg=73.0, n_packets=6, blocks_per_packet=4, disturbed=(), seed=0,
                   offsets=None):
    """Feed blocks to a PacketTracker: packets separated by gaps of noise-only blocks."""
    rng = np.random.default_rng(seed)
    tr = PacketTracker(cfg)
    packets = []
    t = 0.0
    dt = cfg.block_samples / FS
    for k in range(n_packets):
        extra = rng.uniform(60, 150) * rng.choice([-1, 1]) if k in disturbed else 0.0
        if offsets is not None:
            extra = offsets[k]
        for b in range(blocks_per_packet):
            x = synth(cfg, theta, hw_deg=hw_deg + extra, n=cfg.block_samples, seed=seed * 100 + k * 10 + b)
            p = tr.feed(analyze_block(x, FS, cfg), t)
            packets += [p] if p else []
            t += dt
        for b in range(int(0.5 / dt)):                     # 0.5 s of silence between packets
            x = synth(cfg, theta, snr_db=-80, n=cfg.block_samples, seed=999 + k * 10 + b)
            p = tr.feed(analyze_block(x, FS, cfg), t)
            packets += [p] if p else []
            t += dt
    return packets


def test_packet_tracker_groups_blocks():
    cfg = make_cfg(block_samples=16384)
    pk = _packet_stream(cfg, 10, n_packets=5)
    assert len(pk) == 5
    assert all(p.n_blocks == 4 for p in pk)


def test_packet_calibration_and_estimate_reject_disturbed_packets():
    cfg = make_cfg(block_samples=16384, avg_packets=6, calibration_packets=6)
    # calibration at 0 deg with 2 of 6 packets disturbed by "people walking past"
    cal = Calibrator.for_packets(cfg, 0.0)
    for p in _packet_stream(cfg, 0.0, n_packets=6, disturbed=(1, 4), seed=1):
        cal.feed_packet(p)
    assert cal.done
    data = cal.finish()
    assert cal.n_outliers == 2
    assert data.phase_offset_deg == pytest.approx(73.0, abs=1.5)
    # measurement at +35 deg, again with 2 disturbed packets
    est = DoAEstimator(cfg)
    est.set_calibration(np.radians(data.phase_offset_deg), data.amp_ratio)
    out = None
    for p in _packet_stream(cfg, 35.0, n_packets=6, disturbed=(0, 3), seed=2):
        out = est.update_packet(p)
    assert out["n_used"] == 4 and out["n_window"] == 6
    assert out["angle_deg"] == pytest.approx(35.0, abs=1.5)
    assert out["spread_deg"] < 3


def test_packet_calibration_rejected_when_phase_is_random():
    cfg = make_cfg(block_samples=16384, calibration_packets=6)
    cal = Calibrator.for_packets(cfg, 0.0)
    # every packet has a different phase (like the measurement with students walking around)
    for p in _packet_stream(cfg, 0.0, n_packets=6, offsets=[0, 60, 120, 180, 240, 300], seed=3):
        cal.feed_packet(p)
    with pytest.raises(RuntimeError, match="REJECTED"):
        cal.finish()


# ----------------------------------------------------------------- ctypes layout
def test_struct_layout_matches_msvc_rules():
    """Sizes computed by hand from the v3.15 header with x64 MSVC alignment."""
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("64-bit only")
    assert ctypes.sizeof(sa.DeviceT) == 96
    assert sa.DeviceT.rspDuoSampleFreq.offset == 80
    assert ctypes.sizeof(sa.GainT) == 24
    assert ctypes.sizeof(sa.TunerParamsT) == 72
    assert sa.TunerParamsT.rfFreq.offset == 40
    assert sa.DevParamsT.fsFreq.offset == 8
    assert sa.StreamCbParamsT.numSamples.offset == 16
