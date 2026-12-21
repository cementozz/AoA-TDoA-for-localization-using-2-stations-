"""
Phone / web remote control.

A small HTTP server (Python standard library only) that serves a mobile web page and a
JSON API, so a phone on the same Wi-Fi can watch the angle and Start / Stop / Calibrate.

    GET  /                  the phone page (doa_app/web/index.html)
    GET  /api/state         engine snapshot (angle, candidates, calibration, history, log)
    POST /api/cmd           {"cmd": "start"|"stop"|"calibrate"|"cancel"|"confirm"|"clear"
                                    |"source"|"sim_angle"|"avg", "value": ...}

Every /api request must carry the access key (header ``X-DoA-Key`` or ``?k=``). The key
is part of the URL/QR code shown in the desktop GUI, so other people on the same
(university) network cannot control the receiver.

Commands are handed to a ``dispatch`` function. The GUI passes one that runs them in the
Qt main thread (so the desktop window stays in sync); the headless server runs them
directly. Run without the GUI:   python -m doa_app.remote   (or run_phone_server.bat)
"""

from __future__ import annotations

import json
import os
import queue
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
COMMANDS = ("start", "stop", "calibrate", "cancel", "confirm", "clear", "source", "sim_angle", "avg",
            "guide_start", "guide_next", "guide_redo", "guide_skip", "guide_stop")


def state_with_guide(engine, guide):
    """state_fn for RemoteServer: engine snapshot + the test-guide instructions."""
    def state():
        s = engine.snapshot()
        if guide is not None:
            guide.update()
            s["guide"] = guide.state()
        return s
    return state


def ensure_token(cfg) -> str:
    """Create the access key once and store it in config.json (so a bookmarked URL keeps working)."""
    if not cfg.web_token:
        cfg.web_token = secrets.token_urlsafe(6)
        try:
            cfg.save_fields(("web_token",))
        except OSError:
            pass
    return cfg.web_token


def lan_addresses() -> list[str]:
    """IPv4 addresses of this PC that a phone on the same network could reach."""
    ips = []
    try:
        # No packet is sent: connecting a UDP socket only selects the outgoing interface.
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    ips = [ip for ip in ips if not ip.startswith(("127.", "169.254."))]
    return ips or ["127.0.0.1"]


class CommandQueue:
    """
    Runs commands in another thread (the Qt main thread): the web thread calls ``dispatch``,
    which blocks until the owner thread has called ``drain()`` and executed the command.
    """

    def __init__(self):
        self.q: queue.Queue = queue.Queue()

    def dispatch(self, fn, timeout: float = 8.0):
        done = threading.Event()
        box = {}

        def run():
            try:
                box["result"] = fn()
            except Exception as e:          # reported back to the phone
                box["error"] = str(e)
            done.set()

        self.q.put(run)
        if not done.wait(timeout):
            raise TimeoutError("the desktop application did not respond")
        if "error" in box:
            raise RuntimeError(box["error"])
        return box.get("result")

    def drain(self):
        while True:
            try:
                fn = self.q.get_nowait()
            except queue.Empty:
                return
            fn()


class _HTTPServer(ThreadingHTTPServer):
    """
    Exclusive port: the default (SO_REUSEADDR) lets a second program on Windows bind the
    SAME port silently, and the phone would then talk to whichever instance answers.
    """
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):            # Windows
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # TCPServer.server_bind (HTTPServer's version calls getfqdn(), slow on Windows)
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[:2]


