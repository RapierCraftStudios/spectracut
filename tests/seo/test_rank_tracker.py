# SPDX-License-Identifier: AGPL-3.0-or-later
"""Daily rank and search-traffic tracking for published videos' target queries."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

from sqlmodel import Session, select

from spectracut.api.projects import ensure_default_project
from spectracut.db.models import (
    Publication,
    RankObservation,
    Render,
    SearchTrafficShare,
    Video,
)
from spectracut.providers.service_mocks import MockYouTube
from spectracut.seo import rank_tracker

DAY1 = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
QUERIES = ["arma 3 operation recap", "isd arma 3"]


def publication(session: Session, remote_id: str | None, queries: list[str]) -> Publication:
    project = Video(
        title="ISD", slug=f"isd-{remote_id}", project_id=ensure_default_project(session).id or 0
    )
    session.add(project)
    session.commit()
    render = Render(
        project_id=project.id or 0,
        status="done",
        otio="{}",
        fps_num=30,
        frames=1,
        target_path="out.mp4",
    )
    session.add(render)
    session.commit()
    pub = Publication(
        project_id=project.id or 0,
        render_id=render.id or 0,
        payload=json.dumps({"target_queries": queries}),
        payload_hash="h",
        remote_id=remote_id,
        status="live" if remote_id else "draft",
    )
    session.add(pub)
    session.commit()
    session.refresh(pub)
    return pub


def test_records_one_position_per_query_per_day(session: Session) -> None:
    pub = publication(session, "vid-1", QUERIES)
    publication(session, None, ["draft query"])  # not uploaded: skipped
    yt = MockYouTube(rankings={QUERIES[0]: ["other", "vid-1"]})

    assert rank_tracker.track_due(session, yt, DAY1) == 3  # 2 ranks + 1 traffic share
    rows = session.exec(select(RankObservation)).all()
    assert {(r.query, r.day, r.position) for r in rows} == {
        (QUERIES[0], date(2026, 12, 2), 2),
        (QUERIES[1], date(2026, 12, 2), None),
    }
    assert all(r.project_id == pub.project_id and r.video_id == "vid-1" for r in rows)

    # Same day again: nothing new and no extra search calls.
    calls = len(yt.searches)
    assert rank_tracker.track_due(session, yt, DAY1 + timedelta(hours=6)) == 0
    assert len(yt.searches) == calls

    # Next day appends.
    yt.rankings[QUERIES[0]] = ["vid-1"]
    assert rank_tracker.track_due(session, yt, DAY1 + timedelta(days=1)) == 3
    assert rank_tracker.history(session, pub.id or 0, QUERIES[0]) == [
        (date(2026, 12, 2), 2),
        (date(2026, 12, 3), 1),
    ]


def test_records_search_traffic_share(session: Session) -> None:
    pub = publication(session, "vid-2", QUERIES[:1])
    rank_tracker.track_due(session, MockYouTube(), DAY1)
    [share] = session.exec(select(SearchTrafficShare)).all()
    assert share.publication_id == pub.id and share.project_id == pub.project_id
    assert share.day == date(2026, 11, 30)  # analytics lag
    assert share.total_views > 0
    assert share.share == round(share.search_views / share.total_views, 4)


def test_caps_queries_per_video(session: Session) -> None:
    publication(session, "vid-3", [f"q{i}" for i in range(9)])
    yt = MockYouTube()
    rank_tracker.track_due(session, yt, DAY1)
    assert len(yt.searches) == rank_tracker.MAX_QUERIES_PER_VIDEO
