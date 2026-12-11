"""Stem export and delivery loudness.

- ``export_stem``: SFX/M&E stem at final-mix level (no music), exactly ``frames`` long at 48 kHz 24-bit, with a
  safety limiter only if its own true peak would pass the ceiling.
- ``aac_true_peak``: true peak after an AAC encode (sharp clicks overshoot ~0.4 dB on encode); ``deliver_mix`` lowers
  the limiter ceiling until the encoded mix is at or under the target.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

import numpy as np
from pydantic import BaseModel

from . import audio as A
from .library import sha256_file


class StemReport(BaseModel):
    file: str
    samples: int
    seconds: float
    frames: int
    fps: float
    sr: int
    bits: int
    lufs: float
    true_peak_db: float
    safety_limited: bool
    sha256: str


def export_stem(sfx: np.ndarray, dest: str | Path, frames: int, fps: float = 24.0, ceiling_db: float = -1.3) -> StemReport:
    dest = Path(dest)
    n = int(round(frames / fps * A.SR))
    x = np.pad(sfx, ((0, 0), (0, max(0, n - sfx.shape[1]))))[:, :n]
    limited = A.true_peak_db(x) > ceiling_db
    if limited:
        x = A.limit(x, ceiling_db)
    x = A.fade(x, n_out=int(0.005 * A.SR))
    A.write_wav(dest, x, bits=24)
    rep = StemReport(file=dest.name, samples=n, seconds=round(n / A.SR, 5), frames=frames, fps=fps, sr=A.SR, bits=24,
                     lufs=round(A.lufs(x), 2), true_peak_db=round(A.true_peak_db(x), 2), safety_limited=limited,
                     sha256=sha256_file(dest))
    dest.with_suffix(".json").write_text(rep.model_dump_json(indent=1))
    return rep


def aac_true_peak(x: np.ndarray, bitrate: str = "256k") -> float:
    """True peak (dBTP) of ``x`` after an AAC encode, measured by ffmpeg's ebur128."""
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is needed for the AAC true-peak check")
    with tempfile.TemporaryDirectory() as td:
        w, m = Path(td) / "x.wav", Path(td) / "x.m4a"
        A.write_wav(w, x, bits=24)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(w), "-c:a", "aac", "-b:a", bitrate, str(m)], check=True)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(m), "-af", "ebur128=peak=true", "-f", "null", "-"],
                           capture_output=True, text=True)
        tp = re.findall(r"True peak:\s*\n\s*Peak:\s*(-?[\d.]+|-inf)", r.stderr)
        return float(tp[-1]) if tp and tp[-1] != "-inf" else -120.0


class MixReport(BaseModel):
    lufs: float
    true_peak_db: float
    encoded_true_peak_db: float | None
    ceiling_db: float
    gain_db: float


def deliver_mix(mix: np.ndarray, target_lufs: float = -14.0, target_tp: float = -1.0, ceiling_db: float = -1.3,
                encoded_peak: Callable[[np.ndarray], float] | None = aac_true_peak, tries: int = 4) -> tuple[np.ndarray, float, MixReport]:
    """Normalise to ``target_lufs`` under a true-peak ceiling; if the encoded peak still exceeds ``target_tp``,
    lower the ceiling by the excess + 0.3 dB and retry. Returns (mix, linear gain, report)."""
    enc = None
    for _ in range(tries):
        out, gain = A.normalize(mix, target_lufs, ceiling_db)
        if encoded_peak is None:
            break
        enc = encoded_peak(out)
        if enc <= target_tp:
            break
        ceiling_db = round(ceiling_db - (enc - target_tp) - 0.3, 2)
    rep = MixReport(lufs=round(A.lufs(out), 2), true_peak_db=round(A.true_peak_db(out), 2),
                    encoded_true_peak_db=None if enc is None else round(enc, 2), ceiling_db=ceiling_db,
                    gain_db=round(20 * float(np.log10(gain)), 2))
    return out, gain, rep


def write_json(path: str | Path, obj) -> None:
    Path(path).write_text(json.dumps(obj, indent=1, default=lambda o: o.model_dump() if hasattr(o, "model_dump") else str(o)))
