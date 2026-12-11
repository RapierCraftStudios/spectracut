"""Depth-consistent defocus for a real still plate (insert mode, locked off). Pure numpy.

The plate itself is sharp everywhere, so a CG insert focused at one plane only looks filmed if the plate's own foreground and
background objects are defocused by the SAME thin-lens model. Doing that with a blur-inside-a-polygon leaves a hard edge and a
grey ghost (the blur reaches outside the object, the matte stops short). This module does it properly:

- ``coc_px`` / ``sigma_px``: thin-lens circle of confusion (diameter) in plate pixels for an object at a distance, and the
  gaussian sigma that approximates the disc (std of a uniform disc of diameter d is d/4).
- ``silhouette_matte``: soft matte of a dark object against a brighter wall, refined with an edge-aware guided filter.
- ``fill_behind``: colour extended into the matte from outside (normalised convolution), so a blurred layer never drags
  the wrong colour in and the layer behind it is complete.
- ``variable_blur``: per-pixel sigma (stack of gaussians, linear interpolation between levels).
- ``layered_defocus``: back-to-front defocus. Each layer carries its own matte and sigma; it is blurred WITH its alpha and
  composited over the (already defocused) layers behind, so an occluder hides what is behind it and its soft edge is
  physically correct (no ghost, no arc).
"""
from __future__ import annotations

import numpy as np


# ---------------------------------------------------------------- thin lens
def coc_px(dist_m, focus_m, focal_mm, fstop, sensor_width_mm, width_px):
    """Circle-of-confusion DIAMETER in image pixels for an object at ``dist_m`` with focus at ``focus_m`` (thin lens)."""
    f = focal_mm / 1000.0
    dist_m = np.asarray(dist_m, dtype=np.float64)
    c_m = (f * f / (fstop * (focus_m - f))) * np.abs(dist_m - focus_m) / np.maximum(dist_m, 1e-6)    # on the sensor, metres
    return c_m * 1000.0 / sensor_width_mm * width_px


def sigma_px(dist_m, focus_m, focal_mm, fstop, sensor_width_mm, width_px, scale: float = 0.25):
    """Gaussian sigma (px) matching the defocus disc; a uniform disc of diameter d has std d/4."""
    return coc_px(dist_m, focus_m, focal_mm, fstop, sensor_width_mm, width_px) * scale


# ---------------------------------------------------------------- filters
def _box(a, r):
    """Mean over a (2r+1)^2 window, edge-replicated, via cumulative sums (works on (H, W) or (H, W, C))."""
    if r <= 0: return a.astype(np.float32, copy=True)
    p = np.pad(a, [(r, r), (r, r)] + [(0, 0)] * (a.ndim - 2), mode="edge").astype(np.float64)
    c = np.cumsum(p, axis=0); c = np.concatenate([np.zeros_like(c[:1]), c], 0); s = c[2 * r + 1:] - c[:-(2 * r + 1)]
    c = np.cumsum(s, axis=1); c = np.concatenate([np.zeros_like(c[:, :1]), c], 1); s = c[:, 2 * r + 1:] - c[:, :-(2 * r + 1)]
    return (s / float((2 * r + 1) ** 2)).astype(np.float32)


def guided_filter(guide, src, radius: int = 8, eps: float = 1e-3):
    """Edge-aware smoothing of ``src`` (H, W) steered by ``guide`` (H, W) (He et al.). Snaps a rough matte to real image edges."""
    I = np.asarray(guide, dtype=np.float32); p = np.asarray(src, dtype=np.float32)
    mI, mp = _box(I, radius), _box(p, radius)
    cov = _box(I * p, radius) - mI * mp; var = _box(I * I, radius) - mI * mI
    a = cov / (var + eps); b = mp - a * mI
    return _box(a, radius) * I + _box(b, radius)


def gaussian(a, sigma):
    """Separable gaussian blur on axes 0 and 1 (edge-replicated). ``sigma`` <= 0.05 returns a copy."""
    a = np.asarray(a, dtype=np.float32)
    if sigma <= 0.05: return a.copy()
    r = max(1, int(np.ceil(sigma * 3.5)))
    x = np.arange(-r, r + 1, dtype=np.float32); k = np.exp(-0.5 * (x / sigma) ** 2); k /= k.sum()
    def conv(arr, axis):
        pad = [(0, 0)] * arr.ndim; pad[axis] = (r, r)
        p = np.pad(arr, pad, mode="edge"); out = np.zeros(arr.shape, np.float32); n = arr.shape[axis]
        for i, kv in enumerate(k):
            sl = [slice(None)] * arr.ndim; sl[axis] = slice(i, i + n); out += kv * p[tuple(sl)]
        return out
    return conv(conv(a, 0), 1)


