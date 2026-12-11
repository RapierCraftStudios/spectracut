"""Composite CG passes over the plate and match the look. Pure numpy; works in display space for matching and linear for
light transport. Order (see ``composite``):

 1. plate -> scene-linear (``color.to_linear``; identity round trip for untouched pixels);
 2. shadow-catcher ratio pass -> plate: ``shadow_gain`` on the darkening part, ``bounce_gain`` on the brightening part,
    plus an AO contact shadow on the catcher (never over the insert);
 3. CG layer (premultiplied linear RGBA): redistort to the plate lens, defocus from the depth pass at the plate's DOF, plate softness,
    lateral CA, halation, vignette (all on the CG only);
 4. straight display colour: white balance, black level + toe, highlight cap (``match``), then back to premultiplied linear;
 5. over the plate in linear; 6. caption/text layer (own clean pass, composited AFTER every lens effect); 7. display encode;
 8. grain: measured plate grain synthesised on the CG (and text) mask only.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..camera_realism import finish
from . import color, grain as grainmod, lens, match
from .models import CompSpec


@dataclass
class CompInputs:
    beauty: np.ndarray                       # (H, W, 4) linear premultiplied RGBA
    shadow: np.ndarray | None = None         # (H, W, 3) shadow-catcher ratio pass (1 = unshadowed)
    ao: np.ndarray | None = None             # (H, W[,3]) ambient occlusion pass (1 = open)
    depth: np.ndarray | None = None          # (H, W) metres along z
    catcher: np.ndarray | None = None        # (H, W) coverage of the catcher planes (cryptomatte); None: derived from shadow != 1
    text_rgba: np.ndarray | None = None      # (H, W, 4) display-referred straight RGBA caption layer


@dataclass
class CompResult:
    image: np.ndarray                        # (H, W, 3) display float
    cg_mask: np.ndarray                      # (H, W) float 0..1: where CG (and text) replaced the plate
    plate_display: np.ndarray
    layers: dict = field(default_factory=dict)
    measured: dict = field(default_factory=dict)


def _over_catcher_ratio(plate_lin, ratio, spec_shadow_gain, spec_bounce_gain):
    dark = np.minimum(ratio, 1.0); light = np.maximum(ratio, 1.0)
    dark = 1.0 - (1.0 - dark) * spec_shadow_gain
    light = 1.0 + (light - 1.0) * spec_bounce_gain
    return plate_lin * np.clip(dark, 0, 1) * light


def composite(plate_display, inp: CompInputs, spec: CompSpec, *, transfer: str = "srgb", grain_profile=None, solve=None,
              lens_k=(0.0, 0.0, 0.0), contact_ao_strength: float = 0.55, shadow_gain: float = 1.0, bounce_gain: float = 1.0,
              focal_mm: float | None = None, sensor_width_mm: float = 36.0, plate_stats_region=None) -> CompResult:
    plate_d = np.asarray(plate_display, dtype=np.float32)
    H, W = plate_d.shape[:2]
    measured = {}
    k = tuple(lens_k) + (0.0,) * (3 - len(lens_k))
    focal_px = (focal_mm / sensor_width_mm * W) if focal_mm else (solve.focal_px if solve is not None else None)

    beauty = np.asarray(inp.beauty, dtype=np.float32)
    shadow = inp.shadow; ao = inp.ao; depth = inp.depth; catcher = inp.catcher
    # -- lens: redistort every CG layer onto the plate (render may be overscanned)
    if any(abs(v) > 0 for v in k) and focal_px:
        arrs = [beauty] + [a for a in (shadow, ao, depth, catcher) if a is not None]
        warped = lens.redistort(arrs, W, H, focal_px, k)
        beauty = warped.pop(0)
        if shadow is not None: shadow = warped.pop(0)
        if ao is not None: ao = warped.pop(0)
        if depth is not None: depth = warped.pop(0)
        if catcher is not None: catcher = warped.pop(0)
    elif beauty.shape[:2] != (H, W):
        raise ValueError("beauty is %s but the plate is %dx%d; pass lens_k/focal for an overscanned render" % (beauty.shape[:2], W, H))
    if depth is not None and depth.ndim == 3: depth = depth[..., 0]

    plate_lin = color.to_linear(plate_d, transfer)
    base = plate_lin
    # -- shadow catcher ratio + contact AO
    if spec.shadow_catcher and shadow is not None:
        base = _over_catcher_ratio(base, shadow[..., :3], shadow_gain, bounce_gain)
    if ao is not None and contact_ao_strength > 0:
        a2 = ao if ao.ndim == 2 else ao[..., 0]
        cm = catcher if catcher is not None else (np.abs(shadow[..., :3] - 1).max(axis=2) > 1e-3 if shadow is not None else np.ones((H, W), np.float32))
        base = base * (1.0 - contact_ao_strength * (1.0 - np.clip(a2, 0, 1)) * np.clip(cm, 0, 1) * (1.0 - beauty[..., 3]))[..., None]

    # -- CG layer lens matching (premultiplied linear RGBA)
    cg = beauty.copy()
    if spec.defocus and depth is not None and spec.focus_m and focal_px:
        fmm = focal_mm or (focal_px / W * sensor_width_mm)
        cg, coc = match.defocus(cg, depth, spec.focus_m, fmm, spec.t_stop, sensor_width_mm, W)
        measured["max_coc_px"] = float(coc[beauty[..., 3] > 0.5].max()) if (beauty[..., 3] > 0.5).any() else 0.0
        measured["insert_coc_px"] = float(np.median(coc[beauty[..., 3] > 0.5])) if (beauty[..., 3] > 0.5).any() else 0.0
    if spec.softness_px_1080 > 0: cg = finish.blur(cg, spec.softness_px_1080 * W / 1920.0)
    ca = spec.lateral_ca_px_1080 if spec.lateral_ca_px_1080 is not None else match.estimate_lateral_ca(plate_d)
    ca_px = ca * (W / 1920.0) if spec.lateral_ca_px_1080 is not None else ca
    measured["lateral_ca_px_corner"] = float(ca_px)
    if ca_px > 0.05: cg[..., :3] = finish.lateral_ca(cg[..., :3], ca_px)
    if spec.halation > 0:
        cg[..., :3] = finish.halation_bloom(cg[..., :3], spec.halation, (1.0, 0.45, 0.2), 0.8, 0.0, 0.9, W)
    vig = spec.vignette if spec.vignette is not None else match.estimate_vignette(plate_d)
    measured["vignette"] = float(vig)
    if vig > 0: cg[..., :3] = finish.vignette(cg[..., :3], vig)
    a = np.clip(cg[..., 3], 0, 1)

    # -- straight display colour, levels
    straight_lin = np.where(a[..., None] > 1e-4, cg[..., :3] / np.maximum(a[..., None], 1e-4), 0.0)
    sd = color.to_display(np.clip(straight_lin, 0, None), transfer)
    cg_in = a > 0.5
    if cg_in.sum() > 50 and (spec.match_black or spec.match_wb or spec.match_highlights):
        if spec.levels_region == "ring" and cg_in.any():
            region = match.ring_mask(cg_in, spec.ring_px)
            if region.sum() < 500: region = ~cg_in
        else: region = ~cg_in
        if plate_stats_region is not None: region = plate_stats_region
        curve = match.fit_levels(sd, cg_in, plate_d, region, spec.match_black, spec.match_toe, spec.match_highlights, spec.match_wb, spec.wb_strength)
        sd = match.apply_levels(sd, curve)
        measured["levels"] = curve.to_dict()
    cg_lin = color.to_linear(sd, transfer) * a[..., None]

    # -- over the plate (linear)
    out_lin = cg_lin + base * (1.0 - a[..., None])
    out = color.to_display(out_lin, transfer)

    # -- caption/text: its own clean pass, after every lens effect (no CA / haze / defocus / vignette on it)
    text_mask = np.zeros((H, W), np.float32)
    if inp.text_rgba is not None:
        t = np.asarray(inp.text_rgba, dtype=np.float32); ta = np.clip(t[..., 3:4], 0, 1)
        out = out * (1 - ta) + t[..., :3] * ta; text_mask = ta[..., 0]

    # -- grain on the CG (and optionally text) only
    cg_mask = np.clip(np.maximum(a, text_mask if spec.grain_on_text else 0.0), 0, 1)
    if spec.grain_match and grain_profile is not None:
        out = grainmod.apply(out, grain_profile, cg_mask, seed=spec.seed)
    out = np.clip(out, 0, 1).astype(np.float32)
    return CompResult(out, np.maximum(a, text_mask), plate_d, {"cg_alpha": a, "base_plate_display": color.to_display(base, transfer)}, measured)
