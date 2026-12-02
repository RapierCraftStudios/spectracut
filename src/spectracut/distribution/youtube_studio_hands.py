# SPDX-License-Identifier: AGPL-3.0-or-later
"""YouTube features the Data API lacks, driven through AlterLab Hands on the holder's own Studio.

Platform facts, checked against the YouTube Data API reference and YouTube Help: the Data API has no
endpoints for end screens, cards, a Short's related video, community posts and polls, premieres,
channel-home sections or Thumbnail Test & Compare, so each goes through
``hands.act("youtube_studio", ...)`` on the account holder's own session. Every action requires
a connected account and a recorded approval of its exact payload (``require_action``); an
unapproved action makes no Hands call.
"""

from __future__ import annotations

from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from sqlmodel import Session

from spectracut.db.models import Publication
from spectracut.distribution.youtube_channel_ops import Account, NotConnected, require_action

SITE = "youtube_studio"
VARIANTS = 3
MAX_CARDS = 3


class Hands(Protocol):
    def act(self, site: str, action: str, **params: Any) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Candidate:
    """A video in the series that a link may point at, with its performance."""

    video_id: str
    views: int = 0
    retention: float = 0.0


def rank_related(candidates: Sequence[Candidate], exclude: str) -> list[Candidate]:
    """Best next videos first: retention, then views, then id for a stable order."""
    pool = [c for c in candidates if c.video_id != exclude]
    return sorted(pool, key=lambda c: (-c.retention, -c.views, c.video_id))


def plan_links(
    video_id: str, is_short: bool, candidates: Sequence[Candidate], recap_id: str | None = None
) -> dict[str, Any]:
    """A Short links its full recap or stream; a long video gets an end screen and cards."""
    if is_short:
        if not recap_id:
            raise ValueError(f"short {video_id} has no recap or stream to link")
        return {"video_id": video_id, "kind": "short", "related_video_id": recap_id}
    ranked = [c.video_id for c in rank_related(candidates, video_id)]
    if not ranked:
        raise ValueError(f"no other video in the series to link from {video_id}")
    return {
        "video_id": video_id,
        "kind": "long",
        "end_screen_video_id": ranked[0],
        "card_video_ids": ranked[:MAX_CARDS],
    }


def apply_links(
    session: Session,
    publication: Publication,
    hands: Hands,
    account: Account,
    plan: dict[str, Any],
) -> list[dict[str, Any]]:
    require_action(session, publication, "video_links", plan, account)
    if plan["kind"] == "short":
        return [
            hands.act(
                SITE,
                "set_related_video",
                video_id=plan["video_id"],
                related_video_id=plan["related_video_id"],
            )
        ]
    out = [
        hands.act(
            SITE,
            "set_end_screen",
            video_id=plan["video_id"],
            target_video_id=plan["end_screen_video_id"],
        )
    ]
    for target in plan["card_video_ids"]:
        out.append(hands.act(SITE, "add_card", video_id=plan["video_id"], target_video_id=target))
    return out


def post_community(
    session: Session,
    publication: Publication,
    hands: Hands,
    account: Account,
    text: str,
    poll_options: Sequence[str] = (),
    image_paths: Sequence[str] = (),
) -> dict[str, Any]:
    """A community post, or a poll when options are given, only after approval."""
    payload = {"text": text, "poll_options": list(poll_options), "image_paths": list(image_paths)}
    require_action(session, publication, "community_post", payload, account)
    action = "create_poll" if poll_options else "create_post"
    return hands.act(SITE, action, **payload)


def schedule_premiere(
    session: Session,
    publication: Publication,
    hands: Hands,
    account: Account,
    video_id: str,
    start_at: str,
) -> dict[str, Any]:
    payload = {"video_id": video_id, "start_at": start_at}
    require_action(session, publication, "premiere", payload, account)
    return hands.act(SITE, "schedule_premiere", **payload)


def update_channel_home(
    session: Session,
    publication: Publication,
    hands: Hands,
    account: Account,
    trailer_video_id: str,
    sections: Sequence[str],
    featured_playlist_id: str,
) -> dict[str, Any]:
    payload = {
        "trailer_video_id": trailer_video_id,
        "sections": list(sections),
        "featured_playlist_id": featured_playlist_id,
    }
    require_action(session, publication, "channel_home", payload, account)
    return hands.act(SITE, "update_channel_home", **payload)


def run_thumbnail_test(
    session: Session,
    publication: Publication,
    hands: Hands,
    account: Account,
    video_id: str,
    variant_paths: Sequence[str],
) -> dict[str, Any]:
    """Start a Test & Compare with exactly three variants (from the #389 generator)."""
    if len(variant_paths) != VARIANTS:
        raise ValueError(f"Test & Compare needs {VARIANTS} thumbnail variants")
    payload = {"video_id": video_id, "variant_paths": list(variant_paths)}
    require_action(session, publication, "thumbnail_test", payload, account)
    return hands.act(SITE, "start_thumbnail_test", **payload)


def record_thumbnail_winner(
    hands: Hands,
    account: Account,
    video_id: str,
    variant_paths: Sequence[str],
    learning: MutableMapping[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Read the finished test's winner and store it in ``learning``; None while it still runs."""
    if not account.connected:
        raise NotConnected(f"{account.workspace}/{account.project}: account is not connected")
    result = hands.act(SITE, "read_thumbnail_test", video_id=video_id)
    winner = result.get("winner")
    if winner is None:
        return None
    entry = {
        "video_id": video_id,
        "winner_index": int(winner),
        "winner_path": variant_paths[int(winner)],
        "workspace": account.workspace,
        "project": account.project,
    }
    learning[video_id] = entry
    return entry
