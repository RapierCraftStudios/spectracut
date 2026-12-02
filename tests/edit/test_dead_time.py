# SPDX-License-Identifier: AGPL-3.0-or-later
"""Dead time: silence, menus, loading and walking without comms; comms never count (#413)."""

from __future__ import annotations

import pytest

from spectracut.db.models import TranscriptWord
from spectracut.edit import DeadSpan, MediaSignals, detect_dead_time
from spectracut.edit.dead_time import NO_COMMS_S, speech_seconds


def w(start: float, end: float, word: str = "go") -> TranscriptWord:
    return TranscriptWord(word=word, start=start, end=end, confidence=0.9)


def signals(n: int, **ranges: tuple[int, int]) -> MediaSignals:
    """n seconds of loud, moving, bright footage; ranges override (menu, loading, quiet)."""
    loud = [-20.0] * n
    diff = [0.05] * n
    luma = [0.5] * n
    for kind, (a, b) in ranges.items():
        for i in range(a, b):
            if kind == "menu":
                diff[i] = 0.0
            elif kind == "loading":
                diff[i], luma[i] = 0.0, 0.02
            elif kind == "quiet":
                loud[i] = -70.0
    return MediaSignals(loud, diff, luma)


def test_silence_without_signals_is_a_long_wordless_run() -> None:
    words = [w(0.2, 0.6), w(1.0, 1.4), w(9.5, 9.9)]
    assert detect_dead_time(words, 10.0) == [DeadSpan(2.0, 9.0, "silence")]


def test_a_short_pause_between_lines_is_not_dead() -> None:
    assert detect_dead_time([w(0.0, 1.0), w(3.1, 4.0)], 4.0) == []


def test_menu_loading_and_quiet_are_named() -> None:
    words = [w(0.1, 0.9), w(29.1, 29.9)]
    sig = signals(30, menu=(2, 8), loading=(10, 16), quiet=(18, 24))
    got = detect_dead_time(words, 30.0, sig)
    assert [(s.start, s.end, s.reason) for s in got] == [
        (2.0, 8.0, "menu"),
        (10.0, 16.0, "loading"),
        (18.0, 24.0, "silence"),
    ]


def test_walking_needs_a_long_stretch_without_comms() -> None:
    n = int(NO_COMMS_S) + 20
    words = [w(0.1, 0.9), w(10.1, 10.9), w(n - 0.9, n - 0.1)]
    got = detect_dead_time(words, float(n), signals(n))
    assert [(s.start, s.end, s.reason) for s in got] == [(11.0, float(n - 1), "walking")]


def test_comms_seconds_are_never_dead() -> None:
    words = [w(5.2, 5.4, "contact"), w(12.0, 12.3, "left")]
    got = detect_dead_time(words, 20.0, signals(20, menu=(0, 20)))
    speech = speech_seconds(words, 20)
    for span in got:
        for i in range(int(span.start), int(span.end)):
            assert not speech[i]
        for word in words:
            assert word.end <= span.start or word.start >= span.end


def test_signals_must_line_up() -> None:
    with pytest.raises(ValueError):
        MediaSignals([0.0, 0.0], [0.0])
    with pytest.raises(ValueError):
        MediaSignals([0.0], [0.0], [0.1, 0.2])
