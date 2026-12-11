"""Typed recipe API for ``layerflight``. Pure Python (no Blender); ``blender/scene.py`` builds what the JSON says.

A flight is: N layers laid out along the flight axis (+Y) with a spacing and a corridor pattern (sheets alternate
left/right/top/bottom so the camera passes through the gaps), camera keys locked to a beat grid (seconds on the ad
clock), DOF pulls (focus distance and f-stop per key), and gates (0..1 curves) that switch haze, beams and particles
off during claim holds. Type items are per-glyph tracked-in supers living in the scene.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

SIDES = ("L", "R", "T", "B")


@dataclass
class LayerPose:
    image: str
    y: float
    side: str          # L, R, T, B: which side of the corridor the sheet sits on
    x: float
    z: float
    yaw_deg: float     # turn towards the corridor centre
    roll_deg: float


@dataclass
class CameraKey:
    t: float           # seconds on the ad clock (beat-locked)
    y: float
    x: float = 0.0
    z: float = 0.0
    focus_y: float = 0.0   # world Y of the focal plane (DOF pull)
    fstop: float = 1.8
    ease: str = "out"      # out | inout | linear | cut (jump: no interpolation from the previous key)


@dataclass
class Gate:
    """0..1 curve for haze, beams and particles: (t, value) keys, linear between."""
    keys: list[tuple[float, float]]


@dataclass
class TypeSeg:
    text: str
    font: str                   # key into FlightRecipe.fonts
    accent: bool = False        # per-glyph gradient colour from accent_a to accent_b
    color: tuple[float, float, float] = (0.92, 0.93, 0.95)


@dataclass
class TypeItem:
    segs: list[TypeSeg]
    y: float
    z: float
    width: float               # target width in scene units
    t_in: float                # first glyph starts
    t_off: float               # hard off (cut)
    stagger_frames: float = 1.0
    x: float = 0.0


@dataclass
class FlightRecipe:
    name: str
    t0: float
    t1: float
    fps: int
    cut_times: list[float]
    layers: list[LayerPose]
    camera: list[CameraKey]
    gates: dict[str, Gate]
    type_items: list[TypeItem]
    fonts: dict[str, str]
    core: dict
    accent_a: str = "#e40072"
    accent_b: str = "#fe932d"
    palette: tuple[str, ...] = ("#e40072", "#ff5a1b", "#fe932d", "#fdc225")
    lens_mm: float = 50.0

    def dump(self, path) -> Path:
        p = Path(path)
        p.write_text(json.dumps(asdict(self), indent=1))
        return p

    @property
    def n_frames(self) -> int:
        return int(round((self.t1 - self.t0) * self.fps)) + 1


def frame_of(t: float, t0: float, fps: int = 24) -> int:
    """1-based Blender frame of ad time ``t``."""
    return 1 + int(round((t - t0) * fps))


def layer_stack(images: list[str], y0: float, spacing: float, pattern: str = "LRTRBL", gap: float = 2.3,
                sheet_w: float = 14.4, sheet_h: float = 4.7) -> list[LayerPose]:
    """N sheets along +Y, ``spacing`` apart, cycling through ``pattern`` so a corridor stays open at the centre."""
    out = []
    for i, img in enumerate(images):
        s = pattern[i % len(pattern)]
        x = z = 0.0
        yaw = roll = 0.0
        if s == "L":
            x, z, yaw, roll = -(sheet_w / 2 + gap), 0.3 * math.sin(i), -14, 3
        elif s == "R":
            x, z, yaw, roll = (sheet_w / 2 + gap), -0.3 * math.cos(i), 14, -3
        elif s == "T":
            x, z, yaw, roll = 0.8 * math.sin(i), sheet_h / 2 + gap, 0, 0
        else:
            x, z, yaw, roll = -0.8 * math.cos(i), -(sheet_h / 2 + gap), 0, 0
        out.append(LayerPose(img, y0 + i * spacing, s, x, z, yaw, roll))
    return out


def ease(u: float, kind: str = "out") -> float:
    u = min(1.0, max(0.0, u))
    if kind == "linear":
        return u
    if kind == "inout":
        return 0.5 - 0.5 * math.cos(math.pi * u)
    return 1.0 - (1.0 - u) ** 4 if kind == "out" else u


def sample_camera(keys: list[CameraKey], t: float) -> dict:
    """Camera pose at time t. A key with ease 'cut' jumps (no interpolation from the previous key)."""
    ks = sorted(keys, key=lambda k: k.t)
    if t <= ks[0].t:
        k = ks[0]
        return dict(y=k.y, x=k.x, z=k.z, focus_y=k.focus_y, fstop=k.fstop)
    for a, b in zip(ks, ks[1:]):
        if a.t <= t < b.t:
            if b.ease == "cut":
                k = a
                return dict(y=k.y, x=k.x, z=k.z, focus_y=k.focus_y, fstop=k.fstop)
            u = ease((t - a.t) / (b.t - a.t), b.ease)
            return {n: getattr(a, n) + (getattr(b, n) - getattr(a, n)) * u for n in ("y", "x", "z", "focus_y", "fstop")}
    k = ks[-1]
    return dict(y=k.y, x=k.x, z=k.z, focus_y=k.focus_y, fstop=k.fstop)


def gate_value(g: Gate, t: float) -> float:
    ks = sorted(g.keys)
    if t <= ks[0][0]:
        return ks[0][1]
    for (ta, va), (tb, vb) in zip(ks, ks[1:]):
        if ta <= t <= tb:
            return va + (vb - va) * (t - ta) / (tb - ta) if tb > ta else vb
    return ks[-1][1]


def build_recipe(images: list[str], *, t0: float, cuts: tuple[float, float, float], fps: int = 24,
                 spacing: float = 2.0, name: str = "layerflight") -> FlightRecipe:
    """The agent-ready-ad B beat: 2 bars, flight in bar 1 settles on the heading, cut on the downbeat, flight on to the core.

    ``images``: 5 source sheets (front to back). ``cuts`` = (start, mid, end) downbeats.
    """
    a, b, c = cuts
    heading_y, lens = 15.0, 50.0
    d1 = 7.0  # camera standoff at the heading settle
    cam_y1 = heading_y - d1
    stack = layer_stack(images[:3], 1.5, spacing, "LRT") + layer_stack(images[3:] + [images[2], images[0]], 17.5, spacing, "LRTR")
    cam_f, super_y, core_y = 26.0, 27.9, 28.8
    s0 = a + 0.80   # settle begins to land
    cam = [
        CameraKey(a, -3.0, -0.9, 0.5, 1.5, 1.8),
        CameraKey(s0, cam_y1, 0.0, 0.0, heading_y, 1.0, "out"),
        CameraKey(b - 0.02, cam_y1 + 0.10, 0.0, 0.0, heading_y, 1.0, "linear"),
        CameraKey(b, 15.4, 0.35, 0.05, 20.0, 2.8, "cut"),
        CameraKey(b + 0.55, cam_f - 0.05, 0.0, 0.0, super_y, 5.6, "out"),
        CameraKey(b + 1.16, cam_f, 0.0, 0.0, super_y, 5.6, "linear"),
        CameraKey(b + 1.30, cam_f + 0.04, 0.0, 0.0, core_y, 5.6, "inout"),
        CameraKey(c, cam_f + 0.10, 0.0, 0.0, core_y, 5.6, "linear"),
    ]
    gates = {
        "haze": Gate([(a, 0.0), (a + 0.25, 1.0), (s0 - 0.15, 0.9), (s0 + 0.12, 0.0), (b - 0.001, 0.0), (b, 1.0),
                      (b + 0.40, 0.8), (b + 0.62, 0.0), (c, 0.0)]),
    }
    gates["particles"] = Gate(list(gates["haze"].keys))
    fonts = {"sans": r"C:\SpectraCut\jobs\agent-ready-ad\ld\kit\fonts\InterVariable.ttf",
             "serif": r"C:\Windows\Fonts\georgiai.ttf", "mono": r"C:\Windows\Fonts\consolab.ttf"}
    grey = (0.62, 0.64, 0.68)
    items = [
        TypeItem([TypeSeg("Turn websites into ", "sans"), TypeSeg("clean data.", "serif", True)], heading_y, 0.55, 3.35,
                 a + 0.80, b, 0.8),
        TypeItem([TypeSeg("VISITOR 01 \u00b7 PEOPLE", "mono", color=grey)], heading_y, -0.52, 1.25, a + 1.00, b, 1.0),
        TypeItem([TypeSeg("People get the ", "serif"), TypeSeg("page.", "serif", True)], heading_y, -0.92, 2.4, a + 1.10, b, 1.0),
        TypeItem([TypeSeg("VISITOR 02 \u00b7 AGENTS", "mono", color=grey)], super_y, -0.12, 0.62, b + 0.12, b + 1.17, 1.0),
        TypeItem([TypeSeg("Agents can ask for ", "serif"), TypeSeg("markdown.", "serif", True)], super_y, -0.25, 0.92,
                 b + 0.16, b + 1.17, 1.0),
    ]
    core = dict(y=core_y, z=0.24, width=2.1, crop=0.24, a="termA.png", b="termB.png", swap_t=b + 1.17)
    return FlightRecipe(name, a, c, fps, [a, b, c], stack, cam, gates, items, fonts, core, lens_mm=lens)
