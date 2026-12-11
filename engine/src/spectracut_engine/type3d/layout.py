"""Pure layout and legibility maths (no bpy)."""
from __future__ import annotations

import math
from spectracut_engine.camera.models import ease


def glyph_positions(text: str, advance, size: float, tracking: float = -0.015):
    """x offset (metres) of each character's origin. ``advance(prefix)`` returns the width in em of the prefix string
    (use blf.dimensions / font metrics so kerning is included). Tracking is added per glyph in em."""
    xs = []
    for i in range(len(text)):
        xs.append((advance(text[:i]) + i * tracking) * size)
    total = (advance(text) + (len(text) - 1) * tracking) * size if text else 0.0
    return xs, total


def shaped_positions(text: str, pen, size: float, tracking: float = -0.015, word_space: float = 0.0):
    """FINAL x (metres) of every character origin, from the shaped, kerned layout of the WHOLE string.

    ``pen(text, i)`` returns the pen position in em of character ``i`` inside the fully shaped ``text`` (advances of every
    preceding glyph, spaces included, plus kerning); ``pen(text, len(text))`` is the end of the line. Tracking (em) is added
    uniformly per character index; ``word_space`` (em, default 0) is an optional extra per space. Never sum per-glyph
    bounding boxes. Returns (xs, total_width_m)."""
    n = len(text)
    xs = [(pen(text, i) + i * tracking + text[:i].count(" ") * word_space) * size for i in range(n)]
    total = (pen(text, n) + max(n - 1, 0) * tracking + text.count(" ") * word_space) * size if n else 0.0
    return xs, total


def reveal_x(final_x: float, i: int, n: int, k: float, size: float) -> float:
    """Animated x of glyph ``i``: final position plus an offset that is exactly 0.0 when ``k`` is 0."""
    return final_x + (i - (n - 1) / 2) * k * size * 0.5


def track_in_state(t: float, i: int, n: int, t_in: float, dur: float, spread: float, stagger: float, ease_name: str = "expo_out"):
    """Glyph ``i`` of ``n`` at time ``t`` -> (extra_spread_em_multiplier, alpha).
    Glyphs converge from a wide tracking (spread) onto their final positions while fading in; the last glyph lands at
    t_in + dur. The offset applied to glyph x is ``(i - (n-1)/2) * spread_em * size * k`` with k returned here."""
    start = t_in + stagger * i
    u = (t - start) / max(dur - stagger * (n - 1), 1e-6) if dur > stagger * (n - 1) else (t - start) / max(dur, 1e-6)
    u = min(1.0, max(0.0, u))
    if u >= 1.0 - 1e-9:
        return 0.0, 1.0                                   # settled: offset exactly zero
    e = ease(ease_name, u)
    return (1.0 - e) * spread, min(1.0, u * 2.5)


def cap_height_px(cap_m: float, distance_m: float, lens_mm: float, sensor_w_mm: float = 36.0, res_x: int = 1920) -> float:
    """Projected cap height in output pixels for a face-on text at ``distance_m`` (pinhole)."""
    return cap_m * (lens_mm / distance_m) * (res_x / sensor_w_mm)


def legibility_ok(cap_px: float, res_y: int = 1080, min_px_at_1080: float = 28.0) -> bool:
    return cap_px * (1080.0 / res_y) >= min_px_at_1080


def bbox_screen_px(points_cam, lens_mm: float, sensor_w_mm: float = 36.0, res=(1920, 1080)):
    """Project camera-space points (x right, y up, z forward positive, metres) -> pixel bbox (x0, y0, x1, y1), y down."""
    pts = []
    for x, y, z in points_cam:
        if z <= 1e-6: continue
        f = lens_mm / sensor_w_mm * res[0]
        pts.append((res[0] / 2 + x / z * f, res[1] / 2 - y / z * f))
    if not pts: return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))
