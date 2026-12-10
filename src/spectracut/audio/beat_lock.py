# SPDX-License-Identifier: AGPL-3.0-or-later
"""Beat-locked placement: sounds that follow the music, not the picture (#490).

Picture sync wins for anything the eye sees land (cuts, impacts, whips, the logo, text),
so those are never moved here. Sounds that belong to the music (risers, swells, stutters,
tails, detail glitches and UI ticks) are placed on the :class:`~spectracut.edit.rhythm.MusicMap`
grid instead:

- :func:`snap_to_grid`, :func:`place_riser`, :func:`trim_to_grid` and
  :func:`tempo_synced_params` are the primitives;
- :func:`lock_moments` nudges detail moments of chosen classes onto the nearest 16th when
  that is within a frame, and reports every move;
- :func:`offbeat_runs` finds evenly spaced picture events (whips every two beats) that sit
  consistently off the beat grid, so the edit-rhythm notes can say "these land 3 frames late".
"""

from __future__ import annotations

import bisect
from collections.abc import Sequence
from fractions import Fraction
from typing import Literal

from pydantic import Field, JsonValue

from spectracut.audio.design import Moment
from spectracut.edit.rhythm import MusicMap
from spectracut.spec._base import StrictModel

Grid = Literal["beat", "downbeat", "8th", "16th"]
SUBDIVISIONS: dict[str, int] = {"beat": 1, "8th": 2, "16th": 4}

PICTURE_CLASSES = frozenset({"cut", "impact", "whip", "logo", "text_on", "text_off"})
"""Classes the picture owns: :func:`lock_moments` never moves them, whatever it is asked."""
LOCKABLE_CLASSES = frozenset({"glitch", "ui"})
STUTTER_KINDS = frozenset({"stutter", "glitch_crush"})
MIN_STUTTER_HZ = 12.0
"""Tempo-synced stutters pick the slowest division that is at least this fast."""
STUTTER_DIVISIONS = (16, 32, 64)
"""Note values per whole note: 16ths, 32nds, 64ths."""


def _beat_grid(music: MusicMap) -> list[float]:
    """All beats from before time 0 to a beat past the end, extended by the tempo."""
    beat = music.beat_s
    beats = sorted(music.beats)
    if not beats:
        beats = [0.0]
    out = list(beats)
    t = beats[0] - beat
    while t > -beat:
        out.insert(0, t)
        t -= beat
    t = beats[-1] + beat
    while t < music.duration_s + beat:
        out.append(t)
        t += beat
    return out


def grid_times(music: MusicMap, grid: Grid) -> list[float]:
    """Sorted times of ``grid`` over the whole music (extended by the tempo past its beats)."""
    if grid == "downbeat":
        return sorted(music.downbeats)
    beats = _beat_grid(music)
    n = SUBDIVISIONS[grid]
    if n == 1:
        return beats
    out: list[float] = []
    for a, b in zip(beats, beats[1:], strict=False):
        out.extend(a + (b - a) * k / n for k in range(n))
    out.append(beats[-1])
    return out


def _nearest(t: float, times: Sequence[float]) -> float | None:
    if not times:
        return None
    i = bisect.bisect_left(times, t)
    cands = [times[j] for j in (i - 1, i) if 0 <= j < len(times)]
    return min(cands, key=lambda g: abs(g - t))


def snap_to_grid(t: float, music: MusicMap, grid: Grid, max_shift_s: float) -> float | None:
    """The ``grid`` time nearest ``t``, or ``None`` when it is more than ``max_shift_s`` away."""
    near = _nearest(t, grid_times(music, grid))
    if near is None or abs(near - t) > max_shift_s:
        return None
    return near


def place_riser(
    target_t: float,
    music: MusicMap,
    length_beats: int,
    end_on: Literal["beat", "downbeat"] = "downbeat",
) -> float:
    """Start time of a ``length_beats`` riser or swell that ends exactly on the grid.

    The end is the ``end_on`` point nearest ``target_t`` (a downbeat by default) and the
    start is ``length_beats`` beats earlier on the beat grid, so the swell's peak and its
    first beat both sit on the music. The start may be negative when the target is near
    the beginning; the caller decides what to do with that.
    """
    if length_beats <= 0:
        raise ValueError("length_beats must be positive")
    end = _nearest(target_t, grid_times(music, end_on))
    if end is None:
        end = target_t
    beats = _beat_grid(music)
    idx = bisect.bisect_left(beats, end - 1e-6)
    if idx < len(beats) and abs(beats[idx] - end) < 1e-3 and idx - length_beats >= 0:
        return beats[idx - length_beats]
    return end - length_beats * music.beat_s


def tempo_synced_params(
    kind: str, music: MusicMap, division: int | None = None
) -> dict[str, JsonValue]:
    """Params that lock a stutter or glitch to the tempo: ``rate_hz`` on 16ths or 32nds.

    One note of ``division`` (16 = a 16th) lasts ``4 / division`` beats, so the rate is
    ``division / 4`` per beat. Without ``division`` the slowest of 16th, 32nd and 64th
    notes that is still at least :data:`MIN_STUTTER_HZ` is used. Other kinds get ``{}``.
    """
    if kind not in STUTTER_KINDS:
        return {}
    if division is None:
        division = next(
            (d for d in STUTTER_DIVISIONS if d / 4.0 / music.beat_s >= MIN_STUTTER_HZ),
            STUTTER_DIVISIONS[-1],
        )
    return {"rate_hz": round(division / 4.0 / music.beat_s, 6)}


