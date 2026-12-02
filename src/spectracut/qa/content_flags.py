# SPDX-License-Identifier: AGPL-3.0-or-later
"""Content flags: an LLM pass over the transcript for personal info and sensitive moments.

Flags are advice to the owner in the approval queue; they never publish, edit or block anything.
Only transcript text goes to the provider, in time-ordered chunks. Output is parsed leniently:
malformed or out-of-range items are dropped rather than failing the QA run.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from spectracut.db.models import QAFlag, TranscriptWord
from spectracut.providers.base import TextProvider

KINDS = ("personal_info", "sensitive", "off_topic")
CHUNK_S = 120.0

SYSTEM = (
    "You review a gameplay video transcript before publication. Flag spans that contain personal "
    "information (full names, addresses, phone numbers, emails, school or workplace), sensitive "
    "moments, or off-topic personal chatter. Teammates' voices count. Return only real findings."
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "flags": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["kind", "start", "end", "reason"],
            },
        }
    },
    "required": ["flags"],
}


def chunks(words: Sequence[TranscriptWord], size: float = CHUNK_S) -> list[list[TranscriptWord]]:
    out: list[list[TranscriptWord]] = []
    for w in words:
        if not out or w.start - out[-1][0].start >= size:
            out.append([])
        out[-1].append(w)
    return out


def _prompt(chunk: Sequence[TranscriptWord]) -> str:
    lines = [f"[{w.start:.1f}] {w.word}" for w in chunk]
    return "Words with start seconds:\n" + "\n".join(lines)


def _parse(output: Any, chunk: Sequence[TranscriptWord]) -> list[QAFlag]:
    items = output.get("flags") if isinstance(output, dict) else None
    lo, hi = chunk[0].start, chunk[-1].end
    out: list[QAFlag] = []
    for item in items if isinstance(items, list) else []:
        try:
            kind = str(item["kind"])
            start = min(max(float(item["start"]), lo), hi)
            end = min(max(float(item["end"]), start), hi)
        except (KeyError, TypeError, ValueError):
            continue
        if kind not in KINDS or end <= start:
            continue
        excerpt = " ".join(w.word for w in chunk if w.start < end and w.end > start)[:500]
        out.append(
            QAFlag(
                kind=kind,
                start=round(start, 3),
                end=round(end, 3),
                reason=str(item.get("reason", ""))[:500],
                excerpt=excerpt,
            )
        )
    return out


def flag_transcript(words: Sequence[TranscriptWord], provider: TextProvider) -> list[QAFlag]:
    """Content flags for the whole transcript, ordered by start."""
    flags: list[QAFlag] = []
    for chunk in chunks(words):
        flags += _parse(provider.complete(SYSTEM, _prompt(chunk), schema=SCHEMA).output, chunk)
    return sorted(flags, key=lambda f: (f.start, f.end))
