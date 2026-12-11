"""Virtual-camera maths and the low-key finish. Everything is deterministic; frames are float32 RGB 0..1, top row first.

Operated moves come from ``camera_realism.motion`` (dolly overshoot-and-settle, shake profiles, lagged critically damped
focus pulls); this module only maps them onto pixels. A 180 degree shutter is a temporal supersample over half the frame time.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image

from spectracut_engine.camera_realism import motion as M, finish as F, lowkey as LK


# ---- shutter -------------------------------------------------------------------------------------------------------
def shutter_times(t: float, fps: float = 24.0, shutter_deg: float = 180.0, n: int = 6) -> list:
    """``n`` sample times centred on frame time ``t`` spanning the open shutter (shutter_deg/360 of a frame)."""
    exp = shutter_deg / 360.0 / fps
    return [t - exp / 2 + (k + 0.5) / n * exp for k in range(n)]


def accumulate_shutter(render_at, t: float, fps: float = 24.0, shutter_deg: float = 180.0, n: int = 6):
    """Average ``render_at(t_sub) -> float32 HxWx3`` over the open shutter (linear-light would be purer; the sources here
    are display-referred and the extra step changes nothing visible at these exposures)."""
    acc = None
    for ts in shutter_times(t, fps, shutter_deg, n):
        f = render_at(ts)
        acc = f.astype(np.float32).copy() if acc is None else acc + f
    return acc / n


# ---- perspective / affine placement --------------------------------------------------------------------------------
def perspective_coeffs(dst_quad, src_w: int, src_h: int):
    """PIL PERSPECTIVE coefficients mapping OUTPUT pixels to SOURCE pixels, such that the output quad ``dst_quad``
    (TL, TR, BR, BL, pixels) is the whole source rectangle."""
    src = [(0, 0), (src_w, 0), (src_w, src_h), (0, src_h)]
    A, b = [], []
    for (X, Y), (x, y) in zip(dst_quad, src):
        A.append([X, Y, 1, 0, 0, 0, -X * x, -Y * x]); b.append(x)
        A.append([0, 0, 0, X, Y, 1, -X * y, -Y * y]); b.append(y)
    return tuple(np.linalg.solve(np.array(A, dtype=np.float64), np.array(b, dtype=np.float64)))


def quad_for_pose(w: float, h: float, out_w: int, out_h: int, cx: float, cy: float, scale: float, dx: float, dy: float,
                  roll_deg: float = 0.0):
    """Output-pixel quad (TL, TR, BR, BL) of a ``w x h`` sheet whose centre sits at (cx, cy) in the output, scaled by
    ``scale`` about the frame centre, shifted by (dx, dy) and rolled about the frame centre."""
    ox, oy = out_w / 2, out_h / 2
    r = math.radians(roll_deg); c, s = math.cos(r), math.sin(r)
    quad = []
    for ux, uy in ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)):
        x, y = (cx + ux - ox) * scale, (cy + uy - oy) * scale
        quad.append((ox + dx + x * c - y * s, oy + dy + x * s + y * c))
    return quad


def warp_quad(img: Image.Image, quad, out_size, resample=Image.BICUBIC) -> Image.Image:
    """Warp ``img`` (RGB/RGBA) so it fills ``quad`` in an ``out_size`` RGBA canvas (transparent elsewhere). Only the
    quad's bounding box is resampled, so small placements are cheap."""
    W, H = out_size
    xs = [p[0] for p in quad]; ys = [p[1] for p in quad]
    x0, y0 = max(int(math.floor(min(xs))) - 1, 0), max(int(math.floor(min(ys))) - 1, 0)
    x1, y1 = min(int(math.ceil(max(xs))) + 1, W), min(int(math.ceil(max(ys))) + 1, H)
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if x1 <= x0 or y1 <= y0: return canvas
    local = [(x - x0, y - y0) for x, y in quad]
    co = perspective_coeffs(local, img.width, img.height)
    rgba = img if img.mode == "RGBA" else img.convert("RGBA")
    piece = rgba.transform((x1 - x0, y1 - y0), Image.PERSPECTIVE, co, resample)
    canvas.paste(piece, (x0, y0))
    return canvas


# ---- operated camera -----------------------------------------------------------------------------------------------
@dataclass
class CameraPose:
    scale: float = 1.0
    dx: float = 0.0     # pixels
    dy: float = 0.0
    roll: float = 0.0   # degrees


