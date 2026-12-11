"""Recipe schema for camera rigs. All times are seconds on the ad clock; frames are derived at ``fps`` (default 24).

World frame: +x right, +y away from the default camera, +z up (Blender world).
A ``Segment`` is a spherical rig around a moving ``target``: azimuth (deg, 0 = camera at -y looking +y, positive
swings the camera toward +x), elevation (deg above the horizontal), distance (m), lens (mm), roll (deg), and an
optional ``slide`` (world vector added to camera AND target = dolly/truck; added to the camera only = parallax).
Every scalar goes start -> end with an easing preset. Kinds are only constructors that fill these fields; the
solver is generic, so new moves never need solver changes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict, fields
from typing import Optional

Vec = tuple  # (x, y, z)


def _smooth(u): return u * u * (3 - 2 * u)
EASES = {
    "linear": lambda u: u,
    "in": lambda u: u * u,
    "out": lambda u: 1 - (1 - u) ** 2,
    "in_out": _smooth,
    "expo_out": lambda u: 1.0 if u >= 1 else 1 - 2 ** (-10 * u),
    "expo_in": lambda u: 0.0 if u <= 0 else 2 ** (10 * u - 10),
    "back_out": lambda u: 1 + 2.70158 * (u - 1) ** 3 + 1.70158 * (u - 1) ** 2,
    "snap": lambda u: _smooth(_smooth(u)),
}


def ease(name: str, u: float) -> float:
    """Easing preset ``name`` at normalised time ``u`` (clamped to 0..1)."""
    if name not in EASES:
        raise ValueError("unknown ease %r (have %s)" % (name, sorted(EASES)))
    return EASES[name](min(1.0, max(0.0, u)))


def time_to_frame(t: float, fps: float = 24.0, first_frame: int = 1) -> int:
    """Seconds -> frame number (frame ``first_frame`` is t = 0)."""
    return int(round(t * fps)) + first_frame


def beats_to_frames(beats, fps: float = 24.0, first_frame: int = 1) -> list:
    return [time_to_frame(b, fps, first_frame) for b in beats]


@dataclass
class FocusKey:
    """Rack-focus keyframe. ``t`` seconds; ``distance`` metres, or ``point`` (world xyz) focused on, or neither = target."""
    t: float
    distance: Optional[float] = None
    point: Optional[tuple] = None
    ease: str = "in_out"


@dataclass
class Handheld:
    """Micro drift: sum of incommensurate sines, deterministic per seed. pos in metres, rot in degrees."""
    pos: float = 0.0012
    rot: float = 0.12
    freq: float = 1.6
    seed: int = 1


@dataclass
class Segment:
    kind: str
    t0: float
    t1: float
    target: tuple = (0.0, 0.0, 0.1)
    target_end: Optional[tuple] = None
    az: tuple = (0.0, 0.0)          # start, end (deg)
    el: tuple = (10.0, 10.0)
    dist: tuple = (1.0, 1.0)
    lens: tuple = (50.0, 50.0)
    roll: tuple = (0.0, 0.0)
    slide: tuple = (0.0, 0.0, 0.0)  # total world translation over the segment
    slide_target: bool = True       # True: dolly/truck (camera+target); False: parallax (camera only)
    ease: str = "in_out"
    fstop: Optional[float] = None
    focus: Optional[tuple] = None   # fixed world focus point for the segment (else target distance)

    def validate(self):
        if self.t1 <= self.t0: raise ValueError("segment %s: t1 <= t0" % self.kind)
        ease("linear", 0.0); ease(self.ease, 0.0)
        for k in ("az", "el", "dist", "lens", "roll"):
            if len(getattr(self, k)) != 2: raise ValueError("%s needs (start, end)" % k)
        if min(self.dist) <= 0: raise ValueError("dist must be > 0")

    # --- constructors for the named moves ---
    @classmethod
    def push_in(cls, t0, t1, target, dist, az=0.0, el=10.0, lens=50.0, roll=(0.0, 0.0), **kw):
        return cls("push_in", t0, t1, tuple(target), az=(az, az), el=(el, el), dist=tuple(dist), lens=(lens, lens), roll=tuple(roll), **kw)

    @classmethod
    def orbit(cls, t0, t1, target, az, dist=1.0, el=10.0, lens=50.0, **kw):
        return cls("orbit", t0, t1, tuple(target), az=tuple(az), el=(el, el), dist=(dist, dist), lens=(lens, lens), **kw)

    @classmethod
    def crane(cls, t0, t1, target, el, dist=1.0, az=0.0, lens=50.0, **kw):
        return cls("crane", t0, t1, tuple(target), az=(az, az), el=tuple(el), dist=(dist, dist), lens=(lens, lens), **kw)

    @classmethod
    def dolly(cls, t0, t1, target, slide, dist=1.0, az=0.0, el=8.0, lens=50.0, **kw):
        return cls("dolly", t0, t1, tuple(target), az=(az, az), el=(el, el), dist=(dist, dist), lens=(lens, lens), slide=tuple(slide), slide_target=True, **kw)

    @classmethod
    def parallax(cls, t0, t1, target, slide, dist=1.0, az=0.0, el=8.0, lens=50.0, **kw):
        return cls("parallax", t0, t1, tuple(target), az=(az, az), el=(el, el), dist=(dist, dist), lens=(lens, lens), slide=tuple(slide), slide_target=False, **kw)


@dataclass
class CameraRecipe:
    fps: float = 24.0
    width: int = 1920
    height: int = 1080
    sensor_width: float = 36.0
    fstop: float = 2.8
    shutter: float = 0.5            # motion-blur shutter, frames
    segments: list = field(default_factory=list)
    focus: list = field(default_factory=list)       # FocusKey list (rack focus), global
    handheld: Optional[Handheld] = None
    first_frame: int = 1

    def validate(self):
        if not self.segments: raise ValueError("recipe has no segments")
        for s in self.segments: s.validate()
        if not (0 < self.shutter <= 1.0): raise ValueError("shutter must be in (0, 1]")
        return self

    def to_dict(self): return asdict(self)

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        segs = []
        for s in d.pop("segments", []):
            s = dict(s)
            for k in ("target", "target_end", "az", "el", "dist", "lens", "roll", "slide", "focus"):
                if s.get(k) is not None: s[k] = tuple(s[k])
            segs.append(Segment(**s))
        fk = [FocusKey(**dict(k, point=tuple(k["point"]) if k.get("point") else None)) for k in d.pop("focus", [])]
        hh = d.pop("handheld", None)
        return cls(segments=segs, focus=fk, handheld=Handheld(**hh) if hh else None, **d).validate()


@dataclass
class CameraState:
    t: float
    location: tuple
    target: tuple
    roll: float
    lens: float
    focus_distance: float
    fstop: float
    shot: int = 0   # index of the active segment (a change between frames is a cut)
