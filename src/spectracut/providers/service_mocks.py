# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mock providers: every external service has one, so dev and CI never need credentials.

Mocks only record what they were asked to do, in memory. They never touch the network or disk.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from typing import Any

from spectracut.providers.base import Completion
from spectracut.providers.mock_text import MockTextProvider

# Query modifiers the search mocks derive their deterministic results from.
_MODIFIERS = (
    "recap",
    "gameplay",
    "funny moments",
    "tactics",
    "full mission",
    "milsim",
    "highlights",
    "best moments",
    "guide",
    "squad",
    "operation",
    "2026",
)


def _stable(text: str, mod: int) -> int:
    """A deterministic number in [0, mod) from ``text`` (no randomness in mocks)."""
    return zlib.crc32(text.encode()) % mod


@dataclass
class MockYouTube:
    """Records uploads, thumbnails and caption tracks; returns canned analytics."""

    uploads: list[dict[str, Any]] = field(default_factory=list)
    thumbnails: list[dict[str, Any]] = field(default_factory=list)
    captions: list[dict[str, Any]] = field(default_factory=list)
    playlists: list[dict[str, Any]] = field(default_factory=list)
    playlist_items: list[dict[str, Any]] = field(default_factory=list)
    localizations: list[dict[str, Any]] = field(default_factory=list)
    comments: list[dict[str, Any]] = field(default_factory=list)

    def upload(self, path: str, title: str, **meta: Any) -> str:
        video_id = f"mock-{len(self.uploads) + 1}"
        self.uploads.append({"id": video_id, "path": path, "title": title, **meta})
        return video_id

    def set_thumbnail(self, video_id: str, path: str) -> None:
        self.thumbnails.append({"id": video_id, "path": path})

    def insert_caption(self, video_id: str, srt: str, language: str) -> None:
        self.captions.append({"id": video_id, "srt": srt, "language": language})

    def create_playlist(self, title: str) -> str:
        playlist_id = f"mock-pl-{len(self.playlists) + 1}"
        self.playlists.append({"id": playlist_id, "title": title})
        return playlist_id

    def add_to_playlist(self, playlist_id: str, video_id: str, position: int) -> None:
        self.playlist_items.append({"playlist": playlist_id, "id": video_id, "position": position})

    def localize(self, video_id: str, localizations: Any) -> None:
        self.localizations.append({"id": video_id, "localizations": dict(localizations)})

    def post_comment(self, video_id: str, text: str) -> str:
        self.comments.append({"id": video_id, "text": text})
        return f"mock-c-{len(self.comments)}"

    def analytics(self, video_id: str) -> dict[str, Any]:
        return {"video_id": video_id, "views": 0, "watch_time_s": 0, "ctr": 0.0, "retention": []}

    # Rankings a test can pin: query -> video ids in result order (put first in ``search``).
    rankings: dict[str, list[str]] = field(default_factory=dict)
    searches: list[str] = field(default_factory=list)

    def search(self, query: str, max_results: int = 10) -> list[dict[str, Any]]:
        """Ranked video results for a query (``search.list``, type=video, order=relevance)."""
        self.searches.append(query)
        pinned = list(self.rankings.get(query, []))
        filler = [f"comp-{_stable(query, 997)}-{i}" for i in range(max_results)]
        ids = (pinned + [v for v in filler if v not in pinned])[:max_results]
        return [
            {
                "video_id": vid,
                "title": f"{query} {_MODIFIERS[i % len(_MODIFIERS)]}",
                "position": i + 1,
            }
            for i, vid in enumerate(ids)
        ]

    def video_details(self, video_ids: list[str]) -> list[dict[str, Any]]:
        """Title, tags and description (with chapter timestamps) per video (``videos.list``)."""
        out = []
        for n, vid in enumerate(video_ids):
            mods = [_MODIFIERS[(n + k) % len(_MODIFIERS)] for k in range(4)]
            out.append(
                {
                    "video_id": vid,
                    "title": f"Arma 3 {mods[0]} | {mods[1]}",
                    "tags": ["arma 3", f"arma 3 {mods[0]}", f"arma 3 {mods[1]}", mods[2]],
                    "description": (
                        f"Our {mods[0]}.\n\n0:00 Briefing\n1:30 {mods[1].title()}\n"
                        f"5:10 {mods[3].title()}"
                    ),
                }
            )
        return out

    def search_terms(self, channel_id: str) -> list[dict[str, Any]]:
        """The channel's YouTube-search terms (Analytics ``insightTrafficSourceDetail``,
        filtered to ``insightTrafficSourceType==YT_SEARCH``)."""
        return [
            {"term": "isd arma 3", "views": 420},
            {"term": "indian arma 3 unit", "views": 180},
            {"term": "arma 3 operation recap", "views": 95},
        ]

    def traffic_sources(self, video_id: str, day: Any) -> dict[str, Any]:
        """Views by traffic source for one video and day (Analytics, by
        ``insightTrafficSourceType``)."""
        total = 100 + _stable(f"{video_id}{day}", 400)
        return {"video_id": video_id, "yt_search_views": total // 4, "total_views": total}


@dataclass
class MockHands:
    """Records AlterLab Hands browser-task actions (X, Instagram, Facebook, TikTok)."""

    actions: list[dict[str, Any]] = field(default_factory=list)

    def act(self, site: str, action: str, **params: Any) -> dict[str, Any]:
        record = {"site": site, "action": action, **params}
        self.actions.append(record)
        return {"ok": True, "mock": True, **record}


@dataclass
class MockAlterLab:
    """Returns a fixture page for any scrape."""

    requests: list[str] = field(default_factory=list)

    def scrape(self, url: str) -> dict[str, Any]:
        self.requests.append(url)
        return {"url": url, "status": 200, "markdown": f"# Fixture page\n\nMock content for {url}."}

    def serp(self, query: str) -> dict[str, Any]:
        """A Google results page (``alterlab_serp``): organic, video carousel, related searches."""
        self.requests.append(f"serp:{query}")
        return {
            "query": query,
            "organic": [
                {"position": i + 1, "title": f"{query} {m}", "url": f"https://example.com/{i}"}
                for i, m in enumerate(_MODIFIERS[:5])
            ],
            "video_carousel": [
                {
                    "position": i + 1,
                    "title": f"{query} {m}",
                    "url": f"https://youtube.com/watch?v=c{i}",
                }
                for i, m in enumerate(_MODIFIERS[2:6])
            ],
            "related_searches": [f"{query} {m}" for m in _MODIFIERS[3:9]],
        }

    def keyword_ideas(self, seed: str) -> list[dict[str, Any]]:
        """Keyword ideas with monthly volume and competition 0..1 (``alterlab_keyword_ideas``)."""
        self.requests.append(f"keyword_ideas:{seed}")
        ideas = [
            seed,
            *(f"{seed} {m}" for m in _MODIFIERS),
            *(f"{m} {seed}" for m in _MODIFIERS[:4]),
        ]
        return [
            {
                "keyword": k,
                "volume": 50 + _stable(k, 9000),
                "competition": round(_stable(k[::-1], 100) / 100, 2),
            }
            for k in ideas
        ]

    def autocomplete(self, query: str, site: str = "youtube") -> dict[str, Any]:
        """Search-box suggestions (in order) and related searches for ``site``."""
        self.requests.append(f"autocomplete:{site}:{query}")
        return {
            "query": query,
            "suggestions": [f"{query} {m}" for m in _MODIFIERS[:8]],
            "related": [f"{m} {query}" for m in _MODIFIERS[8:]],
        }


@dataclass
class MockMusic:
    """A licensed-music library stand-in with an empty CC0 catalogue."""

    catalogue: list[dict[str, Any]] = field(default_factory=list)

    def search(self, query: str) -> list[dict[str, Any]]:
        return [t for t in self.catalogue if query.lower() in str(t.get("title", "")).lower()]


@dataclass
class LocalCpuWorker:
    """A CPU-only render worker on the local machine."""

    name: str = "local-cpu"
    capabilities: tuple[str, ...] = ("cpu", "ffmpeg")

    @property
    def kinds(self) -> tuple[str, ...]:
        """Every render job kind: the CPU fallback runs the same kinds as a GPU worker, slower."""
        from spectracut.render.queue import JobKind

        return tuple(JobKind)


@dataclass
class MockLLM:
    """Deterministic, schema-valid structured completions for CI (SpectraCut ``TextProvider``).

    Delegates to SpectraCut's ``MockTextProvider``: no network, no CLI, and it honours the schema's
    ``minItems``/``maxItems``, ``enum`` and ``minLength``.
    """

    name: str = "mock-llm"
    prompts: list[str] = field(default_factory=list)

    def complete(self, system: str, prompt: str, *, schema: dict[str, Any]) -> Completion:
        self.prompts.append(prompt)
        result: Completion = MockTextProvider().complete(system, prompt, schema=schema)
        return result
