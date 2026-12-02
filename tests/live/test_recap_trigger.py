# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mission recap trigger (#479): the post-stream run turns the mined story map into a mission
recap draft in the approval queue within 48 h of the stream ending, never twice, drafts only."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from fractions import Fraction

import pytest
from sqlmodel import Session, col, select

from spectracut.clips import gameplay_miner as gm
from spectracut.clips.audio_events import EventSpan
from spectracut.db.models import (
    Approval,
    ArchiveApproval,
    LiveStream,
    PostStreamRun,
    Publication,
    Render,
    RenderJob,
)
from spectracut.db.session import get_engine, migrate
from spectracut.edit import FPS_24, Transition
from spectracut.edit import mission_recap as mr
from spectracut.live import post_stream as ps
from spectracut.render import queue, split

from .test_post_stream import (
    DURATION,
    ENDED,
    STEP,
    beat,
    connected,
    disconnected,
    jobs,
    make_stream,
    run_of,
    tick,
    work,
)

SHORTS_WINDOW_OVER = ENDED + ps.DEADLINE


@pytest.fixture
def session(tmp_db: str) -> Iterator[Session]:
    migrate()
    with Session(get_engine()) as s:
        yield s


@pytest.fixture
def stream(session: Session) -> LiveStream:
    return make_stream(session)


def drain_all(session: Session, now: datetime) -> list[RenderJob]:
    """Finish every queued job like the fleet would, moving render jobs on (split.advance)."""
    done: list[RenderJob] = []
    beat(session, now)
    waiting = len([j for j in jobs(session) if j.status == "queued"])
    for _ in range(waiting):
        job = queue.next_job_for(session, "gpu-a", now)
        if job is None:
            break
        work(session, job)
        session.refresh(job)
        split.advance(session, job)
        done.append(job)
    return done


def mined(session: Session) -> datetime:
    """Tick and work until the story map is mined; returns the clock."""
    now = ENDED + timedelta(minutes=5)
    for _ in range(12):
        tick(session, now)
        drain_all(session, now)
        now += STEP
        if json.loads(run_of(session).story):
            return now
    raise AssertionError("the story map was never mined")


def recap_of(session: Session) -> dict:  # type: ignore[type-arg]
    return dict(json.loads(run_of(session).recap or "{}"))


def recap_jobs(session: Session) -> list[RenderJob]:
    ids = set(recap_of(session).get("section_job_ids", []))
    ids |= set(recap_of(session).get("render_job_ids", []))
    return [j for j in jobs(session) if j.id in ids]


# --- R4: the mission recap follows within 48 hours ------------------------------------------


def test_two_hour_stream_gets_a_mission_recap_draft_within_48_hours(
    session: Session, stream: LiveStream
) -> None:
    now = mined(session)
    run = run_of(session)
    assert run.recap_deadline_at is not None
    assert run.recap_deadline_at.replace(tzinfo=UTC) == ENDED + ps.RECAP_DEADLINE
    assert recap_of(session) == {}, "the recap waits for the 6 h Shorts window"

    now = max(now, SHORTS_WINDOW_OVER)
    drafts: list[int] = []
    for _ in range(12):
        drafts += tick(session, now).recap_drafts
        drain_all(session, now)
        now += STEP
        if drafts:
            break
    data = recap_of(session)
    assert data["state"] == ps.RecapState.done, data
    assert drafts == [data["draft_id"]]
    draft = session.get(Publication, data["draft_id"])
    assert draft is not None and draft.status == "draft" and draft.remote_id is None
    assert draft.created_at.replace(tzinfo=UTC) <= ENDED + ps.RECAP_DEADLINE
    payload = json.loads(draft.payload)
    assert payload["privacy"] == "private" and payload["title"].startswith("Mission recap")
    assert "0:00 Briefing" in payload["description"]
    assert draft.id not in json.loads(run_of(session).draft_ids), "not counted as a Short"

    render = session.get(Render, draft.render_id)
    assert render is not None and render.output_path
    edit = split.parse_otio(render.otio)
    assert [m.name for m in edit.markers] == [f"{k}:0" for k in mr.STORY + ("exfil", "debrief")]
    assert 480 * 24 <= edit.duration <= 900 * 24  # an 8-15 min cut at the recap's 24 fps
    sections = [j for j in recap_jobs(session) if j.kind == queue.JobKind.fetch]
    assert sections and all(json.loads(j.payload)["mode"] == "section" for j in sections)
    assert run_of(session).recap_missed_at is None
    assert tick(session, ENDED + ps.RECAP_DEADLINE + STEP).recap_missed == []


def test_recap_waits_for_the_shorts_window_and_never_enqueues_twice(
    session: Session, stream: LiveStream
) -> None:
    mined(session)
    assert tick(session, SHORTS_WINDOW_OVER - timedelta(minutes=1)).recap_jobs == []
    first = tick(session, SHORTS_WINDOW_OVER)
    assert first.recap_jobs, "section fetches queued once the Shorts window closed"
    before = [(j.id, j.kind) for j in jobs(session)]
    again = tick(session, SHORTS_WINDOW_OVER)
    assert again.recap_jobs == [] and again.recap_drafts == []
    assert [(j.id, j.kind) for j in jobs(session)] == before
    drain_all(session, SHORTS_WINDOW_OVER)
    render = tick(session, SHORTS_WINDOW_OVER + STEP)
    assert render.recap_jobs, "render segment jobs queued after the sections arrived"
    count = len(jobs(session))
    assert tick(session, SHORTS_WINDOW_OVER + STEP).recap_jobs == []
    assert len(jobs(session)) == count


