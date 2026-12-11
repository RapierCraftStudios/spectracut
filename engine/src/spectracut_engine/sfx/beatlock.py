"""Beat-locked placement: sounds that follow the music, not the picture.

Picture sync wins for anything the eye sees land (cuts, explodes, lifts, the logo, whips), so those are never moved
here. Sounds that belong to the music (risers, swells, stutters, tails, detail glitch/text ticks) are placed on a
:class:`Grid` of plain beat/downbeat times instead:

- ``snap_to_grid``, ``place_riser``, ``trim_to_grid`` and ``tempo_synced_rate`` are the primitives;
- ``lock_moments`` nudges glitch_tick / text_tick moments onto the nearest 16th when that is within a frame;
- ``offbeat_runs`` finds evenly spaced picture events (whips every two beats) that sit consistently off the beat
  grid, so the edit notes can say "these land 2 frames late".

Ported from the M2 stack's audio/beat_lock.py (PR #490), on lists of times instead of a MusicMap.
"""
from __future__ import annotations

import bisect
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from .events import HIT_TYPES, Moment

GridName = Literal["beat", "downbeat", "8th", "16th"]
SUBDIVISIONS = {"beat": 1, "8th": 2, "16th": 4}
LOCKABLE_TYPES = frozenset({"glitch_tick", "text_tick"})
STUTTER_KINDS = frozenset({"stutter", "glitch_crush"})
MIN_STUTTER_HZ = 12.0   # tempo-synced stutters use the slowest division at least this fast
STUTTER_DIVISIONS = (16, 32, 64)   # note values per whole note