class RemoteServer:
    """
    handlers: dict  cmd-name -> callable(value) -> str (message shown on the phone)
    state_fn: callable() -> dict (engine snapshot + anything extra)
    dispatch: callable(fn) -> result ; runs fn in the thread that owns the engine
    """

    def __init__(self, cfg, state_fn, handlers, dispatch=None, host: str = "0.0.0.0"):
        self.cfg = cfg
        self.token = ensure_token(cfg)
        self.state_fn = state_fn
        self.handlers = handlers
        self.dispatch = dispatch or (lambda fn: fn())
        self.host = host
        self.port = int(cfg.web_port)
        self.httpd = None
        self.thread = None
        self.clients: dict[str, float] = {}      # ip -> last request time
        self.error = None

    # ------------------------------------------------------------------ #
    def start(self):
        handler = self._make_handler()
        last = None
        for port in (self.port, self.port + 1, self.port + 2, 0):   # fall back if the port is taken
            try:
                self.httpd = _HTTPServer((self.host, port), handler)
                break
            except OSError as e:
                last = e
        if self.httpd is None:
            self.error = str(last)
            raise last
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="DoA-web", daemon=True)
        self.thread.start()
        return self

    def stop(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def urls(self) -> list[str]:
        return [f"http://{ip}:{self.port}/?k={self.token}" for ip in lan_addresses()]

    def active_clients(self, within_s: float = 5.0) -> int:
        now = time.time()
        return sum(1 for t in self.clients.values() if now - t < within_s)

    # ------------------------------------------------------------------ #
    def run_command(self, cmd: str, value=None) -> str:
        if cmd not in self.handlers:
            raise ValueError(f"unknown command {cmd!r}")
        h = self.handlers[cmd]
        return self.dispatch(lambda: h(value)) or "ok"

    def _make_handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "DoA/1.0"

            def log_message(self, *a):          # keep the console quiet
                pass

            def _send(self, code, body: bytes, ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code, obj):
                self._send(code, json.dumps(obj, allow_nan=False, default=_json_default).encode())

            def _authorised(self, qs) -> bool:
                key = self.headers.get("X-DoA-Key") or (qs.get("k") or [""])[0]
                ok = secrets.compare_digest(key.encode(), srv.token.encode())
                if not ok:
                    self._json(403, {"ok": False, "error": "wrong or missing access key - "
                                                           "open the link / QR code shown on the PC"})
                return ok

            def do_GET(self):
                u = urlparse(self.path)
                qs = parse_qs(u.query)
                if u.path in ("/", "/index.html"):
                    return self._static("index.html", "text/html; charset=utf-8")
                if u.path == "/manifest.json":
                    return self._static("manifest.json", "application/manifest+json")
                if u.path == "/icon.svg":
                    return self._static("icon.svg", "image/svg+xml")
                if u.path in ("/icon-180.png", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
                    return self._static("icon-180.png", "image/png")
                if u.path == "/api/state":
                    if not self._authorised(qs):
                        return
                    srv.clients[self.client_address[0]] = time.time()
                    try:
                        st = _clean(srv.state_fn())
                    except Exception as e:
                        return self._json(500, {"ok": False, "error": str(e)})
                    return self._json(200, st)
                self._json(404, {"ok": False, "error": "not found"})

            def do_POST(self):
                u = urlparse(self.path)
                qs = parse_qs(u.query)
                if u.path != "/api/cmd":
                    return self._json(404, {"ok": False, "error": "not found"})
                if not self._authorised(qs):
                    return
                try:
                    n = min(int(self.headers.get("Content-Length") or 0), 4096)
                    body = json.loads(self.rfile.read(n) or b"{}")
                    msg = srv.run_command(str(body.get("cmd")), body.get("value"))
                    self._json(200, {"ok": True, "message": msg})
                except Exception as e:
                    self._json(400, {"ok": False, "error": str(e)})

            def _static(self, name, ctype):
                path = os.path.join(WEB_DIR, name)
                try:
                    with open(path, "rb") as f:
                        self._send(200, f.read(), ctype)
                except OSError:
                    self._json(404, {"ok": False, "error": f"{name} missing"})

        return Handler


def _json_default(o):
    try:
        return float(o)
    except Exception:
        return str(o)


def _clean(o):
    """Replace NaN/inf (not valid JSON) by None, recursively."""
    if isinstance(o, float):
        return o if o == o and abs(o) != float("inf") else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


# ---------------------------------------------------------------------- #
# Engine command handlers shared by the GUI-less server
# ---------------------------------------------------------------------- #
def engine_handlers(engine, cfg) -> dict:
    """Plain handlers acting directly on a DoAEngine (headless mode)."""

    def start(_):
        if engine.running:
            return "already running"
        engine.start(threaded=True)
        return "receiver started - calibrate now"

    def stop(_):
        if engine.running:
            engine.stop()
        return "stopped"

    def calibrate(v):
        if engine.calibrator is not None:
            return "calibration already running"
        engine.start_calibration(float(v or 0.0))
        return "calibration started"

    def cancel(_):
        engine.cancel_calibration()
        return "calibration cancelled"

    def confirm(_):
        engine.confirm_calibration()
        return "saved calibration confirmed"

    def clear(_):
        engine.clear_calibration()
        return "calibration cleared"

    def source(v):
        if engine.running:
            raise RuntimeError("stop the receiver before changing the source")
        if v not in ("rspduo", "simulator"):
            raise ValueError("source must be 'rspduo' or 'simulator'")
        cfg.source = v
        return f"source = {v}"

    def sim_angle(v):
        cfg.sim_angle_deg = max(-90.0, min(90.0, float(v)))
        return f"simulator angle {cfg.sim_angle_deg:+.0f} deg"

    def avg(v):
        cfg.avg_packets = max(1, min(30, int(v)))
        return f"averaging over {cfg.avg_packets} packets"

    return dict(start=start, stop=stop, calibrate=calibrate, cancel=cancel, confirm=confirm,
                clear=clear, source=source, sim_angle=sim_angle, avg=avg)


def main():
    """Headless phone server: no desktop window, everything controlled from the phone."""
    import argparse

    from .config import Config
    from .engine import DoAEngine

    ap = argparse.ArgumentParser(description="DoA phone server (no desktop GUI)")
    ap.add_argument("--simulator", action="store_true", help="use the simulator instead of the RSPduo")
    ap.add_argument("--port", type=int, help="HTTP port (default from config.json, 8080)")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(line_buffering=True)        # show messages immediately
    except Exception:
        pass
    cfg = Config.load()
    if args.simulator:
        cfg.source = "simulator"
    if args.port:
        cfg.web_port = args.port
    eng = DoAEngine(cfg)
    lock = threading.Lock()                      # one command at a time

    def dispatch(fn):
        with lock:
            return fn()

    from .guide import TestGuide, guide_handlers
    guide = TestGuide(eng, cfg)
    handlers = engine_handlers(eng, cfg)
    handlers.update(guide_handlers(guide))
    srv = RemoteServer(cfg, state_with_guide(eng, guide), handlers, dispatch).start()
    print("DoA phone server running. Open one of these on your phone (same Wi-Fi):")
    for u in srv.urls():
        print("   ", u)
    _print_qr(srv.urls()[0])
    print("Press Ctrl+C to quit.")
    try:
        while True:
            guide.update()
            for e in eng.pop_events():
                print(e)
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        if eng.running:
            eng.stop()
        srv.stop()


def _print_qr(url):
    try:
        import segno
    except ImportError:
        return
    try:
        segno.make(url, error="m").terminal(compact=True)
    except Exception:
        pass


if __name__ == "__main__":
    main()
