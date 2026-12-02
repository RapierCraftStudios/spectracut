# SPDX-License-Identifier: AGPL-3.0-or-later
"""Music risk: caption tags and classifier spans, clip overlap, mute filter."""

from __future__ import annotations

import pytest

from spectracut.db.models import QAMusicSpan, TranscriptWord
from spectracut.qa.music_risk import (
    ClipSpan,
    clips_overlapping,
    detect_music,
    flag_clips,
    is_music_tag,
    merge_spans,
    mute_filter,
    tag_spans,
)


def w(word: str, start: float, end: float) -> TranscriptWord:
    return TranscriptWord(word=word, start=start, end=end, confidence=0.9)


@pytest.mark.parametrize("word", ["[Music]", "[music]", "♪", "(Music)", "[ Music ]", "♪♪"])
def test_music_tags_match(word: str) -> None:
    assert is_music_tag(word)


@pytest.mark.parametrize(
    "word", ["music", "musical", "Music!", "hello", "[Laughter]", "[Applause]"]
)
def test_ordinary_words_and_other_tags_do_not_match(word: str) -> None:
    assert not is_music_tag(word)


def test_tag_spans_only_tagged_words() -> None:
    words = [w("hi", 0, 1), w("[Music]", 2, 6), w("music", 7, 8)]
    assert tag_spans(words) == [(2, 6)]


def test_merge_joins_overlap_and_near_gaps() -> None:
    assert merge_spans([(10, 12), (0, 3), (2, 5), (5.5, 6), (20, 20)]) == [(0, 6), (10, 12)]


class Fixed:
    def detect(self, path: str) -> list[tuple[float, float]]:
        assert path == "final.mp4"
        return [(4, 9)]


def test_classifier_and_tags_merge_with_sources() -> None:
    spans = detect_music([w("[Music]", 0, 5)], path="final.mp4", classifier=Fixed())
    assert [(s.start, s.end, s.source) for s in spans] == [(0, 9, "caption+audio")]


def test_default_classifier_finds_nothing_without_tags() -> None:
    assert detect_music([w("hello", 0, 1)], path="final.mp4") == []


def test_overlapping_clips_are_flagged() -> None:
    spans = [QAMusicSpan(start=10, end=20)]
    clips = [
        ClipSpan("a", 0, 10),
        ClipSpan("b", 10, 15),
        ClipSpan("c", 18, 30),
        ClipSpan("d", 20, 25),
    ]
    assert [c.id for c in clips_overlapping(clips, spans)] == ["b", "c"]
    flags = flag_clips(clips, spans)
    assert [(f.kind, f.start, f.end) for f in flags] == [("music", 10, 15), ("music", 18, 20)]


def test_mute_filter_silences_each_span() -> None:
    spans = [QAMusicSpan(start=1, end=2.5, action="mute"), QAMusicSpan(start=8, end=9)]
    assert mute_filter(spans) == (
        "volume=enable='between(t,1,2.5)':volume=0,volume=enable='between(t,8,9)':volume=0"
    )
    assert mute_filter([]) is None