def _gauss_fast(a, sigma):
    """Gaussian blur that downsamples for big sigma (keeps the cost bounded on 3000x2000 plates)."""
    a = np.asarray(a, dtype=np.float32)
    if sigma <= 6: return gaussian(a, sigma)
    f = int(sigma // 3)                           # sigma/f >= 3 px after the box downsample
    h, w = a.shape[:2]; H2, W2 = h - h % f, w - w % f
    small = a[:H2, :W2].reshape(H2 // f, f, W2 // f, f, *a.shape[2:]).mean((1, 3))
    small = gaussian(small, sigma / f)
    up = np.repeat(np.repeat(small, f, 0), f, 1)
    out = np.empty_like(a); out[:H2, :W2] = up
    if H2 < h: out[H2:, :W2] = up[-1:, :]
    if W2 < w: out[:, W2:] = out[:, W2 - 1:W2]
    # one small smoothing pass removes the f-pixel steps
    return gaussian(out, f * 0.6)


def smoothstep(e0, e1, x):
    t = np.clip((np.asarray(x, dtype=np.float32) - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)


# ---------------------------------------------------------------- matte / fill
def silhouette_matte(luma, roi, dark: float, light: float, radius: int = 6, eps: float = 2e-4, roi_feather: float = 3.0):
    """Soft matte (1 = object) of a DARK object against a brighter wall inside ``roi`` (H, W 0..1; keep it generously larger than the
    object: the matte only ever comes from the luminance, the ROI merely excludes unrelated dark areas). ``dark``: luma at/below which a pixel
    is fully object; ``light``: luma at/above which it is fully background. Edges are refined with a guided filter on the luma."""
    L = np.asarray(luma, dtype=np.float32)
    a = 1.0 - smoothstep(dark, light, L)
    r = gaussian(np.asarray(roi, dtype=np.float32), roi_feather) if roi_feather > 0 else np.asarray(roi, dtype=np.float32)
    a = a * np.clip(r, 0, 1)
    return np.clip(guided_filter(L, a, radius, eps), 0, 1)


def refine_matte(rough, guide_luma, radius: int = 6, eps: float = 2e-4):
    """Snap a hand-drawn (feathered) matte to real edges of the guide luma with the guided filter."""
    return np.clip(guided_filter(guide_luma, rough, radius, eps), 0, 1)


def fill_behind(img, alpha, radius: float = 24.0, scales: int = 4):
    """Replace the pixels where ``alpha`` ~ 1 with the colour of the surroundings (normalised convolution at growing radii, the finest
    scale that has enough support wins). Original pixels are kept where alpha ~ 0."""
    a = np.asarray(img, dtype=np.float32); al = np.clip(np.asarray(alpha, dtype=np.float32), 0, 1)
    w = (1.0 - al) ** 2
    est = None; cov_done = np.zeros(a.shape[:2], np.float32)
    for i in range(scales):
        s = radius * (2 ** i)
        den = _gauss_fast(w, s); num = _gauss_fast(a * w[..., None], s)
        ext = num / np.maximum(den[..., None], 1e-6)
        cov = np.clip(den / 0.25, 0, 1)
        if est is None: est = ext; cov_done = cov
        else:
            take = np.clip(cov - cov_done, 0, 1)[..., None]
            est = est * (1 - take) + ext * take; cov_done = np.maximum(cov_done, cov)
    return a * (1 - al[..., None]) + est * al[..., None]


def extend_foreground(img, alpha, radius: float = 10.0):
    """Colour of the object pushed outward past its edge (so blurring the premultiplied layer does not pull the wall in)."""
    a = np.asarray(img, dtype=np.float32); w = np.clip(np.asarray(alpha, dtype=np.float32), 0, 1) ** 2
    num = _gauss_fast(a * w[..., None], radius); den = _gauss_fast(w, radius)
    ext = num / np.maximum(den[..., None], 1e-5)
    keep = np.clip(w * 2, 0, 1)[..., None]
    return a * keep + ext * (1 - keep)


# ---------------------------------------------------------------- blur
def variable_blur(img, sigma_map, levels=(0.0, 0.7, 1.5, 2.5, 4.0, 6.0, 9.0, 14.0, 20.0)):
    """Per-pixel gaussian blur of ``img`` (H, W, C) with sigma from ``sigma_map`` (H, W); linear blend between two stack levels."""
    a = np.asarray(img, dtype=np.float32); s = np.clip(np.asarray(sigma_map, dtype=np.float32), levels[0], levels[-1])
    lv = np.asarray(levels, dtype=np.float32)
    stack = [a if l <= 0.05 else _gauss_fast(a, float(l)) for l in lv]
    idx = np.clip(np.searchsorted(lv, s, side="right") - 1, 0, len(lv) - 2)
    t = (s - lv[idx]) / (lv[idx + 1] - lv[idx])
    out = np.zeros_like(a)
    for k in range(len(lv) - 1):
        sel = idx == k
        if not sel.any(): continue
        wt = t[sel][:, None]
        out[sel] = stack[k][sel] * (1 - wt) + stack[k + 1][sel] * wt
    return out


def layered_defocus(base, base_sigma, layers):
    """``base``: (H, W, 3) plate with every layer's object REMOVED (use ``fill_behind``); ``base_sigma``: scalar or (H, W) map for it.
    ``layers``: back-to-front list of dicts {alpha (H, W), sigma (float), color (H, W, 3) optional (object colours, default: base)}.
    Returns (image, blur_amount) where blur_amount (H, W, 0..1) says how much of the pixel was blurred (use it to re-grain)."""
    base = np.asarray(base, dtype=np.float32)
    out = variable_blur(base, base_sigma) if np.ndim(base_sigma) else _gauss_fast(base, float(base_sigma))
    amt = np.clip(np.asarray(base_sigma, dtype=np.float32) / 2.0, 0, 1) * np.ones(base.shape[:2], np.float32)
    for ly in layers:
        a = np.clip(np.asarray(ly["alpha"], dtype=np.float32), 0, 1); s = float(ly["sigma"])
        col = extend_foreground(np.asarray(ly.get("color", base), dtype=np.float32), a, max(4.0, s * 1.5))
        pc = _gauss_fast(col * a[..., None], s); pa = _gauss_fast(a, s)
        out = pc + out * (1 - pa[..., None])
        amt = np.maximum(amt * (1 - pa), np.clip(s / 2.0, 0, 1) * pa)
    return out, amt
