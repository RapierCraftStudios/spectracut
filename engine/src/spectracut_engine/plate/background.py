"""Background-plate mode (route d): the real plate is only a defocused backdrop behind a CG foreground.

Blender side (``render_cg.py``, recipe ``mode: "background"``): the plate is an unlit image card standing ``depth_m`` in front of a
reference camera, sized to fill that camera's frustum x ``margin``. The CG camera has real DOF (focus on the foreground subject), so the
card is defocused by exactly the blur a physical object at that depth gets, and a small camera move produces true parallax (the card stays
at its depth; a still plate needs no tracking). Lighting comes from the plate: an HDRI built with ``light.hdri_from_plate`` for the reference
camera and practicals placed on the card plane (``card_point``).

Comp side (``composite_background``): the render already contains the card, so only the look is matched: the CG foreground is fitted to the
plate's black floor / toe / highlights / WB (``match.fit_levels``) with the card region left alone, and the plate's measured grain is
re-synthesised over the whole frame (the card's own grain is defocused away, and the foreground never had any).
"""
from __future__ import annotations

import math

import numpy as np

from ..camera_realism import optics
from . import color, crypto, grain as grainmod, match
from .comp import CompResult
from .models import CompSpec


def _unit(v): return v / np.linalg.norm(v)


def look_at_matrix(pos, target, up=(0.0, 0.0, 1.0)):
    """Blender camera matrix_world (x right, y up, -z forward) at ``pos`` looking at ``target``."""
    pos = np.asarray(pos, float); f = _unit(np.asarray(target, float) - pos); r = _unit(np.cross(f, up)); u = np.cross(r, f)
    M = np.eye(4); M[:3, 0] = r; M[:3, 1] = u; M[:3, 2] = -f; M[:3, 3] = pos
    return M


def orbit_move(base_matrix, target, lateral_m: float, frames: int):
    """A small lateral dolly (smoothstep, centred on the base position) while the camera keeps looking at ``target``. The first and
    last frames are +-lateral/2 from the base. Returns [{"frame": i+1, "matrix_world": 4x4}]."""
    B = np.array(base_matrix, float); right = B[:3, 0]; out = []
    for i in range(frames):
        t = i / max(frames - 1, 1); s = t * t * (3 - 2 * t)
        pos = B[:3, 3] + right * lateral_m * (s - 0.5)
        out.append({"frame": i + 1, "matrix_world": [[float(v) for v in r] for r in look_at_matrix(pos, target)]})
    return out


def card_point(ref_matrix, lens_mm, sensor_width_mm, width, height, depth_m, px):
    """World point on the plate card for plate pixel ``px`` (where a practical in the plate physically sits in the CG scene)."""
    from .calib import camera_from_matrix
    return camera_from_matrix(ref_matrix, lens_mm, sensor_width_mm, width, height).unproject_depth(px, depth_m, "z")


def expected_coc_px(depth_m, focus_m, focal_mm, t_stop, sensor_width_mm, width_px) -> float:
    """Circle of confusion (px, at the render width) of the card at ``depth_m`` for the CG camera: what the defocus should measure."""
    return float(optics.coc_px(depth_m, focus_m, focal_mm, optics.t_to_f(t_stop), sensor_width_mm, width_px))


def composite_background(render_rgba, plate_display, spec: CompSpec, card_cover, *, transfer: str = "srgb", grain_profile=None) -> CompResult:
    """``render_rgba``: (H, W, 4) linear (card + CG, alpha ~1); ``card_cover``: (H, W) coverage of the card (cryptomatte 'Plate_Card')."""
    lin = np.asarray(render_rgba, dtype=np.float32)[..., :3]
    disp = color.to_display(np.maximum(lin, 0), transfer)
    fg = np.clip(1.0 - np.asarray(card_cover, dtype=np.float32), 0, 1)
    fgb = fg > 0.5
    measured = {}
    if fgb.sum() > 50 and (spec.match_black or spec.match_wb or spec.match_highlights):
        curve = match.fit_levels(disp, fgb, plate_display, np.ones(plate_display.shape[:2], bool), spec.match_black, spec.match_toe,
                                 spec.match_highlights, spec.match_wb, spec.wb_strength)
        matched = match.apply_levels(disp, curve)
        disp = disp * (1 - fg[..., None]) + matched * fg[..., None]
        measured["levels"] = curve.to_dict()
    out = disp
    if spec.grain_match and grain_profile is not None:
        out = grainmod.apply(out, grain_profile, np.ones(fg.shape, np.float32), seed=spec.seed)
    return CompResult(np.clip(out, 0, 1).astype(np.float32), fg, np.asarray(plate_display, np.float32), {"card_cover": card_cover}, measured)
