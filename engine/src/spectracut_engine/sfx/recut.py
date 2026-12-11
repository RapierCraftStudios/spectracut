"""Score re-cut: rearrange a track's own whole bars so its drop and section marks land on picture anchors.

Ported natively from the M2 stack's ``score_recut`` (used for the agent-ready ad's T1 score).

* :func:`analyze` (optional): a light numpy beat/downbeat/bar-energy estimate. librosa is not an engine dependency, so
  it is a spectral-flux onset envelope -> autocorrelation tempo (log-normal prior around 120 BPM) -> comb search for
  tempo and phase -> time-domain onset refinement. Downbeats come from the louder phase of the four. A fixed grid:
  tracks with tempo drift should be analysed elsewhere and passed to :func:`plan_recut` as ``source_bars``.
* :func:`plan_recut` cuts the picture into slots between anchors ``(time_s, role)``; each slot gets a whole number of
  source bars, stretched by at most ``max_stretch`` so the slot boundary is exact (the last slot is never stretched
  and ends in the tail fade). Which bars go where is a small dynamic program: the source drop bar sits on the
  ``drop`` anchor, quiet bars fill the intro, a ``lift`` anchor gets the source's own energy step, and every join
  costs more the less it sounds like the music going on (consecutive bars are free, a jump by a multiple of four
  bars keeps the phrase, level steps and repeats cost extra). Deterministic.
* :func:`render_recut` joins the segments with equal-power crossfades that end on the bar line (a downbeat is never
  softened), fades the head (2 ms) and the tail. Stretch: ffmpeg rubberband (pitch kept) when available, else plain
  resampling (pitch moves by the same few percent); the method used is recorded in ``plan.stretch_method``.
* :func:`recut_report` measures where the output's bars and beats fall against the anchors, in ms and frames.
"""
from __future__ import annotations

import hashlib
import math
import shutil
import statistics
import subprocess
import tempfile
from collections.abc import Callable, Sequence
from fractions import Fraction
from pathlib import Path

import numpy as np
from pydantic import BaseModel
from scipy import signal
from scipy.ndimage import uniform_filter1d

from .audio import SR, read_audio, to_stereo, write_wav

SLOT_ROLES = ("drop", "lift", "end_card", "phrase_end")  # anchor roles that cut the picture into slots of whole bars
BEATS_PER_BAR = 4
DEFAULT_MAX_STRETCH = 0.05
DEFAULT_CROSSFADE_MS = 30.0
TEMPO_STEP_CROSSFADE_MS = 10.0
DEFAULT_TAIL_FADE_S = 1.5
FULL_BAR = 0.9  # a trailing source bar shorter than this share of a bar is not a bar
MAX_LEVEL_MATCH_DB = 1.5
LEVEL_MATCH_FLOOR_DB = 0.5
HEAD_FADE_S = 0.002

Stretcher = Callable[[np.ndarray, int, float], np.ndarray]


class RecutError(ValueError):
    """The score cannot be re-cut to the picture's anchors."""


class SourceBar(BaseModel):
    start_s: float
    end_s: float
    energy_db: float = 0.0


class Analysis(BaseModel):
    bpm: float
    beats: list[float]
    downbeats: list[float]
    bars: list[SourceBar]
    drop_bar: int  # biggest energy step between consecutive bars


class Anchor(BaseModel):
    time_s: float
    role: str


class RecutSegment(BaseModel):
    src_start_s: float
    src_end_s: float
    dst_start_s: float
    crossfade_ms: float  # equal-power fade into this segment, ending on dst_start_s (0 = none)
    gain_db: float
    note: str
    stretch: float = 1.0  # output length over source length (1.02 is 2 % slower)

    @property
    def dst_end_s(self) -> float:
        return self.dst_start_s + (self.src_end_s - self.src_start_s) * self.stretch


