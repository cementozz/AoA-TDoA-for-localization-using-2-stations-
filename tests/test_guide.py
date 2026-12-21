"""
Tests of the guided accuracy test (doa_app/guide.py) with the simulator:
the guide must calibrate at 0, measure each angle, check 0 at the end, write the CSV
files, and ask for a re-calibration when the receiver is restarted mid-test.
"""

import csv
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from doa_app import remote                                  # noqa: E402
from doa_app.engine import DoAEngine                        # noqa: E402
from doa_app.guide import TestGuide, guide_handlers, make_plan, position_hint   # noqa: E402

from test_remote import Client, _cfg, isolated_cal          # noqa: E402,F401


def _run_until(guide, pred, timeout):
    t0 = time.time()
    while time.time() - t0 < timeout:
        guide.update()
        if pred(guide.state()):
            return guide.state()
        time.sleep(0.05)
    raise AssertionError(f"timeout, guide state: {guide.state()}")


def _calibrate(g, tries=3):
    """Press 'It's in place' at 0 and wait; a rejected calibration (possible right after Start,
    like on real hardware) sends the guide back to MOVE with a 'failed' note -> try again."""
    for _ in range(tries):
        g.next()
        assert g.state()["phase"] == "calibrating"
        st = _run_until(g, lambda s: s["phase"] == "move", 60)
        if "failed" not in (st["note"] or ""):
            return st
    raise AssertionError(st["note"])


def test_plan_and_positions():
    p = make_plan(15, 60)
    assert [s["angle"] for s in p] == [0, 15, 30, 45, 60, -15, -30, -45, -60, 0]
    assert p[0]["kind"] == "calibrate" and p[-1]["kind"] == "check"
    w = position_hint(30, 2.0)
    assert w["forward_m"] == pytest.approx(1.73, abs=0.01) and w["side_m"] == pytest.approx(1.0)
    assert position_hint(-30, 2.0)["side_m"] < 0                       # ANT 1 side


def test_guide_full_run_with_simulator(isolated_cal, tmp_path):
    cfg = _cfg()
    eng = DoAEngine(cfg)
    g = TestGuide(eng, cfg, out_dir=str(tmp_path))
    g.start({"step_deg": 30, "max_deg": 30, "packets": 4, "settle_s": 0, "label": "unit test"})
    st = g.state()
    assert st["phase"] == "start_rx" and st["action"] == "start" and st["n_steps"] == 4
    with pytest.raises(RuntimeError):
        g.next()                                     # Start first
    eng.start(threaded=True)
    try:
        st = _run_until(g, lambda s: s["phase"] == "move", 5)
        assert st["target_deg"] == 0 and st["kind"] == "calibrate" and "MOVE" in st["title"]
        g.next()
        assert g.state()["phase"] == "calibrating"
        with pytest.raises(RuntimeError):
            g.next()                                 # not while waiting
        st = _run_until(g, lambda s: s["phase"] == "move", 60)
        if "failed" in (st["note"] or ""):
            _calibrate(g)
        for target in (30.0, -30.0, 0.0):
            st = _run_until(g, lambda s: s["phase"] == "move", 60)
            assert st["target_deg"] == target, st
            g.next()                                 # simulator moves to target by itself
            assert cfg.sim_angle_deg == target
            st = _run_until(g, lambda s: s["phase"] in ("measure", "move", "done"), 10)
        st = _run_until(g, lambda s: s["phase"] == "done", 60)
        assert st["active"] is False and st["action"] == "done"
        meas = [r for r in st["results"] if r["kind"] in ("measure", "check")]
        assert [r["true_deg"] for r in meas] == [30, -30, 0]
        for r in meas:
            assert abs(r["error_deg"]) < 4.0, r
            assert r["n"] == 4
        assert st["summary"]["rms_deg"] < 4.0 and abs(st["summary"]["drift_deg"]) < 4.0
        json.dumps(remote._clean(st), allow_nan=False)
        with open(st["file"]) as f:
            rows = list(csv.reader(f))
        assert "label=unit test" in rows[0]
        assert rows[1][0] == "step" and len(rows) == 2 + 4          # calibrate + 3 measurements
        with open(st["file"].replace(".csv", "_packets.csv")) as f:
            assert len(list(csv.reader(f))) == 1 + 3 * 4
        # redo the last step after finishing
        g.redo()
        st = g.state()
        assert st["active"] and st["phase"] == "move" and st["target_deg"] == 0 and st["kind"] == "check"
        g.stop()
        assert g.state()["phase"] == "off"
    finally:
        if eng.running:
            eng.stop()


def test_restart_mid_test_asks_for_recalibration(isolated_cal, tmp_path):
    cfg = _cfg()
    eng = DoAEngine(cfg)
    g = TestGuide(eng, cfg, out_dir=str(tmp_path))
    eng.start(threaded=True)
    try:
        g.start({"step_deg": 30, "max_deg": 60, "packets": 3, "settle_s": 0})
        st = _calibrate(g)                                           # calibrate at 0
        assert st["target_deg"] == 30 and not st["recal"]
        eng.stop()
        st = _run_until(g, lambda s: s["phase"] == "start_rx", 5)
        assert st["recal"] is True
        eng.start(threaded=True)
        st = _run_until(g, lambda s: s["phase"] == "move", 5)
        assert st["recal"] and st["target_deg"] == 0 and "Re-calibration" in st["detail"]
        with pytest.raises(RuntimeError):
            g.skip()
        st = _calibrate(g)
        assert not st["recal"] and st["target_deg"] == 30 and st["step"] == 2   # back to the same step
        assert [r["kind"] for r in st["results"]] == ["calibrate", "recalibrate"]
        g.skip()
        assert g.state()["target_deg"] == 60
        g.stop()
    finally:
        if eng.running:
            eng.stop()


def test_guide_over_http(isolated_cal, tmp_path):
    cfg = _cfg()
    eng = DoAEngine(cfg)
    g = TestGuide(eng, cfg, out_dir=str(tmp_path))
    handlers = remote.engine_handlers(eng, cfg)
    handlers.update(guide_handlers(g))
    srv = remote.RemoteServer(cfg, remote.state_with_guide(eng, g), handlers, host="127.0.0.1").start()
    c = Client(srv.port)
    try:
        assert c.state()["guide"]["phase"] == "off"
        r = c.cmd("guide_start", {"step_deg": 15, "max_deg": 45, "packets": 5, "distance_m": 3,
                                  "label": "x" * 500})
        assert r["ok"], r
        st = c.state()["guide"]
        assert st["phase"] == "start_rx" and st["n_steps"] == 8 and len(st["opts"]["label"]) == 60
        assert c.cmd("guide_next")["ok"] is False                     # receiver is off
        assert c.cmd("start")["ok"]
        assert c.state()["guide"]["phase"] == "move"
        assert c.cmd("guide_next")["ok"]
        assert c.state()["guide"]["phase"] == "calibrating"
        assert c.cmd("guide_stop")["ok"]
        assert c.state()["guide"]["phase"] == "off"
    finally:
        if eng.running:
            eng.stop()
        srv.stop()
