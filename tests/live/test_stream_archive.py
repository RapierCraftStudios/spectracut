# SPDX-License-Identifier: AGPL-3.0-or-later
"""Stream archive ops (#479): title and description cleanup, chapters and the series playlist
are applied through the Data API only after one recorded approval of the exact payload."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlmodel import Session, select

from spectracut.db.models import (
    ArchiveApproval,
    LiveStream,
    LiveStreamStatus,
    PostStreamRun,
    Project,
    YoutubeVod,
)
from spectracut.db.session import get_engine, migrate
from spectracut.distribution import publish_queue as queue
from spectracut.distribution.youtube_channel_ops import Account, NotConnected
from spectracut.live import stream_archive as sa

NOW = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)
ACCOUNT = Account("ws", "isd", connected=True)
STORY = [
    {"segment": "briefing", "start": 0.0, "end": 900.0},
    {"segment": "insertion", "start": 900.0, "end": 1800.0},
    {"segment": "first_contact", "start": 1800.0, "end": 3600.0},
    {"segment": "climax", "start": 3600.0, "end": 5400.0},
    {"segment": "exfil", "start": 5400.0, "end": 6600.0},
    {"segment": "debrief", "start": 6600.0, "end": 7200.0},
]
BUNDLE = {
    "youtube": {
        "title": "🔴 LIVE: Operation Iron Monsoon | ISD Arma 3",
        "description": "Going live at 19:00 IST!\nOperation Iron Monsoon with the ISD.\n"
        "Set a reminder so you don't miss it.\nJoin our Discord.",
    }
}


class Recorder:
    """A Data API double that records every call it receives."""

    def __init__(self, fail: str | None = None) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.fail = fail

    def update_video(self, video_id: str, title: str, description: str, category_id: str) -> None:
        self.calls.append(("videos.update", video_id, title, description, category_id))
        if self.fail == "update":
            raise RuntimeError("quotaExceeded")

    def create_playlist(self, title: str) -> str:
        self.calls.append(("playlists.insert", title))
        return f"PL{len(self.calls)}"

    def add_to_playlist(self, playlist_id: str, video_id: str, position: int) -> None:
        self.calls.append(("playlistItems.insert", playlist_id, video_id, position))


@pytest.fixture
def session(tmp_db: str) -> Iterator[Session]:
    migrate()
    with Session(get_engine()) as s:
        yield s


def make_run(session: Session, slug: str = "isd", vod_id: str = "vod1") -> PostStreamRun:
    project = session.exec(select(Project).where(Project.slug == slug)).first()
    if project is None:
        project = Project(name=slug.upper(), slug=slug)
        session.add(project)
        session.commit()
        session.refresh(project)
    stream = LiveStream(
        project_id=project.id or 0,
        scheduled_at=NOW - timedelta(hours=3),
        status=LiveStreamStatus.scheduled.value,
        payload=json.dumps(BUNDLE),
        payload_hash="",
        vod_id=vod_id,
    )
    vod = YoutubeVod(vod_id=vod_id, channel_id="UC1", duration_s=7200.0, live_status="was_live")
    session.add(stream)
    session.add(vod)
    session.commit()
    session.refresh(stream)
    run = PostStreamRun(
        stream_id=stream.id or 0,
        state="done",
        deadline_at=NOW,
        vod_id=vod_id,
        story=json.dumps(STORY),
    )
    sa.set_archive(run, sa.build_archive(session, stream, vod, STORY), NOW)
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def approve(session: Session, run: PostStreamRun) -> ArchiveApproval:
    return sa.approve_archive(session, run, "yash", run.archive_hash or "", NOW)


# --- drafting -------------------------------------------------------------------------------


def test_title_loses_its_live_markers() -> None:
    assert sa.clean_title("🔴 LIVE: Operation Iron Monsoon | ISD Arma 3") == (
        "Operation Iron Monsoon | ISD Arma 3"
    )
    assert sa.clean_title("[LIVE] Op Kestrel - starting soon") == "Op Kestrel"
    assert sa.clean_title("Op <Kestrel> (live)") == "Op Kestrel"
    assert len(sa.clean_title("Op " + "x" * 200)) <= sa.TITLE_MAX


def test_titles_without_live_markers_are_left_alone() -> None:
    for title in ("Delivering the Oliver report", "Alive in Altis", "Op Livewire", "Liveries"):
        assert sa.clean_title(title) == title


def test_description_drops_lines_that_only_made_sense_before_the_stream() -> None:
    out = sa.clean_description(BUNDLE["youtube"]["description"])
    assert out == "Operation Iron Monsoon with the ISD.\nJoin our Discord."
    assert sa.clean_description("Our live server rules: no TK.") == "Our live server rules: no TK."


def test_chapters_follow_the_story_map() -> None:
    chapters = sa.story_chapters(STORY)
    assert [c.title for c in chapters] == [
        "Briefing",
        "Insertion",
        "First Contact",
        "Climax",
        "Exfil",
        "Debrief",
    ]
    assert chapters[0].start_s == 0.0


def test_no_chapters_unless_youtube_would_show_them() -> None:
    assert sa.story_chapters(STORY[:2]) == []  # fewer than three
    late = [{**STORY[0], "start": 30.0}, *STORY[1:]]
    assert sa.story_chapters(late) == []  # the first must be at 0:00
    short = [*STORY[:-1], {"segment": "debrief", "start": 6600.0, "end": 6605.0}]
    assert sa.story_chapters(short) == []  # one under ten seconds


def test_payload_has_the_cleaned_title_description_chapters_and_series(session: Session) -> None:
    payload = sa.load_archive(make_run(session))
    assert payload["video_id"] == "vod1"
    assert payload["title"] == "Operation Iron Monsoon | ISD Arma 3"
    desc = payload["description"]
    assert desc.startswith("Operation Iron Monsoon with the ISD.")
    assert "0:00:00 Briefing\n0:15:00 Insertion\n0:30:00 First Contact" in desc
    assert "Going live" not in desc
    assert payload["playlist"] == {
        "series_key": "isd-streams",
        "title": "ISD — Mission streams",
        "playlist_id": None,
        "position": 0,
    }


# --- R5 / R2: applied only after one recorded approval --------------------------------------


def test_nothing_is_applied_without_an_approval(session: Session) -> None:
    run = make_run(session)
    provider = Recorder()
    with pytest.raises(queue.NotApproved):
        sa.apply_archive(session, run, provider, ACCOUNT, NOW)
    assert provider.calls == []
    assert run.archive_applied_at is None


def test_an_approval_of_a_stale_hash_is_refused(session: Session) -> None:
    run = make_run(session)
    with pytest.raises(queue.StaleApproval):
        sa.approve_archive(session, run, "yash", "0" * 64, NOW)
    assert session.exec(select(ArchiveApproval)).all() == []


def test_editing_the_payload_after_approval_needs_a_new_approval(session: Session) -> None:
    run = make_run(session)
    approve(session, run)
    payload = sa.load_archive(run)
    sa.edit_archive(session, run, {**payload, "title": "Operation Iron Monsoon"}, NOW)
    provider = Recorder()
    with pytest.raises(queue.NotApproved):
        sa.apply_archive(session, run, provider, ACCOUNT, NOW)
    assert provider.calls == []


def test_a_payload_changed_behind_its_hash_is_not_approved(session: Session) -> None:
    run = make_run(session)
    approve(session, run)
    run.archive = json.dumps({**sa.load_archive(run), "title": "sneaky"})
    provider = Recorder()
    with pytest.raises(queue.NotApproved):
        sa.apply_archive(session, run, provider, ACCOUNT, NOW)
    assert provider.calls == []


@pytest.mark.parametrize(
    "account",
    [Account("ws", "isd", connected=False), Account("ws", "someone-else", connected=True)],
)
def test_nothing_acts_on_an_account_not_connected_for_this_project(
    session: Session, account: Account
) -> None:
    run = make_run(session)
    approve(session, run)
    provider = Recorder()
    with pytest.raises(NotConnected):
        sa.apply_archive(session, run, provider, account, NOW)
    assert provider.calls == []


def test_one_approval_applies_title_description_chapters_and_series_playlist(
    session: Session,
) -> None:
    run = make_run(session)
    approve(session, run)
    provider = Recorder()
    result = sa.apply_archive(session, run, provider, ACCOUNT, NOW)
    update, create, add = provider.calls
    assert update[:3] == ("videos.update", "vod1", "Operation Iron Monsoon | ISD Arma 3")
    assert "0:00:00 Briefing" in update[3] and update[4] == "20"
    assert create == ("playlists.insert", "ISD — Mission streams")
    assert add == ("playlistItems.insert", result["playlist_id"], "vod1", 0)
    assert run.archive_applied_at is not None
    assert sa.archive_status(session, run) == "applied"
    assert sa.apply_archive(session, run, provider, ACCOUNT, NOW) == result
    assert len(provider.calls) == 3, "a second apply calls nothing"
    with pytest.raises(queue.QueueConflict):
        approve(session, run)


def test_the_next_stream_of_the_project_reuses_its_series_playlist(session: Session) -> None:
    first = make_run(session)
    approve(session, first)
    playlist = sa.apply_archive(session, first, Recorder(), ACCOUNT, NOW)["playlist_id"]
    second = make_run(session, vod_id="vod2")
    assert sa.load_archive(second)["playlist"]["playlist_id"] == playlist
    approve(session, second)
    provider = Recorder()
    sa.apply_archive(session, second, provider, ACCOUNT, NOW)
    assert [c[0] for c in provider.calls] == ["videos.update", "playlistItems.insert"]
    other = make_run(session, slug="other", vod_id="vod3")
    assert sa.load_archive(other)["playlist"]["playlist_id"] is None  # never another project's


def test_a_platform_error_is_recorded_and_nothing_counts_as_applied(session: Session) -> None:
    run = make_run(session)
    approve(session, run)
    assert sa.archive_status(session, run) == "approved"
    with pytest.raises(queue.PublishFailed, match="quotaExceeded"):
        sa.apply_archive(session, run, Recorder(fail="update"), ACCOUNT, NOW)
    assert run.archive_applied_at is None and run.archive_error == "quotaExceeded"
    assert sa.archive_status(session, run) == "failed"


# --- R9: platform facts cited ---------------------------------------------------------------


def test_platform_facts_are_cited_in_the_module() -> None:
    source = Path(sa.__file__).read_text(encoding="utf-8")
    for url in (
        "https://developers.google.com/youtube/v3/docs/videos/update",
        "https://developers.google.com/youtube/v3/docs/playlists/insert",
        "https://developers.google.com/youtube/v3/docs/playlistItems/insert",
        "https://developers.google.com/youtube/v3/determine_quota_cost",
        "https://support.google.com/youtube/answer/9884579",
    ):
        assert url in source
