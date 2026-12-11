"""Light match: practicals from 2D plate positions + depth guesses, colour temperature and intensity from the plate, and an
HDRI built from the plate for reflections/fill. Pure numpy (the Blender side lives in blender/render_cg.py)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import color
from .calib import StillSolve


@dataclass
class LightPlacement:
    name: str
    kind: str
    location: tuple
    rgb: tuple               # linear colour, luminance 1
    cct_k: float
    power_w: float
    size_m: float
    spot_deg: float
    aim: tuple | None

    def to_dict(self): return dict(self.__dict__)


def place_practicals(practicals, solve: StillSolve, plate_lin=None, default_cct: float | None = None) -> list:
    """2D position + depth guess -> 3D light. ``cct_k=None`` takes ``default_cct`` (plate estimate) or the plate highlights around the
    practical's own pixel region (a 31 px box) when ``plate_lin`` is given."""
    out = []
    for p in practicals:
        P = solve.unproject_depth(p.px, p.depth_m, p.depth_kind)
        cct = p.cct_k
        if cct is None:
            cct = default_cct
            if cct is None and plate_lin is not None:
                x, y = int(p.px[0]), int(p.px[1]); r = 15
                cct = color.estimate_cct(plate_lin, (max(x - r, 0), max(y - r, 0), 2 * r, 2 * r), lo_pct=80.0)[0]
            cct = cct or 6500.0
        out.append(LightPlacement(p.name, p.kind, tuple(float(v) for v in P), color.cct_to_rgb(cct), float(cct), p.power_w, p.size_m, p.spot_deg,
                                  tuple(p.aim) if p.aim else None))
    return out


def luminance_at(plate_lin, region, stat: str = "median") -> float:
    """Linear luminance of the plate in ``region`` = (x, y, w, h) (a grey card, or the desk near the insert point)."""
    x, y, w, h = [int(v) for v in region]
    L = color.luma(plate_lin[y:y + h, x:x + w])
    return float(np.median(L) if stat == "median" else L.mean())


def exposure_scale(target_lum: float, rendered_lum: float) -> float:
    """Multiplier on all light power so a surface renders at the plate's measured linear luminance."""
    if rendered_lum <= 0: raise ValueError("rendered luminance must be > 0")
    return float(target_lum / rendered_lum)


def calibrate_power(power: float, target_lum: float, rendered_lum: float, max_step: float = 8.0) -> float:
    """One Newton-free step (radiance is linear in power): new power = power * target/rendered, step clamped to ``max_step``x."""
    s = float(np.clip(exposure_scale(target_lum, rendered_lum), 1 / max_step, max_step)); return power * s


def reference_target(plate_lin, ref: dict) -> dict:
    """Plate luminance for a reference {"kind": "grey"|"desk"|"chrome", "region": [x, y, w, h], "albedo": 0.18}: for a grey card the
    illumination E satisfies L = albedo * E / pi, so we return both the luminance and the albedo-normalised irradiance proxy."""
    L = luminance_at(plate_lin, ref["region"])
    a = float(ref.get("albedo", 0.18))
    return {"luminance": L, "albedo": a, "irradiance_proxy": L / max(a, 1e-4), "kind": ref.get("kind", "grey")}


def _dir_to_equirect(d):
    """Blender world mapping: u = 0.5 - atan2(y, x) / 2pi, v = 0.5 + asin(z) / pi (v = 1 at the top of the image)."""
    u = 0.5 - np.arctan2(d[..., 1], d[..., 0]) / (2 * math.pi)
    v = 0.5 + np.arcsin(np.clip(d[..., 2], -1, 1)) / math.pi
    return u, v


