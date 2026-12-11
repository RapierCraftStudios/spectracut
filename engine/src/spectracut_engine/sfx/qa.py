"""Sync, rules and variety gates for a sound score; nobody has to listen for these to be checked.

- ``frame_diffs``: per-frame picture change of a render (mean abs grey-level change, 90x160).
- ``compare_cuts``: did any edit point move between the picture a stem was built on and a new render? Calibrated on
  the agent-ready ad (v0.13 vs FINAL v1: 0 moved). A peak-picking detector was NOT reliable: a glitch-in that changes the
  frame before a cut hid real cuts; argmax within +-3 frames of each stem hit is.
- ``picture_sync``: SFX onset at each detected picture cut (must be within half a frame; target 3 ms).
- ``own_onsets``: every layer's own attack vs its frame, recorded at render time (independent of masking).
- ``rules``: reuse window, whoosh budget/uniqueness.
- ``variety``: absolute timbre distance between hit moments, threshold calibrated as one sound vs its own +-1.2 st
  variant; flags pairs that are too similar.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from . import audio as A
from .features import hit_vector, timbre_distance
from .palette import NEVER_REUSE, REUSE_S, Sound

HIT_EVENTS = ("cut", "whip", "explode", "lift", "logo")


def frame_diffs(video: str | Path, w: int = 90, h: int = 160) -> np.ndarray:
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is needed to read frames")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", f"scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    fr = np.frombuffer(raw, np.uint8).reshape(-1, h, w).astype(np.float32)
    return np.r_[0.0, np.abs(np.diff(fr, axis=0)).mean((1, 2))]


class CutComparison(BaseModel):
    frames_new: int
    frames_old: int | None = None
    hits_checked: int
    moved: list[tuple[int, int, float, float]]       # (stem frame, new picture frame, diff at stem frame, diff at new)
    uncovered: list[tuple[int, float]]               # big new picture changes with no stem hit near them
    length_changed: bool

    @property
    def ok(self) -> bool:
        return not self.moved and not self.uncovered and not self.length_changed


def compare_cuts(new: np.ndarray, hit_frames: list[int], old: np.ndarray | None = None, window: int = 3,
                 min_change: float = 12.0, new_cut: float = 25.0) -> CutComparison:
    moved = []
    hits = set(hit_frames)
    for f in sorted(hits):
        lo, hi = max(1, f - window), min(len(new) - 1, f + window)
        if lo > hi:
            moved.append((f, -1, 0.0, 0.0))
            continue
        g = lo + int(np.argmax(new[lo:hi + 1]))
        if new[g] < min_change:
            continue  # no visible change here (soft reveal, a whip without a cut)
        ref = lo + int(np.argmax(old[lo:hi + 1])) if old is not None and hi < len(old) else None
        if g != f and g not in hits and (ref is None or g != ref):  # a change on another hit's frame is that hit
            moved.append((f, g, round(float(new[f]) if f < len(new) else 0.0, 1), round(float(new[g]), 1)))
    covered = {g for f in hit_frames for g in range(f - 2, f + 3)}
    uncovered = [(i, round(float(new[i]), 1)) for i in range(1, len(new)) if new[i] > new_cut and i not in covered
                 and new[i] >= new[i - 1] and (i + 1 >= len(new) or new[i] >= new[i + 1])]
    return CutComparison(frames_new=len(new), frames_old=None if old is None else len(old), hits_checked=len(set(hit_frames)),
                         moved=moved, uncovered=uncovered, length_changed=old is not None and len(old) != len(new))


def hit_frames(cues: list[dict]) -> list[int]:
    return sorted({c["frame"] for c in cues if c.get("file") and c["event"] in HIT_EVENTS})


def picture_cuts(diff: np.ndarray, thr: float = 30.0) -> list[int]:
    """Hard cuts: frames whose change is large and at least twice the previous frame's (skips the 2nd frame of a cut)."""
    return [i for i in range(1, len(diff)) if diff[i] > thr and diff[i] > 2 * diff[i - 1]]


