# SPDX-License-Identifier: AGPL-3.0-or-later
"""Live chat spikes and "clip it" become stream-timeline markers and raise the miner (#477)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlmodel import Session, select

from spectracut.clips import gameplay_miner as gm
from spectracut.clips.audio_events import EventSpan
from spectracut.clips.live_chat import BIN_S, REACTION_LAG_S
from spectracut.db.models import LiveStream, Project, StreamMarker
from spectracut.db.session import get_engine, migrate
from spectracut.distribution.youtube_channel_ops import Account, NotConnected
from spectracut.live import chat_markers as cm

STARTED = datetime(2026, 12, 5, 19, 0, tzinfo=UTC)
CONNECTED = {"youtube": Account("ws", "isd", connected=True)}


class FakeChat:
    """liveChatMessages.list pages, one per call; records the tokens it was asked for."""

    def __init__(self, pages: list[list[tuple[float, str, str]]], interval_ms: int = 2000) -> None:
        self.pages = pages
        self.calls: list[tuple[str, str | None]] = []
        self.interval_ms = interval_ms

    def list_messages(self, live_chat_id: str, page_token: str | None) -> cm.LiveChatPage:
        self.calls.append((live_chat_id, page_token))
        n = len(self.calls) - 1
        items = self.pages[n] if n < len(self.pages) else []
        return cm.LiveChatPage(
            items=[cm.LiveChatItem(STARTED + timedelta(seconds=t), a, x) for t, a, x in items],
            next_page_token=f"p{n + 1}",
            polling_interval_ms=self.interval_ms,
        )


def baseline(t0: float, t1: float) -> list[tuple[float, str, str]]:
    """One quiet message every 5 s."""
    return [(t, f"u{int(t) % 7}", "ok") for t in range(int(t0), int(t1), 5)]


def burst(at: float, n: int = 20, text: str = "LOL") -> list[tuple[float, str, str]]:
    return [(at + i * 0.3, f"v{i}", text) for i in range(n)]


@pytest.fixture
def session(tmp_db: str) -> Iterator[Session]:
    migrate()
    with Session(get_engine()) as s:
        yield s


@pytest.fixture
def stream(session: Session) -> LiveStream:
    project = Project(name="ISD", slug="isd")
    session.add(project)
    session.commit()
    session.refresh(project)
    row = LiveStream(
        project_id=project.id or 0, scheduled_at=STARTED, payload="{}", payload_hash="", vod_id="v1"
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def tracker() -> cm.ChatTracker:
    return cm.ChatTracker(live_chat_id="chat1", started_at=STARTED)


def test_chat_spike_writes_one_marker_on_the_stream_timeline(
    session: Session, stream: LiveStream
) -> None:
    source = FakeChat([baseline(0, 600), burst(612.0), baseline(620, 700)])
    tr = tracker()
    assert cm.poll_once(session, stream, source, CONNECTED, tr) == []  # a flat baseline
    rows = cm.poll_once(session, stream, source, CONNECTED, tr)
    assert [(r.kind, r.source) for r in rows] == [("chat_spike", "live_chat")]
    assert rows[0].t_s == pytest.approx(610.0 - REACTION_LAG_S)
    assert rows[0].z >= 3.5
    assert cm.poll_once(session, stream, source, CONNECTED, tr) == []  # no duplicate
    timeline = cm.stream_markers(session, stream)
    assert [(m.kind, m.stream_id) for m in timeline] == [("chat_spike", stream.id)]
    # paging: each call carries the previous nextPageToken; the platform's interval is honoured
    assert source.calls == [("chat1", None), ("chat1", "p1"), ("chat1", "p2")]
    assert tr.next_poll_ms == 2000


def test_near_empty_chat_writes_no_spike(session: Session, stream: LiveStream) -> None:
    source = FakeChat([burst(30.0, n=10)])
    assert cm.poll_once(session, stream, source, CONNECTED, tracker()) == []


def test_platform_interval_is_floored(session: Session, stream: LiveStream) -> None:
    tr = tracker()
    cm.poll_once(session, stream, FakeChat([[]], interval_ms=10), CONNECTED, tr)
    assert tr.next_poll_ms == cm.MIN_POLL_MS


def test_clip_it_tokens_become_one_marker_per_bin(session: Session, stream: LiveStream) -> None:
    msgs = [
        (100.0, "a", "clip it!!"),
        (101.0, "b", "CLIP THAT"),
        (102.0, "c", "clip that lol"),
        (300.0, "d", "copy to clipboard"),  # negative: not a clip request
        (301.0, "e", "eclipse it"),  # negative
        (302.0, "f", "clipping"),  # negative
    ]
    rows = cm.poll_once(session, stream, FakeChat([msgs]), CONNECTED, tracker())
    assert [(r.kind, r.t_s) for r in rows] == [("clip_it", 100.0 - REACTION_LAG_S)]
    assert int(rows[0].t_s // BIN_S) == int((100.0 - REACTION_LAG_S) // BIN_S)


@pytest.mark.parametrize(
    "accounts",
    [
        {},
        {"youtube": Account("ws", "isd", connected=False)},
        {"youtube": Account("ws", "other-project", connected=True)},
    ],
)
def test_no_read_and_no_marker_without_a_connected_account_for_this_project(
    session: Session, stream: LiveStream, accounts: dict[str, Account]
) -> None:
    source = FakeChat([[(100.0, "a", "clip it")]])
    with pytest.raises(NotConnected):
        cm.poll_once(session, stream, source, accounts, tracker())
    assert source.calls == []
    assert session.exec(select(StreamMarker)).all() == []


def test_platform_facts_are_cited_from_the_official_docs() -> None:
    doc = Path(str(cm.__file__)).read_text(encoding="utf-8")
    for url in (
        "https://developers.google.com/youtube/v3/live/docs/liveChatMessages/list",
        "https://developers.google.com/youtube/v3/determine_quota_cost",
        "https://developers.google.com/youtube/v3/live/docs/liveChatMessages",
        "https://developers.google.com/youtube/v3/docs/videos",
    ):
        assert url in doc
    for fact in ("pollingIntervalMillis", "nextPageToken", "actualStartTime", "publishedAt"):
        assert fact in doc
    assert cm.LIVE_BROADCAST_CONTENT == {"live", "none", "upcoming"}
    assert cm.QUOTA_UNITS_PER_POLL == 5
    # the chat is only read: no send, insert or post call
    for verb in ("insert(", ".send", "post_", "hands.act"):
        assert verb not in doc


def test_chat_spike_markers_raise_the_miners_viral_score(
    session: Session, stream: LiveStream
) -> None:
    source = FakeChat([baseline(0, 600), burst(612.0)])
    tr = tracker()
    cm.poll_once(session, stream, source, CONNECTED, tr)
    cm.poll_once(session, stream, source, CONNECTED, tr)
    markers = cm.stream_markers(session, stream)
    assert markers
    spans = [EventSpan("laughter", 600.0, 604.0, 0.5, laughers=1)]
    start, end = 595.0, 625.0
    with_marker = gm.viral_score(gm.signal_terms(start, end, spans, None, markers))
    elsewhere = [StreamMarker(stream_id=1, t_s=3000.0, kind="chat_spike", z=8.0, source="x")]
    without = gm.viral_score(gm.signal_terms(start, end, spans, None, elsewhere))
    assert with_marker > without
