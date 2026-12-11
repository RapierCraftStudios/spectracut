"""Synthetic plate for tests: ``photoify`` turns a clean CG render into something that behaves like camera footage (lens softness,
lateral CA, vignette, a lifted tone curve, signal-dependent correlated noise, an H.264 round trip). The Blender side
(``blender/gen_plate.py``) renders the desk; this makes it a plate. The noise parameters are returned as ground truth so tests
can check the grain measurement."""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from ..camera_realism import finish

TRUTH = {"noise_a": 0.006, "noise_b": 0.020, "corr": 0.55, "blur_px": 0.55, "vignette": 0.22, "black_lift": 0.028, "ca_px": 1.2}


def photoify(img, seed: int = 5, truth: dict | None = None):
    """img: (H, W, 3) display float 0..1 clean render -> plate-like display float (before the codec)."""
    t = dict(TRUTH, **(truth or {}))
    h, w = img.shape[:2]
    x = finish.blur(img.astype(np.float32), t["blur_px"])
    x = finish.lateral_ca(x, t["ca_px"])
    x = finish.vignette(x, t["vignette"])
    x = t["black_lift"] + (1 - t["black_lift"]) * x
    x = x * 0.97 + 0.0
    rng = np.random.default_rng(seed)
    L = np.clip(x @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32), 0, 1)[..., None]
    n = rng.standard_normal((h, w, 3)).astype(np.float32)
    lum = n.mean(axis=2, keepdims=True)
    n = lum * t["corr"] + n * (1 - t["corr"])
    n = finish._blur_small(n, 0.7); n = n / (n.std() + 1e-6)
    sigma = t["noise_a"] + t["noise_b"] * np.sqrt(L) * (1 - L) * 2.2 * 0.5   # shot-like: grows with signal, rolls off near white
    return np.clip(x + n * sigma, 0, 1).astype(np.float32)


def encode_clip(frames_dir, pattern, out_path, fps: int = 24, crf: int = 18):
    """H.264 (BT.709 tagged) round trip of PNG frames -> mp4, nice 19 ionice idle."""
    cmd = ["nice", "-n19", "ionice", "-c3", "ffmpeg", "-v", "error", "-y", "-framerate", str(fps), "-i", str(Path(frames_dir) / pattern),
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
           "-colorspace", "bt709", "-color_trc", "bt709", "-color_primaries", "bt709", str(out_path)]
    cp = subprocess.run(cmd, capture_output=True, text=True)
    if cp.returncode: raise RuntimeError(cp.stderr[-500:])
    return str(out_path)
