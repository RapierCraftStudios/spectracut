# SPDX-License-Identifier: AGPL-3.0-or-later
"""Post-stream fast-clip pipeline (#478): a 2 h stream's first Shorts reach the approval queue
within 6 h, at a raised queue priority, and re-running a tick never enqueues a step twice."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import Session, col, select

from spectracut.clips import gameplay_miner as gm
from spectracut.clips.audio_events import queue_audio_events
from spectracut.db.models import (
    Approval,
    ArchiveApproval,
    Asset,
    AudioEventFeatures,
    LiveStream,
    LiveStreamStatus,
    PostStreamRun,
    Project,
    Publication,
    Render,
    RenderJob,
    Transcript,
    TranscriptWord,
    WorkerHeartbeat,
    YoutubeVod,
)
from spectracut.db.session import get_engine, migrate
from spectracut.distribution.youtube_channel_ops import Account
from spectracut.ingest import youtube_source as yt
from spectracut.live import post_stream as ps
from spectracut.providers.mock_text import MockTextProvider
from spectracut.render import queue
from spectracut.render.registry import record_heartbeat

CHANNEL = "UCabcdefghijklmnopqrstuv"
STARTED = datetime(2026, 12, 5, 19, 0, tzinfo=UTC)
DURATION = 7200.0  # a 2 h stream
ENDED = STARTED + timedelta(seconds=DURATION)
STEP = timedelta(minutes=10)  # each simulated job takes this long
ALLOWED = [CHANNEL]


def connected(_project: Project) -> dict[str, Account]:
    return {"youtube": Account("ws", "isd", connected=True)}


def disconnected(_project: Project) -> dict[str, Account]:
    return {"youtube": Account("ws", "isd", connected=False)}


def scripted() -> MockTextProvider:
    """Every moment is funny banter with a payoff 22 s after the hook; the story is six parts."""

    def respond(system: str, prompt: str, schema: dict[str, Any]) -> Any:
        if "segments" in schema.get("properties", {}):
            cuts = [DURATION * i / 6 for i in range(7)]
            return {
                "segments": [
                    {"segment": name, "start": cuts[i], "end": cuts[i + 1], "reasons": ["ear"]}
                    for i, name in enumerate(gm.STORY_SEGMENTS)
                ]
            }
        at = float(re.search(r"\(([\d.]+) s of stream time\)", prompt).group(1))  # type: ignore[union-attr]
        return {
            "category": "banter",
            "funny": 0.9,
            "standalone_3s": 0.8,
            "setup_payoff": True,
            "shareability": 0.6,
            "hook_s": at,
            "payoff_end_s": at + 22.0,
            "reasons": [f"squad loses it at {at:.0f}s"],
        }

    return MockTextProvider(respond)


def mission_words() -> list[dict[str, Any]]:
    """Four words every 8 s for the whole stream."""
    words: list[dict[str, Any]] = []
    t = 2.0
    while t + 2.0 < DURATION:
        for i, w in enumerate(("bhai", "ye", "kya", "hua")):
            start = t + i * 0.5
            words.append(
                TranscriptWord(word=w, start=start, end=start + 0.4, confidence=0.9).model_dump()
            )
        t += 8.0
    return words


@pytest.fixture
def session(tmp_db: str) -> Iterator[Session]:
    migrate()
    with Session(get_engine()) as s:
        yield s


def make_stream(session: Session, live_status: str = "was_live") -> LiveStream:
    project = Project(name="ISD", slug="isd")
    session.add(project)
    session.commit()
    session.refresh(project)
    stream = LiveStream(
        project_id=project.id or 0,
        scheduled_at=STARTED,
        status=LiveStreamStatus.scheduled.value,
        payload="{}",
        payload_hash="",
        vod_id="vod1",
    )
    vod = YoutubeVod(
        vod_id="vod1", channel_id=CHANNEL, duration_s=DURATION, live_status=live_status
    )
    session.add(stream)
    session.add(vod)
    session.commit()
    session.refresh(stream)
    return stream


@pytest.fixture
def stream(session: Session) -> LiveStream:
    return make_stream(session)


def tick(session: Session, now: datetime, accounts: Any = connected) -> ps.TickReport:
    return ps.tick(
        session,
        now,
        accounts,
        provider=scripted,
        chat_for=lambda _vod, _d: None,
        allowed_channels=ALLOWED,
    )


def beat(session: Session, now: datetime) -> None:
    hb = WorkerHeartbeat(
        name="gpu-a",
        gpu_model="RTX",
        vram_total_mb=12000,
        vram_free_mb=11000,
        capabilities=["cuda", "nvenc"],
    )
    record_heartbeat(session, hb, now)


def vod(session: Session) -> YoutubeVod:
    row = yt.get_vod(session, "vod1")
    assert row is not None
    return row


def work(session: Session, job: RenderJob) -> None:
    """Do what the worker and its upload endpoints would do for one claimed job."""
    payload = json.loads(job.payload)
    outputs: dict[str, Any] = {"output": payload.get("output")}
    queue.complete(session, int(job.id or 0), "gpu-a", True, outputs)
    if job.kind == queue.JobKind.fetch:
        report = yt.FetchReport(
            vod_id="vod1",
            mode=payload["mode"],
            status="ok",
            media_path=f"/worker/{payload['output']}.media",
            duration_s=DURATION if payload["mode"] == "audio" else None,
            start_s=payload.get("start_s"),
            end_s=payload.get("end_s"),
        )
        yt.apply_fetch_report(session, vod(session), report)
    elif job.kind == queue.JobKind.transcribe:
        asset = session.get(Asset, payload["asset_id"])
        assert asset is not None
        row = Transcript(
            asset_id=asset.id or 0, engine="mock", text="", words=json.dumps(mission_words())
        )
        session.add(row)
        session.flush()
        asset.transcript_id = row.id
        session.add(asset)
        session.commit()
    elif job.kind == queue.JobKind.audio_events:
        session.add(
            AudioEventFeatures(
                asset_id=payload["asset_id"], tagger="mock", duration_s=DURATION, windows="[]"
            )
        )
        session.commit()


def drain(session: Session, now: datetime) -> list[RenderJob]:
    """Claim and finish as many jobs as were queued when the worker polled, in claim order.

    A job queued meanwhile (the transcription apply_fetch_report queues) waits for the next
    poll, after the scheduler's next tick: as on the real fleet."""
    done: list[RenderJob] = []
    beat(session, now)
    waiting = len([j for j in jobs(session) if j.status == "queued"])
    for _ in range(waiting):
        job = queue.next_job_for(session, "gpu-a", now)
        if job is None:
            break
        work(session, job)
        done.append(job)
    return done


