"""Readability and house-rule gates on a Timeline (no renderer needed). Returns rhythm-style Violations."""
from __future__ import annotations

import re
from typing import Callable, Optional

import numpy as np

from spectracut_engine.rhythm.models import Violation

from .beats import Grid
from .models import FACES, Timeline
from .motion import hold_interval, line_bbox, line_state, placed, word_times

CLAIM_HOLD_S = 1.0
CUT_GUARD_FRAMES = 6
MIN_PX = 28.0            # at 1080 wide
MIN_PX_CLAIM = 40.0
MIN_CONTRAST_CLAIM = 4.5
MIN_CONTRAST = 3.0
DIM = 0.5                # phone at half brightness


def min_px_at_1080(tl: Timeline, size_frac: float) -> float:
    """Font px of a style once the frame is scaled to 1080 wide (the client's delivery test)."""
    return size_frac * tl.fmt.w * 1080.0 / tl.fmt.w


def _lin(c):
    c = np.asarray(c, dtype=np.float64) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def luminance(rgb) -> np.ndarray:
    l = _lin(rgb)
    return 0.2126 * l[..., 0] + 0.7152 * l[..., 1] + 0.0722 * l[..., 2]


def hex_rgb(h: str):
    return [int(h[i:i + 2], 16) for i in (1, 3, 5)]


def contrast_ratio(text_hex: str, bg_rgb: np.ndarray, brightness: float = DIM, percentile: float = 90.0) -> float:
    """WCAG ratio of the text against the BRIGHTEST plausible background in its bbox (``percentile`` of its luminance), with
    the screen dimmed to ``brightness`` (linear-light scale, applied to both)."""
    lt = float(luminance(hex_rgb(text_hex))) * brightness
    lb = float(np.percentile(luminance(bg_rgb.reshape(-1, 3)), percentile)) * brightness
    hi, lo = max(lt, lb), min(lt, lb)
    return (hi + 0.05) / (lo + 0.05)


def _lum_hex(h):
    return float(luminance(hex_rgb(h)))


