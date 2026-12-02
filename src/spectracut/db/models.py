# SPDX-License-Identifier: AGPL-3.0-or-later
"""SQLModel tables and API schemas (spike § Data model)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any

from pydantic import field_validator, model_validator
from sqlalchemy import Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class ProjectFormat(StrEnum):
    long = "long"
    short = "short"
    vlog = "vlog"


def _now() -> datetime:
    return datetime.now(UTC)


class ProjectBase(SQLModel):
    title: str = Field(min_length=1, max_length=200)
    format: ProjectFormat = ProjectFormat.long
    target_publish_date: date | None = None


class Project(ProjectBase, table=True):
    """One video."""

    id: int | None = Field(default=None, primary_key=True)
    slug: str = Field(index=True, unique=True, max_length=220)
    status: str = Field(default="draft", max_length=32)
    created_at: datetime = Field(default_factory=_now)


class ProjectCreate(ProjectBase):
    pass


class ProjectRead(ProjectBase):
    id: int
    slug: str
    status: str
    created_at: datetime


class ScriptVersion(SQLModel, table=True):
    """One saved version of a project's script markdown (spike § Data model: versioned script)."""

    __table_args__ = (UniqueConstraint("project_id", "version"),)

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    version: int
    source: str = Field(sa_type=Text)
    locked_at: datetime | None = None
    created_at: datetime = Field(default_factory=_now)


class ScriptPut(SQLModel):
    source: str = Field(max_length=500_000)


class ScriptVersionRead(SQLModel):
    id: int
    project_id: int
    version: int
    source: str
    locked_at: datetime | None
    created_at: datetime


# --- Teleprompter take marks (spike § Route/API map: /api/prompter/:project) --------------------


class TakeMarkKind(StrEnum):
    retake = "retake"


class TakeMark(SQLModel, table=True):
    """A marker pressed on the teleprompter while recording; points back to a locked script line.

    `marked_at` is the device's wall clock so the best-take cut (#11) can match it to footage time;
    `offset_ms` is the time since the reader pressed start.
    """

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    script_version_id: int = Field(foreign_key="scriptversion.id", index=True)
    kind: str = Field(default=TakeMarkKind.retake.value, max_length=16)
    beat_slug: str = Field(max_length=64)
    line_no: int
    marked_at: datetime
    offset_ms: int
    created_at: datetime = Field(default_factory=_now)


class TakeMarkCreate(SQLModel):
    kind: TakeMarkKind = TakeMarkKind.retake
    script_version: int = Field(ge=1, description="version number of the locked script read")
    beat_slug: str = Field(min_length=1, max_length=64)
    line_no: int = Field(ge=1)
    marked_at: datetime
    offset_ms: int = Field(ge=0)

    @field_validator("marked_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("marked_at needs a timezone (send an ISO 8601 timestamp with Z)")
        return value


class TakeMarkRead(SQLModel):
    id: int
    project_id: int
    script_version_id: int
    script_version: int
    kind: str
    beat_slug: str
    line_no: int
    marked_at: datetime
    offset_ms: int
    created_at: datetime


# --- Render workers and jobs (spike § Runtime topology) ---------------------------------------


class WorkerHeartbeat(SQLModel):
    """What a worker agent reports every few seconds."""

    name: str = Field(min_length=1, max_length=64)
    host: str = Field(default="", max_length=128)
    gpu_model: str = Field(default="", max_length=128)
    vram_total_mb: int = Field(default=0, ge=0)
    vram_free_mb: int = Field(default=0, ge=0)
    utilization_pct: int = Field(default=0, ge=0, le=100)
    temperature_c: int = 0
    capabilities: list[str] = Field(default_factory=list)
    yielding: bool = False
    busy: bool = False


class Worker(SQLModel, table=True):
    """The latest heartbeat of one render worker (one card, or a CPU-only fallback)."""

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True, max_length=64)
    host: str = Field(default="", max_length=128)
    gpu_model: str = Field(default="", max_length=128)
    vram_total_mb: int = 0
    vram_free_mb: int = 0
    utilization_pct: int = 0
    temperature_c: int = 0
    capabilities: str = Field(default="", max_length=256)
    yielding: bool = False
    busy: bool = False
    last_heartbeat: datetime = Field(default_factory=_now)


class WorkerRead(SQLModel):
    name: str
    host: str
    gpu_model: str
    vram_total_mb: int
    vram_free_mb: int
    utilization_pct: int
    temperature_c: int
    capabilities: list[str]
    yielding: bool
    busy: bool
    last_heartbeat: datetime


