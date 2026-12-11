"""``low_key_silhouette``: the owner's dark, low-key look (most of the frame in deep shadow, practical sources only, rim /
edge light so subjects read as silhouettes, LIFTED filmic blacks never crushed) plus the compression check that proves it
survives phone brightness and social-style H.264 (shadow mush, blocking, banding, no pure black)."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field, replace

import numpy as np


@dataclass
class LowKeySpec:
    # light-ratio targets (scene)
    key_to_fill: float = 10.0      # key : ambient fill >= 10:1 (deep shadow)
    key_to_rim: float = 0.6        # key : rim  <= 1 (rim stronger than key so edges separate from the dark)
    practical_share_min: float = 0.5   # share of the lit energy that comes from practicals (tube, sconce, screen)
    # look
    black_lift: float = 0.035      # display-referred floor
    exposure: float = -0.6         # AgX exposure offset vs the neutral studio preset
    look: str = "AgX - High Contrast"
    # frame statistics targets (display-referred luma 0..1, measured on the finished frame)
    shadow_level: float = 0.12
    min_shadow_fraction: float = 0.45   # >= this share of pixels below shadow_level
    max_median: float = 0.20
    min_p99: float = 0.55             # something must be properly lit
    floor_p01: float = 0.018            # p1 luma >= this: no crushed or codec-black frame
    max_clipped: float = 0.002


PRESETS = {"low_key_silhouette": LowKeySpec()}


def preset(name: str = "low_key_silhouette") -> LowKeySpec:
    return PRESETS[name]


def apply_to_recipe(r, spec: LowKeySpec | None = None):
    """Return a copy of a ``RealismRecipe`` with the finishing floor, AgX look and exposure of the preset."""
    spec = spec or LowKeySpec()
    return replace(r, light=replace(r.light, look=spec.look, exposure=spec.exposure), finish=replace(r.finish, black_lift=spec.black_lift))


def apply_to_lighting(lr, spec: LowKeySpec | None = None):
    """Scale a ``lighting.LightingRecipe`` toward the ratios: ambient/key groups down so key:fill ~ key_to_fill; rim up so
    key:rim ~ key_to_rim. Neon (practical) groups and ``screen`` are left alone. Returns the same recipe (mutated)."""
    spec = spec or LowKeySpec()
    key = [l for l in lr.lights if l.group == "key" and l.name.lower().startswith("key")]
    fill = [l for l in lr.lights if l.group == "env" or "fill" in l.name.lower()]
    rim = [l for l in lr.lights if l.group in ("rim", "kicker")]
    kp = sum(l.power for l in key)
    if kp and fill:
        fp = sum(l.power for l in fill)
        if fp and kp / fp < spec.key_to_fill:
            f = (kp / spec.key_to_fill) / fp
            for l in fill: l.power *= f
    if kp and rim:
        rp = sum(l.power for l in rim)
        if rp and kp / rp > spec.key_to_rim:
            f = (kp / spec.key_to_rim) / rp
            for l in rim: l.power *= f
    lr.exposure.exposure = spec.exposure; lr.exposure.look = spec.look
    return lr


def ratios(lr) -> dict:
    kp = sum(l.power for l in lr.lights if l.group == "key" and l.name.lower().startswith("key"))
    fp = sum(l.power for l in lr.lights if l.group == "env" or "fill" in l.name.lower())
    rp = sum(l.power for l in lr.lights if l.group in ("rim", "kicker"))
    pp = sum(p.spill_power for p in lr.practicals)
    tot = kp + fp + rp + pp
    return {"key_to_fill": kp / fp if fp else float("inf"), "key_to_rim": kp / rp if rp else float("inf"),
            "practical_share": pp / tot if tot else 0.0}


def check_ratios(lr, spec: LowKeySpec | None = None) -> list:
    spec = spec or LowKeySpec(); r = ratios(lr); e = []
    if r["key_to_fill"] < spec.key_to_fill: e.append("key:fill %.1f below %.1f (not deep enough shadow)" % (r["key_to_fill"], spec.key_to_fill))
    if r["key_to_rim"] > spec.key_to_rim: e.append("key:rim %.2f above %.2f (rim too weak to silhouette)" % (r["key_to_rim"], spec.key_to_rim))
    return e


# ---- frame statistics gate ---------------------------------------------------------------------------------------
def _luma(a): return a[..., :3] @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def frame_stats(img, spec: LowKeySpec | None = None) -> dict:
    spec = spec or LowKeySpec(); L = _luma(np.asarray(img, dtype=np.float32))
    return {"median": float(np.median(L)), "p01": float(np.percentile(L, 1)), "p99": float(np.percentile(L, 99)),
            "shadow_fraction": float((L < spec.shadow_level).mean()), "clipped": float((np.asarray(img)[..., :3] >= 0.995).all(axis=2).mean()),
            "min": float(L.min())}


def check_frame(img, spec: LowKeySpec | None = None) -> list:
    spec = spec or LowKeySpec(); s = frame_stats(img, spec); e = []
    if s["shadow_fraction"] < spec.min_shadow_fraction: e.append("only %.0f%% of the frame is in shadow (need %.0f%%)" % (100 * s["shadow_fraction"], 100 * spec.min_shadow_fraction))
    if s["median"] > spec.max_median: e.append("median luma %.3f too bright for low key (max %.2f)" % (s["median"], spec.max_median))
    if s["p99"] < spec.min_p99: e.append("p99 %.2f: nothing is lit properly" % s["p99"])
    if s["p01"] < spec.floor_p01: e.append("p1 luma %.3f: shadows crushed to black (floor %.3f)" % (s["p01"], spec.floor_p01))
    if s["clipped"] > spec.max_clipped: e.append("%.2f%% pixels clipped white" % (100 * s["clipped"]))
    return e


# ---- compression check -------------------------------------------------------------------------------------------
PROFILES = {   # name -> (width, video bitrate kbps, extra x264 args)
    "instagram": (1080, 3500, ["-preset", "medium", "-profile:v", "main"]),
    "youtube": (1920, 8000, ["-preset", "medium", "-profile:v", "high"]),
}


def phone_preview(img, boost: float = 1.25, lift: float = 0.02):
    """What a phone at high brightness / auto-brightness shows: shadows pulled up, so grey mush and banding become visible."""
    x = np.asarray(img, dtype=np.float32)
    return np.clip(np.power(np.clip(x, 0, 1), 1.0 / boost) * 1.12 + lift, 0, 1)


def blocking_metric(img) -> float:
    """Ratio of mean luma step across 16 px block seams vs elsewhere, in shadow areas only. ~1.0 clean; > 1.2 blocky."""
    L = _luma(np.asarray(img, dtype=np.float32)) * 255.0
    dark = (L < 0.3 * 255)[:, 1:] & (L < 0.3 * 255)[:, :-1]
    d = np.abs(np.diff(L, axis=1)); idx = np.arange(d.shape[1])
    seam = (idx % 16 == 15)[None, :] & dark; non = (idx % 16 != 15)[None, :] & dark
    if seam.sum() < 100 or non.sum() < 100: return 1.0
    return float(d[seam].mean() / max(d[non].mean(), 1e-6))


def mush_metric(src, dec, block: int = 8) -> float:
    """Fraction of dark blocks whose texture (grain / detail, std >= 1.2 levels in ``src``) was flattened to < 35% of it
    in ``dec``: the grey blocky mush of an over-compressed shadow. 0 = texture survives."""
    a = _luma(np.asarray(src, dtype=np.float32)) * 255.0; b = _luma(np.asarray(dec, dtype=np.float32)) * 255.0
    h, w = a.shape; h8, w8 = h // block * block, w // block * block
    def blk(x): return x[:h8, :w8].reshape(h8 // block, block, w8 // block, block).transpose(0, 2, 1, 3).reshape(h8 // block, w8 // block, -1)
    A, B = blk(a), blk(b)
    dark = A.mean(axis=2) < 0.25 * 255
    sa, sb = A.std(axis=2), B.std(axis=2)
    cand = dark & (sa >= 1.2)
    if cand.sum() < 50: return 0.0
    return float(((sb < 0.35 * sa) & cand).sum() / cand.sum())


def banding_metric(dec, block: int = 16) -> float:
    """Share of dark, smooth-gradient blocks whose luma takes <= 2 distinct 8-bit values while the block mean varies across
    neighbours (contouring). Computed on the decoded frame only; grain keeps it near 0."""
    L = np.rint(_luma(np.asarray(dec, dtype=np.float32)) * 255.0).astype(np.int16)
    h, w = L.shape; h2, w2 = h // block * block, w // block * block
    B = L[:h2, :w2].reshape(h2 // block, block, w2 // block, block).transpose(0, 2, 1, 3).reshape(h2 // block, w2 // block, -1)
    dark = B.mean(axis=2) < 0.25 * 255
    mx, mn = B.max(axis=2), B.min(axis=2)
    flat = dark & ((mx - mn) <= 1) & (B.mean(axis=2) > 6)
    return float(flat.sum() / max(dark.sum(), 1))


@dataclass
class CodecReport:
    profile: str
    bitrate_kbps: float
    blocking: float
    mush: float
    banding: float
    min_luma: float
    problems: list = field(default_factory=list)
    decoded_png: str = ""

    @property
    def passed(self): return not self.problems


def _rgb8(img): return (np.clip(img, 0, 1) * 255 + 0.5).astype(np.uint8)


def _write_png(path, arr):
    from PIL import Image
    Image.fromarray(_rgb8(arr)).save(path)


def codec_test(frames, profile: str = "instagram", fps: int = 24, out_dir: str | None = None, nice: bool = True) -> CodecReport:
    """Encode ``frames`` (list of float RGB arrays; pass several with independent grain: a static still compresses
    unrealistically well) at the profile's size/bitrate as yuv420p H.264, decode the middle frame back and measure."""
    if shutil.which("ffmpeg") is None: raise RuntimeError("ffmpeg not found")
    width, kbps, extra = PROFILES[profile]
    d = out_dir or tempfile.mkdtemp(prefix="codec_"); os.makedirs(d, exist_ok=True)
    for i, f in enumerate(frames): _write_png(os.path.join(d, "f%03d.png" % i), f)
    mp4 = os.path.join(d, profile + ".mp4"); dec = os.path.join(d, profile + "_decoded.png")
    h = int(round(frames[0].shape[0] * width / frames[0].shape[1] / 2) * 2)
    cmd = (["nice", "-n19"] if nice else []) + ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", os.path.join(d, "f%03d.png"),
           "-vf", "scale=%d:%d:flags=lanczos,format=yuv420p" % (width, h), "-c:v", "libx264", "-b:v", "%dk" % kbps, "-maxrate", "%dk" % int(kbps * 1.4),
           "-bufsize", "%dk" % (kbps * 2), "-g", str(fps * 2), "-bf", "2", *extra, "-pix_fmt", "yuv420p", mp4]
    subprocess.run(cmd, check=True)
    mid = len(frames) // 2
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp4, "-vf", "select=eq(n\\,%d)" % mid, "-frames:v", "1", dec], check=True)
    from PIL import Image
    decoded = np.asarray(Image.open(dec).convert("RGB"), dtype=np.float32) / 255.0
    ref = np.asarray(Image.fromarray(_rgb8(frames[mid])).resize((decoded.shape[1], decoded.shape[0]), Image.LANCZOS), dtype=np.float32) / 255.0
    ph = phone_preview(decoded)
    rep = CodecReport(profile, kbps, blocking_metric(ph), mush_metric(ref, decoded), banding_metric(ph), float(_luma(decoded).min()), [], dec)
    if rep.blocking > 1.2: rep.problems.append("blocking ratio %.2f > 1.2 in the shadows" % rep.blocking)
    if rep.mush > 0.25: rep.problems.append("%.0f%% of shadow texture flattened to mush (max 25%%)" % (100 * rep.mush))
    if rep.banding > 0.10: rep.problems.append("banding: %.0f%% of dark blocks are contoured (max 10%%)" % (100 * rep.banding))
    if rep.min_luma < 0.0 or float(np.percentile(_luma(decoded), 0.5)) < 0.014: rep.problems.append("shadows at codec black")
    return rep