class RecutPlan(BaseModel):
    segments: list[RecutSegment]
    duration_s: float
    tail_fade_start_s: float
    bar_s: float
    bars: list[int]  # source bar index of every output bar, in order
    dst_beats_s: list[float]
    dst_downbeats_s: list[float]
    anchors: list[Anchor]
    stretch_method: str = "unrendered"  # none | rubberband | resample | custom, set by render_recut

    def content_hash(self) -> str:
        body = self.model_copy(update={"stretch_method": ""}).model_dump_json()
        return hashlib.sha256(body.encode()).hexdigest()


# --------------------------------------------------------------------------- analysis
def _onset_env(x: np.ndarray, sr: int, hop: int) -> np.ndarray:
    _, _, z = signal.stft(x, sr, nperseg=hop * 2, noverlap=hop, boundary=None, padded=False)
    mag = np.log1p(10 * np.abs(z) / (np.abs(z).max() + 1e-12))
    flux = np.maximum(0, np.diff(mag, axis=1)).sum(axis=0)
    return np.r_[0.0, flux]


def analyze(y: np.ndarray, sr: int = SR, *, bpm: float | None = None, bpm_range: tuple[float, float] = (70, 180)) -> Analysis:
    """Beats, downbeats and per-bar energy of a track (see the module docstring for the method).

    ``bpm`` pins the tempo search to +-1.5 BPM around a known value."""
    x = to_stereo(y).mean(axis=0)
    hop = max(1, int(sr * 0.004))
    env = _onset_env(x, sr, hop)
    fs = sr / hop
    if bpm is None:
        e = env - env.mean()
        ac = np.correlate(e, e, "full")[len(e) - 1:]
        bpms = np.arange(bpm_range[0], bpm_range[1], 0.25)
        score = np.array([np.interp(60 * fs / b, np.arange(len(ac)), ac) + 0.5 * np.interp(120 * fs / b, np.arange(len(ac)), ac)
                          for b in bpms])
        score = score * np.exp(-0.5 * (np.log2(bpms / 120) / 0.6) ** 2)
        bpm = float(bpms[int(np.argmax(score))])
    dur = len(x) / sr
    best = (-1.0, bpm, 0.0)
    tt = np.arange(len(env)) / fs
    for b in np.arange(bpm - 1.5, bpm + 1.51, 0.05):
        p = 60 / b
        t0s = np.arange(0, p, 1 / fs)
        k = np.arange(int(dur / p))
        pts = t0s[:, None] + p * k[None, :]
        s = np.interp(pts, tt, env).mean(axis=1)
        i = int(np.argmax(s))
        if s[i] > best[0]:
            best = (float(s[i]), float(b), float(t0s[i]))
    _, bpm, t0 = best
    period = 60 / bpm
    t0 += _refine_phase(x, sr, t0, period)
    t0 %= period
    beats = [float(t0 + period * k) for k in range(int((dur - t0) / period) + 1) if t0 + period * k < dur]
    onset = np.interp(beats, tt, env)
    phase = int(np.argmax([onset[q::BEATS_PER_BAR].mean() if len(onset[q::BEATS_PER_BAR]) else 0 for q in range(BEATS_PER_BAR)]))
    downs = beats[phase::BEATS_PER_BAR]
    bars = []
    for a, b in zip(downs, [*downs[1:], downs[-1] + BEATS_PER_BAR * period], strict=True):
        if b - a >= FULL_BAR * BEATS_PER_BAR * period and b <= dur + 1e-6:
            seg = x[int(a * sr):int(b * sr)]
            bars.append(SourceBar(start_s=a, end_s=b, energy_db=float(10 * np.log10(np.mean(seg**2) + 1e-12))))
    if len(bars) < 2:
        raise RecutError("fewer than two whole bars found")
    steps = [bars[i].energy_db - bars[i - 1].energy_db for i in range(1, len(bars))]
    return Analysis(bpm=bpm, beats=beats, downbeats=downs, bars=bars, drop_bar=1 + int(np.argmax(steps)))


