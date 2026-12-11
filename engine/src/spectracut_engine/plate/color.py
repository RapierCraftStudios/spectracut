"""Plate colour handling: transfer functions, the linearisation path into Blender's scene-linear, colour temperature.

DECISION (documented): plates are display-referred (sRGB / Rec.709-tagged video, JPEG/PNG stills). We linearise with the
inverse of the display transfer (``to_linear``) and view/encode with the matching forward transfer (``to_display``), and in
Blender we use the **Standard** view transform (``blender_colour_setup``), NOT AgX. With Standard the round trip is an exact
identity for every pixel the CG does not touch, so the composite cannot shift the plate's look. AgX/Filmic are scene-to-display
tone mappers: viewing an already display-referred plate through them would compress its highlights and desaturate it. Only
the CG is lit in scene-linear; its highlights roll off with ``finish.shoulder`` in the comp instead. Rec.709-tagged video is
decoded with the sRGB curve on purpose (browsers, phones and Blender's own sRGB display all show it that way), and a gamma-2.4
(BT.1886) plate can be declared explicitly with ``transfer="gamma24"``.

Pure numpy (no bpy) except ``blender_colour_setup``.
"""
from __future__ import annotations

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def srgb_to_linear(x):
    x = np.asarray(x, dtype=np.float32)
    return np.where(x <= 0.04045, x / 12.92, ((np.maximum(x, 0) + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(x):
    x = np.asarray(x, dtype=np.float32)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.maximum(x, 0) ** (1 / 2.4) - 0.055).astype(np.float32)


def bt709_to_linear(x):
    x = np.asarray(x, dtype=np.float32)
    return np.where(x < 0.081, x / 4.5, ((np.maximum(x, 0) + 0.099) / 1.099) ** (1 / 0.45)).astype(np.float32)


def linear_to_bt709(x):
    x = np.asarray(x, dtype=np.float32)
    return np.where(x < 0.018, x * 4.5, 1.099 * np.maximum(x, 0) ** 0.45 - 0.099).astype(np.float32)


_DEC = {"srgb": srgb_to_linear, "bt709": bt709_to_linear, "linear": lambda x: np.asarray(x, dtype=np.float32),
        "gamma22": lambda x: np.maximum(np.asarray(x, dtype=np.float32), 0) ** 2.2,
        "gamma24": lambda x: np.maximum(np.asarray(x, dtype=np.float32), 0) ** 2.4}
_ENC = {"srgb": linear_to_srgb, "bt709": linear_to_bt709, "linear": lambda x: np.asarray(x, dtype=np.float32),
        "gamma22": lambda x: np.maximum(np.asarray(x, dtype=np.float32), 0) ** (1 / 2.2),
        "gamma24": lambda x: np.maximum(np.asarray(x, dtype=np.float32), 0) ** (1 / 2.4)}


class UnsupportedTransfer(ValueError):
    pass


def resolve_transfer(declared: str = "auto", color_trc: str | None = None) -> str:
    """Map the recipe's ``transfer`` (+ ffprobe's ``color_transfer`` tag) to the curve used to linearise."""
    if declared and declared != "auto":
        if declared not in _DEC: raise UnsupportedTransfer("unknown transfer %r" % declared)
        return declared
    t = (color_trc or "").lower()
    if t in ("smpte2084", "arib-std-b67"): raise UnsupportedTransfer("HDR plate (%s): tone-map to SDR first (ffmpeg zscale/tonemap)" % t)
    if t in ("linear",): return "linear"
    if t in ("gamma22",): return "gamma22"
    if t in ("gamma28",): return "gamma22"
    if t in ("bt1886",): return "gamma24"
    return "srgb"     # bt709 / iec61966-2-1 / untagged / unknown: viewers show these with an sRGB-like curve


def to_linear(display, transfer: str = "srgb"):
    return _DEC[transfer](display)


def to_display(linear, transfer: str = "srgb"):
    return _ENC[transfer](linear)


def luma(a): return np.asarray(a, dtype=np.float32)[..., :3] @ LUMA


# ---- colour temperature ----------------------------------------------------------------------------------------------
_M_RGB = np.array([[3.2406, -1.5372, -0.4986], [-0.9689, 1.8758, 0.0415], [0.0557, -0.2040, 1.0570]])


def _cie_xyz_bar(lam):
    """Wyman, Sloan & Shirley (2013) multi-lobe fit of the CIE 1931 observer; ``lam`` in nm."""
    def g(x, mu, s1, s2):
        s = np.where(x < mu, s1, s2); return np.exp(-0.5 * ((x - mu) / s) ** 2)
    x = 1.056 * g(lam, 599.8, 37.9, 31.0) + 0.362 * g(lam, 442.0, 16.0, 26.7) - 0.065 * g(lam, 501.1, 20.4, 26.2)
    y = 0.821 * g(lam, 568.8, 46.9, 40.5) + 0.286 * g(lam, 530.9, 16.3, 31.1)
    z = 1.217 * g(lam, 437.0, 11.8, 36.0) + 0.681 * g(lam, 459.0, 26.0, 13.8)
    return x, y, z


def planck_xy(cct: float):
    lam = np.arange(360.0, 831.0, 5.0)
    l = lam * 1e-9
    c2 = 1.4388e-2
    B = 1.0 / (l ** 5 * (np.exp(c2 / (l * cct)) - 1.0))
    x, y, z = _cie_xyz_bar(lam)
    X, Y, Z = (B * x).sum(), (B * y).sum(), (B * z).sum()
    return X / (X + Y + Z), Y / (X + Y + Z)


def cct_to_rgb(cct: float):
    """Linear sRGB colour of a blackbody at ``cct`` kelvin, normalised to luminance 1."""
    lam = np.arange(360.0, 831.0, 5.0); l = lam * 1e-9
    B = 1.0 / (l ** 5 * (np.exp(1.4388e-2 / (l * cct)) - 1.0))
    x, y, z = _cie_xyz_bar(lam)
    xyz = np.array([(B * x).sum(), (B * y).sum(), (B * z).sum()]); xyz = xyz / xyz[1]
    rgb = np.clip(_M_RGB @ xyz, 1e-4, None)
    return tuple(float(v) for v in rgb / (rgb @ LUMA.astype(np.float64)))


def rgb_to_cct(rgb_lin) -> float:
    """McCamy's approximation from linear sRGB (assumed near the Planckian locus). Returns kelvin, clamped 1800..20000."""
    rgb = np.asarray(rgb_lin, dtype=np.float64)
    X, Y, Z = np.linalg.inv(_M_RGB) @ rgb
    s = X + Y + Z
    if s <= 0: return 6500.0
    x, y = X / s, Y / s
    n = (x - 0.3320) / (0.1858 - y)
    return float(np.clip(449 * n ** 3 + 3525 * n ** 2 + 6823.3 * n + 5520.33, 1800, 20000))


def estimate_cct(plate_lin, region=None, lo_pct: float = 90.0, hi_clip: float = 0.97, max_sat: float = 0.55):
    """Colour temperature of the plate's light from its highlight neutrals: take pixels in the top (100-``lo_pct``)% of luma that
    are not clipped and have low saturation, average their linear RGB and map the chromaticity to kelvin.
    Returns (cct_k, mean_rgb_lin, n_pixels). ``region`` = (x, y, w, h) or None."""
    a = np.asarray(plate_lin, dtype=np.float32)
    if region is not None:
        x, y, w, h = [int(v) for v in region]; a = a[y:y + h, x:x + w]
    L = luma(a)
    mx = a.max(axis=2); mn = a.min(axis=2)
    sat = (mx - mn) / np.maximum(mx, 1e-6)
    from .color import linear_to_srgb as _l2s
    clipped = _l2s(mx) > hi_clip
    ok = ~clipped & (sat < max_sat) & (L > 1e-5)
    if ok.sum() < 20: ok = ~clipped & (L > 1e-5)
    thr = np.percentile(L[ok], lo_pct) if ok.any() else 0.0
    sel = ok & (L >= thr)
    if sel.sum() < 10: sel = ok
    m = a[sel].mean(axis=0)
    return rgb_to_cct(m), m, int(sel.sum())


def blender_colour_setup(scene, plate_transfer: str = "srgb"):
    """Standard view transform, no look, sRGB display: the plate-matched comp setup (needs bpy). Returns the image colour space
    name to give plate images / movie clips (Blender's 'sRGB' = the sRGB curve; use 'Non-Color' + our own linearisation for gamma24)."""
    vs = scene.view_settings
    vs.view_transform = "Standard"; vs.look = "None"; vs.exposure = 0.0; vs.gamma = 1.0
    scene.display_settings.display_device = "sRGB"
    scene.sequencer_colorspace_settings.name = "sRGB"
    return "sRGB" if plate_transfer in ("srgb", "bt709") else "Non-Color"
