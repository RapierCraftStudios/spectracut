# SPDX-License-Identifier: AGPL-3.0-or-later
"""Gameplay audio events: AudioSet tagger windows -> event spans and action density (#457).

The audio_events worker job (host/spectracut_host/worker/jobs/audio_events.py) runs where the
footage is and uploads one JSON document per asset: 1 s windows with a 0.5 s hop, each with the
tagger scores below, short-term RMS loudness in dBFS and, on laughter windows, a speaker id from
ECAPA clustering (spectracut.ingest.voice.cluster_windows). Only that JSON reaches the server,
after the free-disk floor check.

This module is plain Python (no numpy). It turns the windows into spans:

- laughter, gunfire, explosion, scream, music: windows at or above the kind's threshold, merged
  across gaps up to MERGE_GAP_S; a laughter span also counts how many people laugh (distinct
  speakers in its windows, or CROWD_LAUGHERS when the crowd class fires with it);
- loudness_jump: RMS at least LOUDNESS_JUMP_DB over the median of the trailing BASELINE_S;
- silence: RMS drops at least SILENCE_DROP_DB under that baseline to below SILENCE_DB.

Action density is the share of each bucket covered by gunfire or explosion.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from spectracut.db.models import (
    Asset,
    AudioEventFeatures,
    AudioEventSpanRead,
    AudioEventsUpload,
    RenderJob,
)
from spectracut.ingest import proxy
from spectracut.ingest.transcript import check_free_floor
from spectracut.render import queue
from spectracut.render.queue import JobKind, JobStatus

WINDOW_S = 1.0
HOP_S = 0.5
# Score keys the job writes per window (each the max over its AudioSet labels).
SCORE_KEYS = ("laughter", "crowd", "gunshot", "explosion", "scream", "music", "speech")
# Span kind -> (score key, threshold).
THRESHOLDS: dict[str, tuple[str, float]] = {
    "laughter": ("laughter", 0.3),
    "gunfire": ("gunshot", 0.3),
    "explosion": ("explosion", 0.3),
    "scream": ("scream", 0.3),
    "music": ("music", 0.4),
}
LAUGHTER_THRESHOLD = THRESHOLDS["laughter"][1]
ACTION_KINDS = ("gunfire", "explosion")
MERGE_GAP_S = 1.0  # windows closer than this are one span
MIN_SPAN_S = 1.0
LOUDNESS_JUMP_DB = 12.0
SILENCE_DB = -50.0
SILENCE_DROP_DB = 20.0
BASELINE_S = 5.0
MIN_BASELINE_WINDOWS = 2
CROWD_THRESHOLD = 0.3
CROWD_LAUGHERS = 3  # AudioSet has no crowd-laughter leaf: laughter with Crowd counts as 3+
DENSITY_BUCKET_S = 10.0

AUDIO_EVENTS_CONTENT_TYPE = "application/json"
AUDIO_EVENTS_MIN_VRAM_MB = 1024
MAX_AUDIO_EVENTS_UPLOAD_BYTES = 32 * 1024 * 1024

Window = Mapping[str, Any]


@dataclass
class EventSpan:
    kind: str
    start: float
    end: float
    peak: float
    laughers: int | None = None

    def to_read(self) -> AudioEventSpanRead:
        return AudioEventSpanRead(
            kind=self.kind,
            start=round(self.start, 3),
            end=round(self.end, 3),
            peak=round(self.peak, 3),
            laughers=self.laughers,
        )


def window_bounds(
    duration_s: float, window_s: float = WINDOW_S, hop_s: float = HOP_S
) -> list[tuple[float, float]]:
    """(start, end) of each tagger window over duration_s; the last one may be shorter."""
    out: list[tuple[float, float]] = []
    n = 0
    while n * hop_s < duration_s:
        start = round(n * hop_s, 3)
        out.append((start, round(min(start + window_s, duration_s), 3)))
        n += 1
    return out


def window_score(window: Window, key: str) -> float:
    return float((window.get("scores") or {}).get(key, 0.0))


def _merge(
    hits: Iterable[tuple[float, float, float]], gap_s: float, min_s: float
) -> list[tuple[float, float, float]]:
    """Merge (start, end, value) hits closer than gap_s; keep spans at least min_s long."""
    spans: list[list[float]] = []
    for start, end, value in sorted(hits):
        if spans and start <= spans[-1][1] + gap_s:
            spans[-1][1] = max(spans[-1][1], end)
            spans[-1][2] = max(spans[-1][2], value)
        else:
            spans.append([start, end, value])
    return [(s, e, v) for s, e, v in spans if e - s >= min_s]


def laughers(span: EventSpan, windows: Sequence[Window]) -> int:
    """How many people laugh in span: distinct speakers, or the crowd floor; at least one."""
    inside = [
        w
        for w in windows
        if float(w["start"]) < span.end
        and float(w["end"]) > span.start
        and window_score(w, "laughter") >= LAUGHTER_THRESHOLD
    ]
    speakers = {int(w["speaker"]) for w in inside if w.get("speaker") is not None}
    crowd = max((window_score(w, "crowd") for w in inside), default=0.0)
    return max(len(speakers), CROWD_LAUGHERS if crowd >= CROWD_THRESHOLD else 0, 1)


def event_spans(
    windows: Sequence[Window], gap_s: float = MERGE_GAP_S, min_s: float = MIN_SPAN_S
) -> list[EventSpan]:
    """Laughter, gunfire, explosion, scream and music spans; laughter spans count laughers."""
    out: list[EventSpan] = []
    for kind, (key, threshold) in THRESHOLDS.items():
        hits = [
            (float(w["start"]), float(w["end"]), window_score(w, key))
            for w in windows
            if window_score(w, key) >= threshold
        ]
        for start, end, peak in _merge(hits, gap_s, min_s):
            span = EventSpan(kind, start, end, peak)
            if kind == "laughter":
                span.laughers = laughers(span, windows)
            out.append(span)
    return sorted(out, key=lambda s: (s.start, s.kind))


def loudness_spans(
    windows: Sequence[Window], gap_s: float = MERGE_GAP_S, baseline_s: float = BASELINE_S
) -> list[EventSpan]:
    """Sudden loudness jumps and abrupt silences against the trailing baseline median."""
    ordered = sorted(windows, key=lambda w: float(w["start"]))
    jumps: list[tuple[float, float, float]] = []
    drops: list[tuple[float, float, float]] = []
    for i, w in enumerate(ordered):
        start = float(w["start"])
        trail = [
            float(p.get("rms_db", -120.0))
            for p in ordered[:i]
            if start - baseline_s <= float(p["start"]) < start
        ]
        if len(trail) < MIN_BASELINE_WINDOWS:
            continue
        base = statistics.median(trail)
        level = float(w.get("rms_db", -120.0))
        if level - base >= LOUDNESS_JUMP_DB:
            jumps.append((start, float(w["end"]), level - base))
        elif level <= SILENCE_DB and base - level >= SILENCE_DROP_DB:
            drops.append((start, float(w["end"]), base - level))
    out = [EventSpan("loudness_jump", s, e, v) for s, e, v in _merge(jumps, gap_s, 0.0)]
    out += [EventSpan("silence", s, e, v) for s, e, v in _merge(drops, gap_s, 0.0)]
    return sorted(out, key=lambda s: s.start)


def all_spans(windows: Sequence[Window]) -> list[EventSpan]:
    return sorted(event_spans(windows) + loudness_spans(windows), key=lambda s: (s.start, s.kind))


def action_density(
    spans: Iterable[EventSpan], duration_s: float, bucket_s: float = DENSITY_BUCKET_S
) -> list[float]:
    """Per bucket of bucket_s, the share of its time covered by gunfire or explosion."""
    action = _merge(
        ((s.start, s.end, 0.0) for s in spans if s.kind in ACTION_KINDS), gap_s=0.0, min_s=0.0
    )
    out: list[float] = []
    n = 0
    while n * bucket_s < duration_s:
        lo, hi = n * bucket_s, min((n + 1) * bucket_s, duration_s)
        covered = sum(max(0.0, min(e, hi) - max(s, lo)) for s, e, _ in action)
        out.append(round(covered / (hi - lo), 4))
        n += 1
    return out


# --- queue and storage ------------------------------------------------------------------------


def upload_path(project_id: int, asset_id: int) -> str:
    return f"/api/projects/{project_id}/assets/{asset_id}/audio-events"


def audioEventsOutput_name(asset_id: int) -> str:
    return f"sc-audio-events-{asset_id}.json"


def enqueue_audio_events(session: Session, asset: Asset, priority: int = 0) -> int:
    """Queue an audio_events job (cuda cap) where the footage is. The picker chooses the worker."""
    assert asset.id is not None
    payload = {
        "asset_id": asset.id,
        "input": asset.path,
        "output": audioEventsOutput_name(asset.id),
        "upload": upload_path(asset.project_id, asset.id),
        "content_type": AUDIO_EVENTS_CONTENT_TYPE,
    }
    job = queue.enqueue(
        session,
        JobKind.audio_events,
        payload,
        min_vram_mb=AUDIO_EVENTS_MIN_VRAM_MB,
        priority=priority,
    )
    assert job.id is not None
    return job.id


def _pending_asset_ids(session: Session) -> set[int]:
    jobs = session.exec(
        select(RenderJob).where(
            RenderJob.kind == JobKind.audio_events.value,
            col(RenderJob.status).in_([JobStatus.queued.value, JobStatus.claimed.value]),
        )
    ).all()
    return {int(json.loads(j.payload).get("asset_id", -1)) for j in jobs}


def queue_audio_events(session: Session) -> int:
    """Queue a job for each asset with neither stored features nor a pending job."""
    done = set(session.exec(select(AudioEventFeatures.asset_id)).all())
    pending = _pending_asset_ids(session)
    queued = 0
    for asset in session.exec(select(Asset)).all():
        if asset.id is None or asset.id in done or asset.id in pending:
            continue
        enqueue_audio_events(session, asset)
        queued += 1
    return queued


def store_audio_events(
    session: Session,
    asset: Asset,
    upload: AudioEventsUpload,
    size_bytes: int,
    budget: proxy.ProxyBudget | None = None,
) -> AudioEventFeatures:
    """Replace the asset's features with the upload, after the free-disk floor check."""
    assert asset.id is not None
    check_free_floor(size_bytes, budget)
    old = session.exec(
        select(AudioEventFeatures).where(AudioEventFeatures.asset_id == asset.id)
    ).first()
    if old is not None:
        session.delete(old)
        session.flush()
    row = AudioEventFeatures(
        asset_id=asset.id,
        tagger=upload.tagger,
        window_s=upload.window_s,
        hop_s=upload.hop_s,
        duration_s=upload.duration_s,
        window_count=len(upload.windows),
        windows=json.dumps([w.model_dump() for w in upload.windows]),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def windows_of(row: AudioEventFeatures) -> list[dict[str, Any]]:
    return list(json.loads(row.windows))


def spans_of(session: Session, asset_id: int) -> list[AudioEventSpanRead] | None:
    """The asset's event spans, or None when it has no stored features."""
    row = session.exec(
        select(AudioEventFeatures).where(AudioEventFeatures.asset_id == asset_id)
    ).first()
    if row is None:
        return None
    return [s.to_read() for s in all_spans(windows_of(row))]
