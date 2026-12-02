# SPDX-License-Identifier: AGPL-3.0-or-later
"""YouTube channel ops through the Data API: playlists, captions, localizations, comments.

Every outward call needs a recorded human approval for the exact payload (``require_action``), and
only runs on an account its holder has connected. Platform facts, checked against the YouTube Data
API reference (developers.google.com/youtube/v3/docs): ``playlists.insert``,
``playlistItems.insert`` (``snippet.position`` orders an item), ``captions.insert`` (one track
per language),
``videos.update`` with ``localizations`` (title/description per language) and
``commentThreads.insert`` (a top-level comment). Pinning a comment is not exposed by the Data API,
so :func:`pin_comment` posts through the provider and the pin itself is a Studio step in
``youtube_studio_hands``. End screens, cards, related video, community posts and Test & Compare have
no API either.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from sqlmodel import Session, col, select

from spectracut.db.models import Approval, Publication
from spectracut.distribution import publish_queue as queue


class NotConnected(RuntimeError):
    """The account holder has not connected this account: nothing may act on it."""


class ChannelOpsProvider(Protocol):
    def create_playlist(self, title: str) -> str: ...

    def add_to_playlist(self, playlist_id: str, video_id: str, position: int) -> None: ...

    def insert_caption(self, video_id: str, srt: str, language: str) -> None: ...

    def localize(self, video_id: str, localizations: Mapping[str, Mapping[str, str]]) -> None: ...

    def post_comment(self, video_id: str, text: str) -> str: ...


@dataclass(frozen=True)
class Account:
    """The connected account an operation acts on, scoped to a workspace and project."""

    workspace: str
    project: str
    connected: bool = False


@dataclass
class Series:
    """A series playlist: ``video_ids`` is its current order; the trailer always leads."""

    key: str
    title: str
    playlist_id: str | None = None
    trailer_video_id: str | None = None
    video_ids: list[str] = field(default_factory=list)


@dataclass
class ChannelSyncResult:
    video_id: str
    playlists: dict[str, str] = field(default_factory=dict)
    positions: dict[str, int] = field(default_factory=dict)
    captions: list[str] = field(default_factory=list)
    localized: list[str] = field(default_factory=list)


def record_action_approval(
    session: Session,
    publication: Publication,
    action: str,
    payload: Mapping[str, Any],
    approved_by: str,
    now: datetime | None = None,
) -> Approval:
    """Record a human approval of one non-upload action's exact payload."""
    row = Approval(
        publication_id=publication.id or 0,
        approved_by=approved_by,
        payload_hash=queue.payload_hash(payload),
        action=action,
    )
    if now is not None:
        row.approved_at = now
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def require_action(
    session: Session,
    publication: Publication,
    action: str,
    payload: Mapping[str, Any],
    account: Account,
) -> Approval:
    """The gate for every channel-ops call: a connected account and an approval of this payload."""
    if not account.connected:
        raise NotConnected(f"{account.workspace}/{account.project}: account is not connected")
    current = queue.payload_hash(payload)
    for approval in reversed(queue.approvals(session, publication)):
        if approval.action == action and approval.payload_hash == current:
            return approval
    raise queue.NotApproved(f"no approval of action {action!r} for payload {current[:12]}")


def sync_upload(
    session: Session,
    publication: Publication,
    provider: ChannelOpsProvider,
    account: Account,
    series: list[Series],
    captions: Mapping[str, str] | None = None,
    localizations: Mapping[str, Mapping[str, str]] | None = None,
) -> ChannelSyncResult:
    """Put an approved, uploaded video into its series playlists with captions and localizations."""
    queue.require_approval(session, publication)  # the upload approval
    if not account.connected:
        raise NotConnected(f"{account.workspace}/{account.project}: account is not connected")
    video_id = publication.remote_id
    if not video_id:
        raise queue.QueueConflict("the video is not uploaded yet")
    result = ChannelSyncResult(video_id=video_id)
    for item in series:
        if item.playlist_id is None:
            item.playlist_id = provider.create_playlist(item.title)
        trailer = item.trailer_video_id
        if trailer and trailer not in item.video_ids:
            provider.add_to_playlist(item.playlist_id, trailer, 0)  # the trailer leads
            item.video_ids.insert(0, trailer)
        if video_id not in item.video_ids:
            position = len(item.video_ids)
            provider.add_to_playlist(item.playlist_id, video_id, position)
            item.video_ids.append(video_id)
        result.playlists[item.key] = item.playlist_id
        result.positions[item.key] = item.video_ids.index(video_id)
    for language, srt in sorted((captions or {}).items()):
        provider.insert_caption(video_id, srt, language)
        result.captions.append(language)
    if localizations:
        provider.localize(video_id, localizations)
        result.localized = sorted(localizations)
    return result


def pin_comment(
    session: Session,
    publication: Publication,
    provider: ChannelOpsProvider,
    account: Account,
    text: str,
) -> str:
    """Post a question prompt or link as a top-level comment, only after its approval."""
    video_id = publication.remote_id or ""
    require_action(
        session, publication, "pin_comment", {"video_id": video_id, "text": text}, account
    )
    if not video_id:
        raise queue.QueueConflict("the video is not uploaded yet")
    return provider.post_comment(video_id, text)


def approvals_for(session: Session, publication: Publication, action: str) -> list[Approval]:
    return list(
        session.exec(
            select(Approval)
            .where(Approval.publication_id == publication.id, Approval.action == action)
            .order_by(col(Approval.id))
        ).all()
    )
