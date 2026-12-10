# SPDX-License-Identifier: AGPL-3.0-or-later
"""Re-cut a score to a picture's beat spine: rearrange its own bars, not just shift it.

A shifted score rarely puts its own structure (quiet intro, drop, lift) on the picture's
structure. A re-cut rearranges whole bars of the score so that it does:

1. :func:`plan_recut` takes the score as a :class:`~spectracut.edit.rhythm.MusicMap` (beats,
   downbeats and per-bar energy, measured outside: this package has no numpy) and the
   picture's anchors, ``(time_s, role)`` pairs such as ``(2.21, "drop")``, or a target
   map. The picture is cut into slots between the anchors; each slot gets a whole number
   of source bars, stretched by a few percent so the slot boundary is exact. Which bars go
   where is a small dynamic program: the source drop bar sits on the ``drop`` anchor, the
   quiet bars before it fill the intro, a ``lift`` anchor gets the source's own section
   change or strongest accent, and every join costs more the less it sounds like the music
   going on (consecutive bars are free, a jump by a multiple of four bars keeps the
   phrase, level steps and immediate repeats cost extra). The result is deterministic.
2. :func:`render_recut` joins the segments with equal-power crossfades that end on the
   bar line (a downbeat is never softened) and fades the tail.
3. :func:`recut_report` measures where the bars and beats of the result fall against the
   anchors, in milliseconds and frames.

Nothing here reads the reference recording; only the picture's timing points are used.
Stretching goes through the :class:`~spectracut.audio.music_edit.Stretcher` protocol
(Rubber Band, or :class:`FfmpegRubberBandStretcher`).
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import statistics
import subprocess
import tempfile
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from spectracut.audio.music_edit import BEATS_PER_BAR, MusicEditError, Stretcher
from spectracut.audio.render import Channels, read_wav, write_wav
from spectracut.edit.rhythm import MusicMap

SLOT_ROLES = ("drop", "lift", "end_card", "phrase_end")
"""Anchor roles that cut the picture into slots of whole bars; others are only reported."""
DOWNBEAT_ROLES = frozenset(SLOT_ROLES)
DEFAULT_MAX_STRETCH = 0.05
DEFAULT_CROSSFADE_MS = 30.0
TEMPO_STEP_CROSSFADE_MS = 10.0
DEFAULT_TAIL_FADE_S = 1.5
FULL_BAR = 0.9
"""A trailing source bar shorter than this share of a bar is not a bar."""
MAX_LEVEL_MATCH_DB = 1.5
LEVEL_MATCH_FLOOR_DB = 0.5
FIRST_FADE_S = 0.002


class RecutError(MusicEditError):
    """The score cannot be re-cut to the picture's anchors."""


@dataclass(frozen=True)
class Anchor:
    time_s: float
    role: str


@dataclass(frozen=True)
class RecutSegment:
    """One run of source audio placed on the picture's timeline."""

    src_start_s: float
    src_end_s: float
    dst_start_s: float
    crossfade_ms: float
    """Equal-power fade into this segment, ending on ``dst_start_s`` (0 = no fade)."""
    gain_db: float
    note: str
    stretch: float = 1.0
    """Output length over source length of this segment (1.02 is 2% slower)."""

    @property
    def dst_end_s(self) -> float:
        return self.dst_start_s + (self.src_end_s - self.src_start_s) * self.stretch


