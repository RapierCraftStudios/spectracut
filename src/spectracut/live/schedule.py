# SPDX-License-Identifier: AGPL-3.0-or-later
"""Schedule a live stream: one announcement bundle behind one recorded human approval (#476).

Scheduling an op builds a single bundle: the YouTube scheduled broadcast (title, description,
scheduled start, privacy, thumbnail), a Discord scheduled event when Discord is connected, a YouTube
community post and X / Instagram teaser drafts. The bundle is hashed with
``publish_queue.payload_hash``; :func:`execute` makes no provider call until a :class:`LiveApproval`
carries the bundle's current hash and the YouTube account is connected for this project (the
``youtube_channel_ops.require_action`` gate pattern). Editing the bundle changes its hash, so the
old approval no longer matches. A platform that is not connected is recorded in the bundle as
``{"skipped": "not_connected"}``: the approver sees it and nothing acts on that account.

Platform facts, checked against the official docs:

- YouTube Live Streaming API ``liveBroadcasts.insert``
  (https://developers.google.com/youtube/v3/live/docs/liveBroadcasts/insert) needs
  ``snippet.title``, ``snippet.scheduledStartTime`` and ``status.privacyStatus``; its quota cost
  is in https://developers.google.com/youtube/v3/determine_quota_cost. The broadcast id is also
  the id of the video (and later of the VOD), so it is stored in ``LiveStream.vod_id``.
- ``thumbnails.set`` (https://developers.google.com/youtube/v3/docs/thumbnails/set) takes that
  video id; it costs approximately 50 quota units.
- A broadcast's ``status.lifeCycleStatus``
  (https://developers.google.com/youtube/v3/live/docs/liveBroadcasts) is one of complete, created,
  live, liveStarting, ready, revoked, testStarting, testing; a video's
  ``snippet.liveBroadcastContent`` is live, none or upcoming. ``LiveStream.status`` is SpectraCut's
  own approval state, not a mirror of either.
- Community posts have no Data API endpoint (https://developers.google.com/youtube/v3/docs lists
  none), so the post goes through AlterLab Hands on the holder's own Studio session, the same
  ``youtube_studio`` site and ``create_post`` action as ``youtube_studio_hands.post_community``.
- Discord ``Create Guild Scheduled Event``
  (https://discord.com/developers/docs/resources/guild-scheduled-event, POST
  ``/guilds/{guild.id}/scheduled-events``): an EXTERNAL event (``entity_type`` 3) requires
  ``entity_metadata.location`` and ``scheduled_end_time``; ``privacy_level`` 2 is GUILD_ONLY.
- X and Instagram teasers are drafts only here; their adapters are #388.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlmodel import Session, col, select

from spectracut.db.models import LiveApproval, LiveStream, LiveStreamStatus, Project
from spectracut.distribution import publish_queue as queue
from spectracut.distribution.youtube_channel_ops import Account, NotConnected
from spectracut.distribution.youtube_studio_hands import SITE as HANDS_SITE
from spectracut.distribution.youtube_studio_hands import Hands

YOUTUBE = "youtube"
DISCORD = "discord"
X = "x"
INSTAGRAM = "instagram"
SKIPPED = "skipped"
NOT_CONNECTED = "not_connected"
NO_TEXT = "no_text"
PRIVACY = frozenset({"public", "unlisted", "private"})  # status.privacyStatus values
DEFAULT_DURATION = timedelta(hours=2)
# Discord EXTERNAL events (entity_type 3) need a location; GUILD_ONLY is privacy_level 2.
DISCORD_ENTITY_EXTERNAL = 3
DISCORD_PRIVACY_GUILD_ONLY = 2
EDITABLE = frozenset({LiveStreamStatus.draft, LiveStreamStatus.approved, LiveStreamStatus.failed})
SENDABLE = frozenset({LiveStreamStatus.approved, LiveStreamStatus.failed})


class LiveYouTubeProvider(Protocol):
    def insert_broadcast(
        self, title: str, description: str, scheduled_start: str, privacy: str
    ) -> str: ...

    def set_thumbnail(self, video_id: str, path: str) -> None: ...


class DiscordProvider(Protocol):
    def create_scheduled_event(
        self, name: str, description: str, start: str, end: str, location: str
    ) -> str: ...


@dataclass(frozen=True)
class StreamOp:
    """What the human plans: one ISD op (or any project's stream) to announce."""

    title: str
    description: str
    scheduled_at: datetime
    privacy: str = "public"
    thumbnail_path: str | None = None
    end_at: datetime | None = None
    location: str = "YouTube"
    community_text: str = ""
    x_teaser: str = ""
    instagram_teaser: str = ""


def _connected(accounts: Mapping[str, Account], platform: str, project: str) -> bool:
    account = accounts.get(platform)
    return account is not None and account.connected and account.project == project


def _require_youtube(accounts: Mapping[str, Account], project: str) -> None:
    account = accounts.get(YOUTUBE)
    if account is None or not _connected(accounts, YOUTUBE, project):
        who = f"{account.workspace}/{account.project}" if account else project
        raise NotConnected(f"{who}: YouTube is not connected for project {project!r}")


def build_bundle(op: StreamOp, accounts: Mapping[str, Account], project: str) -> dict[str, Any]:
    """The exact bundle the human approves; ``project`` is the workspace project's slug."""
    _require_youtube(accounts, project)
    if op.privacy not in PRIVACY:
        raise ValueError(f"privacy must be one of {sorted(PRIVACY)}")
    start = op.scheduled_at.isoformat()
    end = (op.end_at or op.scheduled_at + DEFAULT_DURATION).isoformat()
    skipped = {SKIPPED: NOT_CONNECTED}
    discord: dict[str, Any] = (
        {
            "name": op.title,
            "description": op.description,
            "scheduled_start_time": start,
            "scheduled_end_time": end,
            "entity_type": DISCORD_ENTITY_EXTERNAL,
            "privacy_level": DISCORD_PRIVACY_GUILD_ONLY,
            "location": op.location,
        }
        if _connected(accounts, DISCORD, project)
        else dict(skipped)
    )
    community: dict[str, Any] = (
        {"text": op.community_text} if op.community_text else {SKIPPED: NO_TEXT}
    )

    def teaser(platform: str, text: str) -> dict[str, Any]:
        if not _connected(accounts, platform, project):
            return dict(skipped)
        return {"draft": text} if text else {SKIPPED: NO_TEXT}

    return {
        YOUTUBE: {
            "title": op.title,
            "description": op.description,
            "scheduled_start_time": start,
            "privacy": op.privacy,
            "thumbnail_path": op.thumbnail_path,
        },
        DISCORD: discord,
        "community_post": community,
        X: teaser(X, op.x_teaser),
        INSTAGRAM: teaser(INSTAGRAM, op.instagram_teaser),
    }


def load_bundle(stream: LiveStream) -> dict[str, Any]:
    bundle: dict[str, Any] = json.loads(stream.payload)
    return bundle


def _set_bundle(stream: LiveStream, bundle: Mapping[str, Any], now: datetime) -> None:
    stream.payload = json.dumps(bundle, sort_keys=True, ensure_ascii=False)
    stream.payload_hash = queue.payload_hash(bundle)
    stream.scheduled_at = datetime.fromisoformat(str(bundle[YOUTUBE]["scheduled_start_time"]))
    stream.updated_at = now


def _project(session: Session, project_id: int) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError(f"no workspace project {project_id}")
    return project


def create_stream(
    session: Session,
    project_id: int,
    op: StreamOp,
    accounts: Mapping[str, Account],
    now: datetime,
) -> LiveStream:
    """A draft live stream of a workspace project with its bundle and hash; nothing is sent."""
    bundle = build_bundle(op, accounts, _project(session, project_id).slug)
    stream = LiveStream(
        project_id=project_id,
        scheduled_at=op.scheduled_at,
        payload="{}",
        payload_hash="",
        created_at=now,
    )
    _set_bundle(stream, bundle, now)
    session.add(stream)
    session.commit()
    session.refresh(stream)
    return stream


def edit_bundle(
    session: Session, stream: LiveStream, bundle: Mapping[str, Any], now: datetime
) -> LiveStream:
    """Replace the bundle: its hash changes, so any earlier approval no longer matches."""
    if stream.status not in EDITABLE:
        raise queue.QueueConflict(f"a {stream.status} stream can no longer be edited")
    if stream.vod_id:
        raise queue.QueueConflict("the broadcast already exists; retry to finish sending it")
    _set_bundle(stream, bundle, now)
    stream.status = LiveStreamStatus.draft
    stream.error = None
    session.add(stream)
    session.commit()
    session.refresh(stream)
    return stream


def stream_approvals(session: Session, stream: LiveStream) -> list[LiveApproval]:
    return list(
        session.exec(
            select(LiveApproval)
            .where(LiveApproval.stream_id == stream.id)
            .order_by(col(LiveApproval.id))
        ).all()
    )


def approve_stream(
    session: Session, stream: LiveStream, approved_by: str, shown_hash: str, now: datetime
) -> LiveApproval:
    """Record one approval of the whole bundle the human saw (by the hash it displayed)."""
    if stream.status not in (LiveStreamStatus.draft, LiveStreamStatus.failed):
        raise queue.QueueConflict(f"a {stream.status} stream was already approved")
    if shown_hash != stream.payload_hash:
        raise queue.StaleApproval("the bundle changed since it was shown; review it again")
    row = LiveApproval(
        stream_id=stream.id or 0, approved_by=approved_by, approved_at=now, payload_hash=shown_hash
    )
    stream.status = LiveStreamStatus.approved
    stream.error = None
    stream.updated_at = now
    session.add(row)
    session.add(stream)
    session.commit()
    session.refresh(row)
    session.refresh(stream)
    return row


def require_live_approval(
    session: Session, stream: LiveStream, accounts: Mapping[str, Account]
) -> LiveApproval:
    """The gate before every provider call: YouTube connected for this project, and an approval
    of the stored bundle's current hash."""
    _require_youtube(accounts, _project(session, stream.project_id).slug)
    current = queue.payload_hash(load_bundle(stream))
    if current != stream.payload_hash:
        raise queue.NotApproved("bundle changed since its hash was recorded")
    for approval in reversed(stream_approvals(session, stream)):
        if approval.payload_hash == current:
            return approval
    raise queue.NotApproved(f"stream {stream.id} has no approval for bundle {current[:12]}")


def execute(
    session: Session,
    stream: LiveStream,
    youtube: LiveYouTubeProvider,
    discord: DiscordProvider | None,
    hands: Hands,
    accounts: Mapping[str, Account],
    now: datetime,
) -> dict[str, Any]:
    """Send the approved bundle. Returns what was done and what was skipped (with why)."""
    if stream.status not in SENDABLE:
        raise queue.QueueConflict(f"a {stream.status} stream cannot be sent")
    require_live_approval(session, stream, accounts)
    project = _project(session, stream.project_id).slug
    bundle = load_bundle(stream)
    done: dict[str, Any] = {}
    skipped: dict[str, str] = {}
    try:
        yt = bundle[YOUTUBE]
        if not stream.vod_id:  # a retry never makes a second broadcast
            stream.vod_id = youtube.insert_broadcast(
                yt["title"], yt["description"], yt["scheduled_start_time"], yt["privacy"]
            )
            session.add(stream)
            session.commit()
        done[YOUTUBE] = stream.vod_id
        if yt.get("thumbnail_path"):
            youtube.set_thumbnail(stream.vod_id, yt["thumbnail_path"])
            done["thumbnail"] = yt["thumbnail_path"]
        event = bundle[DISCORD]
        if SKIPPED in event:
            skipped[DISCORD] = event[SKIPPED]
        elif discord is None or not _connected(accounts, DISCORD, project):
            skipped[DISCORD] = NOT_CONNECTED
        else:
            done[DISCORD] = discord.create_scheduled_event(
                event["name"],
                event["description"],
                event["scheduled_start_time"],
                event["scheduled_end_time"],
                event["location"],
            )
        post = bundle["community_post"]
        if SKIPPED in post:
            skipped["community_post"] = post[SKIPPED]
        else:
            done["community_post"] = hands.act(
                HANDS_SITE, "create_post", text=post["text"], poll_options=[], image_paths=[]
            )
    except Exception as e:  # the platform's own error goes to the dashboard
        stream.status = LiveStreamStatus.failed
        stream.error = (str(e) or type(e).__name__)[:2000]
        stream.updated_at = now
        session.add(stream)
        session.commit()
        session.refresh(stream)
        raise queue.PublishFailed(stream.error) from e
    for platform in (X, INSTAGRAM):  # stored drafts only; nothing is posted (#388)
        teaser = bundle[platform]
        if SKIPPED in teaser:
            skipped[platform] = teaser[SKIPPED]
        else:
            done[platform] = {"draft": teaser["draft"]}
    stream.status = LiveStreamStatus.scheduled
    stream.error = None
    stream.updated_at = now
    session.add(stream)
    session.commit()
    session.refresh(stream)
    return {"done": done, "skipped": skipped}