# ---- the client's scripted delivery test (productions/<ad>/client_deliverytest.sh) -----------------------------------
def black_stats(path_or_array) -> dict:
    """Black-level histogram in 8-bit gray Y, as the client script reports it: % of pixels Y<=2, Y<=8, Y9-24, Y25-48, Y>=250
    and the number of distinct levels in Y0-24. Accepts an image path or a float RGB array."""
    from PIL import Image
    im = Image.open(path_or_array).convert("L") if isinstance(path_or_array, str) else Image.fromarray(_rgb8(_luma(np.asarray(path_or_array)))[..., None].repeat(3, 2)).convert("L")
    w = 960; im = im.resize((w, max(2, int(im.height * w / im.width))), Image.LANCZOS)
    hist = np.bincount(np.asarray(im).ravel(), minlength=256).astype(np.float64); n = hist.sum()
    c = lambda lo, hi: float(hist[lo:hi + 1].sum() / n * 100)
    return {"y_le_2": c(0, 2), "y_le_8": c(0, 8), "y_9_24": c(9, 24), "y_25_48": c(25, 48), "y_ge_250": c(250, 255),
            "levels_0_24": int((hist[0:25] > 0).sum())}


def check_black_stats(st: dict, max_le2: float = 0.5, max_le8: float = 8.0, min_levels: int = 15) -> list:
    e = []
    if st["y_le_2"] > max_le2: e.append("%.1f%% of pixels at Y<=2 (crushed; max %.1f%%)" % (st["y_le_2"], max_le2))
    if st["y_le_8"] > max_le8: e.append("%.1f%% of pixels at Y<=8 (max %.1f%%)" % (st["y_le_8"], max_le8))
    if st["levels_0_24"] < min_levels: e.append("only %d distinct levels in Y0-24 (banding risk)" % st["levels_0_24"])
    return e


