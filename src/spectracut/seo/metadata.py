# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search-intent metadata from ranked keywords, and its merge into a publication payload.

YouTube limits (checked against the Data API reference, videos resource,
https://developers.google.com/youtube/v3/docs/videos#snippet.title and following):

- ``snippet.title``: at most 100 characters, no ``<`` or ``>``.
- ``snippet.description``: at most 5000 *bytes* (UTF-8; Devanagari is 3 bytes a character), no
  ``<`` or ``>``.
- ``snippet.tags``: at most 500 characters in total; commas between tags count, and a tag with a
  space counts as if wrapped in quotation marks.
- ``snippet.categoryId``: 20 is Gaming (``videoCategories.list``).
- ``localizations``: per-language title and description; requires ``snippet.defaultLanguage``
  (https://developers.google.com/youtube/v3/docs/videos#localizations).
- Hashtags: the first three hashtags in a description show above the title, and a video with more
  than 60 hashtags has all of them ignored (https://support.google.com/youtube/answer/6390658).
- Search shows roughly the first 150 characters of a description, so the primary keyword goes
  there.

Caption tracks go up with ``captions.insert`` one language at a time
(https://developers.google.com/youtube/v3/docs/captions/insert).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, Field

from spectracut.db.models import AffiliateLink
from spectracut.distribution.chapters import Chapter, format_chapters
from spectracut.distribution.youtube import compose_description
from spectracut.seo.keywords import KeywordCandidate

TITLE_MAX = 100
DESCRIPTION_MAX_BYTES = 5000
TAGS_MAX = 500
SNIPPET_CHARS = 150
MAX_HASHTAGS = 3
PRIMARY_MAX = 60
GAMING_CATEGORY_ID = "20"
DEFAULT_LANGUAGE = "en"
TARGET_QUERIES = 5
PINNED_KEYWORDS = 5
SERIES_KINDS = ("recap", "funny moments", "tactics")


class Localization(BaseModel):
    title: str
    description: str


class CaptionTrack(BaseModel):
    language: str
    srt: str


class SeoMetadata(BaseModel):
    primary_keyword: str
    summary: str = ""
    title: str
    description_body: str
    description: str
    chapters: list[dict[str, Any]] = Field(default_factory=list)
    hashtags: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    category_id: str = GAMING_CATEGORY_ID
    default_language: str = DEFAULT_LANGUAGE
    pinned_comment_keywords: list[str] = Field(default_factory=list)
    localizations: dict[str, Localization] = Field(default_factory=dict)
    localized_bodies: dict[str, str] = Field(default_factory=dict)
    caption_tracks: list[CaptionTrack] = Field(default_factory=list)
    playlists: list[str] = Field(default_factory=list)
    target_queries: list[str] = Field(default_factory=list)


def clean_text(text: str) -> str:
    """Drop the characters YouTube rejects in titles and descriptions."""
    return text.replace("<", "").replace(">", "")


def fit_chars(text: str, limit: int) -> str:
    """``text`` cut at a word boundary to at most ``limit`` characters."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" |:-—")
    return cut or text[:limit]


def fit_bytes(text: str, limit: int = DESCRIPTION_MAX_BYTES) -> str:
    """``text`` cut to at most ``limit`` UTF-8 bytes without splitting a character."""
    data = text.encode()
    if len(data) <= limit:
        return text
    return data[:limit].decode(errors="ignore").rstrip()


def tag_cost(tags: Sequence[str]) -> int:
    """Characters ``tags`` count against the 500 limit (quotes for spaces, commas between)."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(0, len(tags) - 1)


def pick_tags(texts: Sequence[str], limit: int = TAGS_MAX) -> list[str]:
    tags: list[str] = []
    for text in texts:
        if text not in tags and tag_cost([*tags, text]) <= limit:
            tags.append(text)
    return tags


def hashtag(text: str) -> str:
    return "#" + "".join(w.capitalize() for w in re.split(r"\W+", text) if w)


def _title_case(text: str) -> str:
    return " ".join(w if any(c.isdigit() for c in w) else w.capitalize() for w in text.split())


def keyword_in(keyword: str, text: str) -> bool:
    return keyword.lower() in text.lower()


def primary(candidates: Sequence[KeywordCandidate]) -> str:
    """The best-ranked keyword short enough to lead a title."""
    for cand in candidates:
        if len(cand.text) <= PRIMARY_MAX:
            return cand.text
    raise ValueError("no keyword candidate short enough for a title")


def make_title(primary_kw: str, topic: str) -> str:
    """``Primary Keyword | topic`` within 100 characters; the keyword leads, so it always fits."""
    lead = _title_case(primary_kw)
    hook = " ".join(clean_text(topic).split())
    title = f"{lead} | {hook}" if hook and hook.lower() != primary_kw.lower() else lead
    return fit_chars(clean_text(title), TITLE_MAX)


def make_body(
    primary_kw: str, summary: str, hashtags: Sequence[str], budget: int = DESCRIPTION_MAX_BYTES
) -> str:
    """Description body within ``budget`` bytes: the keyword opens the first line, then the
    summary (shortened to fit), then the hashtags."""
    tail = f"\n\n{' '.join(hashtags)}" if hashtags else ""
    first = f"{_title_case(primary_kw)}: {' '.join(clean_text(summary).split())}".rstrip(": ")
    return fit_bytes(first, max(0, budget - len(tail.encode()))) + tail


def describe(
    primary_kw: str,
    summary: str,
    hashtags: Sequence[str],
    chapters: Sequence[Chapter],
    sponsor: str | None = None,
    links: Sequence[AffiliateLink] = (),
) -> tuple[str, str]:
    """(body, full description) with the full description inside 5000 bytes: the summary is
    what shrinks, never the chapters, disclosure, affiliate block or hashtags."""
    block = format_chapters(chapters)
    fixed = len(compose_description("", block, sponsor, links).encode())
    budget = DESCRIPTION_MAX_BYTES - fixed - (2 if fixed else 0)
    body = make_body(primary_kw, summary, hashtags, budget)
    return body, clean_text(compose_description(body, block, sponsor, links))


def series_playlists(
    candidates: Sequence[KeywordCandidate], kinds: Sequence[str] = SERIES_KINDS
) -> list[str]:
    """One keyword-named series playlist per content kind (the best candidate naming it)."""
    names: list[str] = []
    for kind in kinds:
        match = next((c.text for c in candidates if keyword_in(kind, c.text)), kind)
        name = _title_case(match)
        if name not in names:
            names.append(name)
    return names


_SRT_BLOCK = re.compile(r"(\d+\n[^\n]+ --> [^\n]+\n)(.*?)(?:\n\n|\n?$)", re.DOTALL)


def translate_srt(srt: str, language: str, llm: Any) -> str:
    """``srt`` with each cue's text translated into ``language``; numbering and timings kept."""
    blocks = _SRT_BLOCK.findall(srt.strip() + "\n")
    if not blocks:
        return ""
    lines = [text.replace("\n", " ") for _, text in blocks]
    schema = {
        "type": "object",
        "properties": {
            "lines": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
                "minItems": len(lines),
                "maxItems": len(lines),
            }
        },
        "required": ["lines"],
    }
    out = llm.complete(
        f"Translate each caption line into language {language}. Keep the order and the count.",
        "\n".join(lines),
        schema=schema,
    ).output
    translated = list(out["lines"])
    if len(translated) != len(lines):
        raise ValueError("translation changed the caption count")
    return "\n".join(f"{head}{text}\n" for (head, _), text in zip(blocks, translated, strict=True))


def _translate(texts: Mapping[str, str], language: str, llm: Any) -> dict[str, str]:
    schema = {
        "type": "object",
        "properties": {k: {"type": "string", "minLength": 1} for k in texts},
        "required": list(texts),
    }
    out = llm.complete(
        f"Translate each field into language {language} for a YouTube video. Keep proper nouns, "
        "game names and hashtags as they are.",
        "\n".join(f"{k}: {v}" for k, v in texts.items()),
        schema=schema,
    ).output
    return {k: str(out[k]) for k in texts}


def compose_within(
    body: str,
    chapters: Sequence[Chapter],
    sponsor: str | None = None,
    links: Sequence[AffiliateLink] = (),
) -> str:
    """Full description inside 5000 bytes: the body's tail is what gets cut, never the chapters,
    the disclosure or the affiliate block."""
    block = format_chapters(chapters)
    fixed = len(compose_description("", block, sponsor, links).encode())
    budget = max(0, DESCRIPTION_MAX_BYTES - fixed - (2 if fixed else 0))
    fitted = fit_bytes(clean_text(body), budget)
    return clean_text(compose_description(fitted, block, sponsor, links))


def localize(primary_kw: str, title: str, body: str, language: str, llm: Any) -> tuple[str, str]:
    """(title, description body) in ``language``; the primary keyword (usually a game or unit
    name searched in Latin script) is kept in the title, which stays within 100 characters."""
    got = _translate({"title": title, "description": body}, language, llm)
    loc_title = clean_text(got["title"])
    if not keyword_in(primary_kw, loc_title):
        loc_title = f"{_title_case(primary_kw)} | {loc_title}"
    return fit_chars(loc_title, TITLE_MAX), clean_text(got["description"])


def generate(
    candidates: Sequence[KeywordCandidate],
    topic: str,
    *,
    summary: str = "",
    chapters: Sequence[Chapter] = (),
    english_srt: str = "",
    llm: Any = None,
    languages: Sequence[str] = (DEFAULT_LANGUAGE, "hi"),
    category_id: str = GAMING_CATEGORY_ID,
    series_kinds: Sequence[str] = SERIES_KINDS,
) -> SeoMetadata:
    """Metadata for one video from its ranked keyword candidates."""
    if not candidates:
        raise ValueError("keyword research returned no candidates")
    primary_kw = primary(candidates)
    texts = [c.text for c in candidates]
    title = make_title(primary_kw, topic)
    tags_used = [hashtag(t) for t in texts if 1 < len(hashtag(t)) <= 30][:MAX_HASHTAGS]
    body, description = describe(primary_kw, summary or topic, tags_used, chapters)
    meta = SeoMetadata(
        primary_keyword=primary_kw,
        summary=summary or topic,
        title=title,
        description_body=body,
        description=description,
        chapters=[{"start_s": c.start_s, "title": c.title} for c in chapters],
        hashtags=tags_used,
        tags=pick_tags(texts),
        category_id=category_id,
        default_language=DEFAULT_LANGUAGE,
        pinned_comment_keywords=[t for t in texts if not keyword_in(t, title)][:PINNED_KEYWORDS],
        playlists=series_playlists(candidates, series_kinds),
        target_queries=texts[:TARGET_QUERIES],
    )
    for language in languages:
        if language == DEFAULT_LANGUAGE:
            meta.localized_bodies[language] = body
            meta.localizations[language] = Localization(title=title, description=description)
        elif llm is not None:
            loc_title, loc_body = localize(primary_kw, title, body, language, llm)
            meta.localized_bodies[language] = loc_body
            meta.localizations[language] = Localization(
                title=loc_title, description=compose_within(loc_body, chapters)
            )
    if english_srt:
        meta.caption_tracks.append(CaptionTrack(language=DEFAULT_LANGUAGE, srt=english_srt))
        for language in languages:
            if language != DEFAULT_LANGUAGE and llm is not None:
                srt = translate_srt(english_srt, language, llm)
                if srt:
                    meta.caption_tracks.append(CaptionTrack(language=language, srt=srt))
    return meta


def apply_seo(payload: Mapping[str, Any], meta: SeoMetadata) -> dict[str, Any]:
    """A copy of a publication payload carrying the SEO metadata.

    Call before ``publish_queue.create_draft`` (or ``update_draft``): the approval signs the
    payload hash, so localizations, caption tracks and playlists go out only once a human approved
    exactly these values. The sponsor disclosure and affiliate block are kept.
    """
    out = dict(payload)
    sponsor = payload.get("sponsor")
    links = [AffiliateLink(**link) for link in payload.get("affiliate_links", [])]
    chapters = [Chapter(**c) for c in payload.get("chapters", [])] or [
        Chapter(**c) for c in meta.chapters
    ]
    out["title"] = meta.title
    out["description_body"], out["description"] = describe(
        meta.primary_keyword, meta.summary, meta.hashtags, chapters, sponsor, links
    )
    out["tags"] = list(meta.tags)
    out["category_id"] = meta.category_id
    out["default_language"] = meta.default_language
    out["hashtags"] = list(meta.hashtags)
    out["localizations"] = {
        lang: {
            "title": loc.title,
            "description": out["description"]
            if lang == meta.default_language
            else compose_within(meta.localized_bodies.get(lang, ""), chapters, sponsor, links),
        }
        for lang, loc in meta.localizations.items()
    }
    if meta.caption_tracks:
        out["caption_tracks"] = [t.model_dump() for t in meta.caption_tracks]
    out["pinned_comment_keywords"] = list(meta.pinned_comment_keywords)
    out["playlists"] = list(meta.playlists)
    out["target_queries"] = list(meta.target_queries)
    out["primary_keyword"] = meta.primary_keyword
    return out
