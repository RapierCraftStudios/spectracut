# SPDX-License-Identifier: AGPL-3.0-or-later
"""Scheduling a live stream: one bundle, one approval of its exact hash, then providers (#476)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlmodel import Session, select

from spectracut.db.models import LiveApproval, LiveStream, LiveStreamStatus, Project
from spectracut.db.session import get_engine, migrate
from spectracut.distribution import publish_queue as queue
from spectracut.distribution.youtube_channel_ops import Account, NotConnected
from spectracut.live import schedule

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
START = datetime(2026, 12, 5, 19, 0, tzinfo=UTC)
ALL = {
    p: Account("ws", "isd", connected=True)
    for p in (schedule.YOUTUBE, schedule.DISCORD, schedule.X, schedule.INSTAGRAM)
}
YT_ONLY = {
    schedule.YOUTUBE: Account("ws", "isd", connected=True),
    schedule.DISCORD: Account("ws", "isd", connected=False),
}


class FakeYouTube:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.fail = fail

    def insert_broadcast(
        self, title: str, description: str, scheduled_start: str, privacy: str
    ) -> str:
        self.calls.append(("insert", title, description, scheduled_start, privacy))
        return f"bc{len(self.calls)}"

    def set_thumbnail(self, video_id: str, path: str) -> None:
        self.calls.append(("thumbnail", video_id, path))
        if self.fail:
            raise RuntimeError("thumbnail upload failed")


class FakeDiscord:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def create_scheduled_event(
        self, name: str, description: str, start: str, end: str, location: str
    ) -> str:
        self.calls.append((name, description, start, end, location))
        return "ev1"


class FakeHands:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def act(self, site: str, action: str, **params: Any) -> dict[str, Any]:
        self.calls.append((site, action, params))
        return {"ok": True, "post_id": "cp1"}


@pytest.fixture
def session(tmp_db: str) -> Iterator[Session]:
    migrate()  # the real schema, through the 0017 migration
    with Session(get_engine()) as s:
        yield s


@pytest.fixture
def isd(session: Session) -> Project:
    project = Project(name="ISD", slug="isd")
    session.add(project)
    session.commit()
    session.refresh(project)
    return project


def _op(**kw: Any) -> schedule.StreamOp:
    base: dict[str, Any] = {
        "title": "ISD Op Thunderclap | Arma 3 Milsim LIVE",
        "description": "Full op, live.",
        "scheduled_at": START,
        "privacy": "public",
        "thumbnail_path": "D:\\thumbs\\op.png",
        "community_text": "Op Thunderclap goes live Friday 19:00 UTC",
        "x_teaser": "Op Thunderclap live Friday",
        "instagram_teaser": "Friday: Op Thunderclap",
    }
    base.update(kw)
    return schedule.StreamOp(**base)


def _providers() -> tuple[FakeYouTube, FakeDiscord, FakeHands]:
    return FakeYouTube(), FakeDiscord(), FakeHands()


def _no_calls(yt: FakeYouTube, dc: FakeDiscord, hands: FakeHands) -> None:
    assert yt.calls == [] and dc.calls == [] and hands.calls == []


def test_schedule_isd_op_creates_broadcast_and_drafts_in_one_approval(
    session: Session, isd: Project
) -> None:
    stream = schedule.create_stream(session, isd.id or 0, _op(), ALL, NOW)
    assert stream.status == LiveStreamStatus.draft
    assert stream.payload_hash == queue.payload_hash(json.loads(stream.payload))
    yt, dc, hands = _providers()

    schedule.approve_stream(session, stream, "owner", stream.payload_hash, NOW)
    result = schedule.execute(session, stream, yt, dc, hands, ALL, NOW)

    assert yt.calls == [
        ("insert", _op().title, "Full op, live.", START.isoformat(), "public"),
        ("thumbnail", "bc1", "D:\\thumbs\\op.png"),
    ]
    assert dc.calls == [
        (_op().title, "Full op, live.", START.isoformat(), "2026-12-05T21:00:00+00:00", "YouTube")
    ]
    assert hands.calls == [
        (
            "youtube_studio",
            "create_post",
            {
                "text": "Op Thunderclap goes live Friday 19:00 UTC",
                "poll_options": [],
                "image_paths": [],
            },
        )
    ]
    assert result["done"]["x"] == {"draft": "Op Thunderclap live Friday"}
    assert result["done"]["instagram"] == {"draft": "Friday: Op Thunderclap"}
    assert result["skipped"] == {}
    assert stream.status == LiveStreamStatus.scheduled and stream.vod_id == "bc1"
    assert len(session.exec(select(LiveApproval)).all()) == 1
    bundle = schedule.load_bundle(stream)
    assert bundle["discord"]["entity_type"] == 3 and bundle["discord"]["privacy_level"] == 2


def test_no_provider_call_without_approval(session: Session, isd: Project) -> None:
    stream = schedule.create_stream(session, isd.id or 0, _op(), ALL, NOW)
    yt, dc, hands = _providers()
    with pytest.raises(queue.QueueConflict):  # a draft cannot be sent
        schedule.execute(session, stream, yt, dc, hands, ALL, NOW)
    stream.status = LiveStreamStatus.approved  # even forced past the state check
    with pytest.raises(queue.NotApproved):
        schedule.execute(session, stream, yt, dc, hands, ALL, NOW)
    _no_calls(yt, dc, hands)


def test_edit_invalidates_approval(session: Session, isd: Project) -> None:
    stream = schedule.create_stream(session, isd.id or 0, _op(), ALL, NOW)
    old_hash = stream.payload_hash
    schedule.approve_stream(session, stream, "owner", old_hash, NOW)
    edited = schedule.load_bundle(stream)
    edited["youtube"]["title"] = "Op Thunderclap (moved)"
    schedule.edit_bundle(session, stream, edited, NOW)
    assert stream.payload_hash != old_hash and stream.status == LiveStreamStatus.draft
    yt, dc, hands = _providers()
    stream.status = LiveStreamStatus.approved
    with pytest.raises(queue.NotApproved):
        schedule.execute(session, stream, yt, dc, hands, ALL, NOW)
    _no_calls(yt, dc, hands)
    stream.status = LiveStreamStatus.draft
    with pytest.raises(queue.StaleApproval):  # the old click cannot approve the new bundle
        schedule.approve_stream(session, stream, "owner", old_hash, NOW)
    schedule.approve_stream(session, stream, "owner", stream.payload_hash, NOW)
    schedule.execute(session, stream, yt, dc, hands, ALL, NOW)
    assert yt.calls[0][1] == "Op Thunderclap (moved)"


def test_tampered_payload_blocks(session: Session, isd: Project) -> None:
    stream = schedule.create_stream(session, isd.id or 0, _op(), ALL, NOW)
    schedule.approve_stream(session, stream, "owner", stream.payload_hash, NOW)
    bundle = schedule.load_bundle(stream)
    bundle["youtube"]["privacy"] = "private"
    stream.payload = json.dumps(bundle)  # written behind the queue's back
    yt, dc, hands = _providers()
    with pytest.raises(queue.NotApproved):
        schedule.execute(session, stream, yt, dc, hands, ALL, NOW)
    _no_calls(yt, dc, hands)


def test_discord_and_x_ig_skipped_when_not_connected(session: Session, isd: Project) -> None:
    stream = schedule.create_stream(session, isd.id or 0, _op(), YT_ONLY, NOW)
    bundle = schedule.load_bundle(stream)
    for platform in ("discord", "x", "instagram"):
        assert bundle[platform] == {"skipped": "not_connected"}, platform
    yt, dc, hands = _providers()
    schedule.approve_stream(session, stream, "owner", stream.payload_hash, NOW)
    result = schedule.execute(session, stream, yt, dc, hands, YT_ONLY, NOW)
    assert result["skipped"] == {
        "discord": "not_connected",
        "x": "not_connected",
        "instagram": "not_connected",
    }
    assert dc.calls == [] and stream.status == LiveStreamStatus.scheduled
    assert len(hands.calls) == 1


def test_discord_disconnected_after_approval_is_not_called(session: Session, isd: Project) -> None:
    stream = schedule.create_stream(session, isd.id or 0, _op(), ALL, NOW)
    schedule.approve_stream(session, stream, "owner", stream.payload_hash, NOW)
    yt, dc, hands = _providers()
    result = schedule.execute(session, stream, yt, dc, hands, {**ALL, **YT_ONLY}, NOW)
    assert dc.calls == [] and result["skipped"]["discord"] == "not_connected"


def test_youtube_not_connected_blocks_everything(session: Session, isd: Project) -> None:
    offline = {schedule.YOUTUBE: Account("ws", "isd", connected=False)}
    with pytest.raises(NotConnected):
        schedule.create_stream(session, isd.id or 0, _op(), offline, NOW)
    stream = schedule.create_stream(session, isd.id or 0, _op(), ALL, NOW)
    schedule.approve_stream(session, stream, "owner", stream.payload_hash, NOW)
    yt, dc, hands = _providers()
    with pytest.raises(NotConnected):
        schedule.execute(session, stream, yt, dc, hands, offline, NOW)
    _no_calls(yt, dc, hands)


def test_account_of_another_project_does_not_act(session: Session, isd: Project) -> None:
    other = {p: Account("ws", "other-brand", connected=True) for p in ALL}
    with pytest.raises(NotConnected):
        schedule.create_stream(session, isd.id or 0, _op(), other, NOW)
    stream = schedule.create_stream(session, isd.id or 0, _op(), ALL, NOW)
    assert stream.project_id == isd.id
    schedule.approve_stream(session, stream, "owner", stream.payload_hash, NOW)
    yt, dc, hands = _providers()
    with pytest.raises(NotConnected):
        schedule.execute(session, stream, yt, dc, hands, other, NOW)
    _no_calls(yt, dc, hands)


def test_retry_after_failure_does_not_duplicate_broadcast(session: Session, isd: Project) -> None:
    stream = schedule.create_stream(session, isd.id or 0, _op(), ALL, NOW)
    schedule.approve_stream(session, stream, "owner", stream.payload_hash, NOW)
    yt, dc, hands = FakeYouTube(fail=True), FakeDiscord(), FakeHands()
    with pytest.raises(queue.PublishFailed):
        schedule.execute(session, stream, yt, dc, hands, ALL, NOW)
    assert stream.status == LiveStreamStatus.failed and stream.vod_id == "bc1"
    assert stream.error == "thumbnail upload failed"
    yt.fail = False
    schedule.execute(session, stream, yt, dc, hands, ALL, NOW)  # same approval still matches
    assert [c[0] for c in yt.calls].count("insert") == 1
    assert stream.status == LiveStreamStatus.scheduled
    with pytest.raises(queue.QueueConflict):
        schedule.edit_bundle(session, stream, schedule.load_bundle(stream), NOW)
    assert session.get(LiveStream, stream.id) is not None


def test_create_stream_persists_live_stream_entity(session: Session, isd: Project) -> None:
    project_id = isd.id
    stream = schedule.create_stream(session, project_id or 0, _op(), YT_ONLY, NOW)
    stream_id = stream.id
    assert stream_id is not None
    session.expunge_all()  # read the row back from the database, not the identity map

    row = session.get(LiveStream, stream_id)
    assert row is not None
    assert row.project_id == project_id
    assert row.status == LiveStreamStatus.draft
    assert row.vod_id is None and row.error is None
    assert row.scheduled_at.replace(tzinfo=None) == START.replace(tzinfo=None)
    assert row.payload_hash == queue.payload_hash(schedule.load_bundle(row))
    assert schedule.load_bundle(row)["youtube"]["title"] == _op().title
    assert schedule.stream_approvals(session, row) == []  # nothing approved, nothing sent


def test_platform_facts_cite_official_docs() -> None:
    doc = schedule.__doc__ or ""
    for url in (
        "https://developers.google.com/youtube/v3/live/docs/liveBroadcasts/insert",
        "https://developers.google.com/youtube/v3/determine_quota_cost",
        "https://developers.google.com/youtube/v3/docs/thumbnails/set",
        "https://developers.google.com/youtube/v3/live/docs/liveBroadcasts)",
        "https://discord.com/developers/docs/resources/guild-scheduled-event",
    ):
        assert url in doc, url
    assert "lifeCycleStatus" in doc and "liveBroadcastContent" in doc
    for status in ("complete", "created", "live", "liveStarting", "ready", "revoked", "testing"):
        assert status in doc, status
    assert "upcoming" in doc