def jobs(session: Session) -> list[RenderJob]:
    return list(session.exec(select(RenderJob).order_by(col(RenderJob.id))).all())


def run_of(session: Session) -> PostStreamRun:
    row = session.exec(select(PostStreamRun)).first()
    assert row is not None
    session.refresh(row)
    return row


# --- R8: a 2 h stream reaches the approval queue within 6 h ---------------------------------


def test_two_hour_stream_has_three_shorts_in_the_approval_queue_within_six_hours(
    session: Session, stream: LiveStream
) -> None:
    now = ENDED + timedelta(minutes=5)  # the VOD turned was_live a few minutes after the end
    for _ in range(12):
        tick(session, now)
        drain(session, now)
        now += STEP
    tick(session, now)

    run = run_of(session)
    assert run.state == ps.PostStreamState.done, run.error
    assert run.deadline_at.replace(tzinfo=UTC) == ENDED + ps.DEADLINE
    assert now <= ENDED + ps.DEADLINE
    assert run.missed_at is None
    drafts = session.exec(select(Publication)).all()
    assert ps.MIN_SHORTS <= len(drafts) <= ps.MAX_SHORTS
    assert {d.status for d in drafts} == {"draft"}
    assert sorted(json.loads(run.draft_ids)) == sorted(d.id or 0 for d in drafts)
    renders = {r.id: r for r in session.exec(select(Render)).all()}
    for d in drafts:
        assert renders[d.render_id].output_path, "each draft points at a rendered Short"
    shorts = [j for j in jobs(session) if j.kind == queue.JobKind.short_gameplay]
    assert len(shorts) == len(drafts) and {j.status for j in shorts} == {"done"}
    # guardrail: drafts only, never approved or sent
    assert session.exec(select(Approval)).all() == []
    assert session.exec(select(ArchiveApproval)).all() == []
    assert all(d.remote_id is None for d in drafts)


