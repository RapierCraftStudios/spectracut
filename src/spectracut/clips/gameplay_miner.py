# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gameplay highlight miner: funny and viral Shorts candidates and a mission story map (#459).

Inputs are JSON features only: the speaker-labelled transcript, the audio-event spans of #457, the
optional live-chat signal of #458 and music spans from #416. No media path is read, no subprocess
runs and nothing is published: every candidate leaves here as ``needs_review``.

1. Seeds: laughter, screams, loudness jumps, shocked silence followed by laughter, explosions,
   chat spikes and reaction-token clusters (when the stream has chat), plus one transcript seed per
   TRANSCRIPT_STEP_S so a stream with neither chat nor events still gets moments.
2. Per seed, one ``TextProvider.complete`` call reads the speaker-labelled transcript CONTEXT_S
   either side (Hindi and English as spoken) and returns a MomentJudgement: comedy category,
   funny score, the 3-second standalone test, setup and payoff, shareability, hook and payoff.
3. Boundaries: the clip starts on an utterance or event start within MAX_WINDUP_S of the hook
   (no wind-up) and ends on a completed exchange (an utterance followed by a pause) or an event
   end, 20 to 60 s later; a moment without such an end is dropped with its reason.
4. Viral score: a weighted sum of laughter, chat (relative to the stream's own baseline),
   audio reaction, standalone, shareability and the learned category prior. Without chat its
   weight is spread over the others. The prior is injected (#418 fills it); the default gives
   every category NEUTRAL_PRIOR, so it never changes the ranking.
5. Music: a candidate overlapping an audio-event music span, a ``[Music]`` transcript tag or a
   supplied #416 span is flagged with its sources.
6. Story map: briefing, insertion, first contact, climax, exfil and debrief, proposed by the LLM
   over a per-minute digest and checked (all six, in order, contiguous, covering the mission);
   otherwise derived from action density.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from importlib import resources
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

from spectracut.clips.audio_events import EventSpan, action_density
from spectracut.clips.live_chat import BIN_S as CHAT_BIN_S
from spectracut.clips.live_chat import ChatSignal
from spectracut.db.models import QAMusicSpan, TranscriptWord
from spectracut.providers.base import TextProvider
from spectracut.qa.music_risk import is_music_tag, tag_spans

CATEGORIES = ("physics_chaos", "fail", "banter", "reaction", "wait_for_it")
NOT_FUNNY = "none"
STORY_SEGMENTS = ("briefing", "insertion", "first_contact", "climax", "exfil", "debrief")

CONTEXT_S = 60.0  # transcript the LLM reads either side of a moment
MIN_CLIP_S = 20.0
MAX_CLIP_S = 60.0
MAX_WINDUP_S = 3.0  # the clip starts at most this far from the hook
UTTERANCE_GAP_S = 0.6  # a pause this long (or a speaker change) starts a new utterance
EXCHANGE_GAP_S = 1.0  # an utterance followed by this much quiet completes an exchange
SEED_MERGE_S = 30.0
MAX_SEEDS = 40
TRANSCRIPT_STEP_S = 300.0
TRANSCRIPT_SEED_STRENGTH = 0.1
SILENCE_TO_LAUGH_S = 5.0
FUNNY_MIN = 0.5
NEUTRAL_PRIOR = 0.5
OVERLAP_DEDUP = 0.5  # candidates sharing more than this share of the shorter one are duplicates
WEIGHTS: dict[str, float] = {
    "laughter": 0.25,
    "chat": 0.15,
    "audio_reaction": 0.15,
    "standalone": 0.2,
    "shareability": 0.15,
    "prior": 0.1,
}
# A stream marker (#477) adds its own term on top of WEIGHTS, only when markers are supplied, so
# mining without markers is unchanged and a span holding a marker outscores the same span without.
MARKER_WEIGHT = 0.15
CLIP_IT_STRENGTH = 0.6  # an explicit "clip it" marker carries no z-score: a fixed strength
CONTACT_DENSITY = 0.2  # a 10 s bucket this full of gunfire or explosions is sustained contact
CLIMAX_S = 300.0
DIGEST_CHARS = 80
REVIEW_STATUS = "needs_review"
CHAT_SLACK_S = CHAT_BIN_S  # spike times are binned: a spike may date up to one bin early

_PROMPTS = "spectracut.clips.prompts"
_TEMPLATE = "gameplay_highlights.md"
_SECTION = re.compile(r"^=== (\w+) ===\s*$", re.MULTILINE)


# --- LLM schemas ----------------------------------------------------------------------------


class MomentJudgement(BaseModel):
    """What the LLM answers for one moment."""

    category: Literal["physics_chaos", "fail", "banter", "reaction", "wait_for_it", "none"]
    funny: float = Field(ge=0, le=1)
    standalone_3s: float = Field(ge=0, le=1)
    setup_payoff: bool
    shareability: float = Field(ge=0, le=1)
    hook_s: float = Field(ge=0)
    payoff_end_s: float = Field(ge=0)
    reasons: list[str] = Field(min_length=1, max_length=5)


class SegmentJudgement(BaseModel):
    segment: Literal["briefing", "insertion", "first_contact", "climax", "exfil", "debrief"]
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    reasons: list[str] = Field(min_length=1, max_length=3)


class StoryJudgement(BaseModel):
    segments: list[SegmentJudgement] = Field(min_length=6, max_length=6)


class MarkerLike(Protocol):
    """A moment on the stream timeline (``db.models.StreamMarker`` or any object like it)."""

    @property
    def t_s(self) -> float: ...

    @property
    def kind(self) -> str: ...

    @property
    def z(self) -> float: ...


# --- output ---------------------------------------------------------------------------------


@dataclass
class Evidence:
    kind: str
    at: float


@dataclass
class HighlightCandidate:
    id: str
    start: float
    end: float
    hook_s: float
    category: str
    funny_score: float
    viral_score: float
    is_funny: bool
    standalone: float
    setup_payoff: bool
    shareability: float
    signals: dict[str, float | None]
    reasons: list[str]
    evidence: list[Evidence]
    music_flag: bool = False
    music_sources: list[str] = field(default_factory=list)
    status: str = REVIEW_STATUS

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass
class StorySegment:
    segment: str
    start: float
    end: float
    reasons: list[str]


@dataclass
class MiningResult:
    duration_s: float
    chat_present: bool
    candidates: list[HighlightCandidate]
    story: list[StorySegment]
    story_source: str  # llm | heuristic
    dropped: list[dict[str, Any]] = field(default_factory=list)

    @property
    def funny(self) -> list[HighlightCandidate]:
        return [c for c in self.candidates if c.is_funny]

    def to_json(self) -> dict[str, Any]:
        return {
            "duration_s": round(self.duration_s, 3),
            "chat_present": self.chat_present,
            "publishes": False,
            "candidates": [asdict(c) for c in self.candidates],
            "funny_count": len(self.funny),
            "story": [asdict(s) for s in self.story],
            "story_source": self.story_source,
            "dropped": self.dropped,
        }


# --- transcript -----------------------------------------------------------------------------


@dataclass
class Utterance:
    start: float
    end: float
    speaker: str
    text: str


def utterances(words: Iterable[TranscriptWord]) -> list[Utterance]:
    """Words grouped into utterances: a new one at a pause or a speaker change; music tags out."""
    out: list[Utterance] = []
    for w in sorted(words, key=lambda w: w.start):
        if is_music_tag(w.word):
            continue
        speaker = w.speaker or "unknown"
        last = out[-1] if out else None
        if last and last.speaker == speaker and w.start - last.end < UTTERANCE_GAP_S:
            last.end = max(last.end, w.end)
            last.text = f"{last.text} {w.word}"
        else:
            out.append(Utterance(w.start, w.end, speaker, w.word))
    return out


def clock(t: float) -> str:
    t = max(0, int(t))
    h, rest = divmod(t, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else f"{rest // 60:02d}:{rest % 60:02d}"


def context_lines(utts: Sequence[Utterance], at: float, radius: float = CONTEXT_S) -> list[str]:
    """Speaker-labelled lines of the utterances overlapping at ± radius, text as spoken."""
    lo, hi = at - radius, at + radius
    return [
        f"[{clock(u.start)} {u.start:.1f}s] {u.speaker}: {u.text}"
        for u in utts
        if u.end >= lo and u.start <= hi
    ]


# --- prompts --------------------------------------------------------------------------------


def _sections() -> dict[str, str]:
    text = resources.files(_PROMPTS).joinpath(_TEMPLATE).read_text(encoding="utf-8")
    parts = _SECTION.split(text)
    return {parts[i]: parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}


def _fill(template: str, **values: str) -> str:
    for key, value in values.items():
        template = template.replace("{" + key + "}", value)
    return template


def highlight_system_prompt() -> str:
    return _sections()["system"]


def moment_prompt(utts: Sequence[Utterance], seed: Seed) -> str:
    lines = context_lines(utts, seed.at) or ["(no speech in this window)"]
    return _fill(
        _sections()["moment"],
        moment=f"{seed.at:.1f}",
        moment_clock=clock(seed.at),
        context_s=f"{CONTEXT_S:.0f}",
        signals=", ".join(seed.kinds) or "transcript",
        transcript="\n".join(lines),
    )


def story_prompt(digest: Sequence[str], duration_s: float) -> str:
    return _fill(
        _sections()["story"], duration=f"{duration_s:.1f}", digest="\n".join(digest) or "(empty)"
    )


# --- seeds ----------------------------------------------------------------------------------


@dataclass
class Seed:
    at: float
    strength: float
    kinds: list[str]


def _laugh_strength(span: EventSpan) -> float:
    return min(1.0, span.peak * (1 + 0.25 * ((span.laughers or 1) - 1)))


def seeds(
    spans: Sequence[EventSpan],
    chat: ChatSignal | None,
    utts: Sequence[Utterance],
    duration_s: float,
    max_seeds: int = MAX_SEEDS,
    markers: Sequence[MarkerLike] = (),
) -> list[Seed]:
    """Candidate moments, merged within SEED_MERGE_S, strongest max_seeds, in time order."""
    raw: list[Seed] = []
    laughs = [s for s in spans if s.kind == "laughter"]
    for s in spans:
        if s.kind == "laughter":
            raw.append(Seed(s.start, _laugh_strength(s), ["laughter"]))
        elif s.kind == "scream":
            raw.append(Seed(s.start, min(1.0, s.peak), ["scream"]))
        elif s.kind == "loudness_jump":
            raw.append(Seed(s.start, min(1.0, s.peak / 24.0), ["loudness_jump"]))
        elif s.kind == "explosion":
            raw.append(Seed(s.start, 0.5 * min(1.0, s.peak), ["explosion"]))
        elif s.kind == "silence" and any(
            0 <= lg.start - s.end <= SILENCE_TO_LAUGH_S for lg in laughs
        ):
            raw.append(Seed(s.start, 0.8, ["silence_then_laughter"]))
    if chat is not None:
        for spike in chat.spikes:
            raw.append(Seed(spike.moment_s, _spike_term(spike.z), ["chat_spike"]))
        buckets: dict[int, list[float]] = {}
        for tok in chat.tokens:
            buckets.setdefault(int(tok.moment_s // 10), []).append(tok.moment_s)
        for times in buckets.values():
            if len(times) >= 3:
                raw.append(Seed(min(times), min(1.0, len(times) / 10), ["chat_tokens"]))
    for marker in markers:  # works without a chat replay: markers were written live
        raw.append(Seed(marker.t_s, _marker_strength(marker), ["stream_marker"]))
    step = 0.0
    while step < duration_s:
        block = [u for u in utts if step <= u.start < step + TRANSCRIPT_STEP_S]
        if block:
            longest = max(block, key=lambda u: (u.end - u.start, -u.start))
            raw.append(Seed(longest.start, TRANSCRIPT_SEED_STRENGTH, ["transcript"]))
        step += TRANSCRIPT_STEP_S
    merged: list[Seed] = []
    for seed in sorted(raw, key=lambda s: -s.strength):
        near = next((m for m in merged if abs(m.at - seed.at) < SEED_MERGE_S), None)
        if near is None:
            merged.append(Seed(seed.at, seed.strength, list(seed.kinds)))
        else:
            near.kinds += [k for k in seed.kinds if k not in near.kinds]
    return sorted(merged[:max_seeds], key=lambda s: s.at)


# --- boundaries -----------------------------------------------------------------------------


def start_points(utts: Sequence[Utterance], spans: Sequence[EventSpan]) -> list[float]:
    return sorted({u.start for u in utts} | {s.start for s in spans if s.kind != "silence"})


def end_points(utts: Sequence[Utterance], spans: Sequence[EventSpan]) -> list[float]:
    """Completed exchanges (an utterance followed by EXCHANGE_GAP_S of quiet) and event ends that
    do not cut an utterance."""
    ends = {
        u.end
        for i, u in enumerate(utts)
        if i + 1 == len(utts) or utts[i + 1].start - u.end >= EXCHANGE_GAP_S
    }
    events = {
        s.end
        for s in spans
        if s.kind != "silence" and not any(u.start < s.end < u.end for u in utts)
    }
    return sorted(ends | events)


def clip_bounds(
    hook_s: float,
    payoff_end_s: float,
    starts: Sequence[float],
    ends: Sequence[float],
) -> tuple[float, float] | None:
    """(start, end) of a clip, or None.

    The start is an utterance or event start within MAX_WINDUP_S of the hook (the nearest one at
    or before it, else the nearest after): no wind-up. The end is the first completed exchange or
    event end at or after the payoff, 20 to 60 s after the start.
    """
    near = [s for s in starts if abs(s - hook_s) <= MAX_WINDUP_S]
    if not near:
        return None
    start = min(near, key=lambda s: (s > hook_s, abs(s - hook_s)))
    lo = max(start + MIN_CLIP_S, min(payoff_end_s, start + MAX_CLIP_S))
    end = next((e for e in ends if lo <= e <= start + MAX_CLIP_S), None)
    if end is None:
        end = next((e for e in ends if start + MIN_CLIP_S <= e <= start + MAX_CLIP_S), None)
    return None if end is None else (start, end)


# --- scoring --------------------------------------------------------------------------------


def _overlaps(a0: float, a1: float, b0: float, b1: float) -> bool:
    return a0 < b1 and b0 < a1


def _spike_term(z: float) -> float:
    return min(1.0, max(0.0, z) / 7.0)


def _marker_strength(marker: MarkerLike) -> float:
    if marker.kind == "clip_it":
        return max(CLIP_IT_STRENGTH, _spike_term(marker.z))
    return max(0.1, _spike_term(marker.z))


def _markers_in(start: float, end: float, markers: Sequence[MarkerLike]) -> list[MarkerLike]:
    """Markers dated in the span; like chat spikes, one may date up to one bin early."""
    return [m for m in markers if start - CHAT_SLACK_S <= m.t_s <= end]


def signal_terms(
    start: float,
    end: float,
    spans: Sequence[EventSpan],
    chat: ChatSignal | None,
    markers: Sequence[MarkerLike] = (),
) -> dict[str, float | None]:
    """laughter, chat (None without chat) and audio_reaction in 0..1 for one clip span, plus a
    ``marker`` term when stream markers are supplied (absent otherwise)."""
    inside = [s for s in spans if _overlaps(start, end, s.start, s.end)]
    laughs = [s for s in inside if s.kind == "laughter"]
    laughter = max((_laugh_strength(s) for s in laughs), default=0.0)
    reaction = 0.0
    for s in inside:
        if s.kind == "scream":
            reaction = max(reaction, min(1.0, s.peak))
        elif s.kind == "loudness_jump":
            reaction = max(reaction, min(1.0, s.peak / 24.0))
        elif s.kind == "silence" and any(
            0 <= lg.start - s.end <= SILENCE_TO_LAUGH_S for lg in laughs
        ):
            reaction = max(reaction, 1.0)
    chat_term: float | None = None
    if chat is not None:
        spikes = [
            _spike_term(k.z) for k in chat.spikes if start - CHAT_SLACK_S <= k.moment_s <= end
        ]
        tokens = sum(1 for t in chat.tokens if start <= t.moment_s <= end)
        chat_term = round(0.7 * max(spikes, default=0.0) + 0.3 * min(1.0, tokens / 10), 4)
    terms: dict[str, float | None] = {
        "laughter": round(laughter, 4),
        "chat": chat_term,
        "audio_reaction": round(reaction, 4),
    }
    if markers:
        inside_markers = _markers_in(start, end, markers)
        terms["marker"] = round(max(map(_marker_strength, inside_markers), default=0.0), 4)
    return terms


def viral_score(terms: Mapping[str, float | None]) -> float:
    """Weighted mean of the available terms; a missing (None) term's weight is spread out."""
    weights = {**WEIGHTS, "marker": MARKER_WEIGHT}  # "marker" only counts when present
    have = {k: v for k, v in terms.items() if k in weights and v is not None}
    total = sum(weights[k] for k in have)
    if total <= 0:
        return 0.0
    return round(min(1.0, max(0.0, sum(weights[k] * v for k, v in have.items()) / total)), 4)


def prior_of(prior: Mapping[str, float] | None, category: str) -> float:
    if prior is None:
        return NEUTRAL_PRIOR
    return min(1.0, max(0.0, float(prior.get(category, NEUTRAL_PRIOR))))


def _signal_reasons(
    start: float,
    end: float,
    spans: Sequence[EventSpan],
    chat: ChatSignal | None,
    markers: Sequence[MarkerLike] = (),
) -> list[str]:
    out: list[str] = []
    for s in spans:
        if s.kind == "laughter" and _overlaps(start, end, s.start, s.end):
            out.append(f"{s.laughers or 1} laughing at {clock(s.start)}")
    if chat is not None:
        base = max(chat.baseline_median, 1.0)
        for k in chat.spikes:
            if start - CHAT_SLACK_S <= k.moment_s <= end:
                out.append(
                    f"chat {k.rate_ratio:.1f}x its baseline ({base:g}/bin) "
                    f"after {clock(k.moment_s)}"
                )
    for m in _markers_in(start, end, markers):
        out.append(f"stream marker {m.kind} at {clock(m.t_s)}")
    return out[:4]


def evidence_of(
    hook_s: float,
    start: float,
    end: float,
    spans: Sequence[EventSpan],
    chat: ChatSignal | None,
    markers: Sequence[MarkerLike] = (),
) -> list[Evidence]:
    ev = [Evidence("hook", round(hook_s, 3))]
    ev += [
        Evidence(s.kind, round(s.start, 3)) for s in spans if _overlaps(start, end, s.start, s.end)
    ]
    if chat is not None:
        ev += [
            Evidence("chat_spike", round(k.moment_s, 3))
            for k in chat.spikes
            if start - CHAT_SLACK_S <= k.moment_s <= end
        ]
        ev += [
            Evidence(f"chat_token:{t.token}", round(t.moment_s, 3))
            for t in chat.tokens
            if start <= t.moment_s <= end
        ][:10]
    ev += [
        Evidence(f"stream_marker:{m.kind}", round(m.t_s, 3))
        for m in _markers_in(start, end, markers)
    ]
    return ev


def music_sources(
    start: float,
    end: float,
    spans: Sequence[EventSpan],
    tags: Sequence[tuple[float, float]],
    supplied: Sequence[QAMusicSpan],
) -> list[str]:
    found: list[str] = []
    if any(s.kind == "music" and _overlaps(start, end, s.start, s.end) for s in spans):
        found.append("audio_events")
    if any(_overlaps(start, end, a, b) or (a == b and start <= a <= end) for a, b in tags):
        found.append("transcript_tag")
    if any(_overlaps(start, end, m.start, m.end) for m in supplied):
        found.append("qa")
    return found


# --- story map ------------------------------------------------------------------------------


def digest(utts: Sequence[Utterance], spans: Sequence[EventSpan], duration_s: float) -> list[str]:
    """One line per minute: action share, laughter, first words."""
    density = action_density(spans, duration_s, 60.0)
    out = []
    for i, share in enumerate(density):
        lo, hi = i * 60.0, (i + 1) * 60.0
        speech = " ".join(u.text for u in utts if lo <= u.start < hi)[:DIGEST_CHARS]
        laughs = sum(1 for s in spans if s.kind == "laughter" and lo <= s.start < hi)
        out.append(f"[{clock(lo)}] action={share:.2f} laughs={laughs} speech: {speech}")
    return out


def _valid_story(segs: Sequence[SegmentJudgement], duration_s: float) -> list[StorySegment] | None:
    if tuple(s.segment for s in segs) != STORY_SEGMENTS:
        return None
    tol = 1.0
    if abs(segs[0].start) > tol or abs(segs[-1].end - duration_s) > tol:
        return None
    for left, right in zip(segs, segs[1:], strict=False):
        if abs(left.end - right.start) > tol:
            return None
    if any(s.end <= s.start for s in segs):
        return None
    out = [StorySegment(s.segment, s.start, s.end, list(s.reasons)) for s in segs]
    out[0].start, out[-1].end = 0.0, duration_s
    for prev, seg in zip(out, out[1:], strict=False):
        seg.start = prev.end
    return out


def heuristic_story(spans: Sequence[EventSpan], duration_s: float) -> list[StorySegment]:
    """Six ordered, contiguous segments from action density (10 s buckets)."""
    bucket = 10.0
    density = action_density(spans, duration_s, bucket)
    hot = [i for i, d in enumerate(density) if d >= CONTACT_DENSITY]
    if hot:
        contact, last = hot[0] * bucket, min(duration_s, (hot[-1] + 1) * bucket)
    else:
        contact, last = 0.3 * duration_s, 0.8 * duration_s
    width = max(1, int(CLIMAX_S // bucket))
    first, stop = int(contact // bucket), max(int(contact // bucket) + 1, int(last // bucket))
    best, best_i = -1.0, first
    for i in range(first, max(first + 1, stop - width + 1)):
        total = sum(density[i : i + width])
        if total > best:
            best, best_i = total, i
    climax0 = best_i * bucket
    climax1 = min(last, climax0 + width * bucket)
    bounds = [0.0, contact * 0.5, contact, climax0, climax1, last, duration_s]
    gap = min(5.0, duration_s / 12)
    for i in range(1, 6):
        bounds[i] = max(bounds[i], bounds[i - 1] + gap)
    for i in range(5, 0, -1):
        bounds[i] = min(bounds[i], bounds[i + 1] - gap)
    reasons = {
        "briefing": "speech before any movement: first half of the time before contact",
        "insertion": f"moving in, no sustained fire before {clock(contact)}",
        "first_contact": f"first sustained gunfire or explosions at {clock(contact)}",
        "climax": f"densest {CLIMAX_S / 60:.0f} min of action from {clock(climax0)}",
        "exfil": f"after the climax until the last sustained action at {clock(last)}",
        "debrief": "after the last sustained action to the end",
    }
    return [
        StorySegment(name, round(bounds[i], 3), round(bounds[i + 1], 3), [reasons[name]])
        for i, name in enumerate(STORY_SEGMENTS)
    ]


def story_map(
    provider: TextProvider,
    utts: Sequence[Utterance],
    spans: Sequence[EventSpan],
    duration_s: float,
) -> tuple[list[StorySegment], str]:
    completion = provider.complete(
        highlight_system_prompt(),
        story_prompt(digest(utts, spans, duration_s), duration_s),
        schema=StoryJudgement.model_json_schema(),
    )
    try:
        judged = StoryJudgement.model_validate(completion.output)
    except ValidationError:
        judged = None
    story = _valid_story(judged.segments, duration_s) if judged else None
    if story is not None:
        return story, "llm"
    return heuristic_story(spans, duration_s), "heuristic"


# --- entry point ----------------------------------------------------------------------------


def _dedupe(cands: list[HighlightCandidate]) -> list[HighlightCandidate]:
    kept: list[HighlightCandidate] = []
    for c in sorted(cands, key=lambda c: -c.viral_score):
        clash = any(
            max(0.0, min(c.end, k.end) - max(c.start, k.start))
            > OVERLAP_DEDUP * min(c.duration, k.duration)
            for k in kept
        )
        if not clash:
            kept.append(c)
    return kept


def mine(
    words: Sequence[TranscriptWord],
    spans: Sequence[EventSpan],
    *,
    provider: TextProvider,
    duration_s: float | None = None,
    chat: ChatSignal | None = None,
    music_spans: Sequence[QAMusicSpan] = (),
    prior: Mapping[str, float] | None = None,
    max_seeds: int = MAX_SEEDS,
    markers: Sequence[MarkerLike] = (),
) -> MiningResult:
    """Shorts candidates (sorted by viral score) and the story map of one mission.

    ``markers`` are stream-timeline markers (#477, e.g. live chat spikes and "clip it"); without
    them the result is exactly what it was before markers existed.
    """
    utts = utterances(words)
    duration = duration_s or max([w.end for w in words] + [s.end for s in spans] + [0.0])
    starts, ends = start_points(utts, spans), end_points(utts, spans)
    tags = tag_spans(words)
    system = highlight_system_prompt()
    schema = MomentJudgement.model_json_schema()
    cands: list[HighlightCandidate] = []
    dropped: list[dict[str, Any]] = []
    for seed in seeds(spans, chat, utts, duration, max_seeds, markers):
        completion = provider.complete(system, moment_prompt(utts, seed), schema=schema)
        try:
            j = MomentJudgement.model_validate(completion.output)
        except ValidationError:
            dropped.append({"at": seed.at, "reason": "invalid LLM answer"})
            continue
        hook = j.hook_s if abs(j.hook_s - seed.at) <= CONTEXT_S else seed.at
        payoff = j.payoff_end_s if hook <= j.payoff_end_s <= hook + MAX_CLIP_S else hook
        bounds = clip_bounds(hook, payoff, starts, ends)
        if bounds is None:
            dropped.append({"at": seed.at, "reason": "no hook start or completed end in 20-60 s"})
            continue
        start, end = bounds
        terms = signal_terms(start, end, spans, chat, markers)
        standalone = round(0.5 * j.standalone_3s + (0.5 if j.setup_payoff else 0.0), 4)
        prior_term = prior_of(prior, j.category)
        all_terms: dict[str, float | None] = {
            **terms,
            "standalone": standalone,
            "shareability": j.shareability,
            "prior": prior_term,
        }
        funny = j.category != NOT_FUNNY and j.funny >= FUNNY_MIN
        found = music_sources(start, end, spans, tags, music_spans)
        cands.append(
            HighlightCandidate(
                id=f"c{int(start * 10):07d}",
                start=round(start, 3),
                end=round(end, 3),
                hook_s=round(hook, 3),
                category=j.category,
                funny_score=round(j.funny, 4),
                viral_score=viral_score(all_terms),
                is_funny=funny,
                standalone=standalone,
                setup_payoff=j.setup_payoff,
                shareability=j.shareability,
                signals=all_terms,
                reasons=list(j.reasons) + _signal_reasons(start, end, spans, chat, markers),
                evidence=evidence_of(hook, start, end, spans, chat, markers),
                music_flag=bool(found),
                music_sources=found,
            )
        )
    story, source = story_map(provider, utts, spans, duration)
    return MiningResult(
        duration_s=duration,
        chat_present=chat is not None,
        candidates=_dedupe(cands),
        story=story,
        story_source=source,
        dropped=dropped,
    )


def result_json(result: MiningResult) -> str:
    return json.dumps(result.to_json(), ensure_ascii=False, indent=2)