class RenderJob(SQLModel, table=True):
    """A unit of GPU (or CPU fallback) work, pulled by a worker."""

    id: int | None = Field(default=None, primary_key=True)
    kind: str = Field(max_length=32)
    status: str = Field(default="queued", index=True, max_length=16)
    min_vram_mb: int = 0
    required_caps: str = Field(default="", max_length=256)
    payload: str = "{}"
    worker: str | None = Field(default=None, index=True, max_length=64)
    claimed_at: datetime | None = None
    attempts: int = 0
    outputs: str = "{}"
    created_at: datetime = Field(default_factory=_now)


class RenderJobRead(SQLModel):
    id: int
    kind: str
    status: str
    min_vram_mb: int
    required_caps: list[str]
    payload: dict[str, Any]
    worker: str | None
    attempts: int
    outputs: dict[str, Any]


class JobComplete(SQLModel):
    worker: str = Field(min_length=1, max_length=64)
    ok: bool
    outputs: dict[str, Any] = Field(default_factory=dict)


# --- Assets (spike § Data model; footage stays on the capture PC) -------------------------------


class AssetKind(StrEnum):
    camera = "camera"
    screen = "screen"
    broll = "broll"
    audio = "audio"
    music = "music"


SHA256_HEX = re.compile(r"[0-9a-f]{64}")
VIDEO_KINDS = frozenset({AssetKind.camera, AssetKind.screen, AssetKind.broll})
TRANSCRIBE_KINDS = frozenset({AssetKind.camera, AssetKind.screen})


class Asset(SQLModel, table=True):
    """A source file on the capture PC. Only its metadata and its proxy reach the dev server."""

    __table_args__ = (UniqueConstraint("host", "path", name="uq_asset_host_path"),)

    id: int | None = Field(default=None, primary_key=True)
    host: str = Field(default="", max_length=128)
    path: str = Field(index=True, max_length=1024)
    checksum: str = Field(index=True, unique=True, max_length=64)
    size_bytes: int = 0
    kind: str = Field(max_length=16)
    duration_s: float = 0.0
    proxy_path: str | None = Field(default=None, max_length=1024)
    proxy_job_id: int | None = None
    transcript_id: int | None = None
    transcript_job_id: int | None = None
    # Where the media came from: a local capture folder, or a YouTube VOD (whole or one span).
    source: str = Field(default="local", max_length=16)
    vod_id: str | None = Field(default=None, index=True, max_length=32)
    span_start_s: float | None = None
    span_end_s: float | None = None
    no_audio: bool = False
    created_at: datetime = Field(default_factory=_now)


class AssetSource(StrEnum):
    local = "local"
    youtube = "youtube"


class AssetManifestEntry(SQLModel):
    """One stable, checksummed file the watcher found."""

    path: str = Field(min_length=1, max_length=1024)
    host: str = Field(default="", max_length=128)
    checksum: str = Field(min_length=64, max_length=64)
    size_bytes: int = Field(ge=0)
    kind: AssetKind
    duration_s: float = Field(default=0.0, ge=0)

    @field_validator("checksum")
    @classmethod
    def _sha256_hex(cls, v: str) -> str:
        if not SHA256_HEX.fullmatch(v):
            raise ValueError("checksum must be a lowercase sha256 hex digest")
        return v


class AssetManifest(SQLModel):
    entries: list[AssetManifestEntry] = Field(default_factory=list, max_length=1000)


class AssetRead(SQLModel):
    id: int
    host: str
    path: str
    checksum: str
    size_bytes: int
    kind: AssetKind
    duration_s: float
    proxy_path: str | None
    proxy_job_id: int | None
    transcript_id: int | None = None
    transcript_job_id: int | None = None
    source: AssetSource = AssetSource.local
    vod_id: str | None = None
    span_start_s: float | None = None
    span_end_s: float | None = None
    no_audio: bool = False
    created_at: datetime


# --- YouTube channel source (spike § Sources: VOD list, audio first, on-demand sections) --------


class VodStatus(StrEnum):
    listed = "listed"
    queued = "queued"
    ok = "ok"
    no_audio = "no_audio"
    unavailable = "unavailable"
    bot_walled = "bot_walled"
    rate_limited = "rate_limited"
    failed = "failed"


class YoutubeVod(SQLModel, table=True):
    """One VOD or live stream of an allowed channel. Metadata only: media stays on workers."""

    __tablename__ = "youtube_vod"

    id: int | None = Field(default=None, primary_key=True)
    vod_id: str = Field(index=True, unique=True, max_length=32)
    channel_id: str = Field(index=True, max_length=64)
    title: str = Field(default="", max_length=512)
    published_at: datetime | None = None
    duration_s: float = 0.0
    live_status: str = Field(default="", max_length=32)
    status: str = Field(default=VodStatus.listed.value, index=True, max_length=16)
    no_audio: bool = False
    error: str | None = Field(default=None, max_length=1024)
    fetch_attempts: int = 0
    audio_asset_id: int | None = None
    audio_job_id: int | None = None
    updated_at: datetime = Field(default_factory=_now)