def _refine_phase(x: np.ndarray, sr: int, t0: float, period: float) -> float:
    """Median offset between the grid and the true attack (50 % crossing of a centred 1.5 ms envelope)."""
    env = uniform_filter1d(np.abs(x), max(1, int(0.0015 * sr)))
    offs = []
    for k in range(int((len(x) / sr - t0) / period)):
        c = int((t0 + k * period) * sr)
        lo, hi = max(0, c - int(0.05 * sr)), min(len(x), c + int(0.05 * sr))
        w = env[lo:hi]
        if len(w) and w.max() > 1e-4:
            offs.append((lo + int(np.argmax(w >= 0.5 * w.max())) - c) / sr)
    off = statistics.median(offs) if offs else 0.0
    return off if abs(off) < 0.04 else 0.0


# --------------------------------------------------------------------------- planning
def _bars(source_bars: Sequence[SourceBar | tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    out = [(b.start_s, b.end_s, b.energy_db) if isinstance(b, SourceBar) else (float(b[0]), float(b[1]), float(b[2]))
           for b in source_bars]
    if len(out) < 2:
        raise RecutError("the source needs at least two bars")
    return out


def _lift_bar(bars: Sequence[tuple[float, float, float]], drop: int, before: int) -> int:
    """The source's own lift: a clear energy step after the drop, preferring the drop's four-bar phrase, then the run
    length closest to ``before`` bars (no splice, no repeat), then the bigger step."""
    steps = {i: bars[i][2] - bars[i - 1][2] for i in range(drop + 1, len(bars))}
    if not steps:
        raise RecutError("the source has no bar after its drop to use as the lift")
    big = max(steps.values())
    cand = [i for i, s in steps.items() if s >= max(2.0, 0.5 * big)] or [max(steps, key=steps.get)]
    return min(cand, key=lambda i: ((i - drop) % BEATS_PER_BAR != before % BEATS_PER_BAR, abs((i - drop) - before), -steps[i], i))


def _join_cost(bars: Sequence[tuple[float, float, float]], j: int, i: int) -> float:
    if i == j + 1:
        return 0.0
    step = abs(bars[i][2] - bars[j + 1][2]) if j + 1 < len(bars) else 6.0
    phrase = (i - (j + 1)) % BEATS_PER_BAR
    return 1.0 + 0.25 * step + (0.0 if phrase == 0 else 0.6 if phrase == 2 else 1.5) + (0.5 if i == j else 0.0)


def _solve(bars: Sequence[tuple[float, float, float]], levels: Sequence[str], pins: dict[int, int], drop: int) -> list[int]:
    """Cheapest bar per output position; ``levels`` is ``intro`` or ``body`` per position."""
    n, count = len(levels), len(bars)
    energy = [b[2] for b in bars]
    loud = max(energy[drop:])
    quiet_ref = energy[drop] - 3.0
    inf = math.inf

    def unary(p: int, i: int) -> float:
        if levels[p] == "intro":
            return max(0.0, energy[i] - quiet_ref) / 2.0
        return max(0.0, loud - energy[i] - 2.0) / 2.0

    cost = [[inf] * count for _ in range(n)]
    back = [[-1] * count for _ in range(n)]
    for i in range(count):
        if pins.get(0, i) == i:
            cost[0][i] = unary(0, i)
    for p in range(1, n):
        for i in range(count):
            if pins.get(p, i) != i:
                continue
            best, arg = inf, -1
            for j in range(count):
                if cost[p - 1][j] == inf:
                    continue
                c = cost[p - 1][j] + _join_cost(bars, j, i)
                if c < best:
                    best, arg = c, j
            if arg >= 0:
                cost[p][i] = best + unary(p, i)
                back[p][i] = arg
    end = min(range(count), key=lambda i: (cost[n - 1][i], i))
    if cost[n - 1][end] == inf:
        raise RecutError("no bar sequence satisfies the anchors")
    path = [end]
    for p in range(n - 1, 0, -1):
        path.append(back[p][path[-1]])
    return path[::-1]


def plan_recut(
    source_bars: Sequence[SourceBar | tuple[float, float, float]],
    anchors: Sequence[tuple[float, str]],
    duration_s: float,
    *,
    drop_bar: int | None = None,
    lift_bar: int | None = None,
    max_stretch: float = DEFAULT_MAX_STRETCH,
    crossfade_ms: float = DEFAULT_CROSSFADE_MS,
    tail_fade_s: float = DEFAULT_TAIL_FADE_S,
) -> RecutPlan:
    """Rearrange whole source bars (``SourceBar`` or ``(start_s, end_s, energy_db)``) to ``anchors`` in ``duration_s``.

    Roles ``drop``, ``lift``, ``end_card`` and ``phrase_end`` cut the picture into slots; others are only reported.
    ``drop_bar`` defaults to the biggest energy step; ``lift_bar`` is chosen after the drop unless given."""
    bars = _bars(source_bars)
    if duration_s <= 0 or max_stretch < 0 or crossfade_ms < 0:
        raise RecutError("plan_recut needs a positive duration, max_stretch and crossfade")
    alist = sorted((Anchor(time_s=float(t), role=r) for t, r in anchors), key=lambda a: a.time_s)
    cuts = [a for a in alist if a.role in SLOT_ROLES and 0 <= a.time_s < duration_s]
    if not any(a.role == "drop" for a in cuts):
        raise RecutError("anchors need a drop inside the duration")
    if drop_bar is None:
        drop_bar = 1 + max(range(len(bars) - 1), key=lambda i: bars[i + 1][2] - bars[i][2])
    bar_s = statistics.median(b - a for a, b, _ in bars)
    opening = cuts[0] if cuts[0].time_s <= 1e-6 else None  # a drop on the first frame: no intro
    later = [a for a in cuts if a.time_s > 1e-6]
    edges = [0.0, *[a.time_s for a in later], duration_s]
    slot_roles = [opening.role if opening else "intro", *[a.role for a in later]]
    counts: list[int] = []
    ratios: list[float] = []
    for k, (a, b) in enumerate(zip(edges, edges[1:], strict=False)):
        last = k == len(edges) - 2
        n = max(1, math.ceil(round((b - a) / bar_s, 6)) if last else round((b - a) / bar_s))
        ratio = 1.0 if last else (b - a) / (n * bar_s)
        if abs(ratio - 1.0) > max_stretch + 1e-9:
            raise RecutError(f"slot {a:.2f}-{b:.2f} s needs {ratio - 1:+.1%} stretch for {n} bar(s); limit +-{max_stretch:.0%}")
        counts.append(n)
        ratios.append(ratio)
    slot_of = [k for k, n in enumerate(counts) for _ in range(n)]
    firsts = [sum(counts[:k]) for k in range(len(counts))]
    starts = [edges[k] + (p - firsts[k]) * bar_s * ratios[k] for p, k in enumerate(slot_of)]
    first_drop = slot_roles.index("drop")
    pins = {firsts[first_drop]: drop_bar}
    if "lift" in slot_roles:
        k = slot_roles.index("lift")
        pins[firsts[k]] = lift_bar if lift_bar is not None else _lift_bar(bars, drop_bar, firsts[k] - firsts[first_drop])
    levels = ["intro" if slot_of[p] < first_drop else "body" for p in range(len(slot_of))]
    chosen = _solve(bars, levels, pins, drop_bar)
    segments = _segments(bars, chosen, slot_of, starts, ratios, duration_s, crossfade_ms)
    beats, downs = [], []
    for p, s in enumerate(starts):
        step = bar_s * ratios[slot_of[p]] / BEATS_PER_BAR
        downs.append(round(s, 6))
        beats += [round(s + q * step, 6) for q in range(BEATS_PER_BAR) if s + q * step < duration_s]
    return RecutPlan(segments=segments, duration_s=duration_s, tail_fade_start_s=max(0.0, duration_s - tail_fade_s),
                     bar_s=bar_s, bars=chosen, dst_beats_s=beats, dst_downbeats_s=[d for d in downs if d < duration_s],
                     anchors=alist)


def _segments(bars, chosen, slot_of, starts, ratios, duration_s, crossfade_ms) -> list[RecutSegment]:
    runs: list[list[int]] = []
    for p in range(len(chosen)):
        if runs and chosen[p] == chosen[p - 1] + 1 and slot_of[p] == slot_of[p - 1]:
            runs[-1].append(p)
        else:
            runs.append([p])
    out: list[RecutSegment] = []
    for r, run in enumerate(runs):
        first, last = run[0], run[-1]
        i0, i1 = chosen[first], chosen[last]
        ratio = ratios[slot_of[first]]
        src_start, src_end = bars[i0][0], bars[i1][1]
        dst = starts[first]
        if dst + (src_end - src_start) * ratio > duration_s:  # the last bar is cut by the end
            src_end = src_start + (duration_s - dst) / ratio
        gain, fade, note = 0.0, crossfade_ms, f"bars {i0}-{i1}"
        if r == 0:
            fade, note = 0.0, f"{note}; opening"
        else:
            prev = chosen[first - 1]
            if i0 == prev + 1:
                fade, note = TEMPO_STEP_CROSSFADE_MS, f"{note}; continues bar {prev}, tempo step"
            else:
                step = bars[min(prev + 1, len(bars) - 1)][2] - bars[i0][2]
                if abs(step) > LEVEL_MATCH_FLOOR_DB:
                    gain = round(max(-MAX_LEVEL_MATCH_DB, min(MAX_LEVEL_MATCH_DB, step)), 1)
                note = f"{note}; jump from bar {prev}"
        out.append(RecutSegment(src_start_s=src_start, src_end_s=src_end, dst_start_s=dst, crossfade_ms=fade,
                                gain_db=gain, note=note, stretch=ratio))
    return out


# --------------------------------------------------------------------------- rendering
def rubberband_available() -> bool:
    exe = shutil.which("ffmpeg")
    if not exe:
        return False
    r = subprocess.run([exe, "-hide_banner", "-filters"], capture_output=True, text=True)
    return " rubberband " in r.stdout


def stretch_rubberband(x: np.ndarray, sr: int, ratio: float) -> np.ndarray:
    """ffmpeg rubberband time-stretch (pitch kept): output length = input length * ``ratio``."""
    with tempfile.TemporaryDirectory(prefix="recut_") as td:
        src, dst = Path(td) / "in.wav", Path(td) / "out.wav"
        write_wav(src, x, sr, bits=24)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-af",
                        f"rubberband=tempo={1.0 / ratio:.8f}:transients=crisp:pitchq=quality", str(dst)],
                       check=True, timeout=600)
        return read_audio(dst, sr)


