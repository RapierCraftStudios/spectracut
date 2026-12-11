"""Lens distortion (Blender/libmv polynomial model) in numpy: undistort / redistort images and points, overscan size.

Normalised coordinates are pixel offsets from the principal point divided by the focal length in pixels. The model maps an
undistorted radius to the distorted one: ``x_d = x_u (1 + k1 r^2 + k2 r^4 + k3 r^6)`` (what the Movie Distortion node uses).
CG is rendered undistorted (with ``overscan``), then ``redistort`` warps it onto the plate.
"""
from __future__ import annotations

import numpy as np

from ..camera_realism.finish import sample


def distort_norm(xu, yu, k):
    r2 = xu * xu + yu * yu
    s = 1.0 + k[0] * r2 + k[1] * r2 * r2 + k[2] * r2 ** 3
    return xu * s, yu * s


def undistort_norm(xd, yd, k, iters: int = 12):
    xu, yu = xd.copy(), yd.copy()
    for _ in range(iters):
        r2 = xu * xu + yu * yu
        s = 1.0 + k[0] * r2 + k[1] * r2 * r2 + k[2] * r2 ** 3
        xu, yu = xd / s, yd / s
    return xu, yu


def _grid(w, h):
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    return xs, ys


def redistort(arrs, out_w, out_h, focal_px, k, principal=None, src_offset=(0.0, 0.0)):
    """Warp undistorted render(s) onto the distorted plate frame. ``arrs``: list of (H, W[, C]) float arrays, possibly bigger
    than the output (overscan, centred on the output centre; ``src_offset`` = extra (dx, dy) px if not). Returns a list."""
    k = tuple(k) + (0.0,) * (3 - len(k))
    cx, cy = principal if principal is not None else ((out_w - 1) / 2, (out_h - 1) / 2)
    xs, ys = _grid(out_w, out_h)
    xd, yd = (xs - cx) / focal_px, (ys - cy) / focal_px
    xu, yu = undistort_norm(xd, yd, k)
    outs = []
    for a in arrs:
        sh, sw = a.shape[:2]
        sx = xu * focal_px + cx + ((sw - out_w) / 2 + src_offset[0])
        sy = yu * focal_px + cy + ((sh - out_h) / 2 + src_offset[1])
        outs.append(sample(a, sx, sy))
    return outs


def undistort(img, focal_px, k, principal=None):
    """Distorted plate -> undistorted image of the same size (for tracking checks / clean plates)."""
    k = tuple(k) + (0.0,) * (3 - len(k))
    h, w = img.shape[:2]
    cx, cy = principal if principal is not None else ((w - 1) / 2, (h - 1) / 2)
    xs, ys = _grid(w, h)
    xd, yd = distort_norm((xs - cx) / focal_px, (ys - cy) / focal_px, k)
    return sample(img, xd * focal_px + cx, yd * focal_px + cy)


def overscan_factor(w, h, focal_px, k, margin: float = 1.02):
    """Linear scale (>= 1) of the undistorted render needed to cover the whole distorted frame."""
    k = tuple(k) + (0.0,) * (3 - len(k))
    cx, cy = (w - 1) / 2, (h - 1) / 2
    t = np.linspace(0, 1, 64)
    bx = np.concatenate([t * (w - 1), t * (w - 1), np.zeros(64), np.full(64, w - 1.0)])
    by = np.concatenate([np.zeros(64), np.full(64, h - 1.0), t * (h - 1), t * (h - 1)])
    xu, yu = undistort_norm((bx - cx) / focal_px, (by - cy) / focal_px, k)
    sx = np.abs(xu * focal_px).max() / (w / 2); sy = np.abs(yu * focal_px).max() / (h / 2)
    return float(max(1.0, sx, sy) * margin)
