# SPDX-License-Identifier: AGPL-3.0-or-later
"""SQLModel tables and API schemas (spike § Data model)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import (
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)
from sqlalchemy import Text, UniqueConstraint
from sqlmodel import Field, SQLModel


class ProjectFormat(StrEnum):
    long = "long"
    short = "short"
    vlog = "vlog"


def _now() -> datetime:
    return datetime.now(UTC)


class ProjectBase(SQLModel):
    """A content project: one brand workspace (spike § Content projects: the merged data model)."""

    name: str = Field(min_length=1, max_length=200)
    voice_guide: str = Field(default="", sa_type=Text)
    house_style: str = Field(default="", sa_type=Text)
    audience: str = Field(default="", sa_type=Text)
    # JSON documents kept as text, like ``Render.job_ids``.
    goals: str = Field(default="[]", sa_type=Text)
    platform_accounts: str = Field(default="{}", sa_type=Text)
    sources: str = Field(default="[]", sa_type=Text)


class ProjectCreate(ProjectBase):
    pass


class ProjectUpdate(SQLModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    voice_guide: str | None = None
    house_style: str | None = None
    audience: str | None = None
    goals: str | None = None
    platform_accounts: str | None = None
    sources: str | None = None


class ProjectRead(ProjectBase):
    id: int
    slug: str
    created_at: datetime


class Project(ProjectBase, table=True):
    """One brand workspace. Every Video sits under one; migration 0015 makes the default one."""

    id: int | None = Field(default=None, primary_key=True)
    slug: str = Field(index=True, unique=True, max_length=220)
    created_at: datetime = Field(default_factory=_now)


DEFAULT_PROJECT_SLUG = "default"
DEFAULT_PROJECT_NAME = "Default"


class VideoBase(SQLModel):
    title: str = Field(min_length=1, max_length=200)
    format: ProjectFormat = ProjectFormat.long
    target_publish_date: date | None = None


class Video(VideoBase, table=True):
    """One video under a workspace Project (was the video-level ``Project`` before 0015)."""

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    slug: str = Field(index=True, unique=True, max_length=220)
    status: str = Field(default="draft", max_length=32)
    created_at: datetime = Field(default_factory=_now)


class VideoCreate(VideoBase):
    pass


class VideoRead(VideoBase):
    id: int
    project_id: int
    slug: str
    status: str
    created_at: datetime


class ScriptVersion(SQLModel, table=True):
    """One saved version of a project's script markdown (spike § Data model: versioned script)."""

    __table_args__ = (UniqueConstraint("project_id", "version"),)

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="video.id", index=True)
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
    project_id: int = Field(foreign_key="video.id", index=True)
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
    # Higher runs first; 0 is the normal queue (post-stream fast clips raise it, #442).
    priority: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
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
    project_id: int = Field(foreign_key="project.id", index=True)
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
    project_id: int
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
    # Voice profiles (spectracut.ingest.voice): set once the word is scored against the host's
    # frozen voiceprint. speaker is the profile name or "other"; quote_grade marks words at or
    # above the profile's quote cut-off.
    speaker: str | None = Field(default=None, max_length=64)
    similarity: float | None = Field(default=None, ge=-1, le=1)
    quote_grade: bool = False

    @model_validator(mode="after")
    def _end_after_start(self) -> TranscriptWord:
        if self.end < self.start:
            raise ValueError("word end must not be before its start")
        return self

    @model_serializer(mode="wrap")
    def _omit_unscored(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """Unscored words keep the original four-field shape."""
        data: dict[str, Any] = handler(self)
        if data.get("speaker") is None:
            data.pop("speaker", None)
        if data.get("similarity") is None:
            data.pop("similarity", None)
        if not data.get("quote_grade"):
            data.pop("quote_grade", None)
        return data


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


# --- Voice profiles (issue #410: host voiceprint, per-word speaker labels, blind validation) -----

MAX_EMBEDDING_DIMS = 1024
MAX_VOICE_UPLOAD_CLUSTERS = 64
MAX_VOICE_SAMPLE_B64 = 400_000  # a few seconds of opus, base64


class VoiceProfile(SQLModel, table=True):
    """A voice the owner confirmed by ear (status frozen), or the current proposal.

    The embedding is the talk-time weighted mean of the linked per-video clusters. Once frozen it
    never changes; only the cut-off moves, after a blind validation the owner accepts.
    """

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(default="host", max_length=64)
    status: str = Field(default="proposed", max_length=16)  # proposed|frozen|rejected
    embedding: str = Field(default="[]", sa_type=Text)
    cluster_ids: str = Field(default="[]", sa_type=Text)
    video_count: int = 0
    talk_s: float = 0.0
    confirmed_by: str | None = Field(default=None, max_length=128)
    confirmed_at: datetime | None = None
    frozen_at: datetime | None = None
    cutoff: float = 0.32
    cutoff_validated: bool = False
    cutoff_accepted_by: str | None = Field(default=None, max_length=128)
    quote_cutoff: float = 0.55
    precision: float | None = None
    recall: float | None = None
    created_at: datetime = Field(default_factory=_now)


class VoiceCluster(SQLModel, table=True):
    """One speaker inside one video: centroid of its ECAPA windows, talk time, by-ear samples."""

    id: int | None = Field(default=None, primary_key=True)
    asset_id: int = Field(index=True)
    centroid: str = Field(default="[]", sa_type=Text)
    talk_s: float = 0.0
    windows: int = 0
    samples: str = Field(default="[]", sa_type=Text)  # [{"start", "end", "audio_path"}]
    created_at: datetime = Field(default_factory=_now)


class VoiceCheckClip(SQLModel, table=True):
    """One blind validation clip: a line drawn from a similarity stratum, and the owner's answer."""

    id: int | None = Field(default=None, primary_key=True)
    profile_id: int = Field(index=True)
    asset_id: int
    start: float
    end: float
    similarity: float
    stratum: int
    population: int  # lines in this stratum across the profile's transcripts
    audio_path: str | None = Field(default=None, max_length=1024)
    answer: str | None = Field(default=None, max_length=8)  # host|other|unsure
    answered_at: datetime | None = None
    created_at: datetime = Field(default_factory=_now)


class VoiceSampleIn(SQLModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    audio: str = Field(default="", max_length=MAX_VOICE_SAMPLE_B64)  # base64 opus


class VoiceClusterIn(SQLModel):
    centroid: list[float] = Field(min_length=1, max_length=MAX_EMBEDDING_DIMS)
    talk_s: float = Field(ge=0)
    windows: int = Field(ge=0)
    samples: list[VoiceSampleIn] = Field(default_factory=list, max_length=5)


class VoiceClusterUpload(SQLModel):
    """What the embed job writes in clusters mode for one asset."""

    embedder: str = Field(default="", max_length=64)
    clusters: list[VoiceClusterIn] = Field(
        default_factory=list, max_length=MAX_VOICE_UPLOAD_CLUSTERS
    )


class VoiceScoreUpload(SQLModel):
    """What the embed job writes in score mode: one similarity per transcript word, in order."""

    profile_id: int
    similarities: list[float | None] = Field(default_factory=list, max_length=MAX_TRANSCRIPT_WORDS)


class VoiceClipAudio(SQLModel):
    id: int
    audio: str = Field(min_length=1, max_length=MAX_VOICE_SAMPLE_B64)


class VoiceClipUpload(SQLModel):
    """What the embed job writes in clips mode: the blind clips' audio."""

    clips: list[VoiceClipAudio] = Field(default_factory=list, max_length=200)


class VoiceSampleRead(SQLModel):
    cluster_id: int
    index: int
    asset_id: int
    start: float
    end: float


class VoiceProfileRead(SQLModel):
    id: int
    name: str
    status: str
    video_count: int
    talk_s: float
    confirmed_by: str | None
    confirmed_at: datetime | None
    frozen_at: datetime | None
    cutoff: float
    cutoff_validated: bool
    cutoff_accepted_by: str | None
    quote_cutoff: float
    precision: float | None
    recall: float | None
    samples: list[VoiceSampleRead] = Field(default_factory=list)
    created_at: datetime


class VoiceStatus(SQLModel):
    """The voice-check page's view: the profile (frozen, else proposed) and discovery progress."""

    profile: VoiceProfileRead | None
    transcribed_assets: int
    analysed_assets: int
    pending_jobs: int


class VoiceConfirm(SQLModel):
    confirmed_by: str = Field(min_length=1, max_length=128)
    heard: bool


class VoiceCheckClipRead(SQLModel):
    """A blind clip: no similarity, no stratum."""

    id: int
    asset_id: int
    start: float
    end: float
    has_audio: bool
    answer: str | None


class VoiceCheckAnswer(SQLModel):
    answer: Literal["host", "other", "unsure"]


class VoiceCutoffPoint(SQLModel):
    cutoff: float
    precision: float | None
    recall: float | None
    f1: float | None


class VoiceReport(SQLModel):
    profile_id: int
    clips: int
    answered: int
    population: int
    points: list[VoiceCutoffPoint]
    suggested: VoiceCutoffPoint | None
    stored_cutoff: float
    cutoff_validated: bool


class VoiceCutoffAccept(SQLModel):
    cutoff: float = Field(ge=-1, le=1)
    accepted_by: str = Field(min_length=1, max_length=128)


# --- Renders (spike § Runtime topology: final renders split across free GPUs) ------------------

MAX_OTIO_CHARS = 20_000_000


class Render(SQLModel, table=True):
    """One final render of an Edit for a project: segment jobs, a concat job, a preview proxy.

    ``target_path`` is the requested output on the capture PC. ``output_path`` is set once the
    concat job has written it there. ``preview_path`` is the proxy on the dev server.
    """

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="video.id", index=True)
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


class QAMusicSpan(SQLModel):
    """A stretch of detected music (Content ID risk); ``source`` names the detector."""

    start: float = Field(ge=0)
    end: float = Field(ge=0)
    source: str = Field(default="caption", max_length=32)
    action: str = Field(default="flag", max_length=8)  # flag | mute


class QAFlag(SQLModel):
    """Something the owner should look at before approving: music, personal info, off-topic."""

    kind: str = Field(max_length=32)  # music | personal_info | sensitive | off_topic
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    reason: str = Field(default="", max_length=500)
    excerpt: str = Field(default="", max_length=500)


class QAReport(SQLModel):
    """Media QA of a final render: black, frozen and silent spans, loudness, and the verdict.

    ``music`` and ``flags`` are for review only: they never enter ``issues`` and never fail QA.
    """

    passed: bool
    black: list[QAInterval] = Field(default_factory=list, max_length=10_000)
    frozen: list[QAInterval] = Field(default_factory=list, max_length=10_000)
    silence: list[QAInterval] = Field(default_factory=list, max_length=10_000)
    loudness: QALoudness | None = None
    issues: list[str] = Field(default_factory=list, max_length=10_000)
    music: list[QAMusicSpan] = Field(default_factory=list, max_length=10_000)
    flags: list[QAFlag] = Field(default_factory=list, max_length=10_000)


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
    project_id: int = Field(foreign_key="video.id", index=True)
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


class RankObservation(SQLModel, table=True):
    """A video's position for one target query on one UTC day (``None``: not in the results)."""

    __table_args__ = (
        UniqueConstraint("publication_id", "query", "day", name="uq_rank_publication_query_day"),
    )

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="video.id", index=True)
    publication_id: int = Field(foreign_key="publication.id", index=True)
    video_id: str = Field(max_length=128)
    query: str = Field(max_length=200)
    day: date
    position: int | None = None
    checked_at: datetime = Field(default_factory=_now)


