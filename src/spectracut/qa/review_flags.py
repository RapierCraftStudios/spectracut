# SPDX-License-Identifier: AGPL-3.0-or-later
"""Review flags on the server: music and content flags for a render's QA report.

The worker only sees the final render, so it can add audio music spans at most. The edit's
speech lives on the server as per-asset transcripts; ``review_report`` maps them onto the
render's record time (the caption path), then adds caption-tagged music spans, one flag per
edit clip that overlaps music, and the LLM content flags. Nothing here opens media: only the
render's OTIO and the transcripts are read. Flags are advice for the approval queue and never
change ``passed`` or ``issues``.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlmodel import Session

from spectracut.db.models import QAFlag, QAMusicSpan, QAReport, Render, TranscriptWord
from spectracut.distribution.youtube import edit_transcript_words
from spectracut.edit import Edit
from spectracut.providers.base import TextProvider
from spectracut.qa.content_flags import flag_transcript
from spectracut.qa.music_risk import ClipSpan, detect_music, flag_clips, merge_spans
from spectracut.render.split import parse_otio


def _review(reason: str) -> QAFlag:
    return QAFlag(kind="review", start=0, end=0, reason=reason[:500])


def edit_clips(edit: Edit) -> list[ClipSpan]:
    """Every media clip of the edit on its record time, in seconds."""
    fps = float(edit.rate.fps)
    seen: set[str] = set()
    out: list[ClipSpan] = []
    for track in edit.tracks:
        for clip in track.clips():
            if not clip.media_ref or clip.id in seen:
                continue
            seen.add(clip.id)
            start = track.record_start(clip.id) / fps
            out.append(ClipSpan(clip.id, start, start + clip.duration / fps))
    return out


def merge_music(spans: Sequence[QAMusicSpan]) -> list[QAMusicSpan]:
    """Overlapping or near spans joined; sources and the strongest action (mute) kept."""
    out: list[QAMusicSpan] = []
    for start, end in merge_spans((s.start, s.end) for s in spans):
        hit = [s for s in spans if s.start <= end and s.end >= start]
        sources = sorted({p for s in hit for p in s.source.split("+") if p})
        action = "mute" if any(s.action == "mute" for s in hit) else "flag"
        out.append(
            QAMusicSpan(start=start, end=end, source="+".join(sources) or "caption", action=action)
        )
    return out


def review_report(
    session: Session, render: Render, report: QAReport, provider: TextProvider
) -> QAReport:
    """``report`` plus music spans, clip music flags and content flags from the edit's speech."""
    out = report.model_copy(deep=True)
    try:
        edit = parse_otio(render.otio)
        caption = edit_transcript_words(session, edit)
    except ValueError as e:
        out.flags.append(_review(f"transcript not checked: {e}"))
        return out
    words = [
        TranscriptWord(word=w.text, start=w.start, end=w.end, confidence=1.0)
        for w in caption
        if w.text.strip()
    ]
    out.music = merge_music([*out.music, *detect_music(words)])
    clip_flags = flag_clips(edit_clips(edit), out.music)
    try:
        content = flag_transcript(words, provider) if words else []
    except Exception as e:  # noqa: BLE001 - a provider outage must not lose the QA verdict
        content = [_review(f"content check failed: {type(e).__name__}: {e}")]
    out.flags = sorted([*out.flags, *clip_flags, *content], key=lambda f: (f.start, f.end))
    return out
