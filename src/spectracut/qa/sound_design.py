# SPDX-License-Identifier: AGPL-3.0-or-later
"""Verify a designed sound pass: sync, vacuums and repetition (CAPABILITIES C12).

- :func:`sync_report` measures, for every onset-anchored transient in a
  :class:`~spectracut.audio.design.CuePlan`, where the energy actually rises in **its own
  stem**, and flags any that land more than a frame from their event. Checking each cue
  against its own stem, in a narrow window, avoids false misses from a louder neighbour.
- :func:`check_vacuums` measures the music bus just before each structural hit against
  half a second earlier: the vacuum must take at least half its designed depth out.
- :func:`check_repetition` fails when two consecutive moments of one class share an
  identical sound.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from spectracut.audio.design import CuePlan
from spectracut.audio.procedural.synth import _lowpass
from spectracut.audio.recipe import sound_key
from spectracut.audio.render import Channels
from spectracut.qa.common import QACheck

SYNC_WINDOW_S = 0.06
MAX_SYNC_FRAMES = 1.0
RISE_WINDOW_S = 0.001
TRANSIENT_ROLES = ("transient", "ui_tick", "stutter", "spot", "body")
HIGH_BAND_HZ = 1000.0
MIN_REFERENCE_S = 0.25
LOUD_LOOKAHEAD_S = 0.25
MIN_RISE = 0.25
"""An onset must rise by this share of the loudest 1 ms block near the target."""


class SyncRow:
    __slots__ = ("cue_id", "frame", "measured_frames")

    def __init__(self, cue_id: str, frame: int, measured_frames: float | None) -> None:
        self.cue_id = cue_id
        self.frame = frame
        self.measured_frames = measured_frames


def _onset(chan: Sequence[float], sr: int, centre: int) -> int | None:
    """Sample of the steepest energy rise within :data:`SYNC_WINDOW_S` of ``centre``.

    ``None`` when no rise there reaches :data:`MIN_RISE` of the loudest block from the
    window's start to :data:`LOUD_LOOKAHEAD_S` after ``centre``, so a cue rendered late
    reads as missing instead of matching some small wiggle near its target.
    """
    w = max(1, round(RISE_WINDOW_S * sr))
    span = round(SYNC_WINDOW_S * sr)
    a, b = max(w, centre - span), min(len(chan) - w, centre + span)
    if b <= a:
        return None
    far = min(len(chan) - w, centre + round(LOUD_LOOKAHEAD_S * sr))
    top = max(
        (math.sqrt(sum(v * v for v in chan[s : s + w]) / w) for s in range(a, far, w)),
        default=0.0,
    )
    best, at = MIN_RISE * top, None
    prev = math.sqrt(sum(v * v for v in chan[a - w : a]) / w)
    for s in range(a, b, w):
        cur = math.sqrt(sum(v * v for v in chan[s : s + w]) / w)
        if cur - prev > best:
            best, at = cur - prev, s
        prev = cur
    return at


def sync_report(plan: CuePlan, stems: Mapping[str, Channels]) -> list[SyncRow]:
    """Measured offset (frames) of each cue's first onset-anchored transient from its target.

    The target is the layer's designed anchor (the event frame, or the frame its style
    offsets it to); a cue rendered anywhere else measures as off, or as ``None`` when no
    onset lies within :data:`SYNC_WINDOW_S` of the target.
    """
    sr = plan.sample_rate
    fps = float(plan.rate)
    rows: list[SyncRow] = []
    for dc in plan.cues:
        first = next(
            (pl for pl in dc.layers if pl.role in TRANSIENT_ROLES and pl.anchor == "onset"),
            None,
        )
        if first is None or first.stem not in stems:
            continue
        chan = stems[first.stem][0]
        found = _onset(chan, sr, first.anchor_sample)
        measured = None if found is None else (found - first.anchor_sample) / sr * fps
        rows.append(SyncRow(dc.cue.id, dc.moment.frame, measured))
    return rows


def check_sync(plan: CuePlan, stems: Mapping[str, Channels]) -> QACheck:
    rows = sync_report(plan, stems)
    bad = [r for r in rows if r.measured_frames is None or abs(r.measured_frames) > MAX_SYNC_FRAMES]
    worst = max(
        (abs(r.measured_frames) for r in rows if r.measured_frames is not None), default=0.0
    )
    detail = "; ".join(
        f"{r.cue_id} {'no onset' if r.measured_frames is None else f'{r.measured_frames:+.2f} f'}"
        for r in bad[:8]
    )
    return QACheck(
        name="sound_sync",
        status="fail" if bad else "pass",
        value=round(worst, 3),
        limit=MAX_SYNC_FRAMES,
        detail=detail or f"{len(rows)} transients within ±1 f",
        frame=bad[0].frame if bad else None,
    )


def _rms(ch: Sequence[float], a: int, b: int) -> float:
    a, b = max(0, a), min(len(ch), b)
    if b <= a:
        return 0.0
    return math.sqrt(sum(v * v for v in ch[a:b]) / (b - a))


def vacuum_depths(plan: CuePlan, music_bus: Channels) -> list[tuple[int, float]]:
    """``(hit_frame, dB taken out)`` per vacuum: the last 2 frames before the hit against the
    loudest stretch of the same length in the 0.5 s before the vacuum starts.

    Low-pass and carve vacuums keep the low end on purpose, so they are measured above
    :data:`HIGH_BAND_HZ`; gaps and tape stops on the full band.
    """
    sr = plan.sample_rate
    out = []
    for v in plan.vacuums:
        hit = round(plan.rate.seconds(v.hit_frame) * sr)
        start = round(plan.rate.seconds(v.start_frame) * sr)
        probe = max(start, hit - round(plan.rate.seconds(2) * sr))
        ref_b = start
        ref_a = max(0, ref_b - sr // 2)
        if ref_b - ref_a < MIN_REFERENCE_S * sr:
            continue  # too close to the start to have a reference level
        seg: Sequence[float] = music_bus[0][ref_a:hit]
        if v.kind in ("lowpass", "carve"):
            raw = list(seg)
            low = _lowpass(raw, [HIGH_BAND_HZ] * len(raw), sr)
            seg = [x - y for x, y in zip(raw, low, strict=True)]
        inside = _rms(seg, probe - ref_a, hit - ref_a)
        span = max(1, hit - probe)
        before = max(
            _rms(seg, s, s + span) for s in range(0, max(1, ref_b - ref_a - span), span // 2 or 1)
        )
        if before <= 0:
            continue
        depth = 20.0 * math.log10(before / max(inside, 1e-9))
        out.append((v.hit_frame, round(depth, 2)))
    return out


def check_vacuums(plan: CuePlan, music_bus: Channels) -> QACheck:
    want = {v.hit_frame: v.depth_db for v in plan.vacuums}
    rows = vacuum_depths(plan, music_bus)
    bad = [(f, d) for f, d in rows if d < min(6.0, want[f] / 2)]
    return QACheck(
        name="sound_vacuums",
        status="fail" if bad else "pass",
        value=min((d for _, d in rows), default=None),
        limit=6.0,
        detail="; ".join(f"f{f}: only {d} dB" for f, d in bad)
        or f"{len(rows)} vacuums present"
        + (f", {len(want) - len(rows)} too early to measure" if len(want) > len(rows) else ""),
        frame=bad[0][0] if bad else None,
    )


def check_repetition(plan: CuePlan) -> QACheck:
    last: dict[str, tuple[str, ...]] = {}
    repeats = []
    for dc in plan.cues:
        keys = tuple(sound_key(layer.sound) for layer in dc.cue.layers)
        if last.get(dc.moment.cls) == keys:
            repeats.append(dc.cue.id)
        last[dc.moment.cls] = keys
    return QACheck(
        name="sound_repetition",
        status="fail" if repeats else "pass",
        value=float(len(repeats)),
        limit=0.0,
        detail=", ".join(repeats) or "no identical consecutive cues",
    )


HIT_ROLES = ("transient", "body", "sub")
FINALE_TOLERANCE_DB = 0.5
STRUCTURAL_MARGIN_DB = 1.0


def hit_levels(plan: CuePlan) -> list[tuple[str, str, float]]:
    """``(cue id, importance, designed dB)`` of each accent-or-stronger cue.

    The level is the power sum of the cue's hit layers (transient, body, sub) from their
    gains. Every procedural layer renders peak-normalised to the same level, so gains are
    comparable across cues, where a measurement of summed noise layers swings by a dB or
    more with seed and phase.
    """
    out: list[tuple[str, str, float]] = []
    for dc in plan.cues:
        if dc.moment.importance == "detail":
            continue
        power = sum(
            10.0 ** ((dc.cue.gain_db + layer.gain_db) / 10.0)
            for pl, layer in zip(dc.layers, dc.cue.layers, strict=True)
            if pl.role in HIT_ROLES
        )
        if power > 0:
            out.append((dc.cue.id, dc.moment.importance, 10.0 * math.log10(power)))
    return out


def check_hierarchy(plan: CuePlan) -> QACheck:
    """The finale is the loudest hit, and every structural hit sits over the typical accent."""
    rows = hit_levels(plan)
    structural = [r for r in rows if r[1] == "structural"]
    accents = sorted(r[2] for r in rows if r[1] == "accent")
    problems = []
    if structural:
        finale = structural[-1]
        top = max(r[2] for r in rows)
        if finale[2] < top - FINALE_TOLERANCE_DB:
            problems.append(f"finale {finale[0]} {finale[2]:.1f} dB under the loudest {top:.1f}")
    if structural and accents:
        typical = accents[len(accents) // 2]
        for cid, _, lvl in structural:
            if lvl < typical + STRUCTURAL_MARGIN_DB:
                problems.append(f"{cid} {lvl:.1f} dB not over the typical accent {typical:.1f}")
    return QACheck(
        name="sound_hierarchy",
        status="fail" if problems else "pass",
        value=round(structural[-1][2], 2) if structural else None,
        detail="; ".join(problems) or f"{len(structural)} structural hits over the accents",
    )
