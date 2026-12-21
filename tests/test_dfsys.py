"""
Tests of the two-station AoA + TDoA localisation system (dfsys/).

Signal-processing blocks are tested against exact references; the end-to-end test runs
the simulated world (hidden phase offsets that drift, independent clocks with ppm errors,
LO frequency errors, noise) through the real station code and the real laptop code.
"""

import json
import math
import os
import sys
import urllib.request

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dfsys import config as dfc, sim                       # noqa: E402
from dfsys.central import Central, make_server             # noqa: E402
from dfsys.dsp import Channelizer, fine_delay, pack_iq, unpack_iq   # noqa: E402
from dfsys.fusion import localize                          # noqa: E402
from dfsys.station import Station, receiver_config         # noqa: E402
from doa_app.sources.aligner import PairAligner, RingBuffer2   # noqa: E402


def _cfg():
    cfg = dfc.load("__none__.json")
    cfg["token"] = "k"
    return cfg


def test_geo_and_config():
    fr = dfc.LocalFrame(30.0, 31.0)
    e, n = fr.to_en(30.001, 31.001)
    assert n == pytest.approx(111.3, abs=0.2) and e == pytest.approx(96.4, abs=0.3)
    assert fr.to_ll(e, n) == pytest.approx((30.001, 31.001))
    assert dfc.bearing_deg((0, 0), (1, 1)) == pytest.approx(45)
    assert dfc.bearing_deg((0, 0), (-1, 0)) == pytest.approx(270)
    cfg = _cfg()
    assert dfc.validate(cfg) == []
    cfg["target"]["freq_hz"] = cfg["beacons"][0]["freq_hz"] + 50e3
    assert any("overlap" in e for e in dfc.validate(cfg))
    cfg = _cfg()
    cfg["target"]["freq_hz"] = cfg["center_freq_hz"] + 2e6
    assert any("outside" in e for e in dfc.validate(cfg))


def test_channelizer_index_and_phase():
    fs, off = 2e6, 150e3
    ch = Channelizer(fs, [off, -175e3], 180e3)
    n = 400_000
    start = 1_000_003                                   # not a multiple of 8 on purpose
    t = np.arange(start, start + n)
    tone = np.exp(2j * np.pi * (off + 2e3) * t / fs + 0.7j)
    x = np.vstack([tone, tone * np.exp(0.5j)]).astype(np.complex64)
    outs = []
    for k in range(0, n, 70_001):
        outs += ch.push(x[:, k:k + 70_001], start + k)
    o0, chans = outs[0]
    y = np.concatenate([c[0] for _, c in outs], axis=1)
    # output index i <-> input index 8 i; the tone must appear as (tone * e^-j2pi off_bin t)
    idx = (o0 + np.arange(y.shape[1])) * 8
    ref = np.exp(2j * np.pi * (off + 2e3) * idx / fs + 0.7j) * np.exp(-2j * np.pi * ch.offsets[0] * idx / fs)
    err = np.abs(y[0] - ref)
    assert np.max(err[100:-100]) < 0.02
    assert np.allclose(np.angle(np.mean(y[1] * np.conj(y[0]))), 0.5, atol=1e-3)
    # the other channel (-175 kHz) must not see the tone
    other = np.concatenate([c[1] for _, c in outs], axis=1)
    assert np.mean(np.abs(other) ** 2) < 1e-4


def test_fine_delay_recovers_fractional_delay_and_cfo():
    fs = 250e3
    tx = sim.FSKTx("x", (0, 0), 0, period_s=1.0, t0=0.001, seed=4)
    t = np.arange(6000) / fs
    rng = np.random.default_rng(1)
    for delay, cfo in ((3.3e-6, 1234.0), (-17.81e-6, -2200.0)):
        x1 = tx.emit(t) + 0.02 * (rng.standard_normal(6000) + 1j * rng.standard_normal(6000))
        x2 = tx.emit(t - delay) * np.exp(2j * np.pi * cfo * t + 1.1j) \
            + 0.02 * (rng.standard_normal(6000) + 1j * rng.standard_normal(6000))
        r = fine_delay(x1, x2, fs, 4000.0)
        assert r["lag_s"] == pytest.approx(delay, abs=8e-9)          # 8 ns = 2.4 m, at 31 dB SNR
        x2c = tx.emit(t - delay) * np.exp(2j * np.pi * cfo * t + 1.1j)
        assert fine_delay(tx.emit(t), x2c, fs, 4000.0)["lag_s"] == pytest.approx(delay, abs=1.5e-9)  # noise-free
        assert r["cfo_hz"] == pytest.approx(cfo, abs=5)
        assert r["rho"] > 0.8


def test_iq_packing_roundtrip():
    z = (np.random.default_rng(0).standard_normal(500) + 1j).astype(np.complex64)
    s, sc = pack_iq(z)
    assert np.allclose(unpack_iq(s, sc), z, atol=np.max(np.abs(z)) / 20000)


