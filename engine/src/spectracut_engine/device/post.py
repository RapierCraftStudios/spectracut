"""Restrained, mask-aware post for device stills (numpy + Pillow only). Self-contained: copy this one file to Legion.

    uv run -q --with numpy --with pillow python post.py IN.png OUT.png [--bloom 0.6] [--grain 0.010]
    uv run -q --with numpy --with pillow python post.py --batch A.png B.png --outdir post/

Rules (from the agent-ready-ad device_v2 post):
- bloom comes ONLY from the practicals mask (``<stem>_mask*.png``): glow around neon/lamps, never from the screen;
- no bloom and no grain over the screen mask (``<stem>_screen*.png``): UI stays pixel-clean;
- mild luminance-weighted grain elsewhere (strongest in the mid-tones), fixed seed so frames do not shimmer.
Without masks the image only gets grain.
"""
from __future__ import annotations

import argparse
import glob
import re
from pathlib import Path

import numpy as np
from PIL import Image


def _read(path: str | Path) -> np.ndarray:
    im = Image.open(path)
    if im.mode in ("I;16", "I;16B", "I"):
        a = np.asarray(im).astype(np.float32) / 65535.0
        return a
    return np.asarray(im.convert("RGB")).astype(np.float32) / 255.0


def _fit(a: np.ndarray, w: int, h: int) -> np.ndarray:
    if a.shape[1] == w and a.shape[0] == h:
        return a
    ch = [np.asarray(Image.fromarray(a[..., i], mode="F").resize((w, h), Image.BOX)) for i in range(a.shape[2])] if a.ndim == 3 \
        else [np.asarray(Image.fromarray(a, mode="F").resize((w, h), Image.BOX))]
    return np.stack(ch, -1) if a.ndim == 3 else ch[0]


def _conv1d(a: np.ndarray, k: np.ndarray, axis: int) -> np.ndarray:
    r = len(k) // 2
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r, r)
    p = np.pad(a, pad, mode="edge")
    out = np.zeros_like(a)
    n = a.shape[axis]
    for i, w in enumerate(k):
        sl = [slice(None)] * a.ndim
        sl[axis] = slice(i, i + n)
        out += w * p[tuple(sl)]
    return out


def _kernel(sigma: float) -> np.ndarray:
    r = max(1, int(round(3 * sigma)))
    x = np.arange(-r, r + 1, dtype=np.float32)
    k = np.exp(-(x ** 2) / (2 * sigma ** 2))
    return k / k.sum()


def gaussian(a: np.ndarray, sigma: float) -> np.ndarray:
    """Gaussian blur of an HxW or HxWxC float image. Big sigmas run on a downsampled copy (fast, smooth)."""
    h, w = a.shape[:2]
    f = max(1, int(sigma // 3))
    if f > 1:
        a = _fit(a, max(1, w // f), max(1, h // f))
        sigma /= f
    k = _kernel(sigma)
    a = _conv1d(_conv1d(a, k, 0), k, 1)
    if f > 1:
        a = _bilinear(a, w, h)
    return a


def _bilinear(a: np.ndarray, w: int, h: int) -> np.ndarray:
    if a.ndim == 3:
        return np.stack([np.asarray(Image.fromarray(a[..., i], mode="F").resize((w, h), Image.BILINEAR)) for i in range(a.shape[2])], -1)
    return np.asarray(Image.fromarray(a, mode="F").resize((w, h), Image.BILINEAR))


def find_mask(src: str | Path, tag: str) -> Path | None:
    """Mask file for a still or frame. Stills: ``name.png`` -> ``name_<tag>*.png``; frames: ``name_0007.png`` ->
    ``name_<tag>_0007.png``."""
    p = Path(src)
    m = re.match(r"^(.*)_(\d{3,})$", p.stem)
    pats = [f"{m.group(1)}_{tag}_{m.group(2)}.png"] if m else []
    pats.append(f"{p.stem}_{tag}*.png")
    for pat in pats:
        hits = sorted(glob.glob(str(p.parent / pat)))
        if hits:
            return Path(hits[0])
    return None


def _mask(path: Path | None, w: int, h: int) -> np.ndarray:
    if path is None:
        return np.zeros((h, w), np.float32)
    a = _read(path)
    a = a if a.ndim == 2 else a[..., 0]
    return _fit(a.astype(np.float32), w, h)


def postprocess(img: np.ndarray, practicals: np.ndarray | None = None, screen: np.ndarray | None = None, *,
                bloom: float = 0.6, grain: float = 0.010, seed: int = 7) -> np.ndarray:
    """``img`` float RGB 0..1 (HxWx3). Returns float RGB 0..1."""
    h, w = img.shape[:2]
    pm = practicals if practicals is not None else np.zeros((h, w), np.float32)
    sm = screen if screen is not None else np.zeros((h, w), np.float32)
    keep = (1.0 - gaussian(sm, 1.2))[..., None]
    out = img.copy()
    if bloom > 0 and pm.max() > 0:
        src = img * pm[..., None]
        glow = 0.6 * gaussian(src, max(2.0, 0.004 * w)) + 0.4 * gaussian(src, max(4.0, 0.018 * w))
        out = out + bloom * glow * keep
    if grain > 0:
        rng = np.random.default_rng(seed)
        n = gaussian(rng.normal(0, 1, (h, w)).astype(np.float32), 0.6) * 1.6
        lum = out.mean(axis=2, keepdims=True).clip(0, 0.6)
        wgt = (0.35 + 1.3 * lum * (1 - lum)) * keep
        out = out + grain * n[..., None] * wgt
    return np.clip(out, 0.0, 1.0)


def process_file(src: str | Path, dst: str | Path, *, bloom: float = 0.6, grain: float = 0.010) -> Path:
    img = _read(src)
    if img.ndim == 2:
        img = np.stack([img] * 3, -1)
    h, w = img.shape[:2]
    out = postprocess(img, _mask(find_mask(src, "mask"), w, h) if bloom > 0 else None, _mask(find_mask(src, "screen"), w, h),
                      bloom=bloom, grain=grain)
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray((out * 255 + 0.5).astype(np.uint8)).save(dst)
    return Path(dst)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--batch", action="store_true", help="all files are inputs; write into --outdir")
    ap.add_argument("--outdir", default="post")
    ap.add_argument("--bloom", type=float, default=0.6)
    ap.add_argument("--grain", type=float, default=0.010)
    ns = ap.parse_args(argv)
    if ns.batch:
        pairs = [(f, Path(ns.outdir) / Path(f).name) for f in ns.files]
    else:
        if len(ns.files) != 2:
            ap.error("give IN.png OUT.png (or --batch)")
        pairs = [(ns.files[0], ns.files[1])]
    for s, d in pairs:
        process_file(s, d, bloom=ns.bloom, grain=ns.grain)
        print("post ok", d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