def test_no_recap_draft_at_its_deadline_marks_the_run_recap_missed_once(
    session: Session, stream: LiveStream
) -> None:
    mined(session)
    deadline = ENDED + ps.RECAP_DEADLINE
    assert tick(session, deadline - timedelta(minutes=1)).recap_missed == []
    late = tick(session, deadline + timedelta(minutes=1))
    assert late.recap_missed == [run_of(session).id]
    assert run_of(session).recap_missed_at is not None
    assert tick(session, deadline + timedelta(hours=1)).recap_missed == []
    [status] = ps.run_statuses(session)
    assert status.recap_missed and status.recap_deadline_at == deadline


def test_recap_follows_even_when_the_shorts_part_failed_after_mining(
    session: Session, stream: LiveStream
) -> None:
    mined(session)
    run = run_of(session)
    run.state = ps.PostStreamState.failed.value
    run.error = "no Short rendered"
    session.add(run)
    session.commit()
    now = SHORTS_WINDOW_OVER
    for _ in range(8):
        tick(session, now)
        drain_all(session, now)
        now += STEP
    assert recap_of(session)["state"] == ps.RecapState.done


def test_a_disconnected_account_advances_no_recap_step(
    session: Session, stream: LiveStream
) -> None:
    mined(session)
    count = len(jobs(session))
    report = tick(session, SHORTS_WINDOW_OVER, disconnected)
    assert report.recap_jobs == [] and len(jobs(session)) == count
    assert recap_of(session) == {}


def test_ticks_never_approve_or_send(session: Session, stream: LiveStream) -> None:
    now = mined(session)
    now = max(now, SHORTS_WINDOW_OVER)
    for _ in range(8):
        tick(session, now, connected)
        drain_all(session, now)
        now += STEP
    assert session.exec(select(Approval)).all() == []
    assert session.exec(select(ArchiveApproval)).all() == []
    pubs = session.exec(select(Publication).order_by(col(Publication.id))).all()
    assert pubs and all(p.status == "draft" and p.remote_id is None for p in pubs)
    run = session.exec(select(PostStreamRun)).one()
    assert run.archive_applied_at is None


# --- the story map adapter ------------------------------------------------------------------


def _llm_story() -> list[dict[str, object]]:
    cuts = [DURATION * i / 6 for i in range(7)]
    return [
        {"segment": name, "start": cuts[i], "end": cuts[i + 1]}
        for i, name in enumerate(gm.STORY_SEGMENTS)
    ]


def test_story_map_becomes_a_recap_segment_map_with_escalation() -> None:
    seg_map = ps.story_segment_map(_llm_story())
    kinds = [s.kind for s in seg_map.segments]
    assert kinds == [*mr.STORY, "exfil", "debrief"]
    contact, escalation = seg_map.segments[2], seg_map.segments[3]
    assert contact.start_s == DURATION * 2 / 6 and escalation.end_s == DURATION * 3 / 6
    assert contact.end_s == escalation.start_s


def test_heuristic_story_also_becomes_a_valid_segment_map() -> None:
    spans = [
        EventSpan(kind="gunfire", start=t, end=t + 3.0, peak=0.9) for t in range(3000, 5000, 20)
    ]
    story = gm.heuristic_story(spans, DURATION)
    rows = [{"segment": s.segment, "start": s.start, "end": s.end} for s in story]
    seg_map = ps.story_segment_map(rows)
    assert seg_map.segments[0].start_s == 0.0 and seg_map.segments[-1].end_s == DURATION


def test_an_unknown_or_degenerate_story_is_a_recap_error() -> None:
    with pytest.raises(mr.RecapError):
        ps.story_segment_map([{"segment": "lobby", "start": 0, "end": 10}])
    story = _llm_story()
    story[2] = {**story[2], "end": story[2]["start"]}
    with pytest.raises(mr.RecapError):
        ps.story_segment_map(story)


def test_the_recap_renders_with_hard_cuts_but_keeps_its_timing_and_chapters() -> None:
    edit = mr.build_recap_edit(
        mr.RecapPlan(
            ps.story_segment_map(_llm_story()),
            (
                mr.RecapSpan("briefing", Fraction(10), Fraction(20)),
                mr.RecapSpan("insertion", Fraction(1300), Fraction(1310)),
            ),
            FPS_24,
        ),
        {(10.0, 20.0): "/w/a.mp4", (1300.0, 1310.0): "/w/b.mp4"},
    )
    assert any(isinstance(i, Transition) for t in edit.tracks for i in t.items)
    cut = ps.hard_cuts(edit)
    assert not any(isinstance(i, Transition) for t in cut.tracks for i in t.items)
    assert cut.duration == edit.duration and cut.markers == edit.markers
