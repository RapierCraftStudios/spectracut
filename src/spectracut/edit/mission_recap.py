# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mission recap: a story-structured 8–15 min cut of a 1–3 h mission stream (#413).

Input is a segment map (where briefing, insertion, first contact, escalation, climax and
exfil or debrief happen in the VOD), the VOD's speaker-labelled transcript and, optionally,
per-second media signals for dead-time detection (:mod:`spectracut.edit.dead_time`). Nothing
here touches media: the plan names VOD time spans, :func:`request_sections` queues a
section fetch (#409) for just those spans, and :func:`build_recap_edit` places the fetched
sections on an :class:`~spectracut.edit.timeline.Edit`.

- Candidates are comms runs: words no more than ``RUN_GAP_S`` apart, cut into pieces of at
  most ``MAX_RUN_S`` at the widest pauses, and trimmed off any dead span.
- Each segment gets a share of the target length by story weight. Within it the densest
  exchanges (words per second, plus speaker turns) are picked, then played in source order.
- Cut points sit in the pause around a run (``PAD_S`` outside its words, never past the
  middle of the pause), snapped to whole frames outside every word, so no cut lands mid-word.
- Segments are joined by a short dissolve (``DISSOLVE_S``, under 1 s); cuts inside a
  segment are hard cuts.
- Each segment's first clip carries a marker ``"{kind}:0"``, the convention
  :mod:`spectracut.distribution.chapters` reads, so chapters and the YouTube description
  come from the segment map with :func:`recap_titles`.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING, Literal

from spectracut.captions.build import CaptionCue, CaptionWord, cues, edit_words
from spectracut.captions.style import CaptionStyle
from spectracut.db.models import TranscriptWord
from spectracut.edit.dead_time import DeadSpan, MediaSignals, detect_dead_time
from spectracut.edit.timeline import (
    FPS_24,
    Clip,
    Edit,
    FrameRate,
    Item,
    Marker,
    Track,
    Transition,
)

if TYPE_CHECKING:
    from sqlmodel import Session

    from spectracut.db.models import YoutubeVod

SegmentKind = Literal[
    "briefing", "insertion", "first-contact", "escalation", "climax", "exfil", "debrief"
]
STORY: tuple[SegmentKind, ...] = (
    "briefing",
    "insertion",
    "first-contact",
    "escalation",
    "climax",
)
"""The beats every recap has, in order; it then ends with exfil, debrief, or both."""
ENDINGS: tuple[tuple[SegmentKind, ...], ...] = (("exfil",), ("debrief",), ("exfil", "debrief"))

WEIGHTS: dict[str, float] = {
    "briefing": 0.8,
    "insertion": 0.8,
    "first-contact": 1.2,
    "escalation": 1.2,
    "climax": 1.5,
    "exfil": 0.8,
    "debrief": 0.7,
}
TITLES: dict[str, str] = {
    "briefing": "Briefing",
    "insertion": "Insertion",
    "first-contact": "First Contact",
    "escalation": "Escalation",
    "climax": "Climax",
    "exfil": "Exfil",
    "debrief": "Debrief",
}

TARGET_S = 720.0
MIN_S = 480.0
MAX_S = 900.0
RUN_GAP_S = 2.0
MAX_RUN_S = 45.0
MIN_RUN_S = 2.0
PAD_S = 0.08
DISSOLVE_S = Fraction(1, 4)
"""Each side of a segment dissolve, so the whole transition is 0.5 s."""
TURN_BONUS = 0.5
MERGE_GAP_S = 5.0
MAX_WINDOW_S = 600.0
"""Longest section fetch the API accepts (spectracut.db.models.SectionRequest)."""

Window = tuple[float, float]


class RecapError(ValueError):
    """The mission cannot make a recap (bad segment map, too little comms)."""


@dataclass(frozen=True)
class Segment:
    kind: SegmentKind
    start_s: float
    end_s: float
    title: str = ""

    @property
    def label(self) -> str:
        return self.title.strip() or TITLES[self.kind]


@dataclass(frozen=True)
class SegmentMap:
    """The mission's story segments in VOD time, in order and not overlapping."""

    segments: tuple[Segment, ...]

    def __post_init__(self) -> None:
        kinds = tuple(s.kind for s in self.segments)
        if kinds[: len(STORY)] != STORY or kinds[len(STORY) :] not in ENDINGS:
            want = " → ".join(STORY) + " → exfil and/or debrief"
            raise RecapError(f"segments must run {want}, got {' → '.join(kinds) or 'none'}")
        prev_end = 0.0
        for s in self.segments:
            if not 0 <= s.start_s < s.end_s:
                raise RecapError(f"segment {s.kind}: bad span {s.start_s}-{s.end_s}")
            if s.start_s < prev_end:
                raise RecapError(f"segment {s.kind} overlaps the one before it")
            prev_end = s.end_s


@dataclass(frozen=True)
class RecapSpan:
    """A kept piece of the VOD, ``start..end`` seconds, from one segment."""

    kind: SegmentKind
    start: Fraction
    end: Fraction
    score: float = 0.0

    @property
    def duration(self) -> float:
        return float(self.end - self.start)


@dataclass(frozen=True)
class RecapPlan:
    segment_map: SegmentMap
    spans: tuple[RecapSpan, ...]
    rate: FrameRate
    dead: tuple[DeadSpan, ...] = ()

    @property
    def seconds(self) -> float:
        return sum(s.duration for s in self.spans)


def recap_titles(segment_map: SegmentMap) -> dict[str, str]:
    """Chapter titles keyed by segment kind, for ``distribution.chapters.chapters``."""
    return {s.kind: s.label for s in segment_map.segments}


# --- candidates ---------------------------------------------------------------------------


def _runs(words: Sequence[TranscriptWord], first: int, last: int) -> list[tuple[int, int]]:
    """Comms runs among words[first:last + 1], each no longer than MAX_RUN_S."""
    runs: list[tuple[int, int]] = []
    start = first
    for k in range(first + 1, last + 2):
        if k > last or words[k].start - words[k - 1].end > RUN_GAP_S:
            runs.extend(_split(words, start, k - 1))
            start = k
    return runs


def _split(words: Sequence[TranscriptWord], a: int, b: int) -> list[tuple[int, int]]:
    if words[b].end - words[a].start <= MAX_RUN_S or a == b:
        return [(a, b)]
    # Split at the widest pause that leaves a first piece of at least MIN_RUN_S, no longer
    # than MAX_RUN_S; the rest is split again.
    best, best_gap = a, -1.0
    for k in range(a, b):
        length = words[k].end - words[a].start
        if length > MAX_RUN_S:
            break
        gap = words[k + 1].start - words[k].end
        if length >= MIN_RUN_S and gap > best_gap:
            best, best_gap = k, gap
    if best_gap < 0:
        best = a
    return [(a, best), *_split(words, best + 1, b)]


def _snap_in(t: Fraction, lo: Fraction, fps: Fraction) -> Fraction:
    """A frame time at or after ``lo``, as close to ``t`` as frames allow (t >= lo)."""
    f = math.floor(t * fps)
    while Fraction(f) / fps < lo:
        f += 1
    return Fraction(f) / fps


def _snap_out(t: Fraction, hi: Fraction, fps: Fraction) -> Fraction:
    """A frame time at or before ``hi``, as close to ``t`` as frames allow (t <= hi)."""
    f = math.ceil(t * fps)
    while Fraction(f) / fps > hi:
        f -= 1
    return Fraction(f) / fps


def _span(
    words: Sequence[TranscriptWord],
    a: int,
    b: int,
    kind: SegmentKind,
    dead: Sequence[DeadSpan],
    fps: Fraction,
) -> RecapSpan | None:
    first, last = Fraction(words[a].start), Fraction(words[b].end)
    lo = Fraction(words[a - 1].end) if a > 0 else Fraction(0)
    hi = Fraction(words[b + 1].start) if b + 1 < len(words) else last + 1
    start = max(first - Fraction(PAD_S), (lo + first) / 2, Fraction(0))
    end = min(last + Fraction(PAD_S), (last + hi) / 2)
    for d in dead:
        if first >= Fraction(d.end) > start:
            start = Fraction(d.end)
        if last <= Fraction(d.start) < end:
            end = Fraction(d.start)
    # Snap inside the pause's own half so neighbouring spans never share a frame; a pause
    # under two frames falls back to its far edge.
    start = _snap_in(start, max((lo + first) / 2, Fraction(0)), fps)
    if start > first:
        start = _snap_in(min(start, first), max(lo, Fraction(0)), fps)
    end = _snap_out(end, (last + hi) / 2, fps)
    if end < last:
        end = _snap_out(max(end, last), hi, fps)
    if end <= start:
        return None
    span_words = words[a : b + 1]
    turns = sum(
        1 for p, q in zip(span_words, span_words[1:], strict=False) if p.speaker != q.speaker
    )
    duration = float(end - start)
    score = len(span_words) / duration + TURN_BONUS * turns
    return RecapSpan(kind, start, end, score)


def _candidates(
    segment: Segment,
    words: Sequence[TranscriptWord],
    dead: Sequence[DeadSpan],
    fps: Fraction,
) -> list[RecapSpan]:
    inside = [
        k for k, w in enumerate(words) if segment.start_s <= (w.start + w.end) / 2 < segment.end_s
    ]
    if not inside:
        return []
    out: list[RecapSpan] = []
    for a, b in _runs(words, inside[0], inside[-1]):
        span = _span(words, a, b, segment.kind, dead, fps)
        if span is not None and span.duration >= MIN_RUN_S:
            out.append(span)
    return out


def _pick(cands: list[RecapSpan], budget: float) -> list[RecapSpan]:
    ranked = sorted(cands, key=lambda c: (-c.score, c.start))
    chosen: list[RecapSpan] = [ranked[0]]
    total = ranked[0].duration
    for c in ranked[1:]:
        if total + c.duration <= budget:
            chosen.append(c)
            total += c.duration
    return chosen


def plan_recap(
    segment_map: SegmentMap,
    words: Sequence[TranscriptWord],
    duration_s: float,
    signals: MediaSignals | None = None,
    *,
    rate: FrameRate = FPS_24,
    target_s: float = TARGET_S,
    min_s: float = MIN_S,
    max_s: float = MAX_S,
) -> RecapPlan:
    """Which VOD spans the recap keeps, per segment, in story order."""
    if not min_s <= target_s <= max_s:
        raise RecapError(f"target {target_s} s is outside {min_s}-{max_s} s")
    words = sorted(words, key=lambda w: (w.start, w.end))
    dead = detect_dead_time(words, duration_s, signals)
    weights = {s.kind: WEIGHTS[s.kind] for s in segment_map.segments}
    scale = target_s / sum(weights.values())
    picked: list[RecapSpan] = []
    for segment in segment_map.segments:
        cands = _candidates(segment, words, dead, rate.fps)
        if not cands:
            raise RecapError(f"segment {segment.kind} has no comms to keep")
        picked.extend(_pick(cands, weights[segment.kind] * scale))
    total = sum(s.duration for s in picked)
    # Over the ceiling only because every segment keeps its best run: drop the weakest extras.
    while total > max_s:
        counts = {k: sum(1 for s in picked if s.kind == k) for k in weights}
        extras = [s for s in picked if counts[s.kind] > 1]
        if not extras:
            break
        weakest = min(extras, key=lambda s: s.score)
        picked.remove(weakest)
        total -= weakest.duration
    if not min_s <= total <= max_s:
        raise RecapError(f"recap would run {total:.0f} s, outside {min_s:.0f}-{max_s:.0f} s")
    picked.sort(key=lambda s: s.start)
    return RecapPlan(segment_map, tuple(picked), rate, tuple(dead))


# --- section fetch ------------------------------------------------------------------------


def fetch_windows(
    plan: RecapPlan,
    duration_s: float | None = None,
    merge_gap_s: float = MERGE_GAP_S,
    max_window_s: float = MAX_WINDOW_S,
) -> list[Window]:
    """Whole-second VOD windows covering the plan's spans; near spans share a window."""
    out: list[Window] = []
    for s in plan.spans:
        start = float(math.floor(s.start))
        end = float(math.ceil(s.end))
        if duration_s:
            end = min(end, float(duration_s))
        if out and start - out[-1][1] <= merge_gap_s and end - out[-1][0] <= max_window_s:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def window_of(span: RecapSpan, windows: Iterable[Window]) -> Window:
    for w in windows:
        if w[0] <= span.start and span.end <= w[1]:
            return w
    raise RecapError(f"no fetch window covers {float(span.start):.2f}-{float(span.end):.2f} s")


def request_sections(
    session: Session,
    vod: YoutubeVod,
    plan: RecapPlan,
    allowed: Iterable[str] | None = None,
) -> list[int]:
    """Queue a section fetch for every window not fetched yet; returns the new job ids.

    Media lands on a worker; only a FetchReport reaches the server (#409)."""
    from spectracut.ingest import youtube_source

    jobs: list[int] = []
    for start, end in fetch_windows(plan, vod.duration_s):
        if youtube_source.section_asset(session, vod.vod_id, start, end) is not None:
            continue
        jobs.append(youtube_source.enqueue_section_fetch(session, vod, start, end, allowed))
    return jobs


def section_media(session: Session, vod: YoutubeVod, plan: RecapPlan) -> dict[Window, str]:
    """Media path of each fetched window; RecapError while any window is still missing."""
    from spectracut.ingest import youtube_source

    out: dict[Window, str] = {}
    missing: list[Window] = []
    for w in fetch_windows(plan, vod.duration_s):
        asset = youtube_source.section_asset(session, vod.vod_id, *w)
        if asset is None or not asset.path:
            missing.append(w)
        else:
            out[w] = asset.path
    if missing:
        raise RecapError(f"{len(missing)} section(s) not fetched yet: {missing}")
    return out


def section_words(
    words: Iterable[TranscriptWord], media: Mapping[Window, str]
) -> dict[str, list[TranscriptWord]]:
    """Transcript words moved onto each section's own time, keyed by its media path."""
    out: dict[str, list[TranscriptWord]] = {path: [] for path in media.values()}
    for w in words:
        for (start, end), path in media.items():
            if start <= w.start and w.end <= end:
                out[path].append(
                    w.model_copy(update={"start": w.start - start, "end": w.end - start})
                )
    return out


# --- edit ---------------------------------------------------------------------------------


def build_recap_edit(
    plan: RecapPlan,
    media: Mapping[Window, str],
    *,
    edit_id: str = "mission-recap",
    name: str = "",
) -> Edit:
    """The recap timeline: linked picture and sound per span, dissolves between segments."""
    rate = plan.rate
    side = rate.frames(DISSOLVE_S)
    video: list[Item] = []
    audio: list[Item] = []
    markers: list[Marker] = []
    record = 0
    prev_kind: str | None = None
    prev_clip: Clip | None = None
    for n, span in enumerate(plan.spans):
        window = window_of(span, media)
        offset = Fraction(window[0])
        source_in = round((span.start - offset) * rate.fps)
        source_out = round((span.end - offset) * rate.fps)
        clip = Clip(
            id=f"v{n}",
            name=f"{span.kind} {float(span.start):.1f}s",
            media_ref=media[window],
            source_in=source_in,
            source_out=source_out,
        )
        if prev_kind is not None and span.kind != prev_kind and prev_clip is not None:
            half = min(side, prev_clip.duration // 2, clip.duration // 2)
            if half > 0:
                video.append(Transition(name=f"{span.kind}-in", in_offset=half, out_offset=half))
        if span.kind != prev_kind:
            markers.append(Marker(name=f"{span.kind}:0", frame=record, color="GREEN"))
        video.append(clip)
        audio.append(clip.model_copy(update={"id": f"a{n}", "link": clip.id}))
        record += clip.duration
        prev_kind, prev_clip = span.kind, clip
    return Edit(
        id=edit_id,
        name=name,
        rate=rate,
        tracks=[
            Track(id="v1", kind="video", items=video),
            Track(id="a1", kind="audio", items=audio),
        ],
        markers=markers,
    )


# --- captions -----------------------------------------------------------------------------


def speaker_cues(
    edit: Edit,
    words_by_media: Mapping[str, Sequence[TranscriptWord]],
    style: CaptionStyle,
    labels: Mapping[str, str] | None = None,
) -> list[CaptionCue]:
    """Caption cues that start with the speaker's name whenever someone talks.

    Words keep their ``TranscriptWord.speaker`` (#410); a new speaker starts a new cue, and each
    cue's first line opens with ``"Name:"`` (``labels`` renames speakers; unlabelled words get no
    prefix). The cues feed ``captions.build.to_srt`` and ``to_ass`` as they are.
    """
    labels = labels or {}
    speakers = sorted({w.speaker or "" for ws in words_by_media.values() for w in ws})
    tagged: list[tuple[CaptionWord, str]] = []
    for sp in speakers:
        subset = {k: [w for w in ws if (w.speaker or "") == sp] for k, ws in words_by_media.items()}
        tagged.extend((cw, sp) for cw in edit_words(edit, subset))
    tagged.sort(key=lambda t: (t[0].start, t[0].end))
    out: list[CaptionCue] = []
    k = 0
    while k < len(tagged):
        sp = tagged[k][1]
        run: list[CaptionWord] = []
        while k < len(tagged) and tagged[k][1] == sp:
            run.append(tagged[k][0])
            k += 1
        label = labels.get(sp, sp) if sp else ""
        for cue in cues(run, style):
            if label:
                tag = CaptionWord(f"{label}:", cue.start, cue.start)
                cue.words.insert(0, tag)
                cue.lines[0] = f"{tag.text} {cue.lines[0]}"
                cue.line_sizes[0] += 1
            out.append(cue)
    for n in range(len(out) - 1):
        out[n].end = max(min(out[n].end, out[n + 1].start), out[n].start)
    return out