def picture_sync(diff: np.ndarray, sfx: np.ndarray, fps: float, tol_ms: float = 3.0) -> list[dict]:
    """SFX onset at each hard picture cut: the first ms that rises (upward crossing) halfway from what was already sounding
    (max over [cut - 30 ms, cut - 5 ms]) to the local max in [cut - 60 ms, cut + 100 ms]. A cut whose hit does not rise
    1.5x above an earlier sound still ringing (a sub tail, a riser) is reported as ``masked``, not as early.
    Pass the hit bus (``Score.sync_bus``): layers that ramp into the frame by design would read as early."""
    x = np.abs(sfx).max(0)
    hop = A.SR // 1000
    env = x[: len(x) // hop * hop].reshape(-1, hop).max(1)
    out = []
    for c in picture_cuts(diff):
        i = int(round(c / fps * 1000))
        lo = max(0, i - 60)
        w = env[lo:i + 100]
        pre = float(env[max(0, i - 30):max(0, i - 5)].max()) if i > 5 else 0.0
        if not len(w) or w.max() <= 0:
            out.append(dict(frame=c, onset_ms=None, ok=False, masked=False))
            continue
        if w.max() < 1.5 * pre:
            out.append(dict(frame=c, onset_ms=None, ok=True, masked=True))
            continue
        thr = pre + 0.5 * (w.max() - pre)
        up = np.where((w[1:] >= thr) & (w[:-1] < thr))[0]  # a rising edge: a decaying tail already above it is no onset
        j = (int(up[0]) + 1 if len(up) else int(np.argmax(w >= thr))) - (i - lo)
        out.append(dict(frame=c, onset_ms=j, ok=abs(j) <= tol_ms, masked=False))
    return out


def own_onsets(cues: list[dict], tol_ms: float = 21.0) -> dict:
    """Every placed hit's own attack vs its frame (the anchor check; includes deliberate +-4 ms micro-timing)."""
    vals = [(c["frame"], c["family"], c["onset_ms"]) for c in cues
            if c.get("file") and c.get("align") in ("onset", "peak") and "onset_ms" in c]
    worst = max((abs(v[2]) for v in vals), default=0.0)
    return dict(checked=len(vals), max_abs_ms=worst, over=[v for v in vals if abs(v[2]) > tol_ms], all=vals)


def rules(cues: list[dict], reuse_s: float = REUSE_S, max_whooshes: int = 3) -> dict:
    used = sorted([c for c in cues if c.get("file")], key=lambda c: c["t"])
    last: dict[str, float] = {}
    gaps, repeats_never = [], []
    for c in used:
        if c["file"] in last:
            gaps.append(c["t"] - last[c["file"]])
            if c["family"] in NEVER_REUSE:
                repeats_never.append(c["file"])
        last[c["file"]] = c["t"]
    wh = [c["file"] for c in used if c["family"] == "whoosh"]
    min_gap = min(gaps) if gaps else None
    ok = (min_gap is None or min_gap >= reuse_s - 1e-6) and len(wh) <= max_whooshes and not repeats_never
    return dict(cues=len(used), unique_files=len(last), min_reuse_gap_s=None if min_gap is None else round(min_gap, 3),
                whooshes=len(wh), whoosh_files_unique=len(set(wh)) == len(wh), never_reuse_repeats=repeats_never,
                skipped=len([c for c in cues if not c.get("file")]), ok=ok)


def calibrate_threshold(palette: dict[str, list[Sound]], load, per_family: int = 3) -> float:
    """'Too similar' = as close as one sound is to itself pitched -1.2 vs +1.2 semitones (75th percentile)."""
    ds = []
    for L in palette.values():
        for s in L[:per_family]:
            y = load(s).mean(0)
            pk = A.onset_index(np.abs(y))
            y = y[max(0, pk - 100):]
            ds.append(timbre_distance(hit_vector(A.varispeed(y, -1.2)), hit_vector(A.varispeed(y, 1.2))))
    return float(np.percentile(ds, 75)) if ds else 15.0


def variety(sfx: np.ndarray, cues: list[dict], thr: float, reuse_s: float = REUSE_S) -> dict:
    """One measured hit per moment (layers within 2 frames are one sound); pairs under ``thr`` with centroids within
    1/4 octave are flagged."""
    moments: dict[int, list[dict]] = {}
    for c in cues:
        if c.get("file") and c["family"] not in ("riser", "air"):
            moments.setdefault(round(c["t"] * 12), []).append(c)
    times = [min(c["t"] for c in v) for v in moments.values()]
    labels = ["+".join(sorted({c["family"] for c in v})) for v in moments.values()]
    m = sfx.mean(0)
    X = [hit_vector(m[max(0, int(t * A.SR) - int(0.005 * A.SR)):]) for t in times]
    flags, ds = [], []
    for i in range(len(X)):
        for j in range(i + 1, len(X)):
            d = timbre_distance(X[i], X[j])
            ds.append(d)
            if d < thr and abs(X[i][-1] - X[j][-1]) < 0.25:
                flags.append((round(times[i], 3), labels[i], round(times[j], 3), labels[j], round(d, 2)))
    return dict(threshold=round(thr, 3), hits=len(X), pairs=len(ds), median_distance=round(float(np.median(ds)), 2) if ds else None,
                flagged=len(flags), flagged_within_reuse=len([f for f in flags if abs(f[2] - f[0]) < reuse_s]), flags=flags)