def check(tl: Timeline, bg: Optional[Callable[[float], np.ndarray]] = None) -> list[Violation]:
    """All gates. ``bg(t)`` returns the footage frame (HxWx3 uint8, canvas size) for the contrast gate (skipped if None)."""
    V: list[Violation] = []
    add = lambda code, where, msg, sev="error": V.append(Violation(code=code, severity=sev, where=where, msg=msg))
    fps, g = tl.fps, Grid.of(tl)
    f = tl.fmt
    sl, st, sr, sb = f.safe

    # --- anti-slop: family, weights, accent, colours
    weights = {FACES[tl.styles[n].face][1] for n in {l.style for l in tl.lines}}
    if len(weights) > 2:
        add("WEIGHTS", "styles", f"{len(weights)} weights in use ({sorted(weights)}); max 2")
    if tl.accent.color.lower() not in tl.accent.allowed:
        add("ACCENT_COLOR", "accent", f"{tl.accent.color} is not one of the allowed mark colours {list(tl.accent.allowed)}")
    uses = [f"{l.id}:{l.accent_word}" for l in tl.lines if l.accent_word is not None] + [r.id for r in tl.rules if r.accent]
    if len(uses) > 1:
        add("ACCENT_ONCE", ",".join(uses), "the accent colour is used more than once")
    ink = [s.color.lower() for s in tl.styles.values()]
    for c in ink:
        l = _lum_hex(c)
        if c == tl.accent.color.lower():
            add("ACCENT_AS_INK", c, "a style uses the accent colour as its ink; the accent is one word or one rule, once")
        elif 0.12 < l < 0.6:
            add("INK_COLOUR", c, "text ink must be near-white or near-black (saturated or mid-tone ink reads as a second accent)")
        elif max(hex_rgb(c)) - min(hex_rgb(c)) > 24:
            add("INK_COLOUR", c, "text ink must be neutral")

    # --- per line
    for l in tl.lines:
        stl = tl.styles[l.style]
        px = min_px_at_1080(tl, stl.size)
        need = l.min_px or (MIN_PX_CLAIM if l.role == "claim" else MIN_PX)
        if px + 1e-6 < need:
            add("MIN_PX", l.id, f"{px:.0f}px at 1080 wide < {need:.0f}px")
        lay, x0, y0, offs = placed(tl, l)
        times = word_times(tl, l)
        for i, t in enumerate(times):
            if l.word_at is not None and not g.on_grid(t, fps):
                add("OFF_GRID", f"{l.id}[{i}]", f"word in-time {t:.3f}s is not on a beat/accent/subdivision")
        if l.word_at is None and not g.on_grid(l.t_in, fps):
            add("OFF_GRID", l.id, f"line in-time {l.t_in:.3f}s is not on the grid")
        if not l.world:
            if x0 < sl - 0.5 or x0 + lay.w > f.w - sr + 0.5 or y0 < st - 0.5 or y0 + lay.h > f.h - sb + 0.5:
                add("SAFE_AREA", l.id, f"block {x0:.0f},{y0:.0f} {lay.w:.0f}x{lay.h:.0f} leaves the safe area {f.safe}")
        if l.role == "claim":
            s0, s1 = hold_interval(tl, l)
            if s1 - s0 < CLAIM_HOLD_S - 1e-6:
                add("CLAIM_HOLD", l.id, f"claim holds still for {s1 - s0:.2f}s (settled {s0:.2f}s, exits {s1:.2f}s); need >= {CLAIM_HOLD_S}s")
            for c in tl.cuts:
                if times and times[0] - 1e-9 <= c < times[0] + CUT_GUARD_FRAMES / fps - 1e-9:
                    add("CUT_GUARD", l.id, f"picture cut at {c:.3f}s inside the first {CUT_GUARD_FRAMES} frames of the claim reveal")
            for s in tl.shifts:
                if s0 - 1e-9 < s.t + s.dur_f / fps and s.t < s1 and l.world:
                    add("SHIFT_IN_READ", l.id, f"layout shift at {s.t:.2f}s overlaps the claim's read window {s0:.2f}-{s1:.2f}s")
            for o in tl.lines:
                if o is l:
                    continue
                for k in range(round(s0 * fps), round(s1 * fps)):
                    t = k / fps
                    a, b = line_bbox(tl, l, t), line_bbox(tl, o, t)
                    if a and b and _overlap(a, b):
                        add("CROSSES_CLAIM", f"{o.id}->{l.id}", f"{o.id} overlaps claim {l.id} while it is held ({t:.2f}s)")
                        break
        if l.ride and l.role == "claim":
            s0, s1 = hold_interval(tl, l)
            if l.ride.release_t + (l.ride.release_f / fps) > s0 + 1e-6:
                add("RIDE_IN_READ", l.id, "claim still rides the camera after it settles")
        # contrast on the held frame
        if bg is not None:
            s0, s1 = hold_interval(tl, l)
            tm = min(s1 - 1.0 / fps, (s0 + s1) / 2)
            bb = line_bbox(tl, l, tm)
            if bb:
                x0b, y0b, x1b, y1b = [int(round(v)) for v in bb]
                fr = bg(tm + 0.0)
                crop = fr[max(y0b, 0):min(y1b, fr.shape[0]), max(x0b, 0):min(x1b, fr.shape[1])]
                if crop.size:
                    need = MIN_CONTRAST_CLAIM if l.role == "claim" else MIN_CONTRAST
                    cr = contrast_ratio(stl.color, crop)
                    if cr < need:
                        add("CONTRAST", l.id, f"contrast {cr:.1f}:1 at 50% brightness over the footage < {need}:1")
                    if l.accent_word is not None:
                        ca = contrast_ratio(tl.accent.color, crop)
                        if ca < need:
                            add("CONTRAST", l.id + ":accent", f"accent contrast {ca:.1f}:1 < {need}:1")
    # shifts must not overlap any claim read (screen-fixed claims never move; world claims checked above)
    return V


def _overlap(a, b, pad=0.0):
    return a[0] < b[2] - pad and b[0] < a[2] - pad and a[1] < b[3] - pad and b[1] < a[3] - pad