def trim_to_grid(
    start_s: float,
    duration_s: float,
    music: MusicMap,
    end_on: Grid = "beat",
) -> float:
    """A duration (from ``start_s``) that ends on the ``end_on`` grid, for tails.

    The end is the grid point nearest ``start_s + duration_s``; when that would leave no
    sound at all, the next grid point after the start is used.
    """
    times = grid_times(music, end_on)
    end = _nearest(start_s + duration_s, times)
    if end is None or end <= start_s:
        end = next((g for g in times if g > start_s), start_s + duration_s)
    return end - start_s


# --------------------------------------------------------------------------- moments


class LockMove(StrictModel):
    index: int = Field(ge=0)
    cls: str
    from_frame: int
    to_frame: int
    grid_s: float


class LockReport(StrictModel):
    moved: tuple[LockMove, ...] = ()
    on_grid: int = 0
    """Eligible moments already on a 16th (within rounding)."""
    too_far: int = 0
    """Eligible moments further than ``max_shift_frames`` from any 16th: left alone."""
    protected: int = 0
    """Moments the picture owns or that are above detail: never moved."""


def lock_moments(
    moments: Sequence[Moment],
    music: MusicMap,
    fps: float | Fraction,
    max_shift_frames: int = 1,
    classes: frozenset[str] = frozenset({"glitch", "ui"}),
) -> tuple[list[Moment], LockReport]:
    """Move detail moments of ``classes`` onto the nearest 16th when within the shift.

    Only ``importance == "detail"`` moments are candidates, and cuts, impacts, whips, the
    logo and text are never moved even when listed in ``classes``: picture sync wins.
    Returns the (possibly moved) moments in the input order and a :class:`LockReport`.
    """
    f = float(fps)
    sixteenths = grid_times(music, "16th")
    allowed = classes - PICTURE_CLASSES
    out: list[Moment] = []
    moves: list[LockMove] = []
    on_grid = too_far = protected = 0
    for i, m in enumerate(moments):
        if m.cls not in allowed or m.importance != "detail":
            protected += 1
            out.append(m)
            continue
        near = _nearest(m.frame / f, sixteenths)
        if near is None:
            out.append(m)
            continue
        target = round(near * f)
        shift = target - m.frame
        if shift == 0:
            on_grid += 1
            out.append(m)
        elif abs(shift) <= max_shift_frames and target >= 0:
            out.append(m.model_copy(update={"frame": target}))
            moves.append(
                LockMove(index=i, cls=m.cls, from_frame=m.frame, to_frame=target, grid_s=near)
            )
        else:
            too_far += 1
            out.append(m)
    return out, LockReport(
        moved=tuple(moves), on_grid=on_grid, too_far=too_far, protected=protected
    )


# --------------------------------------------------------------------------- runs


class OffbeatRun(StrictModel):
    """Evenly spaced picture events that sit consistently off the beat grid."""

    frames: tuple[int, ...]
    offsets_frames: tuple[float, ...]
    """Each event minus its nearest beat, in frames: positive is late."""
    mean_offset_frames: float
    interval_frames: float
    suggested_frames: tuple[int, ...]
    """The nearest beat to each event, as a frame."""


def offbeat_runs(
    frames: Sequence[int],
    music: MusicMap,
    fps: float | Fraction,
    min_run: int = 3,
    tolerance_frames: int = 1,
) -> list[OffbeatRun]:
    """Runs of evenly spaced events that sit consistently off the beat grid.

    Events form a run while their spacing stays within ``tolerance_frames`` of the run's
    mean spacing (whips every two beats: 25, 26, 26 frames). A run of at least ``min_run``
    is reported when every event is on the same side of its nearest beat, their offsets
    span no more than ``2 * tolerance_frames + 1`` frames and the mean offset exceeds
    ``tolerance_frames``. Runs on the beat grid are not reported.
    """
    f = float(fps)
    beats = _beat_grid(music)
    ordered = sorted(set(frames))
    runs: list[OffbeatRun] = []
    i = 0
    while i < len(ordered):
        j = i + 1
        while j < len(ordered):
            span = ordered[j] - ordered[i]
            mean_gap = span / (j - i)
            gaps = [b - a for a, b in zip(ordered[i : j + 1], ordered[i + 1 : j + 1], strict=False)]
            if any(abs(g - mean_gap) > tolerance_frames for g in gaps):
                break
            j += 1
        run = ordered[i:j]
        if len(run) >= min_run:
            offsets: list[float] = []
            suggested: list[int] = []
            for fr in run:
                beat = _nearest(fr / f, beats)
                assert beat is not None
                offsets.append(fr - beat * f)
                suggested.append(round(beat * f))
            mean = sum(offsets) / len(offsets)
            same_side = all(o > 0 for o in offsets) or all(o < 0 for o in offsets)
            tight = max(offsets) - min(offsets) <= 2 * tolerance_frames + 1
            if same_side and tight and abs(mean) > tolerance_frames:
                runs.append(
                    OffbeatRun(
                        frames=tuple(run),
                        offsets_frames=tuple(round(o, 3) for o in offsets),
                        mean_offset_frames=round(mean, 3),
                        interval_frames=round((run[-1] - run[0]) / (len(run) - 1), 3),
                        suggested_frames=tuple(suggested),
                    )
                )
            i = j
        else:
            i += 1
    return runs