def test_every_post_stream_job_runs_at_the_raised_priority(
    session: Session, stream: LiveStream
) -> None:
    now = ENDED
    for _ in range(12):
        tick(session, now)
        drain(session, now)
        now += STEP
    kinds = {j.kind for j in jobs(session)}
    assert {"fetch", "transcribe", "audio_events", "short_gameplay"} <= kinds
    assert {j.priority for j in jobs(session)} == {ps.POST_STREAM_PRIORITY}


def test_short_jobs_get_section_footage_and_times_shifted_to_the_section(
    session: Session, stream: LiveStream
) -> None:
    now = ENDED
    for _ in range(12):
        tick(session, now)
        drain(session, now)
        now += STEP
    shorts = [j for j in jobs(session) if j.kind == queue.JobKind.short_gameplay]
    assert shorts
    for job in shorts:
        payload = json.loads(job.payload)
        assert payload["input"].startswith("/worker/rw-fetch-")  # the section's video
        c = payload["candidate"]
        assert c["start"] == pytest.approx(ps.SECTION_PAD_S, abs=1e-3)
        assert c["end"] > c["start"]


# --- R10: idempotent ticks ------------------------------------------------------------------


def test_rerunning_a_tick_never_enqueues_a_step_twice(session: Session, stream: LiveStream) -> None:
    now = ENDED
    for _ in range(12):
        tick(session, now)
        before = [(j.id, j.kind, j.priority) for j in jobs(session)]
        drafts_before = len(session.exec(select(Publication)).all())
        again = tick(session, now)
        assert again.jobs == [] and again.drafts == [] and again.started == []
        assert [(j.id, j.kind, j.priority) for j in jobs(session)] == before
        assert len(session.exec(select(Publication)).all()) == drafts_before
        drain(session, now)
        now += STEP
    assert len(session.exec(select(PostStreamRun)).all()) == 1
    for _ in range(2):  # finished: further ticks change nothing
        assert tick(session, now).advanced == []


def test_backfill_jobs_already_queued_are_raised_not_duplicated(
    session: Session, stream: LiveStream
) -> None:
    now = ENDED
    tick(session, now)
    drain(session, now)  # audio fetch -> apply_fetch_report queues transcription (priority 0)
    asset_id = vod(session).audio_asset_id
    assert asset_id is not None
    transcribe = [j for j in jobs(session) if j.kind == queue.JobKind.transcribe]
    assert len(transcribe) == 1 and transcribe[0].priority == 0
    assert queue_audio_events(session) == 1  # a backfill sweep queued audio events too
    tick(session, now)
    tick(session, now)
    transcribe = [j for j in jobs(session) if j.kind == queue.JobKind.transcribe]
    events = [j for j in jobs(session) if j.kind == queue.JobKind.audio_events]
    assert len(transcribe) == 1 and transcribe[0].priority == ps.POST_STREAM_PRIORITY
    assert len(events) == 1
    drain(session, now)
    tick(session, now)
    tick(session, now)
    events = [j for j in jobs(session) if j.kind == queue.JobKind.audio_events]
    assert len(events) == 1  # the backfill job's features were reused


# --- R2: only a ready VOD starts a run ------------------------------------------------------


@pytest.mark.parametrize("live_status", ["post_live", "is_live", "is_upcoming", "not_live", ""])
def test_a_vod_still_processing_or_live_starts_no_run(session: Session, live_status: str) -> None:
    make_stream(session, live_status)
    report = tick(session, ENDED)
    assert report.started == [] and jobs(session) == []
    row = vod(session)
    row.live_status = "was_live"
    session.add(row)
    session.commit()
    assert len(tick(session, ENDED + STEP).started) == 1


def test_a_stream_that_was_never_scheduled_starts_no_run(
    session: Session, stream: LiveStream
) -> None:
    stream.status = LiveStreamStatus.approved.value
    session.add(stream)
    session.commit()
    assert tick(session, ENDED).started == []


# --- R12: per project, connected accounts only ----------------------------------------------


