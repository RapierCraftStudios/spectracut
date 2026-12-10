"""Device library: real-world dimensions (metres) and the analytic geometry every other layer shares.

All four ids are built procedurally (see ``blender/scene.py``). They are deliberately generic: uniform bezels, no
notch, no camera island, no logos, neutral finishes. Dimensions describe a *class* of product, not a model.

Local device frame: +x right, +y towards the back, +z up, origin on the desk below the footprint centre.
A device is a *panel* (body slab + glass) that leans back by ``tilt_deg`` from vertical about the panel origin:
  up = (0, sin t, cos t)      normal out of the glass n = (0, -cos t, sin t)
For a laptop the panel is the lid (origin at the hinge), for a phone/tablet it leans or lies flat, for a monitor it
sits on a neck.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

LIBRARY_IDS = ("laptop14", "phone61", "tablet11", "monitor27")


@dataclass(frozen=True)
class LibEntry:
    id: str
    label: str
    panel_w: float          # body width (across the panel)
    panel_h: float          # body height (up the panel)
    panel_d: float          # slab thickness
    screen_w: float
    screen_h: float
    bezel_bottom: float     # distance from panel bottom edge to the glass edge
    corner_r: float         # panel corner radius
    px: tuple[int, int]     # native capture resolution for the screen
    edge: float             # edge bevel width


# Real-world class dimensions. 16:10 laptop, 19.5:9 phone, 4:3-ish tablet, 16:9 monitor.
LIB: dict[str, LibEntry] = {
    "laptop14": LibEntry("laptop14", "14-inch laptop", 0.312, 0.204, 0.0052, 0.296, 0.185, 0.012, 0.006, (2880, 1800), 0.0016),
    "phone61": LibEntry("phone61", "6.1-inch phone", 0.0716, 0.1476, 0.0078, 0.0650, 0.1407, 0.0034, 0.0105, (1170, 2532), 0.0011),
    "tablet11": LibEntry("tablet11", "11-inch tablet", 0.2476, 0.1785, 0.0059, 0.2291, 0.1599, 0.0093, 0.0085, (2400, 1675), 0.0013),
    "monitor27": LibEntry("monitor27", "27-inch monitor", 0.614, 0.358, 0.0150, 0.5976, 0.3361, 0.0140, 0.004, (2560, 1440), 0.0015),
}

# laptop base (deck) dimensions
LAPTOP_BASE = {"w": 0.312, "d": 0.221, "h": 0.0135}
MONITOR_STAND = {"foot_w": 0.24, "foot_d": 0.20, "foot_h": 0.012, "neck_w": 0.06, "neck_d": 0.018, "panel_bottom": 0.095}

FINISHES = {   # neutral, non-signature anodised/coated finishes: linear base colour
    "graphite": (0.052, 0.054, 0.060),
    "onyx": (0.018, 0.019, 0.021),
    "slate": (0.110, 0.118, 0.135),
    "mist": (0.300, 0.310, 0.330),
}


def entry(kind: str) -> LibEntry:
    try:
        return LIB[kind]
    except KeyError:
        raise ValueError(f"unknown library id {kind!r}; known: {', '.join(LIBRARY_IDS)}") from None


def geometry(kind: str, *, tilt_deg: float | None = None, lid_angle_deg: float = 108.0, orientation: str | None = None,
             width_m: float | None = None, height_m: float | None = None, depth_m: float | None = None) -> dict:
    """Resolved panel geometry for one device. ``tilt_deg``: lean from vertical (phone/tablet/monitor); laptops use
    ``lid_angle_deg`` (deck-to-lid opening angle). Optional dimension overrides rescale the panel and glass."""
    e = entry(kind)
    pw, ph, pd, sw, sh, bb, r = e.panel_w, e.panel_h, e.panel_d, e.screen_w, e.screen_h, e.bezel_bottom, e.corner_r
    if orientation == "portrait" and kind == "tablet11":
        pw, ph, sw, sh = ph, pw, sh, sw
    elif orientation == "landscape" and kind == "phone61":
        pw, ph, sw, sh = ph, pw, sh, sw
    if width_m:
        k = width_m / pw
        pw, ph, sw, sh, bb, r = pw * k, ph * k, sw * k, sh * k, bb * k, r * k
    elif height_m:
        k = height_m / ph
        pw, ph, sw, sh, bb, r = pw * k, ph * k, sw * k, sh * k, bb * k, r * k
    if depth_m:
        pd = depth_m
    px = e.px if (sw >= sh) == (e.px[0] >= e.px[1]) else (e.px[1], e.px[0])
    g: dict = {
        "kind": kind, "panel_w": pw, "panel_h": ph, "panel_d": pd, "screen_w": sw, "screen_h": sh,
        "bezel_bottom": bb, "corner_r": r, "edge": e.edge, "px": list(px),
    }
    if kind == "laptop14":
        b = LAPTOP_BASE
        g.update(base=dict(b), tilt_deg=lid_angle_deg - 90.0, origin=[0.0, b["d"] / 2 - 0.004, b["h"]])
    elif kind == "monitor27":
        m = MONITOR_STAND
        g.update(stand=dict(m), tilt_deg=6.0 if tilt_deg is None else tilt_deg, origin=[0.0, 0.02, m["panel_bottom"]])
    else:   # phone / tablet: lean from vertical; 90 = lying flat. Origin = back-bottom edge, shifted so the footprint is centred
        t = (80.0 if kind == "tablet11" else 90.0) if tilt_deg is None else tilt_deg
        oy = -(ph * math.sin(math.radians(t))) / 2
        g.update(tilt_deg=t, origin=[0.0, oy, 0.0], stand=bool(10.0 < t < 85.0))
    return g
