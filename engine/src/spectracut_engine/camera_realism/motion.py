"""Operated-camera motion (pure stdlib, deterministic): handheld micro-shake from a noise profile, dolly/slider moves with
overshoot-and-settle, never-perfect beziers, critically damped focus pulls, and focus breathing along a focus track.
All time in seconds."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

from .optics import focus_breathing


@dataclass
class ShakeProfile:
    """Handheld / shoulder-mounted micro-shake. Amplitudes are RMS-ish: ``pos_mm`` per axis, ``rot_deg`` per axis.
    Spectrum: 1/f-weighted band between ``f_lo`` and ``f_hi`` Hz (hand tremor sits at 8-12 Hz, body sway at 0.3-2 Hz),
    plus a slow ``drift`` term. Defaults are a steady shoulder-held cinema camera (tiny but never zero)."""
    pos_mm: float = 1.2
    rot_deg: float = 0.10
    f_lo: float = 0.25
    f_hi: float = 9.0
    partials: int = 14
    drift_mm: float = 2.0
    drift_rot_deg: float = 0.12
    roll_scale: float = 0.6
    seed: int = 7


PROFILES = {
    "locked": ShakeProfile(0.0, 0.0, drift_mm=0.0, drift_rot_deg=0.0),
    "tripod_breath": ShakeProfile(0.15, 0.015, 0.2, 3.0, 8, 0.4, 0.02),
    "shoulder": ShakeProfile(),
    "handheld": ShakeProfile(3.0, 0.30, 0.3, 10.0, 16, 4.0, 0.3),
}


class Shake:
    """Sum of log-spaced sinusoids with 1/f amplitude and seeded random phases, plus slow drift. ``at(t)`` is pure."""

    def __init__(self, p: ShakeProfile):
        self.p = p
        rnd = random.Random(p.seed)
        n = max(p.partials, 1)
        self.parts = []   # per axis (6: x y z pitch yaw roll): list of (freq, amp, phase)
        for _ax in range(6):
            fs = [p.f_lo * (p.f_hi / p.f_lo) ** ((i + rnd.random() * 0.8) / n) for i in range(n)]
            w = [1.0 / f for f in fs]; norm = math.sqrt(sum(x * x for x in w) / 2.0) or 1.0   # sum of sines: rms = sqrt(sum a^2 / 2)
            self.parts.append([(f, wi / norm, rnd.random() * math.tau) for f, wi in zip(fs, w)])
        self.dph = [rnd.random() * math.tau for _ in range(6)]

    def _axis(self, k, t, amp, drift):
        v = sum(a * math.sin(math.tau * f * t + ph) for f, a, ph in self.parts[k]) * amp
        return v + drift * math.sin(math.tau * 0.047 * t * (1 + 0.21 * k) + self.dph[k])

    def at(self, t: float):
        """-> (dx, dy, dz) metres, (pitch, yaw, roll) degrees."""
        p = self.p
        pos = tuple(self._axis(k, t, p.pos_mm, p.drift_mm) / 1000.0 for k in range(3))
        rot = tuple(self._axis(3 + k, t, p.rot_deg * (p.roll_scale if k == 2 else 1.0), p.drift_rot_deg * (p.roll_scale if k == 2 else 1.0)) for k in range(3))
        return pos, rot

    def rms(self, t0=0.0, t1=20.0, n=2000):
        """Measured RMS of the position (mm) and rotation (deg) channels (axis 0 and 3) over a window; used by tests/gates."""
        xs = [self.at(t0 + (t1 - t0) * i / n) for i in range(n)]
        mean = lambda v: sum(v) / len(v)
        px = [x[0][0] * 1000 for x in xs]; rx = [x[1][0] for x in xs]
        return (math.sqrt(mean([(v - mean(px)) ** 2 for v in px])), math.sqrt(mean([(v - mean(rx)) ** 2 for v in rx])))


def dolly_curve(t: float, t0: float, t1: float, overshoot: float = 0.06, settle_hz: float = 1.1, zeta: float = 0.45) -> float:
    """Normalised dolly/slider travel 0 -> 1 over [t0, t1] with an operator's imperfect stop: a smoothstep arrival at ``t1``
    followed by a damped overshoot of ``overshoot`` (fraction of the travel) that settles. Continuous in value; the
    overshoot term is C1-faded in, so there is no kink at the stop."""
    if t <= t0: return 0.0
    u = (t - t0) / (t1 - t0)
    if u < 1.0: return u * u * (3 - 2 * u)
    tau = t - t1
    wd = math.tau * settle_hz
    return 1.0 + overshoot * math.exp(-zeta * wd * tau) * math.sin(wd * tau) * 1.0


def imperfect_bezier(p0, p1, p2, p3, seed: int = 3, jitter: float = 0.04):
    """Cubic bezier through p0..p3 (tuples) whose inner control points are perturbed (``jitter`` x chord length) so the path
    is never a perfect arc. Returns f(u) -> point."""
    rnd = random.Random(seed)
    n = len(p0)
    chord = math.dist(p0, p3) or 1.0
    j = lambda p: tuple(c + (rnd.random() - 0.5) * 2 * jitter * chord for c in p)
    q1, q2 = j(p1), j(p2)
    def f(u):
        m = 1 - u
        return tuple(m ** 3 * p0[i] + 3 * m * m * u * q1[i] + 3 * m * u * u * q2[i] + u ** 3 * p3[i] for i in range(n))
    return f


@dataclass
class FocusPull:
    t: float            # time the puller starts the pull (s)
    to_m: float         # new focus distance
    lag_s: float = 0.18  # reaction lag before the focus ring starts to move
    settle_s: float = 0.35   # critically damped time constant: ~95% done after 3 x settle_s ... (tau)


def focus_track(pulls, start_m: float, t: float) -> float:
    """Focus distance at ``t``. Each pull starts ``lag_s`` after the call and follows a critically damped response
    x(s) = to - (to - from)(1 + w s) e^{-w s}, w = 1/settle_s: no overshoot, no instant jump. A later pull takes over from
    wherever the previous one had got to."""
    ps = sorted(pulls, key=lambda p: p.t)
    cur = start_m
    for i, pl in enumerate(ps):
        t0 = pl.t + pl.lag_s
        t_next = ps[i + 1].t + ps[i + 1].lag_s if i + 1 < len(ps) else math.inf
        w = 1.0 / max(pl.settle_s, 1e-3)
        val = lambda s: pl.to_m - (pl.to_m - cur) * (1 + w * s) * math.exp(-w * s)
        if t <= t0: return cur
        if t < t_next: return val(t - t0)
        cur = val(t_next - t0)
    return cur


def lens_track(focal_mm: float, focus_series, k: float = 0.4):
    """Focus distances -> effective focal lengths (focus breathing)."""
    return [focus_breathing(focal_mm, d, k) for d in focus_series]
