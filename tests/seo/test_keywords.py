# SPDX-License-Identifier: AGPL-3.0-or-later
"""Keyword research for an ISD recap through the registry's providers (mocks, no credentials)."""

from __future__ import annotations

from spectracut.providers.registry import Service, get_provider
from spectracut.seo.keywords import KeywordCandidate, chapter_titles, normalise_keyword, research

from .conftest import ISD_CHANNEL, ISD_PROJECT, ISD_RECAP

SOURCE_GROUPS = {
    "autocomplete and related": {"youtube_autocomplete", "youtube_related"},
    "serp and keyword ideas": {"google_serp", "google_video_carousel", "keyword_ideas"},
    "competitor metadata": {"competitor_tags", "competitor_titles", "competitor_chapters"},
    "own search terms": {"own_search_terms"},
}


def test_isd_recap_research_returns_20_ranked_candidates_with_signals_and_sources(
    isd_candidates: list[KeywordCandidate],
) -> None:
    assert len(isd_candidates) >= 20
    assert [c.rank for c in isd_candidates] == list(range(1, len(isd_candidates) + 1))
    scores = [c.score for c in isd_candidates]
    assert scores == sorted(scores, reverse=True)
    for cand in isd_candidates:
        assert cand.volume is not None or cand.competition is not None, cand
        assert cand.sources, cand
        assert cand.signals["project"] == ISD_PROJECT


def test_every_source_kind_contributes(isd_candidates: list[KeywordCandidate]) -> None:
    seen = {s for c in isd_candidates for s in c.sources}
    for name, group in SOURCE_GROUPS.items():
        assert seen & group, f"no candidate from {name}"


def test_duplicates_merge_their_sources() -> None:
    cands = research(
        ISD_PROJECT,
        ISD_RECAP,
        alterlab=get_provider(Service.alterlab, env={}),
        youtube=get_provider(Service.youtube, env={}),
        channel_id=ISD_CHANNEL,
        limit=500,
    )
    texts = [c.text for c in cands]
    assert len(texts) == len(set(texts))
    recap = next(c for c in cands if c.text == "arma 3 operation recap")
    assert {"keyword_ideas", "own_search_terms"} <= set(recap.sources)
    assert recap.volume is not None and recap.signals["own_views"] == 95


def test_no_own_search_terms_without_a_connected_channel() -> None:
    youtube = get_provider(Service.youtube, env={})
    cands = research(
        ISD_PROJECT, ISD_RECAP, alterlab=get_provider(Service.alterlab, env={}), youtube=youtube
    )
    assert all("own_search_terms" not in c.sources for c in cands)


def test_normalise_and_chapter_titles() -> None:
    assert normalise_keyword("  #Arma_3   Operation, RECAP! ") == "arma 3 operation recap"
    assert normalise_keyword("ऑपरेशन रीकैप") == "ऑपरेशन रीकैप"
    assert chapter_titles("intro\n0:00 Briefing\n1:02:03 Extraction\nnot 5 a chapter") == [
        "Briefing",
        "Extraction",
    ]