class YoutubeVodRead(SQLModel):
    id: int
    vod_id: str
    channel_id: str
    title: str
    published_at: datetime | None
    duration_s: float
    live_status: str
    status: VodStatus
    no_audio: bool
    error: str | None
    fetch_attempts: int
    audio_asset_id: int | None
    audio_job_id: int | None


class SectionRequest(SQLModel):
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)

    @model_validator(mode="after")
    def _span(self) -> SectionRequest:
        if self.end_s <= self.start_s:
            raise ValueError("end_s must be after start_s")
        if self.end_s - self.start_s > 600:
            raise ValueError("a section is at most 600 s")
        return self


# --- Transcripts (spike § Stack: WhisperX word timestamps, faster-whisper fallback) ------------

MAX_TRANSCRIPT_WORDS = 200_000


class Transcript(SQLModel, table=True):
    """Word-timed speech of one Asset; the words are a JSON array of TranscriptWord."""

    id: int | None = Field(default=None, primary_key=True)
    asset_id: int = Field(index=True)
    engine: str = Field(default="", max_length=32)
    model: str = Field(default="", max_length=64)
    device: str = Field(default="", max_length=16)
    language: str = Field(default="", max_length=16)
    text: str = ""
    words: str = "[]"
    word_count: int = 0
    created_at: datetime = Field(default_factory=_now)


class TranscriptWord(SQLModel):
    """One spoken word: seconds from the start of the asset, and the engine's confidence."""

    word: str = Field(min_length=1, max_length=256)
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _end_after_start(self) -> TranscriptWord:
        if self.end < self.start:
            raise ValueError("word end must not be before its start")
        return self


class TranscriptUpload(SQLModel):
    """What the transcribe job writes and the worker uploads."""

    engine: str = Field(min_length=1, max_length=32)
    model: str = Field(default="", max_length=64)
    device: str = Field(default="", max_length=16)
    language: str = Field(default="", max_length=16)
    words: list[TranscriptWord] = Field(default_factory=list, max_length=MAX_TRANSCRIPT_WORDS)


class TranscriptRead(SQLModel):
    id: int
    asset_id: int
    engine: str
    model: str
    device: str
    language: str
    text: str
    words: list[TranscriptWord]
    created_at: datetime


class AssetDetail(AssetRead):
    """The asset view: the asset plus its transcript once the transcribe job is done."""

    transcript: TranscriptRead | None = None


# --- Renders (spike § Runtime topology: final renders split across free GPUs) ------------------

MAX_OTIO_CHARS = 20_000_000


class Render(SQLModel, table=True):
    """One final render of an Edit for a project: segment jobs, a concat job, a preview proxy.

    ``target_path`` is the requested output on the capture PC. ``output_path`` is set once the
    concat job has written it there. ``preview_path`` is the proxy on the dev server.
    """

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    status: str = Field(default="queued", max_length=16)
    otio: str = Field(sa_type=Text)
    fps_num: int
    fps_den: int = 1
    frames: int
    segments: int = 1
    job_ids: str = "[]"
    concat_job_id: int | None = None
    preview_job_id: int | None = None
    target_path: str = Field(max_length=1024)
    output_path: str | None = Field(default=None, max_length=1024)
    preview_path: str | None = Field(default=None, max_length=1024)
    error: str | None = Field(default=None, max_length=2000)
    created_at: datetime = Field(default_factory=_now)
    # Pre-publish media QA (spike § Design system and quality gates): pending|passed|failed|error.
    qa_job_id: int | None = None
    qa_status: str | None = Field(default=None, max_length=16)
    qa_report: str | None = Field(default=None, sa_type=Text)