def hdri_from_plate(plate_lin, solve: StillSolve, out_w: int = 512, highlight_gain: float = 4.0, highlight_knee: float = 0.8,
                    extension_blur: float = 0.06, floor_darken: float = 0.35):
    """Equirectangular environment from the plate: directions inside the plate frustum sample the plate (with a highlight boost to
    recover HDR range above ``highlight_knee`` display-linear), directions outside use an extension: the edge-clamped plate
    blurred in proportion to the angular distance outside the frame, then mixed toward the plate's mean colour; the lower
    hemisphere is the desk colour darkened (``floor_darken``). Returns float32 (H, W, 3) scene-linear, image row 0 = TOP.
    Write it with ``write_radiance_hdr``."""
    from ..camera_realism import finish
    H = out_w // 2
    uu, vv = np.meshgrid((np.arange(out_w) + 0.5) / out_w, (np.arange(H) + 0.5) / H)
    lon = (0.5 - uu) * 2 * math.pi; lat = (vv - 0.5) * math.pi
    # note vv increases downward here; flip so row 0 is the top (lat = +pi/2)
    lat = (0.5 - vv) * math.pi
    d = np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], -1)
    Rw2c = np.array(solve.R_w2c)                 # world axes in camera coords (columns)
    dc = d @ Rw2c.T                              # camera-space direction
    ph, pw = plate_lin.shape[:2]
    sx = solve.focal_px * dc[..., 0] / np.maximum(dc[..., 2], 1e-6) * (dc[..., 2] > 0) + solve.principal[0]
    sy = solve.focal_px * dc[..., 1] / np.maximum(dc[..., 2], 1e-6) * (dc[..., 2] > 0) + solve.principal[1]
    front = dc[..., 2] > 1e-6
    inside = front & (sx >= 0) & (sx <= pw - 1) & (sy >= 0) & (sy <= ph - 1)
    boosted = plate_lin.astype(np.float32).copy()
    L = color.luma(boosted)[..., None]
    k = highlight_knee ** 2.2
    boost = 1.0 + (highlight_gain - 1.0) * np.clip((L - k) / max(1 - k, 1e-3), 0, 1) ** 2
    boosted = boosted * boost
    sharp = finish.sample(boosted, sx, sy)
    soft = finish.blur(boosted, pw * extension_blur) if pw * extension_blur > 1 else boosted
    mean = boosted.reshape(-1, 3).mean(0)
    soft_s = finish.sample(soft, np.clip(sx, 0, pw - 1), np.clip(sy, 0, ph - 1))
    # angular distance outside the frame -> blend weight toward the mean colour
    fov_h = 2 * math.atan(pw / (2 * solve.focal_px)); fov_v = 2 * math.atan(ph / (2 * solve.focal_px))
    ax = np.abs(np.arctan2(dc[..., 0], dc[..., 2])); ay = np.abs(np.arctan2(dc[..., 1], dc[..., 2]))
    out_ang = np.maximum(ax - fov_h / 2, 0) + np.maximum(ay - fov_v / 2, 0)
    w_mean = np.clip(out_ang / 1.2, 0, 1)[..., None] ** 0.8
    ext = soft_s * (1 - w_mean) + mean * 0.7 * w_mean
    ext = np.where(front[..., None], ext, mean * 0.7)
    below = (d[..., 2] < 0)[..., None]
    fade = np.clip(-d[..., 2] * 3, 0, 1)[..., None]
    ext = np.where(below, ext * (1 - fade) + mean * floor_darken * fade, ext)       # only the extension is invented; the plate stays as shot
    env = np.where(inside[..., None], sharp, ext)
    return np.maximum(env, 0).astype(np.float32)


def write_radiance_hdr(path, rgb):
    """Minimal Radiance .hdr (RGBE, flat/uncompressed) writer: Blender reads it as an environment texture. Row 0 = top."""
    a = np.asarray(rgb, dtype=np.float32); h, w = a.shape[:2]
    m = a.max(axis=2); e = np.zeros((h, w), dtype=np.int32)
    nz = m > 1e-32
    mant, ex = np.frexp(m[nz]); e[nz] = ex
    scale = np.zeros((h, w), dtype=np.float32); scale[nz] = mant * 256.0 / np.maximum(m[nz], 1e-32)
    rgbe = np.zeros((h, w, 4), dtype=np.uint8)
    rgbe[..., :3] = np.clip(a * scale[..., None], 0, 255).astype(np.uint8)
    rgbe[..., 3] = np.where(nz, e + 128, 0).astype(np.uint8)
    with open(path, "wb") as f:
        f.write(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y %d +X %d\n" % (h, w))
        f.write(rgbe.tobytes())
    return str(path)


def read_radiance_hdr(path):
    with open(path, "rb") as f:
        data = f.read()
    i = data.index(b"\n\n") + 2; j = data.index(b"\n", i)
    hdr = data[i:j].split(); h, w = int(hdr[1]), int(hdr[3])
    px = np.frombuffer(data[j + 1:j + 1 + h * w * 4], dtype=np.uint8).reshape(h, w, 4).astype(np.float32)
    f = np.where(px[..., 3:4] > 0, np.ldexp(1.0, (px[..., 3:4] - 136).astype(np.int32)), 0.0)
    return px[..., :3] * f