def test_no_run_and_no_job_without_a_connected_youtube_account(
    session: Session, stream: LiveStream
) -> None:
    report = tick(session, ENDED, disconnected)
    assert report.started == [] and jobs(session) == []
    assert session.exec(select(PostStreamRun)).all() == []


def test_an_account_connected_for_another_project_does_not_count(
    session: Session, stream: LiveStream
) -> None:
    other = {"youtube": Account("ws", "someone-else", connected=True)}
    assert tick(session, ENDED, lambda _p: other).started == []


def test_a_run_stops_advancing_when_the_account_is_disconnected(
    session: Session, stream: LiveStream
) -> None:
    tick(session, ENDED)
    drain(session, ENDED)
    count = len(jobs(session))
    tick(session, ENDED + STEP, disconnected)
    assert len(jobs(session)) == count
    assert run_of(session).state == ps.PostStreamState.fetching_audio


# --- R6: the 6 h deadline -------------------------------------------------------------------


def test_a_run_without_three_drafts_at_its_deadline_is_marked_missed_once(
    session: Session, stream: LiveStream
) -> None:
    tick(session, ENDED)
    run = run_of(session)
    assert run.deadline_at.replace(tzinfo=UTC) == ENDED + timedelta(hours=6)
    assert tick(session, ENDED + timedelta(hours=5, minutes=59)).missed == []
    late = tick(session, ENDED + timedelta(hours=6, minutes=1))
    assert late.missed == [run.id]
    assert run_of(session).missed_at is not None
    assert tick(session, ENDED + timedelta(hours=7)).missed == []
    assert [s.missed for s in ps.run_statuses(session)] == [True]


def test_deadline_counts_from_the_stream_end_not_from_detection(
    session: Session, stream: LiveStream
) -> None:
    tick(session, ENDED + timedelta(hours=2))  # VOD noticed two hours late
    assert run_of(session).deadline_at.replace(tzinfo=UTC) == ENDED + ps.DEADLINE


def test_a_failed_audio_fetch_fails_the_run(session: Session, stream: LiveStream) -> None:
    tick(session, ENDED)
    beat(session, ENDED)
    job = queue.next_job_for(session, "gpu-a", ENDED)
    assert job is not None
    queue.complete(session, int(job.id or 0), "gpu-a", False, {})
    yt.apply_fetch_report(
        session, vod(session), yt.FetchReport(vod_id="vod1", mode="audio", status="bot_walled")
    )
    tick(session, ENDED + STEP)
    run = run_of(session)
    assert run.state == ps.PostStreamState.failed and "bot_walled" in (run.error or "")


# --- candidate choice -----------------------------------------------------------------------


def _cand(cid: str, funny: bool, viral: float, music: bool = False) -> gm.HighlightCandidate:
    return gm.HighlightCandidate(
        id=cid, start=0.0, end=20.0, hook_s=0.0, category="banter", funny_score=0.9,
        viral_score=viral, is_funny=funny, standalone=1.0, setup_payoff=True,
        shareability=0.5, signals={}, reasons=["r"], evidence=[], music_flag=music,
    )  # fmt: skip


def test_pick_takes_funny_first_then_viral_and_skips_music() -> None:
    cands = [
        _cand("a", False, 0.99),
        _cand("b", True, 0.4),
        _cand("c", True, 0.8),
        _cand("d", True, 0.95, music=True),
        _cand("e", False, 0.5),
        _cand("f", False, 0.7),
        _cand("g", False, 0.1),
    ]
    assert [c.id for c in ps.pick_candidates(cands)] == ["c", "b", "a", "f", "e"]


# --- R14: platform facts are cited ----------------------------------------------------------


def test_platform_facts_are_cited_in_the_module() -> None:
    source = Path(ps.__file__).read_text(encoding="utf-8")
    assert "https://github.com/yt-dlp/yt-dlp#output-template" in source
    for value in ("was_live", "post_live", "is_live", "is_upcoming", "not_live"):
        assert value in source
    assert "https://support.google.com/youtube/answer/6247592" in source
    assert "https://developers.google.com/youtube/v3/determine_quota_cost" in source


def test_module_imports_no_publisher_send_path() -> None:
    source = Path(ps.__file__).read_text(encoding="utf-8")
    for call in ("publish_queue.approve", "publish_queue.retry", "._send(", "execute("):
        assert call not in source