class Grid(BaseModel):
    beats: list[float]
    downbeats: list[float] = Field(default_factory=list)

    @classmethod
    def from_bpm(cls, bpm: float, first_downbeat_s: float, duration_s: float, beats_per_bar: int = 4) -> Grid:
        """A steady grid whose bar lines run through ``first_downbeat_s``, covering ``0 .. duration_s``."""
        if bpm <= 0 or beats_per_bar <= 0:
            raise ValueError("bpm and beats_per_bar must be positive")
        beat = 60.0 / bpm
        k0 = -int(first_downbeat_s // beat)   # earliest beat index (relative to the downbeat) that is >= 0
        beats, downbeats = [], []
        k = k0
        while first_downbeat_s + k * beat <= duration_s + 1e-9:
            t = round(first_downbeat_s + k * beat, 6)
            if t >= -1e-9:
                beats.append(max(t, 0.0))
                if k % beats_per_bar == 0:
                    downbeats.append(max(t, 0.0))
            k += 1
        return cls(beats=beats, downbeats=downbeats)

    @classmethod
    def from_edit_events(cls, doc: dict) -> Grid:
        """From a ``spectracut.edit-events/1`` doc's ``beat_grid`` (``beats_s``, ``downbeats_s``)."""
        bg = doc.get("beat_grid") or {}
        beats = sorted(float(t) for t in bg.get("beats_s", []))
        if not beats:
            raise ValueError("edit-events doc has no beat_grid.beats_s")
        return cls(beats=beats, downbeats=sorted(float(t) for t in bg.get("downbeats_s", [])))

    @property
    def beat_s(self) -> float:
        """The median beat interval."""
        gaps = sorted(b - a for a, b in zip(self.beats, self.beats[1:]))
        if not gaps:
            raise ValueError("a grid needs at least two beats to have a tempo")
        return gaps[len(gaps) // 2]


def _beat_grid(grid: Grid, until_s: float = 0.0) -> list[float]:
    """All beats from before time 0 to a beat past the end (or ``until_s``), extended by the tempo."""
    beat = grid.beat_s
    out = sorted(grid.beats)
    t = out[0] - beat
    while t > -beat:
        out.insert(0, t)
        t -= beat
    t = out[-1] + beat
    while t < max(out[-1], until_s) + beat:
        out.append(t)
        t += beat
    return out


def grid_times(grid: Grid, name: GridName, until_s: float = 0.0) -> list[float]:
    """Sorted times of ``name`` over the grid (beats extended by the tempo before 0 and past their end, to ``until_s``)."""
    if name == "downbeat":
        return sorted(grid.downbeats)
    beats = _beat_grid(grid, until_s)
    n = SUBDIVISIONS[name]
    if n == 1:
        return beats
    out: list[float] = []
    for a, b in zip(beats, beats[1:]):
        out.extend(a + (b - a) * k / n for k in range(n))
    out.append(beats[-1])
    return out


def _nearest(t: float, times: Sequence[float]) -> float | None:
    if not times:
        return None
    i = bisect.bisect_left(times, t)
    cands = [times[j] for j in (i - 1, i) if 0 <= j < len(times)]
    return min(cands, key=lambda g: abs(g - t))


def snap_to_grid(t: float, grid: Grid, name: GridName, max_shift_s: float) -> float | None:
    """The ``name`` grid time nearest ``t``, or None when it is more than ``max_shift_s`` away."""
    near = _nearest(t, grid_times(grid, name, t + grid.beat_s))
    if near is None or abs(near - t) > max_shift_s:
        return None
    return near


def place_riser(target_t: float, grid: Grid, length_beats: int, end_on: Literal["beat", "downbeat"] = "downbeat") -> float:
    """Start time of a ``length_beats`` riser that ends exactly on the grid.

    The end is the ``end_on`` point nearest ``target_t`` (a downbeat by default); the start is ``length_beats`` beats
    earlier on the beat grid. May be negative when the target is near the start; the caller decides what to do then.
    """
    if length_beats <= 0:
        raise ValueError("length_beats must be positive")
    end = _nearest(target_t, grid_times(grid, end_on, target_t + grid.beat_s))
    if end is None:
        end = target_t
    beats = _beat_grid(grid, end)
    idx = bisect.bisect_left(beats, end - 1e-6)
    if idx < len(beats) and abs(beats[idx] - end) < 1e-3 and idx - length_beats >= 0:
        return beats[idx - length_beats]
    return end - length_beats * grid.beat_s


def tempo_synced_rate(kind: str, grid: Grid, division: int | None = None) -> float | None:
    """``rate_hz`` that locks a stutter/glitch to the tempo, or None for other kinds.

    One note of ``division`` (16 = a 16th) lasts ``4 / division`` beats. Without ``division`` the slowest of 16th, 32nd
    and 64th notes that is still at least ``MIN_STUTTER_HZ`` is used.
    """
    if kind not in STUTTER_KINDS:
        return None
    beat = grid.beat_s
    if division is None:
        division = next((d for d in STUTTER_DIVISIONS if d / 4.0 / beat >= MIN_STUTTER_HZ), STUTTER_DIVISIONS[-1])
    return round(division / 4.0 / beat, 6)


def trim_to_grid(start_s: float, duration_s: float, grid: Grid, end_on: GridName = "beat") -> float:
    """A duration (from ``start_s``) that ends on the ``end_on`` grid, for tails.

    The end is the grid point nearest ``start_s + duration_s``; if that leaves no sound, the next grid point after the start.
    """
    times = grid_times(grid, end_on, start_s + duration_s + grid.beat_s)
    end = _nearest(start_s + duration_s, times)
    if end is None or end <= start_s:
        end = next((g for g in times if g > start_s), start_s + duration_s)
    return end - start_s


# --------------------------------------------------------------------------- moments
class LockMove(BaseModel):
    index: int = Field(ge=0)
    type: str
    from_frame: int
    to_frame: int
    grid_s: float


class LockReport(BaseModel):
    moved: list[LockMove] = Field(default_factory=list)
    on_grid: int = 0      # eligible moments already on a 16th
    too_far: int = 0      # eligible moments further than max_shift_frames from any 16th: left alone
    protected: int = 0    # hits, other types, or ticks glued to a hit's frame: never moved


def lock_moments(moments: Sequence[Moment], grid: Grid, fps: float, max_shift_frames: int = 1,
                 types: frozenset[str] = LOCKABLE_TYPES) -> tuple[list[Moment], LockReport]:
    """Move glitch_tick / text_tick moments onto the nearest 16th when within ``max_shift_frames``.

    Hits (cut/explode/lift/logo/whip) are never moved, even when listed in ``types``; a tick sharing a frame with a hit
    is glued to it and stays. Returns the moments in input order (moved ones are copies) and a ``LockReport``.
    """
    sixteenths = grid_times(grid, "16th", max((m.frame for m in moments), default=0) / fps + grid.beat_s)
    allowed = types - set(HIT_TYPES)
    hit_frames = {m.frame for m in moments if m.type in HIT_TYPES}
    out: list[Moment] = []
    rep = LockReport()
    for i, m in enumerate(moments):
        if m.type not in allowed or m.frame in hit_frames:
            rep.protected += 1
            out.append(m)
            continue
        near = _nearest(m.frame / fps, sixteenths)
        target = round(near * fps) if near is not None else m.frame
        shift = target - m.frame
        if shift == 0:
            rep.on_grid += 1
            out.append(m)
        elif abs(shift) <= max_shift_frames and target >= 0:
            out.append(m.model_copy(update={"frame": target, "t": target / fps}))
            rep.moved.append(LockMove(index=i, type=m.type, from_frame=m.frame, to_frame=target, grid_s=near))
        else:
            rep.too_far += 1
            out.append(m)
    return out, rep


# --------------------------------------------------------------------------- runs
class OffbeatRun(BaseModel):
    """Evenly spaced picture events that sit consistently off the beat grid."""
    frames: list[int]
    offsets_frames: list[float]      # each event minus its nearest beat, in frames: positive is late
    mean_offset_frames: float
    interval_frames: float
    suggested_frames: list[int]      # the nearest beat to each event, as a frame


def offbeat_runs(frames: Sequence[int], grid: Grid, fps: float, min_run: int = 3, tolerance_frames: int = 1) -> list[OffbeatRun]:
    """Runs of evenly spaced events that sit consistently off the beat grid.

    Events form a run while their spacing stays within ``tolerance_frames`` of the run's mean spacing (whips every two
    beats: 25, 26, 26 frames). A run of at least ``min_run`` is reported when every event is on the same side of its
    nearest beat, the offsets span at most ``2 * tolerance_frames + 1`` frames and the mean offset exceeds
    ``tolerance_frames``. Runs on the beat grid are not reported.
    """
    ordered = sorted(set(frames))
    beats = _beat_grid(grid, (ordered[-1] / fps) if ordered else 0.0)
    runs: list[OffbeatRun] = []
    i = 0
    while i < len(ordered):
        j = i + 1
        while j < len(ordered):
            mean_gap = (ordered[j] - ordered[i]) / (j - i)
            gaps = [b - a for a, b in zip(ordered[i:j + 1], ordered[i + 1:j + 1])]
            if any(abs(g - mean_gap) > tolerance_frames for g in gaps):
                break
            j += 1
        run = ordered[i:j]
        if len(run) >= min_run:
            offsets, suggested = [], []
            for fr in run:
                beat = _nearest(fr / fps, beats)
                offsets.append(fr - beat * fps)
                suggested.append(round(beat * fps))
            mean = sum(offsets) / len(offsets)
            same_side = all(o > 0 for o in offsets) or all(o < 0 for o in offsets)
            if same_side and max(offsets) - min(offsets) <= 2 * tolerance_frames + 1 and abs(mean) > tolerance_frames:
                runs.append(OffbeatRun(frames=run, offsets_frames=[round(o, 3) for o in offsets], mean_offset_frames=round(mean, 3),
                                       interval_frames=round((run[-1] - run[0]) / (len(run) - 1), 3), suggested_frames=suggested))
            i = j
        else:
            i += 1
    return runs