def test_aligner_device_time_survives_dropped_samples():
    ring = RingBuffer2(100_000)
    al = PairAligner(ring)
    a = np.ones(1000, np.complex64)
    al.push(0, (1 << 32) - 500, a)
    al.push(1, (1 << 32) - 500, a)
    al.push(0, 500 + 3000, a)                       # wrapped counter + 3000 lost samples
    al.push(1, 500 + 3000, a)
    assert ring.dev_sample(0) == (1 << 32) - 500
    assert ring.dev_sample(999) == (1 << 32) + 499
    assert ring.dev_sample(1000) == (1 << 32) + 3500


def test_fusion_bearings_tdoa_and_ambiguity():
    st = {1: (-30.0, 0.0), 2: (30.0, 0.0)}
    p = np.array([10.0, 40.0])

    def brg(s):
        return math.degrees(math.atan2(p[0] - s[0], p[1] - s[1])) % 360

    obs = []
    for sid, s in st.items():
        b = brg(s)
        h = 0.0                                          # both arrays face North
        th = b - h
        obs.append({"id": sid, "front_deg": b, "back_deg": (h + 180 - th) % 360, "sigma_deg": 2.0,
                    "front_only": False})
    dd = math.dist(p, st[2]) - math.dist(p, st[1])
    r = localize(st, obs, {"s1": 1, "s2": 2, "dd_m": dd, "sigma_m": 2.0}, radius=150)
    assert math.hypot(r["e"] - p[0], r["n"] - p[1]) < 0.5
    assert r["combo"] == ["front", "front"]
    assert r["ellipse"]["a_m"] > r["ellipse"]["b_m"] > 0
    # Both arrays lie ON the baseline here, so the mirror image (10, -40) fits every
    # measurement equally well (true physical ambiguity): it must be reported as alternative.
    assert any(math.hypot(a["e"] - 10, a["n"] + 40) < 1 for a in r["alternatives"])
    for o in obs:
        o["front_only"] = True
    r2 = localize(st, obs, None, radius=150)            # AoA only, front half-planes only
    assert math.hypot(r2["e"] - p[0], r2["n"] - p[1]) < 0.5 and not r2["alternatives"]
    # tilted arrays + TDoA: the ambiguity is resolved without front_only
    p2 = np.array([-15.0, 55.0])
    obs2, rng = [], np.random.default_rng(0)
    for sid, s, h in ((1, st[1], 30.0), (2, st[2], -40.0)):
        b = math.degrees(math.atan2(p2[0] - s[0], p2[1] - s[1])) % 360
        th = dfc.wrap180(b - h)
        obs2.append({"id": sid, "front_deg": b + rng.normal(0, 1), "back_deg": (h + 180 - th) % 360,
                     "sigma_deg": 2.0, "front_only": False})
    dd2 = math.dist(p2, st[2]) - math.dist(p2, st[1])
    r3 = localize(st, obs2, {"s1": 1, "s2": 2, "dd_m": dd2 + 1.0, "sigma_m": 2.0}, radius=150)
    assert math.hypot(r3["e"] - p2[0], r3["n"] - p2[1]) < 4


def test_fusion_rejects_bearings_that_do_not_cross():
    """Station 2 east of station 1, S1 looks north, S2 looks north-east: the rays diverge."""
    st = {1: (-3.0, 0.0), 2: (3.0, 0.0)}
    obs = [{"id": 1, "front_deg": 0.0, "back_deg": 180.0, "sigma_deg": 3.0, "front_only": True},
           {"id": 2, "front_deg": 55.0, "back_deg": 125.0, "sigma_deg": 3.0, "front_only": True}]
    r = localize(st, obs, None, radius=40)
    assert r is None or (math.hypot(r["e"], r["n"]) < 48 and
                         min(math.dist((r["e"], r["n"]), s) for s in st.values()) >= 1.0)


def _run_world(seconds, shared_clock=False, seed=3, target_en=(12.0, 38.0)):
    cfg = _cfg()
    fr = dfc.LocalFrame.for_config(cfg)
    world, target = sim.demo_world(cfg, fr, target_en=target_en, shared_clock=shared_clock, seed=seed)
    clk = {"t": 0.0}
    clock = lambda: clk["t"]                              # noqa: E731
    central = Central(cfg, clock=clock, log_csv=False)
    lat, lon = fr.to_ll(*target.pos)
    central.cfg["truth"] = {"enabled": True, "lat": lat, "lon": lon}
    srcs, sts = [], []
    for s in world.stations:
        src = sim.SimSource(receiver_config(cfg), world, s, realtime=False)
        src.start()
        srcs.append(src)
        sts.append(Station(s.id, cfg, src, clock=clock))
    chunk = 4096 * 25
    for _ in range(int(seconds / (chunk / 2e6))):
        clk["t"] += chunk / 2e6
        for src, st in zip(srcs, sts):
            src.step(chunk)
            st.process()
        for st in sts:
            central.ingest({"meas": st.take_outbox(), "status": st.status(), "sent_at": clock()})
    central.command("stage", "tracking")
    return central, world, target


