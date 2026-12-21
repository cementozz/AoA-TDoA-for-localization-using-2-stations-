"""
System configuration (laptop side, file ``df_config.json``) and geographic helpers.

The laptop is the single source of truth: each Raspberry Pi station downloads the
frequency plan and its own settings from the laptop when it starts.

Coordinates: latitude / longitude in degrees (WGS-84, as shown by Google Maps).
For all geometry they are converted to a local East-North (ENU) plane in metres around
the mean of the station positions - exact enough for distances up to a few km.

Angles:
  * bearing / azimuth  = degrees clockwise from geographic North (0 = N, 90 = E)
  * heading of an array = bearing of its FRONT (broadside) direction
  * array angle theta  = angle from the front, POSITIVE toward ANT 2.
    Mount the array so that ANT 2 is on your RIGHT when you stand behind it looking to
    the front; then  bearing = heading + theta  (set "invert" if ANT 2 is on the left).
"""

from __future__ import annotations

import copy
import json
import math
import os
import secrets

C_LIGHT = 299_792_458.0
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "df_config.json")
EARTH_R = 6_378_137.0

DEFAULT = {
    # ---------------- frequency plan (both stations use the same) ----------------
    # One RSPduo tuning covers both transmitters; the IF filter is 1.536 MHz wide.
    "center_freq_hz": 869.70e6,
    "target": {"name": "Target", "freq_hz": 869.525e6},
    "beacons": [
        {"name": "Beacon 1", "freq_hz": 869.85e6, "lat": 0.0, "lon": 0.0, "enabled": True},
    ],
    "channel_bw_hz": 180e3,          # width kept around each transmitter (FSK 50 kb/s, 50 kHz dev)
    # ---------------- receiver settings sent to the stations ----------------
    "adc_rate_hz": 6e6,
    "if_khz": 1620,
    "bw_khz": 1536,
    "gain_reduction_db": 45,
    "lna_state": 4,
    "detect_snr_db": 8.0,            # packet detection threshold above the noise floor
    # ---------------- stations ----------------
    "stations": [
        {"id": 1, "name": "Station 1", "lat": 0.0001, "lon": -0.0002598, "heading_deg": 45.0,
         "spacing_m": 0.1724, "invert": False, "front_only": True},
        {"id": 2, "name": "Station 2", "lat": 0.0001, "lon": 0.0002598, "heading_deg": 315.0,
         "spacing_m": 0.1724, "invert": False, "front_only": True},
    ],
    # ---------------- calibration / processing (laptop) ----------------
    "phase_track_packets": 5,        # beacon packets in the running phase-offset estimate
    "timing_window_s": 60.0,         # beacon packets used for the clock-offset fit
    "max_rel_cfo_hz": 4000.0,        # search range for the frequency difference between stations
    "estimate_heading": False,       # needs >= 2 beacons: also solve the array headings
    "target_avg_packets": 3,         # target packets averaged per bearing
    "sigma_bearing_floor_deg": 2.0,
    "sigma_tdoa_floor_m": 3.0,
    "use_tdoa": True,
    "search_radius_m": 300.0,        # localisation search area around the stations
    "truth": {"enabled": False, "lat": 0.0003, "lon": 0.0},   # optional ground truth
    # ---------------- network ----------------
    "port": 8090,
    "token": "",
}


def load(path: str = CONFIG_PATH) -> dict:
    cfg = copy.deepcopy(DEFAULT)
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        merge(cfg, data)
    return cfg


def merge(dst: dict, src: dict):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            merge(dst[k], v)
        else:
            dst[k] = v


def save(cfg: dict, path: str = CONFIG_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


def ensure_token(cfg: dict, path: str | None = CONFIG_PATH) -> str:
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(6)
        if path:
            try:
                save(cfg, path)
            except OSError:
                pass
    return cfg["token"]


def validate(cfg: dict) -> list[str]:
    """Human-readable problems with the configuration (empty list = ok)."""
    errs = []
    half = cfg["bw_khz"] * 500.0
    names = [("target", cfg["target"]["freq_hz"])] + [(b["name"], b["freq_hz"]) for b in cfg["beacons"]]
    for n, f in names:
        off = f - cfg["center_freq_hz"]
        if abs(off) + cfg["channel_bw_hz"] / 2 > half * 0.95:
            errs.append(f"{n}: {f/1e6:.4f} MHz is outside the receive band "
                        f"{(cfg['center_freq_hz']-half)/1e6:.3f}-{(cfg['center_freq_hz']+half)/1e6:.3f} MHz")
        if abs(off) < cfg["channel_bw_hz"] / 2 + 10e3:
            errs.append(f"{n}: too close to the tuning centre (DC); move it at least "
                        f"{cfg['channel_bw_hz']/2e3 + 10:.0f} kHz away")
    fs = sorted(f for _, f in names)
    for a, b in zip(fs, fs[1:]):
        if b - a < cfg["channel_bw_hz"]:
            errs.append(f"transmitters at {a/1e6:.4f} and {b/1e6:.4f} MHz overlap "
                        f"(need >= {cfg['channel_bw_hz']/1e3:.0f} kHz apart)")
    ids = [s["id"] for s in cfg["stations"]]
    if len(set(ids)) != len(ids):
        errs.append("station ids must be unique")
    return errs


# --------------------------------------------------------------------------- #
# Geography
# --------------------------------------------------------------------------- #
class LocalFrame:
    """Equirectangular local East/North plane (metres) around an origin."""

    def __init__(self, lat0: float, lon0: float):
        self.lat0, self.lon0 = float(lat0), float(lon0)
        self.kx = math.radians(1.0) * EARTH_R * math.cos(math.radians(self.lat0))
        self.ky = math.radians(1.0) * EARTH_R

    @classmethod
    def for_config(cls, cfg: dict) -> "LocalFrame":
        st = cfg["stations"]
        return cls(sum(s["lat"] for s in st) / len(st), sum(s["lon"] for s in st) / len(st))

    def to_en(self, lat: float, lon: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky

    def to_ll(self, e: float, n: float) -> tuple[float, float]:
        return self.lat0 + n / self.ky, self.lon0 + e / self.kx


def bearing_deg(frm: tuple[float, float], to: tuple[float, float]) -> float:
    """Azimuth (deg from North, clockwise) from point frm to point to (both in E, N)."""
    return math.degrees(math.atan2(to[0] - frm[0], to[1] - frm[1])) % 360.0


def wrap180(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def wrap_pi(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi
