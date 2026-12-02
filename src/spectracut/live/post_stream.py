# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fast post-stream clip pipeline (#478, part 3 of #442): the first Shorts in the approval queue
within 6 h of a stream ending.

:func:`tick` is an idempotent state machine over :class:`PostStreamRun`, driven by the scheduler
(``spectracut scheduler`` runs it every interval) or by hand (``spectracut live post-stream-tick``):

1. **Watch.** A scheduled :class:`LiveStream` whose VOD (``LiveStream.vod_id``, stored by
   ``ingest.youtube_source.sync_channel``) has ``live_status == "was_live"`` gets one run, with
   ``deadline_at`` = stream end + :data:`DEADLINE`. ``post_live`` (YouTube still processing),
   ``is_live`` and ``is_upcoming`` wait.
2. **Audio fetch → transcribe → audio_events**, every job at :data:`POST_STREAM_PRIORITY` (the
   queue claims higher priorities first, ``render.queue.next_job_for``). The transcription that
   ``apply_fetch_report`` queues itself, and a backfill job already pending for the asset, are
   raised to that priority instead of being queued twice.
3. **Mine** in-process (``clips.gameplay_miner.mine``) with the stream's chat replay and its
   timeline markers (#477), then pick the top :data:`MAX_SHORTS` funny or viral candidates.
4. Per candidate: a **section fetch** of its video span, a **short_gameplay** job on that section
   (times shifted to the section start), then one :class:`Render` and one
   ``publish_queue.create_draft`` per rendered Short.

Every step enqueues only when its job id is not yet recorded on the run and no result or pending
job exists, so re-running a tick never enqueues a step twice. A run with fewer than
:data:`MIN_SHORTS` drafts at its deadline gets ``missed_at`` and is reported by :func:`tick` and
:func:`status`.

Guardrails: drafts only. Nothing here approves, publishes, posts or sends; a draft goes out only
after a recorded human approval of its exact ``publish_queue.payload_hash`` (the
``publish_queue.require_approval`` gate). A run starts and advances only for a project whose
YouTube account is connected (``Account.connected``, ``schedule._connected``), per workspace
project. Media stays on the workers; the dev server keeps metadata.

Platform facts, checked against the official docs:

- ``live_status`` is yt-dlp's field (https://github.com/yt-dlp/yt-dlp#output-template): one of
  ``not_live``, ``is_live``, ``is_upcoming``, ``was_live`` and ``post_live`` ("was live, but VOD
  is not yet processed"). Only ``was_live`` means the VOD is ready to fetch.
- YouTube keeps a stream's archive processing after it ends; streams over 12 h are not archived
  at all (https://support.google.com/youtube/answer/6247592). The 6 h budget starts at the end.
- The chat replay is read with yt-dlp (``clips.live_chat``); no YouTube Data API call and no
  quota is used here (Data API quota costs: https://developers.google.com/youtube/v3/determine_quota_cost).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlmodel import Session, col, select

from spectracut.clips import gameplay_miner as gm
from spectracut.clips.audio_events import all_spans, enqueue_audio_events, windows_of
from spectracut.clips.live_chat import ChatSignal, live_chat_signal
from spectracut.db.models import (
    Asset,
    AudioEventFeatures,
    LiveStream,
    LiveStreamStatus,
    PostStreamRun,
    Project,
    ProjectFormat,
    Publication,
    Render,
    RenderJob,
    Transcript,
    TranscriptWord,
    Video,
    YoutubeVod,
)
from spectracut.distribution import publish_queue
from spectracut.distribution.youtube_channel_ops import Account
from spectracut.ingest import youtube_source as yt
from spectracut.ingest.transcript import enqueue_transcribe
from spectracut.live.chat_markers import stream_markers
from spectracut.live.schedule import YOUTUBE, _connected
from spectracut.providers.base import TextProvider
from spectracut.render import queue
from spectracut.render.queue import JobKind, JobStatus

POST_STREAM_PRIORITY = 100  # above the normal queue (0): claimed before older backfill jobs
DEADLINE = timedelta(hours=6)
MIN_SHORTS = 3
MAX_SHORTS = 5
SECTION_PAD_S = 1.0  # video fetched either side of a candidate
SHORT_FPS = 30
VOD_READY = "was_live"  # yt-dlp live_status once the VOD is processed
FETCH_FAILED = frozenset({"no_audio", "unavailable", "bot_walled", "rate_limited", "failed"})
PENDING = (JobStatus.queued.value, JobStatus.claimed.value)


class PostStreamState(StrEnum):
    fetching_audio = "fetching_audio"
    transcribing = "transcribing"
    audio_events = "audio_events"
    mining = "mining"
    rendering = "rendering"
    done = "done"
    failed = "failed"


OPEN = frozenset(
    {
        PostStreamState.fetching_audio,
        PostStreamState.transcribing,
        PostStreamState.audio_events,
        PostStreamState.mining,
        PostStreamState.rendering,
    }
)

AccountsFor = Callable[[Project], Mapping[str, Account]]
ChatFor = Callable[[YoutubeVod, float | None], ChatSignal | None]


@dataclass
class TickReport:
    started: list[int] = field(default_factory=list)  # run ids
    advanced: list[int] = field(default_factory=list)
    jobs: list[int] = field(default_factory=list)  # job ids enqueued this tick
    drafts: list[int] = field(default_factory=list)  # publication ids created this tick
    missed: list[int] = field(default_factory=list)  # runs newly marked missed


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _ids(raw: str) -> list[int]:
    return [int(x) for x in json.loads(raw or "[]")]


def _add_id(run: PostStreamRun, attr: str, value: int) -> None:
    ids = _ids(getattr(run, attr))
    if value not in ids:
        setattr(run, attr, json.dumps(ids + [value]))


def default_chat(vod: YoutubeVod, duration_s: float | None) -> ChatSignal | None:
    """The stream's chat replay via yt-dlp; None (never an error) when it cannot be read."""
    try:
        return live_chat_signal(vod.vod_id, vod.channel_id, duration_s)
    except Exception:  # chat is an optional signal: a refused channel or full disk skips it
        return None


# --- watching -------------------------------------------------------------------------------


def stream_end(stream: LiveStream, vod: YoutubeVod, now: datetime) -> datetime:
    """When the stream ended: its start plus the VOD length when known, never after now."""
    if vod.duration_s > 0:
        return min(_utc(stream.scheduled_at) + timedelta(seconds=vod.duration_s), _utc(now))
    return _utc(now)


def _project(session: Session, project_id: int) -> Project | None:
    return session.get(Project, project_id)


def _allowed(session: Session, stream: LiveStream, accounts_for: AccountsFor) -> bool:
    project = _project(session, stream.project_id)
    if project is None:
        return False
    return _connected(accounts_for(project), YOUTUBE, project.slug)


def _run_of(session: Session, stream_id: int) -> PostStreamRun | None:
    return session.exec(select(PostStreamRun).where(PostStreamRun.stream_id == stream_id)).first()


def watch(session: Session, now: datetime, accounts_for: AccountsFor) -> list[PostStreamRun]:
    """Create one run per scheduled stream whose VOD became ready; never a second one."""
    started: list[PostStreamRun] = []
    streams = session.exec(
        select(LiveStream).where(
            LiveStream.status == LiveStreamStatus.scheduled.value,
            col(LiveStream.vod_id).is_not(None),
        )
    ).all()
    for stream in streams:
        assert stream.id is not None
        if _run_of(session, stream.id) is not None:
            continue
        vod = yt.get_vod(session, str(stream.vod_id))
        if vod is None or vod.live_status != VOD_READY:
            continue
        if not _allowed(session, stream, accounts_for):
            continue
        run = PostStreamRun(
            stream_id=stream.id,
            state=PostStreamState.fetching_audio.value,
            deadline_at=stream_end(stream, vod, now) + DEADLINE,
            vod_id=vod.vod_id,
            created_at=_utc(now),
            updated_at=_utc(now),
        )
        session.add(run)
        session.commit()
        session.refresh(run)
        started.append(run)
    return started


# --- steps ----------------------------------------------------------------------------------


@dataclass
class _Ctx:
    session: Session
    now: datetime
    report: TickReport
    provider: Callable[[], TextProvider]
    chat_for: ChatFor
    allowed_channels: Sequence[str] | None


def _job(session: Session, job_id: int | None) -> RenderJob | None:
    return session.get(RenderJob, job_id) if job_id is not None else None


def _claim_job(ctx: _Ctx, run: PostStreamRun, job_id: int) -> None:
    """Record an existing job on the run and raise it to the post-stream priority."""
    _add_id(run, "job_ids", job_id)
    queue.raise_priority(ctx.session, job_id, POST_STREAM_PRIORITY)


def _new_job(ctx: _Ctx, run: PostStreamRun, job_id: int) -> None:
    _add_id(run, "job_ids", job_id)
    ctx.report.jobs.append(job_id)


def _fail(run: PostStreamRun, message: str) -> None:
    run.state = PostStreamState.failed.value
    run.error = message[:2000]


def _step_fetch_audio(ctx: _Ctx, run: PostStreamRun, vod: YoutubeVod) -> bool:
    if vod.audio_asset_id is not None:
        asset = ctx.session.get(Asset, vod.audio_asset_id)
        if asset is not None and asset.no_audio:
            _fail(run, f"{vod.vod_id} has no audio")
            return False
        run.asset_id = vod.audio_asset_id
        run.state = PostStreamState.transcribing.value
        return True
    job = _job(ctx.session, vod.audio_job_id)
    if job is not None and job.status in PENDING:
        _claim_job(ctx, run, int(job.id or 0))
        return False
    if job is not None and job.id in _ids(run.job_ids):
        if job.status == JobStatus.failed.value or vod.status in FETCH_FAILED:
            _fail(run, f"audio fetch of {vod.vod_id}: {vod.status} {vod.error or ''}".strip())
        return False  # done: waiting for the fetch report
    try:
        job_id = yt.enqueue_audio_fetch(
            ctx.session, vod, ctx.allowed_channels, priority=POST_STREAM_PRIORITY
        )
    except (yt.ChannelNotAllowed, yt.VodNotFetchable) as e:
        _fail(run, str(e))
        return False
    _new_job(ctx, run, job_id)
    return False


def _asset(ctx: _Ctx, run: PostStreamRun) -> Asset:
    asset = ctx.session.get(Asset, run.asset_id)
    assert asset is not None, f"run {run.id} lost asset {run.asset_id}"
    return asset


def _step_transcribe(ctx: _Ctx, run: PostStreamRun) -> bool:
    asset = _asset(ctx, run)
    if asset.transcript_id is not None:
        run.state = PostStreamState.audio_events.value
        return True
    job = _job(ctx.session, asset.transcript_job_id)
    if job is not None and job.status in PENDING:
        _claim_job(ctx, run, int(job.id or 0))
        return False
    if job is not None and job.status == JobStatus.failed.value:
        _fail(run, f"transcription job {job.id} failed")
        return False
    if job is not None:
        return False  # done: waiting for the transcript upload
    job_id = enqueue_transcribe(ctx.session, asset)
    queue.raise_priority(ctx.session, job_id, POST_STREAM_PRIORITY)
    _new_job(ctx, run, job_id)
    return False


def _audio_event_jobs(session: Session, asset_id: int) -> list[RenderJob]:
    jobs = session.exec(
        select(RenderJob)
        .where(RenderJob.kind == JobKind.audio_events.value)
        .order_by(col(RenderJob.id))
    ).all()
    return [j for j in jobs if json.loads(j.payload).get("asset_id") == asset_id]


def _step_audio_events(ctx: _Ctx, run: PostStreamRun) -> bool:
    asset = _asset(ctx, run)
    features = ctx.session.exec(
        select(AudioEventFeatures).where(AudioEventFeatures.asset_id == asset.id)
    ).first()
    if features is not None:
        run.state = PostStreamState.mining.value
        return True
    jobs = _audio_event_jobs(ctx.session, int(asset.id or 0))
    pending = [j for j in jobs if j.status in PENDING]
    if pending:
        for j in pending:
            _claim_job(ctx, run, int(j.id or 0))
        return False
    mine = [j for j in jobs if j.id in _ids(run.job_ids)]
    if mine:
        if all(j.status == JobStatus.failed.value for j in mine):
            _fail(run, f"audio_events job {mine[-1].id} failed")
        return False  # done: waiting for the features upload
    job_id = enqueue_audio_events(ctx.session, asset, priority=POST_STREAM_PRIORITY)
    _new_job(ctx, run, job_id)
    return False


def pick_candidates(
    candidates: Sequence[gm.HighlightCandidate], limit: int = MAX_SHORTS
) -> list[gm.HighlightCandidate]:
    """The top funny-or-viral candidates: funny ones first, each group by viral score.

    Candidates flagged for music are skipped (a Content ID claim would block the Short)."""
    usable = [c for c in candidates if not c.music_flag]
    ranked = sorted(usable, key=lambda c: (not c.is_funny, -c.viral_score, c.start))
    return ranked[:limit]


def _step_mine(ctx: _Ctx, run: PostStreamRun, stream: LiveStream, vod: YoutubeVod) -> bool:
    asset = _asset(ctx, run)
    transcript = ctx.session.exec(
        select(Transcript)
        .where(Transcript.asset_id == asset.id)
        .order_by(col(Transcript.id).desc())
    ).first()
    features = ctx.session.exec(
        select(AudioEventFeatures).where(AudioEventFeatures.asset_id == asset.id)
    ).first()
    if transcript is None or features is None:
        return False
    words = [TranscriptWord.model_validate(w) for w in json.loads(transcript.words)]
    spans = all_spans(windows_of(features))
    duration = asset.duration_s or features.duration_s or vod.duration_s or None
    result = gm.mine(
        words,
        spans,
        provider=ctx.provider(),
        duration_s=duration,
        chat=ctx.chat_for(vod, duration),
        markers=stream_markers(ctx.session, stream),
    )
    chosen = pick_candidates(result.candidates)
    if not chosen:
        _fail(run, "mining found no Short candidates")
        return False
    utts = gm.utterances(words)
    rows: list[dict[str, Any]] = []
    for c in chosen:
        start = max(0.0, c.start - SECTION_PAD_S)
        end = c.end + SECTION_PAD_S
        if vod.duration_s:
            end = min(end, vod.duration_s)
        rows.append(
            {
                "id": c.id,
                "start": c.start,
                "end": c.end,
                "hook_s": c.hook_s,
                "category": c.category,
                "standalone": c.standalone,
                "is_funny": c.is_funny,
                "viral_score": c.viral_score,
                "title": (c.reasons[0] if c.reasons else c.category)[:100],
                "section": [round(start, 3), round(end, 3)],
                "laughter": [
                    {"kind": s.kind, "start": s.start, "end": s.end, "peak": s.peak}
                    for s in spans
                    if s.kind == "laughter" and s.end > start and s.start < end
                ],
                "dialogue": [[u.start, u.end] for u in utts if u.end > start and u.start < end],
                "section_job_id": None,
                "short_job_id": None,
                "render_id": None,
                "draft_id": None,
                "error": None,
            }
        )
    run.candidates = json.dumps(rows)
    run.state = PostStreamState.rendering.value
    return True


def _shift(t: float, origin: float) -> float:
    return round(max(0.0, t - origin), 3)


def _short_payload(run: PostStreamRun, c: Mapping[str, Any], section: Asset) -> dict[str, Any]:
    origin = float(c["section"][0])
    return {
        "input": section.path,
        "output": f"{yt.vod_dir()}/sc-short-{run.id}-{c['id']}.mp4",
        "qa_output": f"{yt.vod_dir()}/sc-short-{run.id}-{c['id']}.qa.json",
        "candidate": {
            "id": c["id"],
            "start": _shift(c["start"], origin),
            "end": _shift(c["end"], origin),
            "hook_s": _shift(c["hook_s"], origin),
            "category": c["category"],
            "standalone": c["standalone"],
        },
        "laughter": [
            {**s, "start": _shift(s["start"], origin), "end": _shift(s["end"], origin)}
            for s in c["laughter"]
        ],
        "dialogue": [[_shift(a, origin), _shift(b, origin)] for a, b in c["dialogue"]],
        "title": c["title"],
        "post_stream_run": run.id,
    }


def _video(ctx: _Ctx, run: PostStreamRun, stream: LiveStream) -> Video:
    if run.video_id is not None:
        video = ctx.session.get(Video, run.video_id)
        if video is not None:
            return video
    slug = f"live-{stream.id}-shorts"
    video = ctx.session.exec(select(Video).where(Video.slug == slug)).first()
    if video is None:
        video = Video(
            project_id=stream.project_id,
            slug=slug,
            title=f"Live stream {stream.id} Shorts",
            format=ProjectFormat.short,
        )
        ctx.session.add(video)
        ctx.session.commit()
        ctx.session.refresh(video)
    run.video_id = video.id
    return video


def _render_and_draft(
    ctx: _Ctx, run: PostStreamRun, stream: LiveStream, c: dict[str, Any], job: RenderJob
) -> None:
    video = _video(ctx, run, stream)
    assert video.id is not None
    if c["render_id"] is None:
        payload = json.loads(job.payload)
        outputs = json.loads(job.outputs or "{}")
        path = str(outputs.get("output") or payload["output"])
        seconds = max(0.0, float(c["end"]) - float(c["start"]))
        render = Render(
            project_id=video.id,
            status="done",
            otio="{}",
            fps_num=SHORT_FPS,
            frames=int(round(seconds * SHORT_FPS)),
            job_ids=json.dumps([job.id]),
            target_path=path,
            output_path=path,
            created_at=_utc(ctx.now),
        )
        ctx.session.add(render)
        ctx.session.commit()
        ctx.session.refresh(render)
        c["render_id"] = render.id
    draft = publish_queue.create_draft(
        ctx.session,
        video.id,
        int(c["render_id"]),
        {
            "platform": "youtube",
            "title": str(c["title"]),
            "description": f"From the live stream ({stream.vod_id}).",
            "privacy": "private",
            "paid_promotion": False,
        },
        _utc(ctx.now),
    )
    assert draft.id is not None
    c["draft_id"] = draft.id
    _add_id(run, "draft_ids", draft.id)
    ctx.report.drafts.append(draft.id)


def _step_candidate(
    ctx: _Ctx, run: PostStreamRun, stream: LiveStream, vod: YoutubeVod, c: dict[str, Any]
) -> None:
    if c["draft_id"] is not None or c["error"]:
        return
    start, end = float(c["section"][0]), float(c["section"][1])
    if c["short_job_id"] is None:
        section = yt.section_asset(ctx.session, vod.vod_id, start, end)
        if section is None:
            job = _job(ctx.session, c["section_job_id"])
            if job is None:
                try:
                    job_id = yt.enqueue_section_fetch(
                        ctx.session,
                        vod,
                        start,
                        end,
                        ctx.allowed_channels,
                        priority=POST_STREAM_PRIORITY,
                    )
                except (yt.ChannelNotAllowed, yt.VodNotFetchable, ValueError) as e:
                    c["error"] = str(e)
                    return
                c["section_job_id"] = job_id
                _new_job(ctx, run, job_id)
            elif job.status == JobStatus.failed.value:
                c["error"] = f"section fetch job {job.id} failed"
            return
        short = queue.enqueue(
            ctx.session,
            JobKind.short_gameplay,
            _short_payload(run, c, section),
            priority=POST_STREAM_PRIORITY,
        )
        assert short.id is not None
        c["short_job_id"] = short.id
        _new_job(ctx, run, short.id)
        return
    job = _job(ctx.session, c["short_job_id"])
    if job is None or job.status in PENDING:
        return
    if job.status == JobStatus.failed.value:
        c["error"] = f"short_gameplay job {job.id} failed"
        return
    _render_and_draft(ctx, run, stream, c, job)


def _step_render(ctx: _Ctx, run: PostStreamRun, stream: LiveStream, vod: YoutubeVod) -> bool:
    rows: list[dict[str, Any]] = json.loads(run.candidates or "[]")
    for c in rows:
        _step_candidate(ctx, run, stream, vod, c)
        run.candidates = json.dumps(rows)  # saved per candidate: ids are never lost
    if all(c["draft_id"] is not None or c["error"] for c in rows):
        if any(c["draft_id"] is not None for c in rows):
            run.state = PostStreamState.done.value
        else:
            _fail(run, "no Short rendered")
        run.finished_at = _utc(ctx.now)
    return False


def advance_run(ctx: _Ctx, run: PostStreamRun, stream: LiveStream, vod: YoutubeVod) -> None:
    """Move the run on as far as the finished work allows (each step at most once per call)."""
    for _ in range(len(PostStreamState)):
        state = run.state
        if state == PostStreamState.fetching_audio:
            moved = _step_fetch_audio(ctx, run, vod)
        elif state == PostStreamState.transcribing:
            moved = _step_transcribe(ctx, run)
        elif state == PostStreamState.audio_events:
            moved = _step_audio_events(ctx, run)
        elif state == PostStreamState.mining:
            moved = _step_mine(ctx, run, stream, vod)
        elif state == PostStreamState.rendering:
            moved = _step_render(ctx, run, stream, vod)
        else:
            moved = False
        if run.state == PostStreamState.failed and run.finished_at is None:
            run.finished_at = _utc(ctx.now)
        if not moved:
            break


# --- deadline -------------------------------------------------------------------------------


def drafts_by(session: Session, run: PostStreamRun, at: datetime) -> int:
    """Drafts of this run created at or before ``at``."""
    ids = _ids(run.draft_ids)
    if not ids:
        return 0
    pubs = session.exec(select(Publication).where(col(Publication.id).in_(ids))).all()
    return sum(1 for p in pubs if _utc(p.created_at) <= _utc(at))


def check_deadline(session: Session, run: PostStreamRun, now: datetime) -> bool:
    """Mark the run missed (once) when it had fewer than MIN_SHORTS drafts at its deadline."""
    if run.missed_at is not None or _utc(now) < _utc(run.deadline_at):
        return False
    if drafts_by(session, run, run.deadline_at) >= MIN_SHORTS:
        return False
    run.missed_at = _utc(now)
    return True


# --- tick -----------------------------------------------------------------------------------


def _default_provider() -> TextProvider:
    from spectracut.providers.registry import Service, get_provider

    provider: TextProvider = get_provider(Service.llm)
    return provider


def tick(
    session: Session,
    now: datetime,
    accounts_for: AccountsFor,
    *,
    provider: Callable[[], TextProvider] = _default_provider,
    chat_for: ChatFor = default_chat,
    allowed_channels: Sequence[str] | None = None,
) -> TickReport:
    """Start runs for streams whose VOD became ready, advance open runs, flag missed deadlines.

    Idempotent: a second call with nothing new finished enqueues nothing and drafts nothing."""
    report = TickReport()
    report.started = [int(r.id or 0) for r in watch(session, now, accounts_for)]
    ctx = _Ctx(session, now, report, provider, chat_for, allowed_channels)
    for run in session.exec(select(PostStreamRun).order_by(col(PostStreamRun.id))).all():
        stream = session.get(LiveStream, run.stream_id)
        before = (run.state, run.job_ids, run.draft_ids, run.candidates, run.missed_at)
        if run.state in OPEN and stream is not None and _allowed(session, stream, accounts_for):
            vod = yt.get_vod(session, str(run.vod_id or stream.vod_id))
            if vod is None:
                _fail(run, f"VOD {run.vod_id} is no longer listed")
            else:
                advance_run(ctx, run, stream, vod)
        if check_deadline(session, run, now):
            report.missed.append(int(run.id or 0))
        if (run.state, run.job_ids, run.draft_ids, run.candidates, run.missed_at) != before:
            run.updated_at = _utc(now)
            session.add(run)
            session.commit()
            report.advanced.append(int(run.id or 0))
    return report


@dataclass
class RunStatus:
    run_id: int
    stream_id: int
    state: str
    deadline_at: datetime
    drafts: int
    jobs: int
    missed: bool
    error: str | None


def run_statuses(session: Session) -> list[RunStatus]:
    """Every run with its state, deadline, draft count and whether it missed the deadline."""
    out: list[RunStatus] = []
    for run in session.exec(select(PostStreamRun).order_by(col(PostStreamRun.id))).all():
        out.append(
            RunStatus(
                run_id=int(run.id or 0),
                stream_id=run.stream_id,
                state=run.state,
                deadline_at=_utc(run.deadline_at),
                drafts=len(_ids(run.draft_ids)),
                jobs=len(_ids(run.job_ids)),
                missed=run.missed_at is not None,
                error=run.error,
            )
        )
    return out
