"""
Position estimate from AoA bearings and a TDoA range difference (weighted least squares).

Measurements (local East/North metres):
  bearing  b_i  from station i (deg from North), std sigma_i (deg); a two-antenna array
           cannot tell front from back, so each station has two candidates
           (front = heading + theta, back = heading + 180 - theta) unless front_only.
  TDoA     dd = |p - s2| - |p - s1|  (metres), std sigma_dd

Cost  J(p) = sum_i (wrap(b_i - az_i(p)) / sigma_i)^2 + ((dd - dd(p)) / sigma_dd)^2

1. a coarse grid over the search area picks the best candidate combination and start point
   (robust against the front/back ambiguity and against bad starting guesses)
2. Gauss-Newton refines it; covariance = (J^T W J)^-1 -> 95 % ellipse
"""

from __future__ import annotations

import itertools
import math

import numpy as np

CHI2_95_2D = 5.991


def _az(p, s):
    return math.degrees(math.atan2(p[0] - s[0], p[1] - s[1]))


def _wrap(a):
    return (a + 180.0) % 360.0 - 180.0


def residuals(p, bearings, tdoa):
    r, J = [], []
    for s, b, sig in bearings:
        dx, dy = p[0] - s[0], p[1] - s[1]
        q = dx * dx + dy * dy
        if q < 1e-6:
            q = 1e-6
        r.append(_wrap(b - _az(p, s)) / sig)
        k = math.degrees(1.0) / sig                         # d(az)/dp in deg
        J.append([-(dy / q) * k, (dx / q) * k])              # derivative of -(az)
    if tdoa is not None:
        s1, s2, dd, sig = tdoa
        d1 = math.hypot(p[0] - s1[0], p[1] - s1[1]) or 1e-6
        d2 = math.hypot(p[0] - s2[0], p[1] - s2[1]) or 1e-6
        r.append((dd - (d2 - d1)) / sig)
        J.append([-((p[0] - s2[0]) / d2 - (p[0] - s1[0]) / d1) / sig,
                  -((p[1] - s2[1]) / d2 - (p[1] - s1[1]) / d1) / sig])
    return np.array(r), np.array(J)


def _cost_grid(X, Y, bearings, tdoa):
    c = np.zeros_like(X)
    for s, b, sig in bearings:
        az = np.degrees(np.arctan2(X - s[0], Y - s[1]))
        c += (((b - az) + 180) % 360 - 180) ** 2 / sig ** 2
    if tdoa is not None:
        s1, s2, dd, sig = tdoa
        d = np.hypot(X - s2[0], Y - s2[1]) - np.hypot(X - s1[0], Y - s1[1])
        c += (dd - d) ** 2 / sig ** 2
    return c


def localize(stations, obs, tdoa=None, center=(0.0, 0.0), radius=300.0):
    """
    stations: {id: (E, N)}
    obs: list of dicts {id, front_deg, back_deg, sigma_deg, front_only}
    tdoa: None or {s1, s2 (ids), dd_m, sigma_m}
    Returns dict or None.
    """
    if not obs and tdoa is None:
        return None
    td = None
    if tdoa is not None:
        td = (stations[tdoa["s1"]], stations[tdoa["s2"]], float(tdoa["dd_m"]), float(tdoa["sigma_m"]))
    n_meas = len(obs) + (1 if td else 0)
    if n_meas < 2:
        return None
    choices = [[("front", o["front_deg"])] if o.get("front_only") else
               [("front", o["front_deg"]), ("back", o["back_deg"])] for o in obs]
    g = np.linspace(-radius, radius, 101)        # coarse start only; Gauss-Newton refines
    X, Y = np.meshgrid(g + center[0], g + center[1])
    sols = []
    for combo in itertools.product(*choices) if choices else [()]:
        brg = [(stations[o["id"]], b, max(o["sigma_deg"], 0.1)) for o, (_, b) in zip(obs, combo)]
        c = _cost_grid(X, Y, brg, td)
        # never on top of a station
        for s in stations.values():
            c[np.hypot(X - s[0], Y - s[1]) < 1.0] = np.inf
        k = np.unravel_index(np.argmin(c), c.shape)
        p = np.array([X[k], Y[k]], float)
        p, cov, cost, ok = _gauss_newton(p, brg, td)
        if not ok:
            continue
        # Lines that do not cross in front (parallel or diverging bearings) make the solver run
        # away to infinity or collapse onto a station: such a "solution" is no position at all.
        if math.hypot(p[0] - center[0], p[1] - center[1]) > radius * 1.2:
            continue
        if any(math.hypot(p[0] - s[0], p[1] - s[1]) < 1.0 for s in stations.values()):
            continue
        # a bearing points AWAY from the station: reject solutions behind the measured ray
        bad = any(abs(_wrap(b - _az(p, s))) > 90 for s, b, _ in brg)
        sols.append({"p": p, "cov": cov, "cost": cost, "combo": [c_[0] for c_ in combo], "behind": bad})
    if not sols:
        return None
    # equal fits (mirror images) -> prefer the solution using front candidates
    sols.sort(key=lambda s: (s["behind"], round(s["cost"], 1), s["combo"].count("back")))
    best = sols[0]
    ell = ellipse(best["cov"])
    dof = max(1, n_meas - 2)
    return {"e": float(best["p"][0]), "n": float(best["p"][1]), "cov": best["cov"].tolist(),
            "cost": float(best["cost"]), "chi2_per_dof": float(best["cost"] / dof) if n_meas > 2 else None,
            "ellipse": ell, "combo": best["combo"], "n_meas": n_meas,
            "alternatives": [{"e": float(s["p"][0]), "n": float(s["p"][1]), "cost": float(s["cost"]),
                              "combo": s["combo"]} for s in sols[1:] if not s["behind"]]}


def _gauss_newton(p, brg, td, iters=25):
    lam = 1e-3
    r, J = residuals(p, brg, td)
    cost = float(r @ r)
    for _ in range(iters):
        H = J.T @ J
        g = J.T @ r
        try:
            step = np.linalg.solve(H + lam * np.diag(np.diag(H) + 1e-9), -g)
        except np.linalg.LinAlgError:
            break
        pn = p + step
        rn, Jn = residuals(pn, brg, td)
        cn = float(rn @ rn)
        if cn < cost:
            p, r, J, cost = pn, rn, Jn, cn
            lam = max(lam / 3, 1e-7)
            if np.linalg.norm(step) < 1e-4:
                break
        else:
            lam *= 5
            if lam > 1e6:
                break
    H = J.T @ J
    try:
        cov = np.linalg.inv(H)
    except np.linalg.LinAlgError:
        return p, np.eye(2) * 1e6, cost, True
    return p, cov, cost, bool(np.all(np.isfinite(p)))


def ellipse(cov, chi2=CHI2_95_2D):
    """95 % ellipse: semi-axes (m) and orientation (deg from North, clockwise)."""
    cov = np.asarray(cov, float)
    w, v = np.linalg.eigh(cov)
    w = np.clip(w, 0, None)
    a = math.sqrt(chi2 * w[1])
    b = math.sqrt(chi2 * w[0])
    major = v[:, 1]
    az = math.degrees(math.atan2(major[0], major[1])) % 180.0
    return {"a_m": a, "b_m": b, "az_deg": az, "cep_m": 0.59 * (math.sqrt(w[0]) + math.sqrt(w[1]))}