@dataclass(frozen=True)
class RecutPlan:
    segments: tuple[RecutSegment, ...]
    duration_s: float
    tail_fade_start_s: float
    bar_s: float
    """Source bar length used to fill the slots."""
    bars: tuple[int, ...]
    """Source bar index of every output bar, in order."""
    dst_beats_s: tuple[float, ...]
    dst_downbeats_s: tuple[float, ...]
    anchors: tuple[Anchor, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "duration_s": self.duration_s,
            "tail_fade_start_s": self.tail_fade_start_s,
            "bar_s": self.bar_s,
            "bars": list(self.bars),
            "dst_beats_s": list(self.dst_beats_s),
            "dst_downbeats_s": list(self.dst_downbeats_s),
            "anchors": [{"time_s": a.time_s, "role": a.role} for a in self.anchors],
            "segments": [
                {
                    "src_start_s": round(s.src_start_s, 6),
                    "src_end_s": round(s.src_end_s, 6),
                    "dst_start_s": round(s.dst_start_s, 6),
                    "dst_end_s": round(s.dst_end_s, 6),
                    "crossfade_ms": s.crossfade_ms,
                    "gain_db": s.gain_db,
                    "stretch": round(s.stretch, 6),
                    "note": s.note,
                }
                for s in self.segments
            ],
        }

    def content_hash(self) -> str:
        body = json.dumps(self.to_dict(), sort_keys=True)
        return hashlib.sha256(body.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- planning


def _source_bars(source: MusicMap) -> list[tuple[float, float, float]]:
    """``(start, end, energy_db)`` of every whole source bar."""
    downs = list(source.downbeats)
    if len(downs) < 2:
        raise RecutError("the source needs at least two downbeats")
    energy = list(source.bar_energy_db)
    if len(energy) == len(downs) + 1:
        energy = energy[1:]  # the partial bar before the first downbeat
    elif len(energy) != len(downs):
        energy = [0.0] * len(downs)
    bar = statistics.median(b - a for a, b in zip(downs, downs[1:], strict=False))
    ends = [*downs[1:], source.duration_s]
    return [
        (a, b, e)
        for a, b, e in zip(downs, ends, energy, strict=True)
        if b - a >= FULL_BAR * bar and b <= source.duration_s + 1e-6
    ]


def _anchors(target: MusicMap | Sequence[tuple[float, str]]) -> list[Anchor]:
    if not isinstance(target, MusicMap):
        return sorted((Anchor(float(t), role) for t, role in target), key=lambda a: a.time_s)
    found: list[Anchor] = []
    drops = [s for s in target.sections if s.role == "drop"]
    if drops:
        found.append(Anchor(drops[0].start_s, "drop"))
        found += [Anchor(s.start_s, "lift") for s in drops[1:]]
    elif target.downbeats:
        found.append(Anchor(target.downbeats[0], "drop"))
    return found


def _drop_bar(source: MusicMap, bars: Sequence[tuple[float, float, float]]) -> int:
    drops = [s for s in source.sections if s.role == "drop"]
    if not drops:
        raise RecutError("the source has no drop section")
    t = drops[0].start_s
    return min(range(len(bars)), key=lambda i: abs(bars[i][0] - t))


def _lift_bar(
    source: MusicMap, bars: Sequence[tuple[float, float, float]], drop: int, before: int
) -> int:
    """The source's own lift: a later section start, else an accent bar, else the biggest step.

    ``before`` is the number of output bars between the drop and the lift. Among equal
    candidates the one that keeps the drop's four-bar phrase wins, then the one whose run
    from the drop is closest to ``before`` bars (no splice, no repeat), then the bigger step.
    """
    starts = [s.start_s for s in source.sections if s.start_s > bars[drop][0] + 1e-6]
    starts_idx = {min(range(len(bars)), key=lambda i: abs(bars[i][0] - t)) for t in starts}
    tol = 0.25 * (bars[drop][1] - bars[drop][0])
    accent_idx = {i for i, b in enumerate(bars) for a in source.accents if abs(a - b[0]) < tol}
    candidates = [(0, i) for i in starts_idx] + [(1, i) for i in accent_idx if i not in starts_idx]
    if not candidates:
        candidates = [(2, i) for i in range(drop + 1, len(bars))]
    candidates = [(rank, i) for rank, i in candidates if i > drop]
    if not candidates:
        raise RecutError("the source has no bar after its drop to use as the lift")

    def key(c: tuple[int, int]) -> tuple[int, bool, int, float, int]:
        rank, i = c
        step = bars[i][2] - bars[i - 1][2]
        aligned = (i - drop) % BEATS_PER_BAR == before % BEATS_PER_BAR
        return (rank, not aligned, abs((i - drop) - before), -step, i)

    return min(candidates, key=key)[1]


def _join_cost(bars: Sequence[tuple[float, float, float]], j: int, i: int) -> float:
    if i == j + 1:
        return 0.0
    step = abs(bars[i][2] - bars[j + 1][2]) if j + 1 < len(bars) else 6.0
    phrase = (i - (j + 1)) % BEATS_PER_BAR
    cost = 1.0 + 0.25 * step + (0.0 if phrase == 0 else 0.6 if phrase == 2 else 1.5)
    return cost + (0.5 if i == j else 0.0)


def _solve(
    bars: Sequence[tuple[float, float, float]],
    levels: Sequence[str],
    pins: dict[int, int],
    drop: int,
) -> list[int]:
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
    source: MusicMap,
    target: MusicMap | Sequence[tuple[float, str]],
    duration_s: float,
    *,
    max_stretch: float = DEFAULT_MAX_STRETCH,
    crossfade_ms: float = DEFAULT_CROSSFADE_MS,
    tail_fade_s: float = DEFAULT_TAIL_FADE_S,
) -> RecutPlan:
    """Rearrange the source's bars to the target's anchors, in ``duration_s``.

    Anchors with the roles ``drop``, ``lift``, ``end_card`` and ``phrase_end`` cut the
    picture into slots; every slot is filled with whole source bars, stretched by at most
    ``max_stretch`` so its boundary lands exactly. The last slot (to ``duration_s``) is
    not stretched and ends in the tail fade. Other roles are only reported.
    """
    bars = _source_bars(source)
    anchors = _anchors(target)
    if duration_s <= 0 or max_stretch < 0 or crossfade_ms < 0:
        raise RecutError("plan_recut needs a positive duration, max_stretch and crossfade")
    cuts = [a for a in anchors if a.role in SLOT_ROLES and 0 <= a.time_s < duration_s]
    if not any(a.role == "drop" for a in cuts):
        raise RecutError("the target needs a drop anchor inside the duration")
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
            raise RecutError(
                f"slot {a:.2f}-{b:.2f} s needs {ratio - 1:+.1%} stretch for {n} bar(s);"
                f" the limit is ±{max_stretch:.0%}"
            )
        counts.append(n)
        ratios.append(ratio)
    # output positions: slot index and start time of every bar
    slot_of = [k for k, n in enumerate(counts) for _ in range(n)]
    starts = [edges[k] + (p - sum(counts[:k])) * bar_s * ratios[k] for p, k in enumerate(slot_of)]
    first_of = {k: sum(counts[:k]) for k in range(len(counts))}
    drop = _drop_bar(source, bars)
    pins = {first_of[slot_roles.index("drop")]: drop}
    if "lift" in slot_roles:
        k = slot_roles.index("lift")
        pins[first_of[k]] = _lift_bar(
            source, bars, drop, first_of[k] - first_of[slot_roles.index("drop")]
        )
    first_drop = slot_roles.index("drop")
    levels = ["intro" if slot_of[p] < first_drop else "body" for p in range(len(slot_of))]
    chosen = _solve(bars, levels, pins, drop)
    segments = _segments(bars, chosen, slot_of, starts, ratios, duration_s, crossfade_ms)
    beats, downs = _placed_beats(source, segments)
    return RecutPlan(
        segments=tuple(segments),
        duration_s=duration_s,
        tail_fade_start_s=max(0.0, duration_s - tail_fade_s),
        bar_s=bar_s,
        bars=tuple(chosen),
        dst_beats_s=beats,
        dst_downbeats_s=downs,
        anchors=tuple(anchors),
    )


