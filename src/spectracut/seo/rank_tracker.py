# SPDX-License-Identifier: AGPL-3.0-or-later
"""Daily rank and search-traffic tracking for every uploaded video's target queries.

``track_due`` runs on every scheduler tick and is idempotent per UTC day: a (publication, query,
day) row is written once, so the YouTube search call is made at most once per query per day.
``search.list`` costs 100 quota units of the default 10,000 a day
(https://developers.google.com/youtube/v3/determine_quota_cost), so at most
``MAX_QUERIES_PER_VIDEO`` queries are tracked per video.

Search-traffic share comes from YouTube Analytics views by ``insightTrafficSourceType``
(``YT_SEARCH`` against all sources;
https://developers.google.com/youtube/analytics/dimensions#Traffic_Source_Dimensions). Analytics
data settles after about two days, so the share is recorded for ``REPORT_LAG_DAYS`` ago.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any

from sqlmodel import Session, col, select

from spectracut.db.models import Publication, RankObservation, SearchTrafficShare

MAX_QUERIES_PER_VIDEO = 5
SEARCH_DEPTH = 50
REPORT_LAG_DAYS = 2


def _queries(publication: Publication) -> list[str]:
    try:
        payload = json.loads(publication.payload)
    except ValueError:
        return []
    queries = payload.get("target_queries") or []
    return [str(q) for q in queries][:MAX_QUERIES_PER_VIDEO]


def position_of(results: list[dict[str, Any]], video_id: str) -> int | None:
    for i, row in enumerate(results):
        if row.get("video_id") == video_id:
            return int(row.get("position") or i + 1)
    return None


def track_due(session: Session, youtube: Any, now: datetime) -> int:
    """Record today's positions and the search-traffic share for every uploaded video that has
    target queries; returns the number of rows written."""
    today = now.date()
    report_day = today - timedelta(days=REPORT_LAG_DAYS)
    written = 0
    pubs = session.exec(select(Publication).where(col(Publication.remote_id).is_not(None))).all()
    for pub in pubs:
        queries = _queries(pub)
        if not queries or pub.id is None or not pub.remote_id:
            continue
        done = set(
            session.exec(
                select(RankObservation.query).where(
                    RankObservation.publication_id == pub.id, RankObservation.day == today
                )
            ).all()
        )
        for query in queries:
            if query in done:
                continue
            results = youtube.search(query, max_results=SEARCH_DEPTH)
            session.add(
                RankObservation(
                    project_id=pub.project_id,
                    publication_id=pub.id,
                    video_id=pub.remote_id,
                    query=query,
                    day=today,
                    position=position_of(results, pub.remote_id),
                    checked_at=now,
                )
            )
            written += 1
        has_share = session.exec(
            select(SearchTrafficShare.id).where(
                SearchTrafficShare.publication_id == pub.id, SearchTrafficShare.day == report_day
            )
        ).first()
        if has_share is None:
            report = youtube.traffic_sources(pub.remote_id, report_day)
            search_views = int(report.get("yt_search_views", 0))
            total = int(report.get("total_views", 0))
            session.add(
                SearchTrafficShare(
                    project_id=pub.project_id,
                    publication_id=pub.id,
                    video_id=pub.remote_id,
                    day=report_day,
                    search_views=search_views,
                    total_views=total,
                    share=round(search_views / total, 4) if total else 0.0,
                    checked_at=now,
                )
            )
            written += 1
    session.commit()
    return written


def history(session: Session, publication_id: int, query: str) -> list[tuple[date, int | None]]:
    """(day, position) for one video and query, oldest first."""
    rows = session.exec(
        select(RankObservation)
        .where(RankObservation.publication_id == publication_id, RankObservation.query == query)
        .order_by(col(RankObservation.day))
    ).all()
    return [(r.day, r.position) for r in rows]