def stretch_resample(x: np.ndarray, sr: int, ratio: float) -> np.ndarray:
    """Plain resampling: length * ``ratio``, pitch moves by the same ratio."""
    f = Fraction(ratio).limit_denominator(2000)
    return signal.resample_poly(x, f.numerator, f.denominator, axis=1)


def _pre(seg: RecutSegment, sr: int, n_src: int) -> tuple[int, int]:
    """Pre-roll (source samples, output samples) used to crossfade into ``seg`` before its bar line."""
    xf = round(seg.crossfade_ms / 1000 * sr)
    a = round(seg.src_start_s * sr)
    pre = min(a, round(xf / seg.stretch))
    return pre, round(pre * seg.stretch)


def render_recut(y: np.ndarray, sr: int, plan: RecutPlan, stretch: str | Stretcher = "auto") -> np.ndarray:
    """Cut ``y`` as ``plan`` says: stereo ``(2, round(duration_s * sr))``.

    A segment fades in over the crossfade *before* its bar line, using the source's own audio there, while the
    previous one fades out: the bar line itself is at full level. ``stretch`` is ``"auto"`` (rubberband if ffmpeg has
    it, else resample), ``"rubberband"``, ``"resample"`` or a callable ``(x, sr, ratio) -> x``. ``plan.stretch_method``
    records what was used."""
    y = to_stereo(y)
    total = round(plan.duration_s * sr)
    out = np.zeros((2, total))
    need = any(abs(s.stretch - 1.0) > 1e-9 for s in plan.segments)
    if not need:
        method, fn = "none", None
    elif callable(stretch):
        method, fn = "custom", stretch
    elif stretch == "resample" or (stretch == "auto" and not rubberband_available()):
        method, fn = "resample", stretch_resample
    elif stretch in ("auto", "rubberband"):
        if not rubberband_available():
            raise RecutError("stretch='rubberband' needs ffmpeg with the rubberband filter")
        method, fn = "rubberband", stretch_rubberband
    else:
        raise RecutError(f"unknown stretch {stretch!r}")
    plan.stretch_method = method
    n_src = y.shape[1]
    for index, seg in enumerate(plan.segments):
        nxt = plan.segments[index + 1] if index + 1 < len(plan.segments) else None
        xf_out = _pre(nxt, sr, n_src)[1] if nxt else 0
        a, b = round(seg.src_start_s * sr), min(n_src, round(seg.src_end_s * sr))
        pre, pre_out = _pre(seg, sr, n_src)
        piece = y[:, a - pre:b]
        if fn is not None and abs(seg.stretch - 1.0) > 1e-9:
            piece = fn(piece, sr, seg.stretch)
        dst = round(seg.dst_start_s * sr)
        want = round(seg.dst_end_s * sr) - dst
        m = pre_out + want
        piece = piece[:, :m]
        if piece.shape[1] < m:
            piece = np.pad(piece, ((0, 0), (0, m - piece.shape[1])))
        env = np.full(m, 10 ** (seg.gain_db / 20))
        if pre_out:
            env[:pre_out] *= np.sin((np.arange(pre_out) + 0.5) / pre_out * np.pi / 2)
        if xf_out:
            xf_out = min(xf_out, want)
            env[-xf_out:] *= np.cos((np.arange(xf_out) + 0.5) / xf_out * np.pi / 2)
        at = dst - pre_out
        lo = max(0, -at)
        hi = min(m, total - at)
        if hi > lo:
            out[:, at + lo:at + hi] += piece[:, lo:hi] * env[lo:hi]
    head = min(total, round(HEAD_FADE_S * sr))
    out[:, :head] *= np.arange(head) / max(head, 1)
    ts = round(plan.tail_fade_start_s * sr)
    span = total - ts
    if span > 0:
        out[:, ts:] *= 0.5 + 0.5 * np.cos(np.pi * (np.arange(span) + 1) / span)
    return out