class QAInterval(SQLModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    duration: float = Field(ge=0)


class QALoudness(SQLModel):
    integrated: float  # LUFS
    true_peak: float  # dBTP


class QAReport(SQLModel):
    """Media QA of a final render: black, frozen and silent spans, loudness, and the verdict."""

    passed: bool
    black: list[QAInterval] = Field(default_factory=list, max_length=10_000)
    frozen: list[QAInterval] = Field(default_factory=list, max_length=10_000)
    silence: list[QAInterval] = Field(default_factory=list, max_length=10_000)
    loudness: QALoudness | None = None
    issues: list[str] = Field(default_factory=list, max_length=10_000)


class RenderCreate(SQLModel):
    otio: str = Field(min_length=2, max_length=MAX_OTIO_CHARS)
    output_path: str = Field(min_length=1, max_length=1000)

    @field_validator("output_path")
    @classmethod
    def _absolute_mp4(cls, value: str) -> str:
        absolute = re.match(r"^(?:[A-Za-z]:[\\/]|\\\\|/)", value) is not None
        if not absolute or not value.lower().endswith(".mp4"):
            raise ValueError("output_path must be an absolute .mp4 path on the capture PC")
        return value


class RenderRead(SQLModel):
    id: int
    project_id: int
    status: str
    frames: int
    fps: float
    segments: int
    target_path: str
    output_path: str | None
    preview_path: str | None
    error: str | None
    created_at: datetime
    qa_status: str | None = None
    qa: QAReport | None = None


# --- Publishing behind approval (spike § Guardrails, § Security: approval records) -------------


class PublicationStatus(StrEnum):
    draft = "draft"
    approved = "approved"
    scheduled = "scheduled"
    live = "live"
    failed = "failed"


class Publication(SQLModel, table=True):
    """One upload of a render to one platform; ``payload`` is the exact JSON that gets sent.

    ``payload_hash`` is the sha256 of the canonical payload. The adapter refuses to run unless an
    Approval row carries that same hash.
    """

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    render_id: int = Field(foreign_key="render.id", index=True)
    platform: str = Field(default="youtube", max_length=16)
    status: str = Field(default=PublicationStatus.draft.value, index=True, max_length=16)
    payload: str = Field(sa_type=Text)
    payload_hash: str = Field(max_length=64)
    remote_id: str | None = Field(default=None, max_length=128)
    publish_at: datetime | None = None
    error: str | None = Field(default=None, max_length=2000)
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class Approval(SQLModel, table=True):
    """A recorded human approval: who, when and the exact payload hash they approved."""

    id: int | None = Field(default=None, primary_key=True)
    publication_id: int = Field(foreign_key="publication.id", index=True)
    approved_by: str = Field(max_length=64)
    approved_at: datetime = Field(default_factory=_now)
    payload_hash: str = Field(max_length=64)
    action: str = Field(default="publish", max_length=16)


class AffiliateLink(SQLModel):
    label: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=9, max_length=2000)

    @field_validator("url")
    @classmethod
    def _https(cls, value: str) -> str:
        if not value.startswith("https://") or any(c.isspace() for c in value):
            raise ValueError("affiliate links must be https:// URLs")
        return value


MAX_TAG_CHARS = 500


def _check_tags(tags: list[str] | None) -> list[str] | None:
    if tags is None:
        return None
    cleaned = [t.strip() for t in tags if t.strip()]
    if sum(len(t) for t in cleaned) + max(0, len(cleaned) - 1) > MAX_TAG_CHARS:
        raise ValueError(f"tags may total at most {MAX_TAG_CHARS} characters")
    return cleaned


def _check_aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise ValueError("publish_at needs a timezone (send an ISO 8601 timestamp with Z)")
    return value


class PublicationFields(SQLModel):
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=100)
    thumbnail_path: str | None = Field(default=None, max_length=1024)
    publish_at: datetime | None = None
    paid_promotion: bool = False
    sponsor: str | None = Field(default=None, max_length=200)
    affiliate_links: list[AffiliateLink] = Field(default_factory=list, max_length=20)


class PublicationCreate(PublicationFields):
    render_id: int

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str]) -> list[str]:
        return _check_tags(value) or []

    @field_validator("publish_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        return _check_aware(value)


class PublicationUpdate(SQLModel):
    """Fields to change on a draft; omitted fields keep their value."""

    title: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = Field(default=None, max_length=100)
    thumbnail_path: str | None = Field(default=None, max_length=1024)
    publish_at: datetime | None = None
    paid_promotion: bool | None = None
    sponsor: str | None = Field(default=None, max_length=200)
    affiliate_links: list[AffiliateLink] | None = Field(default=None, max_length=20)

    @field_validator("tags")
    @classmethod
    def _tags(cls, value: list[str] | None) -> list[str] | None:
        return _check_tags(value)

    @field_validator("publish_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        return _check_aware(value)


class ApprovalCreate(SQLModel):
    approved_by: str = Field(min_length=1, max_length=64)
    payload_hash: str = Field(min_length=64, max_length=64)

    @field_validator("payload_hash")
    @classmethod
    def _sha256_hex(cls, v: str) -> str:
        if not SHA256_HEX.fullmatch(v):
            raise ValueError("payload_hash must be a lowercase sha256 hex digest")
        return v


class ApprovalRead(SQLModel):
    id: int
    approved_by: str
    approved_at: datetime
    payload_hash: str
    action: str


class FieldDiff(SQLModel):
    field: str
    before: Any = None
    after: Any = None


class PublicationRead(SQLModel):
    id: int
    project_id: int
    render_id: int
    platform: str
    status: str
    payload: dict[str, Any]
    payload_hash: str
    remote_id: str | None
    publish_at: datetime | None
    error: str | None
    created_at: datetime
    updated_at: datetime
    approvals: list[ApprovalRead] = Field(default_factory=list)
    diff: list[FieldDiff] = Field(default_factory=list)
    preview_url: str | None = None
