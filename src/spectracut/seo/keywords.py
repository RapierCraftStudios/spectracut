# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keyword research for one project's video: four sources merged into ranked candidates.

Sources (each candidate keeps the names of the sources that produced it):

- ``youtube_autocomplete`` / ``youtube_related``: YouTube search-box suggestions and related
  searches, fetched through AlterLab (YouTube publishes no autocomplete API).
- ``google_serp`` / ``google_video_carousel`` / ``keyword_ideas``: the Google results page and its
  video carousel (AlterLab ``alterlab_serp``) and keyword ideas with volume and competition
  (AlterLab ``alterlab_keyword_ideas``).
- ``competitor_tags`` / ``competitor_titles`` / ``competitor_chapters``: metadata of the
  top-ranking videos for the topic. ``search.list`` costs 100 quota units per call and
  ``videos.list`` 1 unit (https://developers.google.com/youtube/v3/determine_quota_cost);
  ``snippet.tags`` is only returned for videos the caller can read
  (https://developers.google.com/youtube/v3/docs/videos#snippet.tags).
- ``own_search_terms``: the project's own YouTube-search terms from YouTube Analytics, dimension
  ``insightTrafficSourceDetail`` filtered to ``insightTrafficSourceType==YT_SEARCH``
  (https://developers.google.com/youtube/analytics/dimensions#Traffic_Source_Dimensions).

Every candidate ends with a volume or a competition signal: candidates that no keyword-ideas row
covers get a competition estimate from how many top-ranking competitor videos already target them.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

MAX_WORDS = 8
COMPETITOR_VIDEOS = 10
_TIMESTAMP = re.compile(r"^\s*(?:\d+:)?\d{1,2}:\d{2}\s+(.+?)\s*$", re.MULTILINE)


@dataclass
class KeywordCandidate:
    text: str
    score: float = 0.0
    volume: int | None = None
    competition: float | None = None
    sources: list[str] = field(default_factory=list)
    signals: dict[str, Any] = field(default_factory=dict)
    rank: int = 0


def normalise_keyword(text: str) -> str:
    """Lower case, punctuation and ``#`` removed, whitespace collapsed (keeps Devanagari)."""
    kept = (
        ch if ch.isalnum() or unicodedata.category(ch).startswith("M") else " "
        for ch in text.lower()
    )
    return " ".join("".join(kept).split())


def chapter_titles(description: str) -> list[str]:
    """Chapter titles from ``M:SS Title`` lines in a video description."""
    return [m.group(1) for m in _TIMESTAMP.finditer(description)]


class _Pool:
    def __init__(self) -> None:
        self.items: dict[str, KeywordCandidate] = {}

    def add(self, text: str, source: str, **signals: Any) -> KeywordCandidate | None:
        key = normalise_keyword(text)
        if len(key) < 2 or len(key.split()) > MAX_WORDS:
            return None
        cand = self.items.setdefault(key, KeywordCandidate(text=key))
        if source not in cand.sources:
            cand.sources.append(source)
        for name, value in signals.items():
            if name not in cand.signals:
                cand.signals[name] = value
        return cand


def _contains(haystack: str, needle: str) -> bool:
    return f" {needle} " in f" {normalise_keyword(haystack)} "


def score(cand: KeywordCandidate) -> float:
    """Higher is better: volume, low competition, agreement across sources, autocomplete position,
    competitor usage and the channel's own search traffic."""
    vol = min(1.0, math.log10(1 + cand.volume) / 5) if cand.volume else 0.0
    comp = 1 - cand.competition if cand.competition is not None else 0.5
    agree = min(1.0, len(cand.sources) / 4)
    ac_rank = cand.signals.get("autocomplete_position")
    auto = 1 / float(ac_rank) if ac_rank else 0.0
    hits = min(1.0, float(cand.signals.get("competitor_hits", 0)) / 5)
    own = 1.0 if cand.signals.get("own_views") else 0.0
    return round(0.3 * vol + 0.2 * comp + 0.2 * agree + 0.15 * auto + 0.1 * hits + 0.05 * own, 4)


def research(
    project_slug: str,
    topic: str,
    *,
    alterlab: Any,
    youtube: Any,
    channel_id: str | None = None,
    seeds: Iterable[str] = (),
    limit: int = 50,
) -> list[KeywordCandidate]:
    """Ranked keyword candidates for ``topic`` in project ``project_slug``.

    ``alterlab`` and ``youtube`` are the project's connected providers (``registry.get_provider``),
    so nothing touches an account its holder has not connected.
    """
    pool = _Pool()
    queries = [topic, *seeds]
    for query in queries:
        auto = alterlab.autocomplete(query, site="youtube")
        for i, text in enumerate(auto.get("suggestions", [])):
            pool.add(text, "youtube_autocomplete", autocomplete_position=i + 1)
        for text in auto.get("related", []):
            pool.add(text, "youtube_related")

        serp = alterlab.serp(query)
        for row in serp.get("organic", []):
            pool.add(row["title"], "google_serp", serp_position=row.get("position"))
        for row in serp.get("video_carousel", []):
            pool.add(row["title"], "google_video_carousel", carousel_position=row.get("position"))
        for text in serp.get("related_searches", []):
            pool.add(text, "google_serp")

        for idea in alterlab.keyword_ideas(query):
            cand = pool.add(idea["keyword"], "keyword_ideas")
            if cand is not None:
                cand.volume = int(idea["volume"]) if idea.get("volume") is not None else None
                comp = idea.get("competition")
                cand.competition = float(comp) if comp is not None else None

    competitors = youtube.video_details(
        [r["video_id"] for r in youtube.search(topic, max_results=COMPETITOR_VIDEOS)]
    )
    for video in competitors:
        for tag in video.get("tags", []):
            pool.add(tag, "competitor_tags")
        pool.add(video.get("title", ""), "competitor_titles")
        for title in chapter_titles(video.get("description", "")):
            pool.add(title, "competitor_chapters")

    if channel_id:
        for row in youtube.search_terms(channel_id):
            pool.add(row["term"], "own_search_terms", own_views=int(row.get("views", 0)))

    texts = [
        " ".join([v.get("title", ""), " ".join(v.get("tags", [])), v.get("description", "")])
        for v in competitors
    ]
    for cand in pool.items.values():
        hits = sum(_contains(t, cand.text) for t in texts)
        cand.signals["competitor_hits"] = hits
        cand.signals["project"] = project_slug
        if cand.competition is None and texts:
            # Share of the top-ranking videos already targeting the phrase.
            cand.competition = round(hits / len(texts), 2)
            cand.signals["competition_from"] = "competitor_coverage"
        cand.score = score(cand)

    ranked = sorted(pool.items.values(), key=lambda c: (-c.score, c.text))[:limit]
    for i, cand in enumerate(ranked):
        cand.rank = i + 1
    return ranked
