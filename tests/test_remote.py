"""
Tests of the phone / web interface (doa_app/remote.py) and the engine snapshot.

The end-to-end test drives the real HTTP API exactly like the phone page does:
start the (simulated) receiver, calibrate at 0 deg, move the simulated transmitter,
read the angle, stop. The real calibration/calibration.json is never touched.
"""

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from doa_app import remote                                  # noqa: E402
from doa_app.calibration import CalibrationData             # noqa: E402
from doa_app.config import Config                           # noqa: E402
from doa_app.engine import DoAEngine                        # noqa: E402


@pytest.fixture
def isolated_cal(monkeypatch, tmp_path):
    """Keep tests away from the user's real calibration file."""
    path = str(tmp_path / "cal.json")
    orig_save, orig_load = CalibrationData.save, CalibrationData.load.__func__
    monkeypatch.setattr(CalibrationData, "save", lambda self, p=path: orig_save(self, p))
    monkeypatch.setattr(CalibrationData, "load", classmethod(lambda cls, p=path: orig_load(cls, p)))
    return path


def _cfg():
    cfg = Config()
    cfg.source = "simulator"
    cfg.sim_angle_deg = 0.0
    cfg.block_samples = 16384
    cfg.web_port = 0                 # any free port
    cfg.web_token = "test-key"       # never write config.json from tests
    cfg.calibration_packets = 4
    cfg.avg_packets = 3
    return cfg


class Client:
    def __init__(self, port, key="test-key"):
        self.base = f"http://127.0.0.1:{port}"
        self.key = key

    def get(self, path, key=True):
        req = urllib.request.Request(self.base + path, headers={"X-DoA-Key": self.key} if key else {})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()

    def state(self):
        return json.loads(self.get("/api/state")[1])

    def cmd(self, cmd, value=None):
        req = urllib.request.Request(self.base + "/api/cmd", method="POST",
                                     data=json.dumps({"cmd": cmd, "value": value}).encode(),
                                     headers={"X-DoA-Key": self.key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            return json.loads(e.read())


def _wait(pred, timeout, every=0.2):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = pred()
        if v:
            return v
        time.sleep(every)
    return None


# ---------------------------------------------------------------------- #
def test_snapshot_is_json_when_stopped(isolated_cal):
    eng = DoAEngine(_cfg())
    s = eng.snapshot()
    json.dumps(s, allow_nan=False)
    assert s["running"] is False and s["est"] is None
    assert s["cal"]["level"] == "none"


def test_command_queue_runs_in_owner_thread():
    q = remote.CommandQueue()
    owner = threading.current_thread()
    seen = {}

    def caller():
        seen["result"] = q.dispatch(lambda: threading.current_thread() is owner)

    t = threading.Thread(target=caller)
    t.start()
    _wait(lambda: not q.q.empty(), 2, 0.01)
    q.drain()
    t.join(2)
    assert seen["result"] is True


def test_command_queue_reports_errors():
    q = remote.CommandQueue()
    box = {}

    def caller():
        try:
            q.dispatch(lambda: 1 / 0)
        except RuntimeError as e:
            box["err"] = str(e)

    t = threading.Thread(target=caller)
    t.start()
    _wait(lambda: not q.q.empty(), 2, 0.01)
    q.drain()
    t.join(2)
    assert "division" in box["err"]


def test_server_requires_key_and_serves_page(isolated_cal):
    cfg = _cfg()
    eng = DoAEngine(cfg)
    srv = remote.RemoteServer(cfg, eng.snapshot, remote.engine_handlers(eng, cfg), host="127.0.0.1").start()
    try:
        c = Client(srv.port)
        status, body = c.get("/", key=False)
        assert status == 200 and b"DoA Remote" in body
        with pytest.raises(urllib.error.HTTPError) as e:
            c.get("/api/state", key=False)
        assert e.value.code == 403
        with pytest.raises(urllib.error.HTTPError):
            Client(srv.port, key="wrong").get("/api/state")
        assert c.state()["running"] is False
        assert c.cmd("bogus")["ok"] is False
        assert c.cmd("start_and_explode")["ok"] is False
        assert srv.urls()[0].endswith(f":{srv.port}/?k=test-key")
        # Home-screen app: no start_url, so the icon opens the page URL that holds ?k=
        assert "start_url" not in json.loads(c.get("/manifest.json", key=False)[1])
        status, png = c.get("/apple-touch-icon.png", key=False)
        assert status == 200 and png[:4] == b"\x89PNG"
    finally:
        srv.stop()


def test_second_instance_gets_its_own_port(isolated_cal):
    """Two programs must never share one port (Windows SO_REUSEADDR trap)."""
    cfg = _cfg()
    eng = DoAEngine(cfg)
    a = remote.RemoteServer(cfg, eng.snapshot, {}, host="127.0.0.1").start()
    cfg2 = _cfg()
    cfg2.web_port = a.port
    b = remote.RemoteServer(cfg2, eng.snapshot, {}, host="127.0.0.1").start()
    try:
        assert b.port != a.port
    finally:
        a.stop()
        b.stop()


def test_phone_end_to_end_with_simulator(isolated_cal):
    """Start, calibrate, measure two angles and stop - all through the HTTP API."""
    cfg = _cfg()
    eng = DoAEngine(cfg)
    lock = threading.Lock()

    def dispatch(fn):
        with lock:
            return fn()

    srv = remote.RemoteServer(cfg, eng.snapshot, remote.engine_handlers(eng, cfg), dispatch,
                              host="127.0.0.1").start()
    c = Client(srv.port)
    try:
        # calibrating before Start must fail with a clear message
        r = c.cmd("calibrate", 0)
        assert r["ok"] is False and "Start" in r["error"]

        assert c.cmd("start")["ok"]
        assert c.state()["running"] is True
        assert c.cmd("source", "rspduo")["ok"] is False          # not while running

        assert c.cmd("calibrate", 0)["ok"]
        assert c.state()["cal"]["busy"] is True
        assert _wait(lambda: not c.state()["cal"]["busy"], 40), "calibration did not finish"
        st = c.state()
        assert st["cal"]["level"] == "ok", st["cal"]["text"]
        assert os.path.isfile(isolated_cal)

        for true_angle in (30.0, -20.0):
            assert c.cmd("sim_angle", true_angle)["ok"]
            n0 = c.state()["packets"]
            # wait until a full averaging window of packets at the new angle has arrived
            assert _wait(lambda: c.state()["packets"] >= n0 + cfg.avg_packets + 1, 30)
            e = c.state()["est"]
            assert e is not None
            assert abs(e["angle_deg"] - true_angle) < 4.0, e
            back = (180 - true_angle + 180) % 360 - 180            # wrap to [-180, 180)
            assert abs(e["candidates_deg"][1] - back) < 4.0
            json.dumps(c.state(), allow_nan=False)

        assert c.cmd("avg", 99)["ok"] and cfg.avg_packets == 30
        assert c.cmd("stop")["ok"]
        st = c.state()
        assert st["running"] is False and st["est"] is None
        assert c.cmd("source", "simulator")["ok"]
        assert any("Calibration saved" in line for line in st["log"])
    finally:
        if eng.running:
            eng.stop()
        srv.stop()