@dataclass
class DollyIn:
    """A slow dolly-in on a flat subject: scale 1 -> 1+zoom over [t0, t1] with the operator's overshoot-and-settle."""
    t0: float = 0.25
    t1: float = 2.9
    zoom: float = 0.24
    overshoot: float = 0.07
    settle_hz: float = 1.0
    zeta: float = 0.5

    def scale(self, t: float) -> float:
        return 1.0 + self.zoom * M.dolly_curve(t, self.t0, self.t1, self.overshoot, self.settle_hz, self.zeta)


@dataclass
class Handheld:
    """Shake profile -> pixel pose. Rotation (yaw/pitch) shifts the image by f_px*tan(angle); position by f_px*pos/subject_m."""
    profile: str = "shoulder"
    focal_mm: float = 35.0
    sensor_w_mm: float = 24.89
    subject_m: float = 1.4
    width_px: int = 1920
    amount: float = 1.0
    seed: int = 7

    def __post_init__(self):
        p = M.PROFILES[self.profile]
        self._shake = M.Shake(M.ShakeProfile(**{**p.__dict__, "seed": self.seed}))

    @property
    def f_px(self) -> float: return self.focal_mm / self.sensor_w_mm * self.width_px

    def at(self, t: float) -> CameraPose:
        (px, py, _pz), (pitch, yaw, roll) = self._shake.at(t)
        f = self.f_px
        dx = f * math.tan(math.radians(yaw)) + f * px / self.subject_m
        dy = f * math.tan(math.radians(pitch)) + f * py / self.subject_m
        return CameraPose(1.0, dx * self.amount, dy * self.amount, roll * self.amount)


# ---- focus pull on a depth proxy -------------------------------------------------------------------------------------
def depth_ramp(h: int, w: int, tilt: float = 0.15) -> np.ndarray:
    """Depth proxy 0 (far, top) .. 1 (near, bottom) with a slight sideways tilt; the plate has no real depth."""
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    d = ys / max(h - 1, 1) * (1 - tilt) + xs / max(w - 1, 1) * tilt
    return np.clip(d, 0, 1).astype(np.float32)


def focus_blur(img: np.ndarray, depth: np.ndarray, focus_depth: float, max_radius_px: float, levels=(0.0, 2.0, 5.0, 10.0, 18.0)):
    """Defocus: per-pixel Gaussian radius = max_radius * |depth - focus| (0 in the focal plane), by blending a blur pyramid.
    ``max_radius_px`` is the radius at |depth - focus| = 1."""
    r = np.abs(depth - focus_depth) * max_radius_px
    lv = [l for l in levels if l <= max(max_radius_px, 1e-6)] or [0.0]
    if lv[-1] < r.max(): lv = lv + [float(r.max())]
    stack = [img if l == 0 else F.blur(img, l) for l in lv]
    out = np.empty_like(img)
    lv_a = np.array(lv, dtype=np.float32)
    idx = np.clip(np.searchsorted(lv_a, r, side="right") - 1, 0, len(lv) - 2) if len(lv) > 1 else np.zeros(r.shape, dtype=np.int32)
    if len(lv) == 1: return img.copy()
    lo, hi = lv_a[idx], lv_a[idx + 1]
    a = np.clip((r - lo) / np.maximum(hi - lo, 1e-6), 0, 1)[..., None]
    S = np.stack(stack, axis=0)
    ii = np.arange(img.shape[0])[:, None]; jj = np.arange(img.shape[1])[None, :]
    out = S[idx, ii, jj] * (1 - a) + S[idx + 1, ii, jj] * a
    return out.astype(np.float32)


# ---- low-key grade and finish --------------------------------------------------------------------------------------------
def lowkey_grade(img: np.ndarray, gain: float = 0.5, gamma: float = 1.15, sat: float = 0.75) -> np.ndarray:
    """Pull display-referred footage into the low-key look: darker, slightly desaturated, mid-tone gamma lift toward shadow."""
    y = F.luma(img)[..., None]
    x = y + (img - y) * sat
    return np.clip(x, 0, 1) ** gamma * gain


def lowkey_finish(img: np.ndarray, seed: int, spec: LK.LowKeySpec | None = None, grain: float = 0.028, vignette: float = 0.16,
                  tint=(0.985, 1.0, 1.03)) -> np.ndarray:
    """Lifted filmic floor (never crushed), soft shoulder, subtle vignette, a faint cool counter-tone in the lift, matched
    luma-weighted grain + sensor noise. Never sharpens."""
    spec = spec or LK.preset()
    x = F.shoulder(np.clip(img, 0, None), 0.88)
    x = F.vignette(x, vignette)
    lift = spec.black_lift
    x = lift * np.array(tint, dtype=np.float32) + (1 - lift) * x
    x = F.grain(x, grain, 1.25, 0.2, 0.004, seed, x.shape[1])
    return np.clip(x, 0.0, 1.0).astype(np.float32)
