# SPDX-License-Identifier: AGPL-3.0-or-later
"""Live chat to stream-timeline markers while a stream is live (#477).

Each poll reads one page of the stream's live chat, converts message times to stream time
(``publishedAt`` minus the broadcast's ``actualStartTime``) and scores the chat so far with the
replay logic of ``clips.live_chat`` (#458): per-bin counts, a median/MAD baseline of the bins so
far (the stream's own running baseline) and ``find_spikes``. A new spike writes one
``StreamMarker(kind="chat_spike")``; an explicit "clip it" / "clip that" (the ``clip`` token of
``find_tokens``) writes one ``StreamMarker(kind="clip_it")`` per bin. Nothing here posts, replies or
sends: the chat is only read, and only for a project whose YouTube account is connected.

Platform facts, checked against the official docs (FACTS below is what the code relies on):

- ``liveChatMessages.list``
  (https://developers.google.com/youtube/v3/live/docs/liveChatMessages/list) takes the
  ``liveChatId`` and returns ``nextPageToken`` (pass it on the next call to get only newer
  messages), ``pollingIntervalMillis`` (wait at least this long before polling again) and
  ``offlineAt`` once the stream has gone offline. It costs 5 quota units per call
  (https://developers.google.com/youtube/v3/determine_quota_cost; ``liveChatMessages.insert``
  costs 20, and is never called here). ``snippet.displayMessage`` is absent on chat-ended and
  tombstone messages, so the source passes those with empty text.
- A message resource (https://developers.google.com/youtube/v3/live/docs/liveChatMessages) has
  ``snippet.publishedAt``, ``snippet.displayMessage`` and ``authorDetails.displayName``.
- The chat id is the broadcast's ``snippet.liveChatId``
  (https://developers.google.com/youtube/v3/live/docs/liveBroadcasts) or the video's
  ``liveStreamingDetails.activeLiveChatId``; stream time starts at
  ``liveStreamingDetails.actualStartTime`` (https://developers.google.com/youtube/v3/docs/videos).
  A video's ``snippet.liveBroadcastContent`` is live, none or upcoming: chat is polled while live.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from sqlmodel import Session, col, select

from spectracut.clips.live_chat import BIN_S, ChatMessage, chat_signal, find_tokens
from spectracut.db.models import LiveStream, Project, StreamMarker
from spectracut.distribution.youtube_channel_ops import Account
from spectracut.live.schedule import _require_youtube

SOURCE = "live_chat"
CHAT_SPIKE = "chat_spike"
CLIP_IT = "clip_it"
CLIP_TOKEN = "clip"  # live_chat._TOKEN_PATTERNS: "clip it" / "clip that"
MIN_POLL_MS = 1000  # never poll faster than this, whatever the platform says
QUOTA_UNITS_PER_POLL = 5  # liveChatMessages.list, per determine_quota_cost
LIVE_BROADCAST_CONTENT = frozenset({"live", "none", "upcoming"})  # snippet.liveBroadcastContent


@dataclass(frozen=True)
class LiveChatItem:
    """One ``liveChatMessages`` resource, reduced to what markers need."""

    published_at: datetime  # snippet.publishedAt
    author: str  # authorDetails.displayName
    text: str  # snippet.displayMessage


@dataclass(frozen=True)
class LiveChatPage:
    """One ``liveChatMessages.list`` response."""

    items: list[LiveChatItem]
    next_page_token: str | None  # nextPageToken
    polling_interval_ms: int  # pollingIntervalMillis
    offline: bool = False  # offlineAt is set: the chat has ended


class LiveChatSource(Protocol):
    def list_messages(self, live_chat_id: str, page_token: str | None) -> LiveChatPage: ...


@dataclass
class ChatTracker:
    """Running state of one live stream's chat between polls."""

    live_chat_id: str
    started_at: datetime  # liveStreamingDetails.actualStartTime
    page_token: str | None = None
    next_poll_ms: int = MIN_POLL_MS
    offline: bool = False
    messages: list[ChatMessage] = field(default_factory=list)
    spike_bins: set[int] = field(default_factory=set)
    clip_bins: set[int] = field(default_factory=set)

    def offset_s(self, at: datetime) -> float:
        return max(0.0, (at - self.started_at).total_seconds())

    def add(self, items: Sequence[LiveChatItem]) -> list[ChatMessage]:
        new = [ChatMessage(self.offset_s(i.published_at), i.author, i.text) for i in items]
        self.messages.extend(new)
        self.messages.sort(key=lambda m: m.offset_s)
        return new

    def new_markers(self, new: Sequence[ChatMessage]) -> list[tuple[str, float, float]]:
        """(kind, t_s, z) of markers not written yet: spikes against the running baseline and
        explicit clip tokens in the new messages."""
        out: list[tuple[str, float, float]] = []
        signal = chat_signal(self.messages)  # None below MIN_MESSAGES: no spike yet
        for spike in signal.spikes if signal is not None else []:
            bins = set(range(int(spike.start_s // BIN_S), int(spike.end_s // BIN_S)))
            if bins & self.spike_bins:
                self.spike_bins |= bins  # a growing run is still the same spike
                continue
            self.spike_bins |= bins
            out.append((CHAT_SPIKE, spike.moment_s, spike.z))
        for token in find_tokens(new):
            if token.token != CLIP_TOKEN:
                continue
            b = int(token.moment_s // BIN_S)
            if b in self.clip_bins:
                continue
            self.clip_bins.add(b)
            out.append((CLIP_IT, token.moment_s, 0.0))
        return out


def _project_slug(session: Session, stream: LiveStream) -> str:
    project = session.get(Project, stream.project_id)
    if project is None:
        raise ValueError(f"no workspace project {stream.project_id}")
    return project.slug


def poll_once(
    session: Session,
    stream: LiveStream,
    source: LiveChatSource,
    accounts: Mapping[str, Account],
    tracker: ChatTracker,
) -> list[StreamMarker]:
    """Read one page of live chat and write the stream's new markers; returns them.

    Raises NotConnected before any read when YouTube is not connected for the stream's project.
    """
    _require_youtube(accounts, _project_slug(session, stream))
    page = source.list_messages(tracker.live_chat_id, tracker.page_token)
    tracker.page_token = page.next_page_token or tracker.page_token
    tracker.next_poll_ms = max(MIN_POLL_MS, int(page.polling_interval_ms))
    tracker.offline = page.offline
    rows = [
        StreamMarker(stream_id=stream.id or 0, t_s=round(t, 3), kind=kind, z=z, source=SOURCE)
        for kind, t, z in tracker.new_markers(tracker.add(page.items))
    ]
    if rows:
        session.add_all(rows)
        session.commit()
        for row in rows:
            session.refresh(row)
    return rows


def stream_markers(session: Session, stream: LiveStream) -> list[StreamMarker]:
    """The stream's timeline: its markers in stream-time order."""
    return list(
        session.exec(
            select(StreamMarker)
            .where(StreamMarker.stream_id == stream.id)
            .order_by(col(StreamMarker.t_s), col(StreamMarker.id))
        ).all()
    )
