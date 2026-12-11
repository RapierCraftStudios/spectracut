"""Measure the plate and match the CG to it (display-referred numpy): percentiles, black level + toe, highlight roll-off, white
balance, lateral CA, vignette, and depth-driven defocus. Reuses ``camera_realism.finish`` / ``optics`` for the lens effects."""
from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np

from ..camera_realism import finish, optics
from .color import luma

QS = (0.5, 1, 5, 25, 50, 75, 95, 99, 99.5)


def ring_mask(mask, px: int):
    """Ring of ``px`` pixels around ``mask`` (bool H, W), excluding the mask. Box dilation by repeated max (numpy only)."""
    m = mask.astype(np.uint8)
    d = m.copy()
    step = max(1, px // 8)
    for _ in range(int(np.ceil(px / step))):
        p = np.pad(d, step, mode="edge")
        d = np.maximum.reduce([p[s:s + d.shape[0], t:t + d.shape[1]] for s in (0, step, 2 * step) for t in (0, step, 2 * step)])
    return (d > 0) & ~mask


@dataclass
class PlateStats:
    luma_pct: dict           # q -> display luma
    rgb_pct: dict            # q -> [r, g, b]
    n: int

    def to_dict(self): return asdict(self)


def percentiles(img, region=None, qs=QS) -> PlateStats:
    a = np.asarray(img, dtype=np.float32)
    px = a[region] if region is not None else a.reshape(-1, 3)
    L = luma(px)
    return PlateStats({float(q): float(np.percentile(L, q)) for q in qs}, {float(q): [float(v) for v in np.percentile(px, q, axis=0)] for q in qs}, int(len(px)))


def _pchip(x, y):
    """Monotone cubic (Fritsch-Carlson) interpolant as a callable on numpy arrays (x strictly increasing)."""
    x = np.asarray(x, dtype=np.float64); y = np.asarray(y, dtype=np.float64)
    h = np.diff(x); d = np.diff(y) / h
    m = np.zeros_like(y); m[0], m[-1] = d[0], d[-1]
    for i in range(1, len(x) - 1):
        m[i] = 0.0 if d[i - 1] * d[i] <= 0 else 2 * d[i - 1] * d[i] / (d[i - 1] + d[i])
    def f(t):
        t = np.clip(np.asarray(t, dtype=np.float64), x[0], x[-1])
        i = np.clip(np.searchsorted(x, t) - 1, 0, len(h) - 1)
        s = (t - x[i]) / h[i]
        h00 = 2 * s ** 3 - 3 * s ** 2 + 1; h10 = s ** 3 - 2 * s ** 2 + s; h01 = -2 * s ** 3 + 3 * s ** 2; h11 = s ** 3 - s ** 2
        return h00 * y[i] + h10 * h[i] * m[i] + h01 * y[i + 1] + h11 * h[i] * m[i + 1]
    return f


@dataclass
class LevelCurve:
    black_in: list           # per-channel CG black (p0.5 of the CG region)
    black_out: list          # per-channel plate black (p0.5 of the plate region)
    toe_gamma: float
    highlight_cap: float | None
    wb_gains: list

    def to_dict(self): return asdict(self)


def _floor(px, frac: float = 0.02):
    """Per-channel black floor: median of the darkest ``frac`` of the pixels (robust against the noise tail of a single percentile)."""
    L = luma(px); thr = np.percentile(L, frac * 100)
    return np.median(px[L <= thr], axis=0)


def fit_levels(cg_rgb, cg_mask, plate_rgb, plate_region, match_black=True, match_toe=True, match_highlights=True, match_wb=True,
               wb_strength: float = 0.8) -> LevelCurve:
    """Fit black level, toe, highlight cap and white balance of the CG (straight display RGB, ``cg_mask`` bool) to the plate
    pixels in ``plate_region`` (bool mask). Black = per-channel floor (median of the darkest 2%); toe = gamma on the low half so the p5 shape matches."""
    cg = cg_rgb[cg_mask]; pl = plate_rgb[plate_region]
    cb = _floor(cg); pb = _floor(pl)
    if not match_black: pb = cb.copy()
    gamma = 1.0
    if match_toe and match_black:
        Lc, Lp = luma(cg), luma(pl)
        cn = (np.percentile(Lc, 5) - Lc.min()) / max(np.percentile(Lc, 50) - Lc.min(), 1e-4)
        pn = (np.percentile(Lp, 5) - np.percentile(Lp, 0.5)) / max(np.percentile(Lp, 50) - np.percentile(Lp, 0.5), 1e-4)
        if 0.003 < cn < 0.97 and 0.003 < pn < 0.97: gamma = float(np.clip(np.log(pn) / np.log(cn), 0.6, 1.6))
    cap = None
    if match_highlights:
        p995 = float(np.percentile(luma(pl), 99.5))
        if p995 < 0.985: cap = float(min(1.0, p995 * 1.05 + 0.02))
    gains = [1.0, 1.0, 1.0]
    if match_wb:
        Lc, Lp = luma(cg), luma(pl)
        def mids(px, L):
            sel = (L >= np.percentile(L, 30)) & (L <= np.percentile(L, 80))      # inclusive: flat CG surfaces collapse the range
            return px[sel].mean(0) if sel.any() else px.mean(0)
        mc, mp = mids(cg, Lc), mids(pl, Lp)
        # chromaticity ratios r/g, b/g
        rc, bc = mc[0] / max(mc[1], 1e-4), mc[2] / max(mc[1], 1e-4); rp, bp = mp[0] / max(mp[1], 1e-4), mp[2] / max(mp[1], 1e-4)
        gr = float(np.clip(rp / max(rc, 1e-4), 0.85, 1.18)); gb = float(np.clip(bp / max(bc, 1e-4), 0.85, 1.18))
        gains = [1 + (gr - 1) * wb_strength, 1.0, 1 + (gb - 1) * wb_strength]
    return LevelCurve([float(v) for v in cb], [float(v) for v in pb], gamma, cap, gains)


def apply_levels(rgb, curve: LevelCurve):
    """Apply the fitted curve to straight display RGB (…, 3)."""
    x = np.asarray(rgb, dtype=np.float32) * np.array(curve.wb_gains, dtype=np.float32)
    cb = np.array(curve.black_in, dtype=np.float32); pb = np.array(curve.black_out, dtype=np.float32)
    u = np.clip((x - cb) / np.maximum(1.0 - cb, 1e-4), 0, 1)
    if abs(curve.toe_gamma - 1.0) > 1e-3:
        w = 1.0 - finish.smoothstep(0.05, 0.5, u)           # toe only in the low half
        u = u * (1 - w) + (np.maximum(u, 1e-6) ** curve.toe_gamma) * w
    y = pb + u * (1.0 - pb)
    if curve.highlight_cap is not None: y = _cap(y, curve.highlight_cap)
    return np.clip(y, 0, 1)


def _cap(y, cap, knee_frac: float = 0.8):
    """Soft-limit highlights to ``cap`` (asymptote), identity below knee_frac*cap."""
    k = cap * knee_frac
    over = np.clip(y - k, 0, None)
    comp = k + (cap - k) * (1 - np.exp(-over / max(cap - k, 1e-4)))
    return np.where(y > k, comp, y)


# ---- measuring the lens from the plate --------------------------------------------------------------------------------
def estimate_lateral_ca(img, patch: int = 48, max_px: float = 4.0):
    """Lateral CA at the corner in pixels (positive = red shifted outward / blue inward as ``finish.lateral_ca`` models it),
    from the radial shift of the R and B edges relative to G in high-gradient patches near the image corners."""
    a = np.asarray(img, dtype=np.float32); h, w = a.shape[:2]
    cx, cy = (w - 1) / 2, (h - 1) / 2; diag = np.hypot(cx, cy)
    shifts = []
    cands = [(int(w * fx), int(h * fy)) for fx in (0.08, 0.5, 0.92) for fy in (0.08, 0.5, 0.92) if not (fx == 0.5 and fy == 0.5)]
    for (px, py) in cands:
        x0 = int(np.clip(px - patch // 2, 2, w - patch - 3)); y0 = int(np.clip(py - patch // 2, 2, h - patch - 3))
        G = a[y0:y0 + patch, x0:x0 + patch, 1]
        gy, gx = np.gradient(G)
        if np.hypot(gx, gy).max() < 0.08: continue
        rr = np.hypot(x0 + patch / 2 - cx, y0 + patch / 2 - cy) / diag
        if rr < 0.4: continue
        rad = np.array([x0 + patch / 2 - cx, y0 + patch / 2 - cy]); rad /= np.linalg.norm(rad)
        sr = []
        for ch in (0, 2):
            best, bs = None, -1e9
            for s in np.linspace(-max_px, max_px, 41):
                xs = np.arange(x0, x0 + patch)[None, :] + rad[0] * s; ys = np.arange(y0, y0 + patch)[:, None] + rad[1] * s
                C = finish.sample(a[..., ch], xs + 0 * ys, ys + 0 * xs)
                cy_, cx_ = np.gradient(C)
                sc = float((np.hypot(cx_, cy_) * np.hypot(gx, gy)).sum() - 0.0)
                if sc > bs: bs, best = sc, s
            sr.append(best)
        # finish.lateral_ca moves red outward by px * r^3 (r = 1 at the corner) and blue inward by the same
        shifts.append(((sr[0] - sr[1]) / 2.0) / rr ** 3)
    if not shifts: return 0.0
    return float(np.clip(np.median(shifts), 0, max_px))


def estimate_vignette(img, bins: int = 12):
    """Vignette strength v of ``finish.vignette`` (g = 1 - v r^2 (2 - r^2)) from the radial luma profile (median per radius bin of
    the heavily blurred luma). Assumes roughly uniform scene content: use a clean grey/flat plate or treat as a rough hint."""
    L = luma(img); h, w = L.shape
    Ls = finish.blur(L[..., None], max(w * 0.02, 2.0))[..., 0]
    r, _, _ = finish._radius(h, w)
    edges = np.linspace(0, 1, bins + 1); prof = []; rc = []
    for i in range(bins):
        s = (r >= edges[i]) & (r < edges[i + 1])
        if s.any(): prof.append(np.median(Ls[s])); rc.append((edges[i] + edges[i + 1]) / 2)
    prof = np.array(prof); rc = np.array(rc)
    g = prof / max(prof[:2].mean(), 1e-6)
    basis = rc * rc * (2 - rc * rc)
    v = float(np.clip(-(basis @ (g - 1)) / (basis @ basis), 0, 0.8))
    return v


def defocus(layers_rgba, depth, focus_m, focal_mm, t_stop, sensor_w_mm, width_px, levels: int = 6, max_coc_px: float = 40.0):
    """Per-pixel defocus of premultiplied RGBA ``layers_rgba`` (H, W, 4) from ``depth`` (H, W, metres along z) and the plate's
    optics (``optics.coc_px``). Layered blur: CoC diameter -> gaussian sigma (CoC/2.35) in ``levels`` bins, blended by CoC."""
    f = optics.t_to_f(t_stop)
    d = np.maximum(depth, 1e-3)
    zs = d
    # vectorised CoC: c = f^2/(N (S-f)) * |z - S| / z   (S focus, z subject), in mm -> px
    S = focus_m * 1000.0; z = zs * 1000.0; fm = focal_mm
    c_mm = (fm * fm / (f * max(S - fm, 1e-3))) * np.abs(z - S) / np.maximum(z, 1e-3)
    coc_px = np.clip(c_mm / sensor_w_mm * width_px, 0, max_coc_px)
    if coc_px.max() < 0.35: return layers_rgba, coc_px
    sig = coc_px / 2.35
    edges = np.concatenate([[0.0], np.geomspace(0.4, max(sig.max(), 0.5), levels)])
    stack = [layers_rgba if e == 0 else finish.blur(layers_rgba, float(e)) for e in edges]
    out = np.zeros_like(layers_rgba)
    idx = np.clip(np.searchsorted(edges, sig) - 1, 0, len(edges) - 2)
    t = np.clip((sig - edges[idx]) / np.maximum(edges[idx + 1] - edges[idx], 1e-6), 0, 1)[..., None]
    S_ = np.stack(stack, 0)
    ii, jj = np.mgrid[0:sig.shape[0], 0:sig.shape[1]]
    out = S_[idx, ii, jj] * (1 - t) + S_[idx + 1, ii, jj] * t
    return out.astype(np.float32), coc_px
