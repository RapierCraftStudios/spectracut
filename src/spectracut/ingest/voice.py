# SPDX-License-Identifier: AGPL-3.0-or-later
"""Voice profiles: who is speaking, word by word (issue #410).

Gameplay audio mixes the host with squadmates over radio, and WhisperX gives words but no
reliable speaker identity. The embed job (host/spectracut_host/worker/jobs/embed.py) runs ECAPA
over 1.5 s windows with a 0.75 s hop where the footage is, so audio never reaches the dev server.

1. clusters mode: per video, the windows are grouped into speakers; each speaker's centroid, talk
   time and a few short by-ear samples are uploaded (``store_clusters``).
2. Discovery links the per-video speakers across videos and proposes the voice present in the most
   videos, then with the most talk time (``discover``, ``refresh_proposal``).
3. The owner listens and confirms; only then is the profile frozen (``freeze``). A frozen
   embedding never changes.
4. score mode: every transcript word gets its similarity to the frozen voice (``store_scores``),
   and ``label_words`` sets ``speaker`` and ``quote_grade`` from the profile's cut-offs. A new
   validated cut-off relabels every transcript from the stored similarities (``relabel_all``).

Everything here is plain Python so the API server needs no numpy or torch.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlmodel import Session, col, select

from spectracut.db.legacy import setting
from spectracut.db.models import (
    Asset,
    RenderJob,
    Transcript,
    TranscriptWord,
    VoiceCluster,
    VoiceClusterUpload,
    VoiceProfile,
    VoiceProfileRead,
    VoiceSampleRead,
    VoiceScoreUpload,
    VoiceStatus,
)
from spectracut.ingest import proxy
from spectracut.ingest.transcript import check_free_floor
from spectracut.render import queue
from spectracut.render.queue import JobKind, JobStatus

WINDOW_S = 1.5
HOP_S = 0.75
SPEECH_GAP_S = 0.5  # words closer than this are one speech span
CLUSTER_THRESHOLD = 0.6  # cosine: same speaker inside one video
LINK_THRESHOLD = 0.6  # cosine: same speaker across videos
MIN_CLUSTER_TALK_S = 3.0  # shorter per-video speakers are noise for discovery
SAMPLES_PER_CLUSTER = 3
DEFAULT_CUTOFF = 0.32  # prototype (2026-12-01): P ~0.89, R ~0.82; unvalidated until accepted
QUOTE_CUTOFF = 0.55  # prototype: lines at 0.55 or above were 8 of 8 the host
OTHER = "other"
EMBED_MIN_VRAM_MB = 2048
VOICE_CONTENT_TYPE = "application/json"
VOICE_DIR_ENV = "VOICE_DIR"
DEFAULT_VOICE_DIR = "./data/voice"
MAX_VOICE_UPLOAD_BYTES = 16 * 1024 * 1024
MODES = ("clusters", "score", "clips")

Vector = list[float]
Span = tuple[float, float]


class VoiceError(ValueError):
    """A voice-profile action that the current state does not allow."""


# --- vectors -----------------------------------------------------------------------------------


def norm(v: Sequence[float]) -> float:
    return math.sqrt(sum(x * x for x in v))


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na, nb = norm(a), norm(b)
    if na == 0 or nb == 0 or len(a) != len(b):
        return 0.0
    return max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)))


def weighted_mean(vectors: Sequence[Sequence[float]], weights: Sequence[float]) -> Vector:
    if not vectors:
        return []
    total = sum(weights) or float(len(vectors))
    ws = weights if sum(weights) else [1.0] * len(vectors)
    dims = len(vectors[0])
    return [sum(v[i] * w for v, w in zip(vectors, ws, strict=True)) / total for i in range(dims)]


# --- windows -----------------------------------------------------------------------------------


def speech_spans(words: Iterable[Span], gap_s: float = SPEECH_GAP_S) -> list[Span]:
    """Merge word (start, end) pairs into speech spans; words closer than gap_s join."""
    spans: list[list[float]] = []
    for start, end in sorted(words):
        if spans and start - spans[-1][1] <= gap_s:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    return [(s, e) for s, e in spans]


def windows(spans: Iterable[Span], window_s: float = WINDOW_S, hop_s: float = HOP_S) -> list[Span]:
    """1.5 s windows every 0.75 s over each speech span; a short span gets one centred window."""
    out: list[Span] = []
    for start, end in spans:
        if end - start <= window_s:
            mid = (start + end) / 2
            s = max(0.0, mid - window_s / 2)
            out.append((round(s, 3), round(s + window_s, 3)))
            continue
        t = start
        while t + window_s < end + hop_s / 2:
            out.append((round(t, 3), round(t + window_s, 3)))
            t += hop_s
    return out


# --- per-video clusters ------------------------------------------------------------------------


@dataclass
class LocalCluster:
    centroid: Vector
    members: list[int] = field(default_factory=list)

    @property
    def talk_s(self) -> float:
        return len(self.members) * HOP_S


def cluster_windows(
    embeddings: Sequence[Sequence[float]], threshold: float = CLUSTER_THRESHOLD
) -> list[LocalCluster]:
    """Greedy online clustering: each window joins the nearest centroid at or above threshold."""
    clusters: list[LocalCluster] = []
    for i, emb in enumerate(embeddings):
        best, best_sim = None, threshold
        for c in clusters:
            sim = cosine(emb, c.centroid)
            if sim >= best_sim:
                best, best_sim = c, sim
        if best is None:
            clusters.append(LocalCluster(centroid=list(emb), members=[i]))
            continue
        n = len(best.members)
        best.centroid = [(x * n + y) / (n + 1) for x, y in zip(best.centroid, emb, strict=True)]
        best.members.append(i)
    clusters.sort(key=lambda c: -len(c.members))
    return clusters


def cluster_summaries(
    wins: Sequence[Span],
    embeddings: Sequence[Sequence[float]],
    min_talk_s: float = MIN_CLUSTER_TALK_S,
    samples: int = SAMPLES_PER_CLUSTER,
) -> list[dict[str, Any]]:
    """Per-video speakers with talk time and the windows nearest each centroid as samples."""
    out: list[dict[str, Any]] = []
    for c in cluster_windows(embeddings):
        if c.talk_s < min_talk_s:
            continue
        ranked = sorted(c.members, key=lambda i: -cosine(embeddings[i], c.centroid))
        picks = sorted(ranked[:samples], key=lambda i: wins[i][0])
        out.append(
            {
                "centroid": c.centroid,
                "talk_s": c.talk_s,
                "windows": len(c.members),
                "samples": [{"start": wins[i][0], "end": wins[i][1]} for i in picks],
            }
        )
    return out


# --- discovery across videos -------------------------------------------------------------------


@dataclass
class VoiceGroup:
    """One voice across videos: the per-video clusters linked to it."""

    centroid: Vector
    cluster_ids: list[int] = field(default_factory=list)
    asset_ids: set[int] = field(default_factory=set)
    talk_s: float = 0.0


def discover(
    clusters: Sequence[tuple[int, int, Sequence[float], float]],
    threshold: float = LINK_THRESHOLD,
) -> list[VoiceGroup]:
    """Link (cluster_id, asset_id, centroid, talk_s) across videos into voices.

    Ranked by the number of videos the voice is in, then by its total talk time.
    """
    groups: list[VoiceGroup] = []
    for cid, asset_id, centroid, talk_s in sorted(clusters, key=lambda c: (-c[3], c[0])):
        best, best_sim = None, threshold
        for g in groups:
            sim = cosine(centroid, g.centroid)
            if sim >= best_sim:
                best, best_sim = g, sim
        if best is None:
            groups.append(VoiceGroup(list(centroid), [cid], {asset_id}, talk_s))
            continue
        best.centroid = weighted_mean([best.centroid, centroid], [best.talk_s, talk_s])
        best.cluster_ids.append(cid)
        best.asset_ids.add(asset_id)
        best.talk_s += talk_s
    groups.sort(key=lambda g: (-len(g.asset_ids), -g.talk_s, min(g.cluster_ids)))
    return groups


# --- per-word scores and labels ----------------------------------------------------------------


def word_similarities(
    words: Sequence[Span], wins: Sequence[Span], window_sims: Sequence[float]
) -> list[float | None]:
    """Each word's similarity: the mean over the windows that overlap it (None when none do)."""
    order = sorted(range(len(wins)), key=lambda i: wins[i][0])
    out: list[float | None] = []
    lo = 0
    for start, end in words:
        while lo < len(order) and wins[order[lo]][1] <= start:
            lo += 1
        sims = []
        for k in order[lo:]:
            ws, we = wins[k]
            if ws >= end:
                break
            if we > start:
                sims.append(window_sims[k])
        out.append(round(sum(sims) / len(sims), 4) if sims else None)
    return out


