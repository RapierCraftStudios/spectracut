# SPDX-License-Identifier: AGPL-3.0-or-later
"""Generated metadata stays inside YouTube's limits and leads with the primary keyword."""

from __future__ import annotations

from typing import Any

import pytest

from spectracut.distribution import publish_queue as queue
from spectracut.distribution.chapters import Chapter
from spectracut.providers.mock_text import MockTextProvider
from spectracut.seo import metadata as seo
from spectracut.seo.keywords import KeywordCandidate

CHAPTERS = [Chapter(0.0, "Briefing"), Chapter(90.0, "Insertion"), Chapter(310.0, "Extraction")]
SRT = "1\n00:00:00,000 --> 00:00:02,000\nhello team\n\n2\n00:00:02,500 --> 00:00:04,000\nmove out\n"


def hindi(system: str, prompt: str, schema: dict[str, Any]) -> Any:
    """A stand-in translator that answers in Devanagari (3 UTF-8 bytes a character)."""
    props = schema["properties"]
    if "lines" in props:
        return {"lines": ["नमस्ते टीम " * 3 for _ in range(props["lines"]["minItems"])]}
    return {k: "ऑपरेशन रीकैप " * 600 for k in props}


def cands(*texts: str) -> list[KeywordCandidate]:
    return [KeywordCandidate(text=t, score=1 - i / 100, rank=i + 1) for i, t in enumerate(texts)]


def meta_for(candidates: list[KeywordCandidate], topic: str = "Operation Iron Monsoon") -> Any:
    return seo.generate(
        candidates,
        topic,
        summary="ISD clears a jungle valley at night. " * 300,
        chapters=CHAPTERS,
        english_srt=SRT,
        llm=MockTextProvider(respond=hindi),
    )


def assert_limits(meta: seo.SeoMetadata) -> None:
    assert len(meta.title) <= 100
    assert len(meta.description.encode()) <= 5000
    assert seo.tag_cost(meta.tags) <= 500
    assert seo.keyword_in(meta.primary_keyword, meta.title)
    assert seo.keyword_in(meta.primary_keyword, meta.description[:150])
    for loc in meta.localizations.values():
        assert len(loc.title) <= 100 and len(loc.description.encode()) <= 5000
        assert "<" not in loc.title + loc.description and ">" not in loc.title + loc.description


def test_isd_metadata_passes_youtube_limits(isd_candidates: list[KeywordCandidate]) -> None:
    meta = meta_for(isd_candidates)
    assert_limits(meta)
    assert meta.primary_keyword == isd_candidates[0].text


def test_long_keyword_topic_and_many_tags_still_fit() -> None:
    long_kw = "arma 3 indian spearhead division operation recap " * 3
    many = [f"arma 3 keyword number {i}" for i in range(80)]
    meta = meta_for(cands(long_kw, *many), topic="<b>" + "Night raid on the valley " * 10 + "</b>")
    assert_limits(meta)
    assert meta.primary_keyword == "arma 3 keyword number 0"  # the long one cannot lead a title
    assert "<" not in meta.title + meta.description and ">" not in meta.title + meta.description
    assert len(meta.tags) < 81


def test_description_has_hashtags_chapters_category_and_localizations() -> None:
    meta = meta_for(
        cands("arma 3 operation recap", "arma 3 funny moments", "arma 3 tactics", "isd")
    )
    assert meta.hashtags == ["#Arma3OperationRecap", "#Arma3FunnyMoments", "#Arma3Tactics"]
    assert " ".join(meta.hashtags) in meta.description
    assert "Chapters\n0:00 Briefing\n1:30 Insertion\n5:10 Extraction" in meta.description
    assert meta.category_id == "20" and meta.default_language == "en"
    assert set(meta.localizations) == {"en", "hi"}
    assert "ऑपरेशन" in meta.localizations["hi"].description
    assert seo.keyword_in("arma 3 operation recap", meta.localizations["hi"].title)
    assert meta.pinned_comment_keywords and all(
        not seo.keyword_in(k, meta.title) for k in meta.pinned_comment_keywords
    )
    assert meta.target_queries[0] == "arma 3 operation recap"


def test_hindi_caption_track_keeps_timings() -> None:
    meta = meta_for(cands("arma 3 operation recap"))
    en, hi = meta.caption_tracks
    assert (en.language, en.srt) == ("en", SRT)
    assert hi.language == "hi" and "नमस्ते" in hi.srt
    timing = [line for line in SRT.splitlines() if "-->" in line]
    assert [line for line in hi.srt.splitlines() if "-->" in line] == timing


def test_series_playlists_are_keyword_named() -> None:
    meta = meta_for(cands("arma 3 operation recap", "arma funny moments", "how isd runs an op"))
    assert meta.playlists == ["Arma 3 Operation Recap", "Arma Funny Moments", "Tactics"]


def test_no_candidates_is_an_error() -> None:
    with pytest.raises(ValueError):
        seo.generate([], "topic")


def test_apply_seo_changes_the_approved_payload_hash() -> None:
    base = {
        "platform": "youtube",
        "title": "T",
        "description_body": "",
        "description": "",
        "chapters": [{"start_s": c.start_s, "title": c.title} for c in CHAPTERS],
        "tags": [],
        "captions_srt": SRT,
        "sponsor": "Acme",
        "affiliate_links": [],
    }
    meta = meta_for(cands("arma 3 operation recap"))
    out = seo.apply_seo(base, meta)
    assert base["title"] == "T"  # input not mutated
    assert queue.payload_hash(out) != queue.payload_hash(base)
    assert out["description"].startswith("Sponsored by Acme.")  # disclosure kept first
    assert seo.keyword_in("arma 3 operation recap", out["description"][:150])
    assert set(out["localizations"]) == {"en", "hi"}
    assert [t["language"] for t in out["caption_tracks"]] == ["en", "hi"]
    assert out["target_queries"] == ["arma 3 operation recap"]
