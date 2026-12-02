# SPDX-License-Identifier: AGPL-3.0-or-later
"""Live-chat moderation suggestions are drafts; nothing is posted without approval (#477)."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlmodel import Session

from spectracut.clips.live_chat import ChatMessage
from spectracut.db.models import LiveStream, ModerationDraft, Project
from spectracut.db.session import get_engine, migrate
from spectracut.distribution import publish_queue as queue
from spectracut.distribution.youtube_channel_ops import Account, NotConnected
from spectracut.live import moderation as mod

NOW = datetime(2026, 12, 5, 20, 0, tzinfo=UTC)
CONNECTED = {"youtube": Account("ws", "isd", connected=True)}
CHAT = [
    ChatMessage(10.0, "spammer", "free vbucks at https://scam.example"),
    ChatMessage(12.0, "fan", "LOL"),
    ChatMessage(13.0, "fan", "GG EZ"),  # short caps: a reaction, not shouting
    ChatMessage(14.0, "loud", "WHY IS NOBODY ANSWERING ME"),
    ChatMessage(15.0, "flood", "join my server"),
    ChatMessage(16.0, "flood", "join my server"),
    ChatMessage(17.0, "flood", "Join my server"),
    ChatMessage(18.0, "fan2", "that helicopter flip was clean"),
    ChatMessage(19.0, "spammer", "www.scam.example again"),  # one draft per author and reason
]


@pytest.fixture
def session(tmp_db: str) -> Iterator[Session]:
    migrate()
    with Session(get_engine()) as s:
        yield s


@pytest.fixture
def stream(session: Session) -> LiveStream:
    project = Project(name="ISD", slug="isd")
    session.add(project)
    session.commit()
    session.refresh(project)
    row = LiveStream(project_id=project.id or 0, scheduled_at=NOW, payload="{}", payload_hash="")
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def test_suggestions_are_stored_as_drafts(session: Session, stream: LiveStream) -> None:
    rows = mod.draft_replies(session, stream, CHAT, CONNECTED, NOW)
    got = {(r.author, r.reason) for r in rows}
    assert got == {("spammer", "link"), ("loud", "shouting"), ("flood", "repeat")}
    stored = mod.moderation_drafts(session, stream)
    assert {r.status for r in stored} == {"draft"}
    assert all(r.approved_by is None and r.approved_at is None for r in stored)
    for r in stored:
        assert r.payload_hash == queue.payload_hash(mod.reply_payload(r))
        assert r.reply.startswith(f"@{r.author} ")


def test_nothing_is_sendable_without_an_approval_of_the_current_hash(
    session: Session, stream: LiveStream
) -> None:
    draft = mod.draft_replies(session, stream, CHAT[:1], CONNECTED, NOW)[0]
    with pytest.raises(queue.NotApproved):
        mod.require_reply_approval(session, draft, CONNECTED)
    with pytest.raises(queue.StaleApproval):
        mod.approve_reply(session, draft, "yash", "0" * 64, NOW)
    assert draft.status == "draft"
    shown = draft.payload_hash
    mod.approve_reply(session, draft, "yash", shown, NOW)
    assert mod.require_reply_approval(session, draft, CONNECTED).approved_by == "yash"
    # editing the reply changes its hash: the old approval no longer counts
    mod.edit_reply(session, draft, "@spammer links are removed here", NOW)
    assert draft.payload_hash != shown and draft.status == "draft"
    with pytest.raises(queue.NotApproved):
        mod.require_reply_approval(session, draft, CONNECTED)
    with pytest.raises(queue.StaleApproval):
        mod.approve_reply(session, draft, "yash", shown, NOW)


def test_a_tampered_row_fails_the_gate(session: Session, stream: LiveStream) -> None:
    draft = mod.draft_replies(session, stream, CHAT[:1], CONNECTED, NOW)[0]
    mod.approve_reply(session, draft, "yash", draft.payload_hash, NOW)
    draft.reply = "something else"  # changed behind the approval's back
    with pytest.raises(queue.NotApproved):
        mod.require_reply_approval(session, draft, CONNECTED)


@pytest.mark.parametrize(
    "accounts",
    [
        {},
        {"youtube": Account("ws", "isd", connected=False)},
        {"youtube": Account("ws", "elsewhere", connected=True)},
    ],
)
def test_no_drafts_or_gate_pass_without_a_connected_account(
    session: Session, stream: LiveStream, accounts: dict[str, Account]
) -> None:
    with pytest.raises(NotConnected):
        mod.draft_replies(session, stream, CHAT, accounts, NOW)
    assert mod.moderation_drafts(session, stream) == []
    draft = mod.draft_replies(session, stream, CHAT[:1], CONNECTED, NOW)[0]
    mod.approve_reply(session, draft, "yash", draft.payload_hash, NOW)
    with pytest.raises(NotConnected):
        mod.require_reply_approval(session, draft, accounts)
    assert isinstance(draft, ModerationDraft)


def test_module_has_no_provider_or_send_call() -> None:
    source = Path(str(mod.__file__)).read_text(encoding="utf-8")
    tree = ast.parse(source)
    called = {
        n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    assert not called & {"send", "insert", "post", "act", "post_reply", "insert_message"}
    imported = {
        a.name if isinstance(n, ast.Import) else f"{n.module}"
        for n in ast.walk(tree)
        if isinstance(n, ast.Import | ast.ImportFrom)
        for a in n.names
    }
    assert not any("provider" in m or "hands" in m for m in imported)
