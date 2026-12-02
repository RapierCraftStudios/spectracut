# SPDX-License-Identifier: AGPL-3.0-or-later
"""Dead time in a mission stream: silence, menus, loading screens and walking without comms.

Detection is per second of source time. Speech comes from the transcript (any word touching
the second). The media side is optional per-second series measured on a worker from the proxy
(loudness in dBFS, mean absolute frame difference 0..1, mean luma 0..1), so no media is
decoded here and raw footage never reaches the dev server. Without them only silence (a run
of seconds with no words) can be found.

A second with speech is never dead. Otherwise:

- the picture does not move (frame difference at or below ``STATIC_DIFF``): a loading screen
  when it is dark, else a menu (map, arsenal, briefing slides);
- the audio is quiet (loudness at or below ``SILENCE_DB``): silence;
- the picture moves but nobody talks: walking (travel, waiting in formation).

Silence, menus and loading count once they last ``MIN_DEAD_S``; walking only after
``NO_COMMS_S``, so the ordinary pauses between comms lines are kept.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from spectracut.db.models import TranscriptWord

Reason = Literal["silence", "menu", "loading", "walking"]

SILENCE_DB = -45.0
STATIC_DIFF = 0.002
DARK_LUMA = 0.08
MIN_DEAD_S = 3.0
NO_COMMS_S = 20.0


@dataclass(frozen=True)
class MediaSignals:
    """Per-second measurements of the source, index ``i`` covering seconds ``[i, i + 1)``."""

    loudness_db: Sequence[float]
    frame_diff: Sequence[float]
    luma: Sequence[float] | None = None

    def __post_init__(self) -> None:
        if len(self.loudness_db) != len(self.frame_diff):
            raise ValueError("loudness_db and frame_diff must cover the same seconds")
        if self.luma is not None and len(self.luma) != len(self.frame_diff):
            raise ValueError("luma must cover the same seconds as frame_diff")

    def __len__(self) -> int:
        return len(self.frame_diff)


@dataclass(frozen=True)
class DeadSpan:
    """Seconds ``start..end`` of source time that a recap should not show."""

    start: float
    end: float
    reason: Reason

    @property
    def duration(self) -> float:
        return self.end - self.start


def speech_seconds(words: Iterable[TranscriptWord], n: int) -> list[bool]:
    """Which of the first ``n`` seconds any word touches."""
    mask = [False] * n
    for w in words:
        first = max(int(math.floor(w.start)), 0)
        last = min(int(math.ceil(w.end)), n)
        for i in range(first, max(last, first + 1)):
            if i < n:
                mask[i] = True
    return mask


def _reason(i: int, signals: MediaSignals | None, static_diff: float, silence_db: float) -> Reason:
    if signals is None or i >= len(signals):
        return "silence"
    if signals.frame_diff[i] <= static_diff:
        dark = signals.luma is not None and signals.luma[i] <= DARK_LUMA
        return "loading" if dark else "menu"
    if signals.loudness_db[i] <= silence_db:
        return "silence"
    return "walking"


def detect_dead_time(
    words: Sequence[TranscriptWord],
    duration_s: float,
    signals: MediaSignals | None = None,
    *,
    min_dead_s: float = MIN_DEAD_S,
    no_comms_s: float = NO_COMMS_S,
    static_diff: float = STATIC_DIFF,
    silence_db: float = SILENCE_DB,
) -> list[DeadSpan]:
    """Dead spans of a stream ``duration_s`` long, in time order; none overlaps a word."""
    n = int(math.ceil(duration_s))
    speech = speech_seconds(words, n)
    runs: list[tuple[int, int, Reason]] = []
    for i in range(n):
        if speech[i]:
            continue
        reason = _reason(i, signals, static_diff, silence_db)
        if runs and runs[-1][1] == i and runs[-1][2] == reason:
            runs[-1] = (runs[-1][0], i + 1, reason)
        else:
            runs.append((i, i + 1, reason))
    out: list[DeadSpan] = []
    for start, end, reason in runs:
        need = no_comms_s if reason == "walking" else min_dead_s
        if end - start >= need:
            out.append(DeadSpan(float(start), float(min(end, duration_s)), reason))
    return out


def dead_seconds(spans: Iterable[DeadSpan]) -> float:
    return sum(s.duration for s in spans)