def label_word(word: TranscriptWord, profile: VoiceProfile) -> TranscriptWord:
    sim = word.similarity
    if sim is None:
        return word.model_copy(update={"speaker": None, "quote_grade": False})
    return word.model_copy(
        update={
            "speaker": profile.name if sim >= profile.cutoff else OTHER,
            "quote_grade": sim >= profile.quote_cutoff,
        }
    )


def label_words(words: Iterable[TranscriptWord], profile: VoiceProfile) -> list[TranscriptWord]:
    return [label_word(w, profile) for w in words]


# --- storage -----------------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def voice_dir() -> Path:
    return Path(setting(VOICE_DIR_ENV) or DEFAULT_VOICE_DIR)


def write_audio(name: str, b64: str, budget: proxy.ProxyBudget | None = None) -> str:
    """Decode a base64 opus snippet and write it under the voice dir, after the floor check."""
    try:
        data = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError) as e:
        raise VoiceError(f"audio is not base64: {e}") from None
    check_free_floor(len(data), budget)
    dest = voice_dir() / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return str(dest)


def words_of(row: Transcript) -> list[TranscriptWord]:
    return [TranscriptWord.model_validate(w) for w in json.loads(row.words)]


def _save_words(row: Transcript, words: Sequence[TranscriptWord]) -> None:
    row.words = json.dumps([w.model_dump() for w in words])