def _segments(
    bars: Sequence[tuple[float, float, float]],
    chosen: Sequence[int],
    slot_of: Sequence[int],
    starts: Sequence[float],
    ratios: Sequence[float],
    duration_s: float,
    crossfade_ms: float,
) -> list[RecutSegment]:
    runs: list[list[int]] = []  # positions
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
                expected = bars[min(prev + 1, len(bars) - 1)][2]
                step = expected - bars[i0][2]
                if abs(step) > LEVEL_MATCH_FLOOR_DB:
                    gain = round(max(-MAX_LEVEL_MATCH_DB, min(MAX_LEVEL_MATCH_DB, step)), 1)
                note = f"{note}; jump from bar {prev}"
        out.append(RecutSegment(src_start, src_end, dst, fade, gain, note, ratio))
    return out


def _placed_beats(
    source: MusicMap, segments: Sequence[RecutSegment]
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    beats: list[float] = []
    downs: list[float] = []
    for s in segments:
        for src, bucket in ((source.beats, beats), (source.downbeats, downs)):
            for b in src:
                if s.src_start_s - 1e-9 <= b < s.src_end_s - 1e-9:
                    bucket.append(round(s.dst_start_s + (b - s.src_start_s) * s.stretch, 6))
    return tuple(beats), tuple(downs)


# --------------------------------------------------------------------------- rendering


def _equal_power(u: float) -> tuple[float, float]:
    """``(fade_out, fade_in)`` gains at position ``u`` in [0, 1]."""
    return math.cos(u * math.pi / 2), math.sin(u * math.pi / 2)


def render_recut(
    channels: Sequence[Sequence[float]],
    sr: int,
    plan: RecutPlan,
    *,
    stretcher: Stretcher | None = None,
) -> Channels:
    """Cut ``channels`` as ``plan`` says: ``round(duration_s * sr)`` samples per channel.

    A segment fades in over the ``crossfade_ms`` *before* its bar line, using the source's
    own audio there, while the segment before fades out: the bar line itself is at full
    level. The tail fades to silence from ``tail_fade_start_s``.
    """
    total = round(plan.duration_s * sr)
    n_in = min(len(c) for c in channels)
    out: Channels = [array("f", bytes(4 * total)) for _ in channels]
    for index, seg in enumerate(plan.segments):
        nxt = plan.segments[index + 1] if index + 1 < len(plan.segments) else None
        xf_in = round(seg.crossfade_ms / 1000.0 * sr)
        xf_out = round(nxt.crossfade_ms / 1000.0 * sr) if nxt else 0
        a = round(seg.src_start_s * sr)
        b = min(n_in, round(seg.src_end_s * sr))
        pre = min(xf_in, a)  # pre-roll from the source, in source samples
        if seg.stretch != 1.0:
            pre = min(a, round(xf_in / seg.stretch))
        piece: Channels = [array("f", chan[a - pre : b]) for chan in channels]
        if seg.stretch != 1.0:
            if stretcher is None:
                raise RecutError("the plan stretches segments; pass a stretcher")
            piece = stretcher.stretch(piece, sr, seg.stretch)
        pre_out = round(pre * seg.stretch)
        dst = round(seg.dst_start_s * sr)
        want = round(seg.dst_end_s * sr) - dst
        gain = 10.0 ** (seg.gain_db / 20.0)
        for c, row in enumerate(piece):
            for k in range(min(len(row), pre_out + want)):
                at = dst - pre_out + k
                if not 0 <= at < total:
                    continue
                g = gain
                if k < pre_out and pre_out > 0:
                    g *= _equal_power((k + 0.5) / pre_out)[1]
                elif xf_out and k - pre_out >= want - xf_out:
                    g *= _equal_power((k - pre_out - (want - xf_out) + 0.5) / xf_out)[0]
                out[c][at] += row[k] * g
    _shape_ends(out, sr, plan)
    return out


def _shape_ends(out: Channels, sr: int, plan: RecutPlan) -> None:
    total = len(out[0])
    head = min(total, round(FIRST_FADE_S * sr))
    tail_start = round(plan.tail_fade_start_s * sr)
    for row in out:
        for k in range(head):
            row[k] *= k / head
        span = total - tail_start
        for k in range(max(0, tail_start), total):
            row[k] *= 0.5 + 0.5 * math.cos(math.pi * (k - tail_start + 1) / span)


@dataclass(frozen=True)
class FfmpegRubberBandStretcher:
    """Time-stretch with ffmpeg's ``rubberband`` filter (pitch kept)."""

    binary: str | None = None
    timeout: float = 600.0

    def stretch(self, channels: Channels, rate: int, ratio: float) -> Channels:
        exe = self.binary or shutil.which("ffmpeg")
        if exe is None:
            raise MusicEditError("ffmpeg is not on PATH; install it with the rubberband filter")
        with tempfile.TemporaryDirectory(prefix="score_recut_") as tmp:
            src, dst = Path(tmp, "in.wav"), Path(tmp, "out.wav")
            write_wav(src, channels, rate, float_format=True)
            argv = [
                exe, "-v", "error", "-y", "-i", str(src), "-af",
                f"rubberband=tempo={1.0 / ratio:.8f}:transients=crisp:pitchq=quality",
                "-c:a", "pcm_f32le", str(dst),
            ]  # fmt: skip
            try:
                proc = subprocess.run(
                    argv, capture_output=True, text=True, check=False, timeout=self.timeout
                )
            except subprocess.TimeoutExpired as exc:
                raise MusicEditError(f"ffmpeg timed out after {self.timeout} s") from exc
            except OSError as exc:
                raise MusicEditError(f"ffmpeg could not run: {exc}") from exc
            if proc.returncode != 0 or not dst.exists():
                raise MusicEditError(
                    f"ffmpeg failed (exit {proc.returncode}): {proc.stderr[-500:]}"
                )
            _, out = read_wav(dst)
        return out


# --------------------------------------------------------------------------- report


def recut_report(
    plan: RecutPlan,
    target: MusicMap | Sequence[tuple[float, str]],
    *,
    fps: float = 24.0,
) -> dict[str, Any]:
    """Offsets (output minus picture, ms and frames) of the result's grid at each anchor.

    Roles in :data:`DOWNBEAT_ROLES` are judged against the nearest output downbeat, the
    rest against the nearest beat; both offsets are listed. A positive offset means the
    music is late.
    """
    rows: list[dict[str, Any]] = []
    frame_ms = 1000.0 / fps
    for a in _anchors(target):
        row: dict[str, Any] = {"time_s": a.time_s, "role": a.role}
        for name, grid in (("downbeat", plan.dst_downbeats_s), ("beat", plan.dst_beats_s)):
            if grid:
                near = min(grid, key=lambda g, t=a.time_s: abs(g - t))  # type: ignore[misc]
                ms = (near - a.time_s) * 1000.0
                row[f"{name}_s"] = round(near, 4)
                row[f"{name}_offset_ms"] = round(ms, 2)
                row[f"{name}_offset_frames"] = round(ms / frame_ms, 2)
        key = "downbeat" if a.role in DOWNBEAT_ROLES else "beat"
        row["judged_on"] = key
        row["within_one_frame"] = abs(row.get(f"{key}_offset_ms", math.inf)) <= frame_ms
        rows.append(row)
    return {
        "fps": fps,
        "duration_s": plan.duration_s,
        "all_within_one_frame": all(r["within_one_frame"] for r in rows),
        "anchors": rows,
        "plan_hash": plan.content_hash(),
    }