class SearchTrafficShare(SQLModel, table=True):
    """Views from YouTube search against all views for one video and report day."""

    __table_args__ = (
        UniqueConstraint("publication_id", "day", name="uq_search_traffic_publication_day"),
    )

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="video.id", index=True)
    publication_id: int = Field(foreign_key="publication.id", index=True)
    video_id: str = Field(max_length=128)
    day: date
    search_views: int = 0
    total_views: int = 0
    share: float = 0.0
    checked_at: datetime = Field(default_factory=_now)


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
    qa_flags: list[QAFlag] = Field(default_factory=list)


# --- gameplay audio events (#457) --------------------------------------------------------------

MAX_AUDIO_EVENT_WINDOWS = 120_000  # 0.5 s hop: over 16 h of audio
MAX_AUDIO_EVENT_SCORES = 16


class AudioEventFeatures(SQLModel, table=True):
    """AudioSet tagger windows of one Asset (JSON features only: no audio reaches the server)."""

    id: int | None = Field(default=None, primary_key=True)
    asset_id: int = Field(index=True, unique=True)
    tagger: str = Field(default="", max_length=64)
    window_s: float = 1.0
    hop_s: float = 0.5
    duration_s: float = 0.0
    window_count: int = 0
    windows: str = Field(default="[]", sa_type=Text)  # [AudioEventWindowIn]
    created_at: datetime = Field(default_factory=_now)


