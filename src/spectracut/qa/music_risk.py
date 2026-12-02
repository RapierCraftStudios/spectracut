# SPDX-License-Identifier: AGPL-3.0-or-later
"""Music risk: where a render carries music that could draw a Content ID claim.

Spans come from the caption tags the transcriber writes for non-speech ([Music], ♪) and from a
pluggable audio classifier (``MusicClassifier``; the default finds nothing, so dev and CI need no
model). Clips overlapping a span are flagged for review or muted in those spans with an ffmpeg
``volume`` filter. Only spans and JSON travel; footage stays on the worker.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from spectracut.db.models import QAFlag, QAMusicSpan, TranscriptWord

MERGE_GAP_S = 1.0
_TAG = re.compile(
    r"^\s*(?:[\[(]\s*(?:music|musique|song|singing|radio)\s*[\])]|[♪♫]+)\s*$", re.IGNORECASE
)


class MusicClassifier(Protocol):
    def detect(self, path: str) -> Sequence[tuple[float, float]]:
        """(start, end) seconds of music in the audio track of ``path``."""
        ...


class NoMusicClassifier:
    """Default: no audio model, caption tags only."""

    def detect(self, path: str) -> Sequence[tuple[float, float]]:
        return ()


@dataclass(frozen=True)
class ClipSpan:
    id: str
    start: float
    end: float


def is_music_tag(word: str) -> bool:
    return _TAG.match(word.strip()) is not None


def tag_spans(words: Iterable[TranscriptWord]) -> list[tuple[float, float]]:
    return [(w.start, w.end) for w in words if is_music_tag(w.word)]


def merge_spans(
    spans: Iterable[tuple[float, float]], gap: float = MERGE_GAP_S
) -> list[tuple[float, float]]:
    """Sorted spans with overlapping or near (within ``gap`` s) neighbours joined."""
    out: list[tuple[float, float]] = []
    for start, end in sorted((s, e) for s, e in spans if e > s):
        if out and start - out[-1][1] <= gap:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def detect_music(
    words: Iterable[TranscriptWord] = (),
    path: str | None = None,
    classifier: MusicClassifier | None = None,
    action: str = "flag",
) -> list[QAMusicSpan]:
    """Music spans from caption tags plus the classifier (when a media path is given)."""
    raw = tag_spans(words)
    sources = {"caption": raw}
    if path is not None:
        sources["audio"] = list((classifier or NoMusicClassifier()).detect(path))
    merged = merge_spans([s for found in sources.values() for s in found])
    out = []
    for start, end in merged:
        src = "+".join(
            n for n, found in sources.items() if any(s < end and e > start for s, e in found)
        )
        out.append(QAMusicSpan(start=round(start, 3), end=round(end, 3), source=src, action=action))
    return out


def clips_overlapping(clips: Iterable[ClipSpan], spans: Iterable[QAMusicSpan]) -> list[ClipSpan]:
    spans = list(spans)
    return [c for c in clips if any(s.start < c.end and s.end > c.start for s in spans)]


def flag_clips(clips: Iterable[ClipSpan], spans: Iterable[QAMusicSpan]) -> list[QAFlag]:
    """One review flag per clip that overlaps detected music."""
    spans = list(spans)
    flags = []
    for clip in clips_overlapping(clips, spans):
        hit = [s for s in spans if s.start < clip.end and s.end > clip.start]
        flags.append(
            QAFlag(
                kind="music",
                start=max(clip.start, min(s.start for s in hit)),
                end=min(clip.end, max(s.end for s in hit)),
                reason=f"clip {clip.id} overlaps detected music",
            )
        )
    return flags


def mute_filter(spans: Iterable[QAMusicSpan]) -> str | None:
    """An ffmpeg ``-af`` chain silencing every span, or None when there is nothing to mute."""
    parts = [f"volume=enable='between(t,{s.start:g},{s.end:g})':volume=0" for s in spans]
    return ",".join(parts) or None