def client_delivery_test(frame: str, outdir: str, script: str) -> dict:
    """Run the client's ``client_deliverytest.sh`` (IG-like 1080 H.264 3.5 Mbps encode, 50% phone-brightness sim, x4 shadow
    lift, black stats) on ``frame`` and add our own checks on the compressed result. Returns stats + problems + output paths."""
    os.makedirs(outdir, exist_ok=True)
    out = subprocess.run(["bash", script, frame, outdir], capture_output=True, text=True, check=True).stdout
    st = black_stats(frame); ig = os.path.join(outdir, "ig.png")
    dec = np.asarray(__import__("PIL.Image", fromlist=["Image"]).open(ig).convert("RGB"), dtype=np.float32) / 255.0
    src_small = np.asarray(__import__("PIL.Image", fromlist=["Image"]).open(frame).convert("RGB").resize((dec.shape[1], dec.shape[0])), dtype=np.float32) / 255.0
    ph = phone_preview(dec)
    rep = {"script_stdout": out.strip(), "source": st, "blocking": blocking_metric(ph), "mush": mush_metric(src_small, dec), "banding": banding_metric(ph),
           "dim50": os.path.join(outdir, "ig_dim50.png"), "shadowlift": os.path.join(outdir, "ig_shadowlift_x4.png"), "compressed": ig}
    p = check_black_stats(st)
    if rep["blocking"] > 1.2: p.append("blocking %.2f after IG encode" % rep["blocking"])
    if rep["mush"] > 0.25: p.append("shadow mush %.0f%% after IG encode" % (100 * rep["mush"]))
    if rep["banding"] > 0.10: p.append("banding %.0f%% after IG encode" % (100 * rep["banding"]))
    rep["problems"] = p; rep["passed"] = not p
    return rep