class AudioEventWindowIn(SQLModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    scores: dict[str, float] = Field(default_factory=dict, max_length=MAX_AUDIO_EVENT_SCORES)
    rms_db: float = -120.0
    speaker: int | None = None


class AudioEventsUpload(SQLModel):
    """What the audio_events job writes for one asset."""

    tagger: str = Field(default="", max_length=64)
    window_s: float = Field(default=1.0, gt=0)
    hop_s: float = Field(default=0.5, gt=0)
    duration_s: float = Field(default=0.0, ge=0)
    windows: list[AudioEventWindowIn] = Field(
        default_factory=list, max_length=MAX_AUDIO_EVENT_WINDOWS
    )


class AudioEventSpanRead(SQLModel):
    kind: str
    start: float
    end: float
    peak: float
    laughers: int | None = None


class LiveStreamStatus(StrEnum):
    draft = "draft"
    approved = "approved"
    scheduled = "scheduled"
    failed = "failed"


class LiveStream(SQLModel, table=True):
    """One live stream of a workspace project (#442). ``payload`` is the announcement bundle
    (YouTube broadcast, Discord event, community post, X/IG drafts); ``payload_hash`` its sha256.

    ``vod_id`` is the YouTube broadcast id, which becomes the VOD's video id after the stream.
    """

    id: int | None = Field(default=None, primary_key=True)
    project_id: int = Field(foreign_key="project.id", index=True)
    vod_id: str | None = Field(default=None, index=True, max_length=32)
    scheduled_at: datetime
    status: str = Field(default=LiveStreamStatus.draft.value, index=True, max_length=16)
    payload: str = Field(sa_type=Text)
    payload_hash: str = Field(max_length=64)
    error: str | None = Field(default=None, max_length=2000)
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class LiveApproval(SQLModel, table=True):
    """A recorded human approval of one live stream's whole bundle, by its exact hash."""

    id: int | None = Field(default=None, primary_key=True)
    stream_id: int = Field(foreign_key="livestream.id", index=True)
    approved_by: str = Field(max_length=64)
    approved_at: datetime = Field(default_factory=_now)
    payload_hash: str = Field(max_length=64)


class StreamMarker(SQLModel, table=True):
    """A moment on a stream's timeline (e.g. a chat spike) at ``t_s`` seconds, scored ``z``."""

    id: int | None = Field(default=None, primary_key=True)
    stream_id: int = Field(foreign_key="livestream.id", index=True)
    t_s: float
    kind: str = Field(max_length=32)
    z: float = 0.0
    source: str = Field(max_length=32)
    created_at: datetime = Field(default_factory=_now)


class PostStreamRun(SQLModel, table=True):
    """The fast post-stream clip pipeline of one stream; job and draft ids are JSON lists.

    ``state`` is one of spectracut.live.post_stream.PostStreamState (fetching_audio, transcribing,
    audio_events, mining, rendering, done, failed). ``candidates`` is the JSON list of the picked
    Short candidates with their per-candidate section fetch, short job, render and draft ids.
    ``missed_at`` is set once when the run has fewer than the minimum drafts at ``deadline_at``.

    Archive ops and the recap trigger (#479): ``story`` is the mined story map (JSON list of
    segment, start, end, reasons). ``archive`` is the exact JSON payload of the VOD's title and
    description cleanup, chapters and series playlist, ``archive_hash`` its sha256; it is applied
    only after an :class:`ArchiveApproval` of that hash (``archive_result``,
    ``archive_applied_at``, ``archive_error``). ``recap`` is the mission recap's progress (JSON:
    state, section job ids, render id, draft id, error); ``recap_missed_at`` is set once when no
    recap draft existed at ``recap_deadline_at``.
    """

    id: int | None = Field(default=None, primary_key=True)
    stream_id: int = Field(foreign_key="livestream.id", index=True)
    state: str = Field(index=True, max_length=16)
    deadline_at: datetime
    job_ids: str = Field(default="[]", sa_type=Text)
    draft_ids: str = Field(default="[]", sa_type=Text)
    vod_id: str | None = Field(default=None, max_length=32)
    asset_id: int | None = None
    video_id: int | None = None
    candidates: str = Field(default="[]", sa_type=Text, sa_column_kwargs={"server_default": "[]"})
    error: str | None = Field(default=None, max_length=2000)
    missed_at: datetime | None = None
    finished_at: datetime | None = None
    story: str = Field(default="[]", sa_type=Text, sa_column_kwargs={"server_default": "[]"})
    archive: str = Field(default="{}", sa_type=Text, sa_column_kwargs={"server_default": "{}"})
    archive_hash: str | None = Field(default=None, max_length=64)
    archive_result: str = Field(
        default="{}", sa_type=Text, sa_column_kwargs={"server_default": "{}"}
    )
    archive_applied_at: datetime | None = None
    archive_error: str | None = Field(default=None, max_length=2000)
    recap: str = Field(default="{}", sa_type=Text, sa_column_kwargs={"server_default": "{}"})
    recap_deadline_at: datetime | None = None
    recap_missed_at: datetime | None = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class ArchiveApproval(SQLModel, table=True):
    """A recorded human approval of one stream VOD's archive ops payload, by its exact hash."""

    id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(foreign_key="poststreamrun.id", index=True)
    approved_by: str = Field(max_length=64)
    approved_at: datetime = Field(default_factory=_now)
    payload_hash: str = Field(max_length=64)


class ModerationDraftStatus(StrEnum):
    draft = "draft"
    approved = "approved"
    rejected = "rejected"


class ModerationDraft(SQLModel, table=True):
    """A suggested live-chat moderation reply (#477): stored as a draft, never sent by itself.

    ``payload_hash`` is the sha256 of the exact reply payload; an approval records the hash the
    human saw, so editing the reply invalidates it.
    """

    id: int | None = Field(default=None, primary_key=True)
    stream_id: int = Field(foreign_key="livestream.id", index=True)
    at_s: float
    author: str = Field(max_length=128)
    message: str = Field(max_length=2000)
    reason: str = Field(max_length=32)
    reply: str = Field(max_length=2000)
    status: str = Field(default=ModerationDraftStatus.draft.value, index=True, max_length=16)
    payload_hash: str = Field(max_length=64)
    approved_by: str | None = Field(default=None, max_length=64)
    approved_at: datetime | None = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)