def frozen_profile(session: Session) -> VoiceProfile | None:
    return session.exec(
        select(VoiceProfile)
        .where(VoiceProfile.status == "frozen")
        .order_by(col(VoiceProfile.frozen_at).desc(), col(VoiceProfile.id).desc())
    ).first()


def proposed_profile(session: Session) -> VoiceProfile | None:
    return session.exec(
        select(VoiceProfile)
        .where(VoiceProfile.status == "proposed")
        .order_by(col(VoiceProfile.id).desc())
    ).first()


def embedding_of(profile: VoiceProfile) -> Vector:
    return [float(x) for x in json.loads(profile.embedding)]


def _pending_embed(session: Session) -> list[dict[str, Any]]:
    jobs = session.exec(
        select(RenderJob).where(
            RenderJob.kind == JobKind.embed.value,
            col(RenderJob.status).in_([JobStatus.queued.value, JobStatus.claimed.value]),
        )
    ).all()
    return [json.loads(j.payload) for j in jobs]


def output_name(mode: str, asset_id: int, profile_id: int | None = None) -> str:
    suffix = f"-{profile_id}" if profile_id is not None else ""
    return f"sc-voice-{mode}-{asset_id}{suffix}.json"


def enqueue_embed(
    session: Session,
    asset: Asset,
    mode: str,
    upload: str,
    extra: dict[str, Any] | None = None,
    profile_id: int | None = None,
) -> int:
    """Queue an embed job (cuda cap) where the footage is. The picker chooses the worker."""
    if mode not in MODES:
        raise VoiceError(f"unknown embed mode {mode!r}")
    assert asset.id is not None
    payload = {
        "asset_id": asset.id,
        "mode": mode,
        "input": asset.path,
        "output": output_name(mode, asset.id, profile_id),
        "upload": upload,
        "content_type": VOICE_CONTENT_TYPE,
        **(extra or {}),
    }
    job = queue.enqueue(session, JobKind.embed, payload, min_vram_mb=EMBED_MIN_VRAM_MB)
    assert job.id is not None
    return job.id


def _transcribed(session: Session) -> list[tuple[Asset, Transcript]]:
    out = []
    for asset in session.exec(select(Asset).where(col(Asset.transcript_id).is_not(None))).all():
        row = session.get(Transcript, asset.transcript_id)
        if row is not None and row.word_count:
            out.append((asset, row))
    return out


def clusters_upload_path(asset_id: int) -> str:
    return f"/api/voices/uploads/assets/{asset_id}/clusters"


def scores_upload_path(asset_id: int) -> str:
    return f"/api/voices/uploads/assets/{asset_id}/scores"