def test_end_to_end_localisation_with_simulated_hardware():
    central, world, target = _run_world(14)
    snap = central.snapshot()
    assert snap["ready"], snap["problems"]
    # clock model: relative rate of the two simulated RSPduo clocks
    s1, s2 = world.stations
    assert snap["timing"]["ppm"] == pytest.approx(s2.ppm - s1.ppm, abs=0.05)
    assert snap["timing"]["sigma_ns"] < 20
    # hardware delay between the tuners found from the beacon
    for st, truth in zip(snap["stations"], world.stations):
        assert st["cal"]["delay_ns"] == pytest.approx(truth.ab_delay * 1e9, abs=8)
        tb = dfc.bearing_deg((st["e"], st["n"]), tuple(target.pos))
        assert abs(dfc.wrap180(st["bearing"]["front"] - tb)) < 3.0
    f = snap["fused"]
    assert f is not None and "TDoA" in f["method"]
    assert f["truth_err_m"] < 5.0
    assert abs(f["truth_dd_err_m"]) < 6.0
    assert central.counts["rejected_pairs"] <= 1


def test_target_channel_calibration_removes_a_frequency_dependent_offset():
    """Receiver adds a different phase at the target frequency than at the beacon frequency:
    the colocated calibration (target next to the beacon) must remove it."""
    cfg = _cfg()
    c = Central(cfg, clock=lambda: 100.0, log_csv=False)
    b = c.beacons["beacon:0"]
    for sid in (1, 2):
        alpha = c._array_angle(sid, b["pos"])
        geo_b = c._kd(sid, b["freq_hz"]) * math.sin(math.radians(alpha))
        geo_t = c._kd(sid, cfg["target"]["freq_hz"]) * math.sin(math.radians(alpha))
        hw, extra = 1.0 + sid, -1.2 * sid                      # hidden offset + frequency-dependent extra
        for k in range(6):
            c._beacon_phase({"station": sid, "channel": "beacon:0", "t": 95 + k, "dphi": geo_b + hw,
                             "slope": 3e-7, "coh": 0.99, "snr_db": 30})
        for k in range(10):
            c._target_phase({"station": sid, "channel": "target", "t": 95 + k * 0.5, "dphi": geo_t + hw + extra,
                             "freq_hz": cfg["target"]["freq_hz"], "coh": 0.99, "snr_db": 30})
    assert "calibrated" in c.command("calibrate_target")
    for sid in (1, 2):
        alpha = c._array_angle(sid, b["pos"])
        geo_t = c._kd(sid, cfg["target"]["freq_hz"]) * math.sin(math.radians(alpha))
        c._target_phase({"station": sid, "channel": "target", "t": 100.0, "dphi": geo_t + 1.0 + sid - 1.2 * sid,
                         "freq_hz": cfg["target"]["freq_hz"], "coh": 0.99, "snr_db": 30})
        br = c.bearing(sid, 100.0)
        assert abs(dfc.wrap180(br["front"] - dfc.bearing_deg(c.st_pos[sid], b["pos"]))) < 0.5


def test_station_restart_resets_its_calibration():
    cfg = _cfg()
    c = Central(cfg, clock=lambda: 100.0, log_csv=False)
    c.ingest({"status": {"station": 1, "session": "a", "counts": {}}, "sent_at": 100.0})
    c.phase[1].append({"t": 99, "ch": "beacon:0", "f": 869.85e6, "dphi": 0, "slope": 0, "phi0": 0, "snr": 20})
    c.ingest({"status": {"station": 1, "session": "b", "counts": {}}, "sent_at": 100.0})
    assert len(c.phase[1]) == 0
    assert any("restarted" in e for e in c.events)


def test_http_api(tmp_path):
    cfg = _cfg()
    central = Central(cfg, log_csv=False)
    httpd, token = make_server(central, host="127.0.0.1", port=0)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        def req(path, body=None, key=token):
            r = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                       headers={"X-DoA-Key": key, "Content-Type": "application/json"},
                                       method="POST" if body is not None else "GET")
            with urllib.request.urlopen(r, timeout=10) as resp:
                return json.loads(resp.read())

        with urllib.request.urlopen(base + "/", timeout=10) as r:
            assert b"DF Localization" in r.read()
        with pytest.raises(urllib.error.HTTPError):
            req("/api/state", key="bad")
        sc = req("/api/station_config?id=2")
        assert sc["station_id"] == 2 and "token" not in sc
        assert req("/api/station", {"status": {"station": 2, "session": "x", "counts": {}}})["ok"]
        st = req("/api/state")
        assert st["stations"][1]["online"] is True and st["stage"] == "calibration"
        assert "tracking" in req("/api/cmd", {"cmd": "stage", "value": "tracking"})["message"]
        bad = dict(cfg)
        bad["target"] = {"name": "T", "freq_hz": cfg["beacons"][0]["freq_hz"]}
        with pytest.raises(urllib.error.HTTPError):
            req("/api/config", bad)
    finally:
        httpd.shutdown()
