# SPDX-License-Identifier: AGPL-3.0-or-later
"""Live-chat moderation suggestions, stored as drafts only (#477).

Rule-based flags (a link, the same text repeated by one author, all-caps shouting) turn a chat
message into a ``ModerationDraft`` with a suggested reply. The draft's ``payload_hash`` is
``publish_queue.payload_hash`` of the exact reply payload; :func:`approve_reply` records a human
approval only for the hash the human was shown, and :func:`require_reply_approval` is the gate any
future sender must pass (the ``youtube_channel_ops.require_action`` pattern: a connected account
for this project and an approval of the current hash). This module has no provider and no send
call: nothing here posts, replies or sends.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from sqlmodel import Session, col, select

from spectracut.clips.live_chat import ChatMessage
from spectracut.db.models import LiveStream, ModerationDraft, ModerationDraftStatus, Project
from spectracut.distribution import publish_queue as queue
from spectracut.distribution.youtube_channel_ops import Account
from spectracut.live.schedule import _require_youtube

LINK = "link"
REPEAT = "repeat"
SHOUTING = "shouting"
REPEAT_MIN = 3  # the same text this many times from one author is a flood
SHOUT_MIN_LETTERS = 12  # shorter all-caps ("LOL", "GG EZ") is just a reaction
_LINK_RE = re.compile(r"(?:https?://|www\.)\S+|\b[\w-]+\.(?:com|net|org|io|ly|gg|xyz|in)\b", re.I)
REPLIES = {
    LINK: "@{author} please don't post links in chat, thanks!",
    REPEAT: "@{author} please don't repeat the same message, the mods can see it.",
    SHOUTING: "@{author} easy on the caps please :)",
}
EDITABLE = frozenset({ModerationDraftStatus.draft, ModerationDraftStatus.approved})


def flag(message: ChatMessage, repeats: int = 1) -> str | None:
    """Why a message needs a reply, or None."""
    if _LINK_RE.search(message.text):
        return LINK
    if repeats >= REPEAT_MIN:
        return REPEAT
    letters = [c for c in message.text if c.isalpha()]
    if len(letters) >= SHOUT_MIN_LETTERS and all(c.isupper() for c in letters):
        return SHOUTING
    return None


def reply_payload(draft: ModerationDraft) -> dict[str, Any]:
    """The exact payload a human approves (and a sender would send)."""
    return {
        "stream_id": draft.stream_id,
        "author": draft.author,
        "message": draft.message,
        "reply": draft.reply,
    }


def _rehash(draft: ModerationDraft) -> None:
    draft.payload_hash = queue.payload_hash(reply_payload(draft))


def _project_slug(session: Session, stream_id: int) -> str:
    stream = session.get(LiveStream, stream_id)
    project = session.get(Project, stream.project_id) if stream is not None else None
    if project is None:
        raise ValueError(f"no workspace project for stream {stream_id}")
    return project.slug


def draft_replies(
    session: Session,
    stream: LiveStream,
    messages: Iterable[ChatMessage],
    accounts: Mapping[str, Account],
    now: datetime,
) -> list[ModerationDraft]:
    """Store one draft reply per flagged message (one per author and reason); nothing is sent."""
    _require_youtube(accounts, _project_slug(session, stream.id or 0))
    seen = Counter[tuple[str, str]]()
    done: set[tuple[str, str]] = set()
    rows: list[ModerationDraft] = []
    for m in sorted(messages, key=lambda m: m.offset_s):
        seen[(m.author, m.text.strip().lower())] += 1
        reason = flag(m, seen[(m.author, m.text.strip().lower())])
        if reason is None or (m.author, reason) in done:
            continue
        done.add((m.author, reason))
        row = ModerationDraft(
            stream_id=stream.id or 0,
            at_s=m.offset_s,
            author=m.author[:128],
            message=m.text[:2000],
            reason=reason,
            reply=REPLIES[reason].format(author=m.author)[:2000],
            payload_hash="",
            created_at=now,
            updated_at=now,
        )
        _rehash(row)
        rows.append(row)
    if rows:
        session.add_all(rows)
        session.commit()
        for row in rows:
            session.refresh(row)
    return rows


def moderation_drafts(session: Session, stream: LiveStream) -> list[ModerationDraft]:
    return list(
        session.exec(
            select(ModerationDraft)
            .where(ModerationDraft.stream_id == stream.id)
            .order_by(col(ModerationDraft.at_s), col(ModerationDraft.id))
        ).all()
    )


def edit_reply(
    session: Session, draft: ModerationDraft, reply: str, now: datetime
) -> ModerationDraft:
    """Change the reply text: its hash changes, so any earlier approval no longer matches."""
    if draft.status not in EDITABLE:
        raise queue.QueueConflict(f"a {draft.status} draft can no longer be edited")
    draft.reply = reply[:2000]
    _rehash(draft)
    draft.status = ModerationDraftStatus.draft.value
    draft.approved_by = None
    draft.approved_at = None
    draft.updated_at = now
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def approve_reply(
    session: Session, draft: ModerationDraft, approved_by: str, shown_hash: str, now: datetime
) -> ModerationDraft:
    """Record a human approval of the reply the human saw (by the hash it displayed)."""
    if draft.status != ModerationDraftStatus.draft:
        raise queue.QueueConflict(f"a {draft.status} draft cannot be approved")
    if shown_hash != draft.payload_hash or shown_hash != queue.payload_hash(reply_payload(draft)):
        raise queue.StaleApproval("the reply changed since it was shown; review it again")
    draft.status = ModerationDraftStatus.approved.value
    draft.approved_by = approved_by[:64]
    draft.approved_at = now
    draft.updated_at = now
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def require_reply_approval(
    session: Session, draft: ModerationDraft, accounts: Mapping[str, Account]
) -> ModerationDraft:
    """The gate before any send: YouTube connected for this project and an approval of the
    current reply hash. Raises NotConnected or NotApproved."""
    _require_youtube(accounts, _project_slug(session, draft.stream_id))
    current = queue.payload_hash(reply_payload(draft))
    if (
        draft.status != ModerationDraftStatus.approved
        or not draft.approved_by
        or draft.payload_hash != current
    ):
        raise queue.NotApproved(f"moderation draft {draft.id} has no approval for {current[:12]}")
    return draft