def queue_discovery(session: Session) -> int:
    """Queue a clusters-mode job for each transcribed asset not analysed nor already queued."""
    analysed = set(session.exec(select(VoiceCluster.asset_id)).all())
    pending = {(p.get("mode"), p.get("asset_id")) for p in _pending_embed(session)}
    queued = 0
    for asset, row in _transcribed(session):
        if asset.id in analysed or ("clusters", asset.id) in pending:
            continue
        spans = speech_spans((w.start, w.end) for w in words_of(row))
        enqueue_embed(
            session, asset, "clusters", clusters_upload_path(asset.id or 0), {"spans": spans}
        )
        queued += 1
    return queued


def store_clusters(
    session: Session,
    asset: Asset,
    upload: VoiceClusterUpload,
    size_bytes: int,
    budget: proxy.ProxyBudget | None = None,
) -> list[VoiceCluster]:
    """Replace the asset's per-video speakers with the upload, after the free-disk floor check."""
    assert asset.id is not None
    check_free_floor(size_bytes, budget)
    for old in session.exec(select(VoiceCluster).where(VoiceCluster.asset_id == asset.id)).all():
        session.delete(old)
    rows = []
    for c in upload.clusters:
        row = VoiceCluster(
            asset_id=asset.id,
            centroid=json.dumps(c.centroid),
            talk_s=c.talk_s,
            windows=c.windows,
        )
        session.add(row)
        session.flush()
        samples = []
        for n, s in enumerate(c.samples):
            path = write_audio(f"sample-{row.id}-{n}.ogg", s.audio, budget) if s.audio else None
            samples.append({"start": s.start, "end": s.end, "audio_path": path})
        row.samples = json.dumps(samples)
        rows.append(row)
    session.commit()
    refresh_proposal(session)
    return rows


def _rejected_cluster_ids(session: Session) -> set[int]:
    out: set[int] = set()
    for p in session.exec(select(VoiceProfile).where(VoiceProfile.status == "rejected")).all():
        out.update(json.loads(p.cluster_ids))
    return out


def refresh_proposal(session: Session) -> VoiceProfile | None:
    """Re-run discovery and update the proposal; nothing changes once a profile is frozen."""
    if frozen_profile(session) is not None:
        return None
    rejected = _rejected_cluster_ids(session)
    rows = [
        r
        for r in session.exec(select(VoiceCluster)).all()
        if r.id is not None and r.id not in rejected
    ]
    groups = discover([(r.id or 0, r.asset_id, json.loads(r.centroid), r.talk_s) for r in rows])
    proposal = proposed_profile(session)
    if not groups:
        if proposal is not None:
            session.delete(proposal)
            session.commit()
        return None
    top = groups[0]
    proposal = proposal or VoiceProfile()
    proposal.embedding = json.dumps(top.centroid)
    proposal.cluster_ids = json.dumps(sorted(top.cluster_ids))
    proposal.video_count = len(top.asset_ids)
    proposal.talk_s = round(top.talk_s, 2)
    session.add(proposal)
    session.commit()
    session.refresh(proposal)
    return proposal


def reject(session: Session, profile: VoiceProfile) -> VoiceProfile | None:
    """The owner heard the proposal and it is not the host: propose the next voice."""
    if profile.status != "proposed":
        raise VoiceError("only a proposed voice can be rejected")
    profile.status = "rejected"
    session.add(profile)
    session.commit()
    return refresh_proposal(session)


def freeze(session: Session, profile: VoiceProfile, confirmed_by: str, heard: bool) -> VoiceProfile:
    """Freeze the proposal once the owner confirmed it by ear; then score every transcript."""
    if profile.status != "proposed":
        raise VoiceError(f"profile {profile.id} is {profile.status}, not proposed")
    if not heard or not confirmed_by.strip():
        raise VoiceError("the owner must listen to the samples and confirm by name")
    if not embedding_of(profile):
        raise VoiceError("the proposal has no voiceprint yet")
    now = _now()
    profile.status = "frozen"
    profile.confirmed_by = confirmed_by.strip()
    profile.confirmed_at = now
    profile.frozen_at = now
    profile.cutoff = DEFAULT_CUTOFF
    profile.quote_cutoff = QUOTE_CUTOFF
    session.add(profile)
    session.commit()
    session.refresh(profile)
    for asset, _ in _transcribed(session):
        queue_score(session, asset, profile)
    return profile