# --------------------------------------------------------------------------- report
def recut_report(plan: RecutPlan, fps: float = 24.0) -> dict:
    """Offsets (output minus picture, ms and frames) of the result's grid at each anchor. Slot roles are judged on the
    nearest output downbeat, the rest on the nearest beat. Positive = the music is late."""
    frame_ms = 1000.0 / fps
    rows = []
    for a in plan.anchors:
        row: dict = {"time_s": a.time_s, "role": a.role}
        for name, grid in (("downbeat", plan.dst_downbeats_s), ("beat", plan.dst_beats_s)):
            if grid:
                near = min(grid, key=lambda g: abs(g - a.time_s))
                ms = (near - a.time_s) * 1000.0
                row |= {f"{name}_s": round(near, 4), f"{name}_offset_ms": round(ms, 2), f"{name}_offset_frames": round(ms / frame_ms, 2)}
        key = "downbeat" if a.role in SLOT_ROLES else "beat"
        row["judged_on"] = key
        row["within_one_frame"] = abs(row.get(f"{key}_offset_ms", math.inf)) <= frame_ms
        rows.append(row)
    return {"fps": fps, "duration_s": plan.duration_s, "stretch_method": plan.stretch_method,
            "segments": len(plan.segments), "bars": plan.bars,
            "all_within_one_frame": all(r["within_one_frame"] for r in rows), "anchors": rows, "plan_hash": plan.content_hash()}