def queue_score(session: Session, asset: Asset, profile: VoiceProfile) -> int:
    """Queue a score-mode job: the asset's word spans against the frozen voiceprint."""
    assert asset.id is not None and profile.id is not None
    row = session.get(Transcript, asset.transcript_id) if asset.transcript_id else None
    if row is None:
        raise VoiceError(f"asset {asset.id} has no transcript")
    extra = {
        "profile_id": profile.id,
        "profile": embedding_of(profile),
        "words": [[w.start, w.end] for w in words_of(row)],
    }
    return enqueue_embed(
        session, asset, "score", scores_upload_path(asset.id), extra, profile_id=profile.id
    )


def store_scores(
    session: Session,
    asset: Asset,
    upload: VoiceScoreUpload,
    size_bytes: int,
    budget: proxy.ProxyBudget | None = None,
) -> Transcript:
    """Store each word's similarity and label it with the profile's cut-offs."""
    profile = session.get(VoiceProfile, upload.profile_id)
    if profile is None or profile.status != "frozen":
        raise VoiceError(f"profile {upload.profile_id} is not a frozen voice profile")
    row = session.get(Transcript, asset.transcript_id) if asset.transcript_id else None
    if row is None:
        raise VoiceError(f"asset {asset.id} has no transcript")
    words = words_of(row)
    if len(upload.similarities) != len(words):
        raise VoiceError(
            f"{len(upload.similarities)} similarities for {len(words)} transcript words"
        )
    check_free_floor(size_bytes, budget)
    scored = [
        w.model_copy(update={"similarity": None if s is None else max(-1.0, min(1.0, s))})
        for w, s in zip(words, upload.similarities, strict=True)
    ]
    _save_words(row, label_words(scored, profile))
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def relabel_all(session: Session, profile: VoiceProfile) -> int:
    """Relabel every scored transcript from its stored similarities (after a cut-off change)."""
    count = 0
    for row in session.exec(select(Transcript)).all():
        words = words_of(row)
        if not any(w.similarity is not None for w in words):
            continue
        _save_words(row, label_words(words, profile))
        session.add(row)
        count += 1
    session.commit()
    return count


# --- views -------------------------------------------------------------------------------------


def samples_of(session: Session, profile: VoiceProfile, limit: int = 6) -> list[VoiceSampleRead]:
    """By-ear samples: the first sample of each linked cluster, one per video, then the rest."""
    ids = json.loads(profile.cluster_ids)
    rows = [r for r in (session.get(VoiceCluster, i) for i in ids) if r is not None]
    rows.sort(key=lambda r: -r.talk_s)
    out: list[VoiceSampleRead] = []
    for n in range(SAMPLES_PER_CLUSTER):
        for r in rows:
            samples = json.loads(r.samples)
            if n < len(samples) and samples[n].get("audio_path") and len(out) < limit:
                s = samples[n]
                out.append(
                    VoiceSampleRead(
                        cluster_id=r.id or 0,
                        index=n,
                        asset_id=r.asset_id,
                        start=s["start"],
                        end=s["end"],
                    )
                )
    return out


def profile_to_read(session: Session, profile: VoiceProfile) -> VoiceProfileRead:
    assert profile.id is not None
    return VoiceProfileRead(
        **profile.model_dump(exclude={"embedding", "cluster_ids"}),
        samples=samples_of(session, profile),
    )


def status(session: Session) -> VoiceStatus:
    profile = frozen_profile(session) or proposed_profile(session)
    analysed = set(session.exec(select(VoiceCluster.asset_id)).all())
    return VoiceStatus(
        profile=profile_to_read(session, profile) if profile is not None else None,
        transcribed_assets=len(_transcribed(session)),
        analysed_assets=len(analysed),
        pending_jobs=len(_pending_embed(session)),
    )


def sample_path(session: Session, cluster_id: int, index: int) -> Path | None:
    row = session.get(VoiceCluster, cluster_id)
    if row is None:
        return None
    samples = json.loads(row.samples)
    if not 0 <= index < len(samples) or not samples[index].get("audio_path"):
        return None
    path = Path(samples[index]["audio_path"])
    return path if path.is_file() else None
