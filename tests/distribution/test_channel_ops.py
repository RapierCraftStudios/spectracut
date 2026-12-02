# SPDX-License-Identifier: AGPL-3.0-or-later
"""YouTube channel ops: playlists, captions, Studio features and their approval gate."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlmodel import Session

from spectracut.db.models import Publication, PublicationFields, Render
from spectracut.distribution import publish_queue as queue
from spectracut.distribution import youtube
from spectracut.distribution import youtube_channel_ops as ops
from spectracut.distribution import youtube_studio_hands as studio
from spectracut.providers.service_mocks import MockHands, MockYouTube

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
ACCOUNT = ops.Account("ws", "isd", connected=True)
OFFLINE = ops.Account("ws", "isd", connected=False)


@pytest.fixture
def pub(session: Session, render: Render) -> Publication:
    payload = youtube.build_payload(session, render, PublicationFields(title="Recap"), {})
    draft = queue.create_draft(session, render.project_id, render.id or 0, payload, NOW)
    return queue.approve(session, draft, "yash", draft.payload_hash, NOW, MockYouTube())


def approve(session: Session, pub: Publication, action: str, payload: dict[str, Any]) -> None:
    ops.record_action_approval(session, pub, action, payload, "yash", NOW)


def test_upload_lands_in_series_playlists_with_captions_and_localizations(
    session: Session, pub: Publication
) -> None:
    mock = MockYouTube()
    existing = ops.Series("s1", "Ops", playlist_id="pl-1", trailer_video_id="trl", video_ids=["a"])
    fresh = ops.Series("s2", "Recaps")
    result = ops.sync_upload(
        session,
        pub,
        mock,
        ACCOUNT,
        [existing, fresh],
        captions={"en": "1\n", "de": "2\n"},
        localizations={"de": {"title": "T"}},
    )
    assert result.playlists == {"s1": "pl-1", "s2": "mock-pl-1"}
    assert existing.video_ids == ["trl", "a", pub.remote_id]  # trailer leads
    assert result.positions == {"s1": 2, "s2": 0}
    assert {i["position"] for i in mock.playlist_items if i["id"] == pub.remote_id} == {2, 0}
    assert [c["language"] for c in mock.captions] == ["de", "en"]
    assert mock.localizations[0]["localizations"] == {"de": {"title": "T"}}
    # a second sync does not duplicate the playlist entry
    ops.sync_upload(session, pub, mock, ACCOUNT, [existing])
    assert len([i for i in mock.playlist_items if i["id"] == pub.remote_id]) == 2


def test_sync_needs_upload_approval_and_connection(
    session: Session, render: Render, pub: Publication
) -> None:
    payload = youtube.build_payload(session, render, PublicationFields(title="X"), {})
    draft = queue.create_draft(session, render.project_id, render.id or 0, payload, NOW)
    mock = MockYouTube()
    with pytest.raises(queue.NotApproved):
        ops.sync_upload(session, draft, mock, ACCOUNT, [ops.Series("s", "S")])
    with pytest.raises(ops.NotConnected):
        ops.sync_upload(session, pub, mock, OFFLINE, [ops.Series("s", "S")])
    assert mock.playlists == [] and mock.playlist_items == []


def test_pinned_comment_only_after_approval(session: Session, pub: Publication) -> None:
    mock = MockYouTube()
    with pytest.raises(queue.NotApproved):
        ops.pin_comment(session, pub, mock, ACCOUNT, "Which op next?")
    assert mock.comments == []
    approve(session, pub, "pin_comment", {"video_id": pub.remote_id, "text": "Which op next?"})
    ops.pin_comment(session, pub, mock, ACCOUNT, "Which op next?")
    assert mock.comments == [{"id": pub.remote_id, "text": "Which op next?"}]
    with pytest.raises(queue.NotApproved):  # an edited text needs a new approval
        ops.pin_comment(session, pub, mock, ACCOUNT, "Edited")
    with pytest.raises(ops.NotConnected):
        ops.pin_comment(session, pub, mock, OFFLINE, "Which op next?")


def test_short_gets_related_video_and_long_gets_end_screen_and_card(
    session: Session, pub: Publication
) -> None:
    hands = MockHands()
    short = studio.plan_links("sh", True, [], recap_id="recap")
    long_ = studio.plan_links(
        "lv",
        False,
        [
            studio.Candidate("lv", 99, 0.9),
            studio.Candidate("b", 10, 0.5),
            studio.Candidate("c", 5, 0.8),
        ],
    )
    assert long_["end_screen_video_id"] == "c" and long_["card_video_ids"][0] == "c"
    for plan in (short, long_):
        with pytest.raises(queue.NotApproved):
            studio.apply_links(session, pub, hands, ACCOUNT, plan)
    assert hands.actions == []
    approve(session, pub, "video_links", short)
    approve(session, pub, "video_links", long_)
    studio.apply_links(session, pub, hands, ACCOUNT, short)
    studio.apply_links(session, pub, hands, ACCOUNT, long_)
    acts = [a["action"] for a in hands.actions]
    assert acts == ["set_related_video", "set_end_screen", "add_card", "add_card"]
    assert hands.actions[0]["related_video_id"] == "recap"
    assert all(a["site"] == "youtube_studio" for a in hands.actions)


def test_plan_links_rejects_unlinkable_videos() -> None:
    with pytest.raises(ValueError):
        studio.plan_links("sh", True, [])
    with pytest.raises(ValueError):
        studio.plan_links("lv", False, [studio.Candidate("lv")])


def test_community_posts_polls_premieres_and_home_need_approval(
    session: Session, pub: Publication
) -> None:
    hands = MockHands()
    calls: list[Callable[[], object]] = [
        lambda: studio.post_community(session, pub, hands, ACCOUNT, "Mission up"),
        lambda: studio.post_community(session, pub, hands, ACCOUNT, "Next?", ["A", "B"]),
        lambda: studio.schedule_premiere(session, pub, hands, ACCOUNT, "v", "2026-12-05T10:00Z"),
        lambda: studio.update_channel_home(session, pub, hands, ACCOUNT, "t", ["s"], "pl"),
    ]
    for call in calls:
        with pytest.raises(queue.NotApproved):
            call()
    assert hands.actions == []
    approve(
        session,
        pub,
        "community_post",
        {"text": "Next?", "poll_options": ["A", "B"], "image_paths": []},
    )
    approve(
        session,
        pub,
        "community_post",
        {"text": "Mission up", "poll_options": [], "image_paths": []},
    )
    approve(session, pub, "premiere", {"video_id": "v", "start_at": "2026-12-05T10:00Z"})
    approve(
        session,
        pub,
        "channel_home",
        {"trailer_video_id": "t", "sections": ["s"], "featured_playlist_id": "pl"},
    )
    for call in calls:
        call()
    assert [a["action"] for a in hands.actions] == [
        "create_post",
        "create_poll",
        "schedule_premiere",
        "update_channel_home",
    ]
    with pytest.raises(ops.NotConnected):
        studio.post_community(session, pub, hands, OFFLINE, "Mission up")


@dataclass
class DoneHands(MockHands):
    winner: int | None = 1

    def act(self, site: str, action: str, **params: Any) -> dict[str, Any]:
        out = super().act(site, action, **params)
        return {**out, "winner": self.winner} if action == "read_thumbnail_test" else out


def test_thumbnail_test_runs_with_three_variants_and_stores_winner(
    session: Session, pub: Publication
) -> None:
    variants = ["a.png", "b.png", "c.png"]
    hands = DoneHands()
    with pytest.raises(ValueError):
        studio.run_thumbnail_test(session, pub, hands, ACCOUNT, "v", variants[:2])
    with pytest.raises(queue.NotApproved):
        studio.run_thumbnail_test(session, pub, hands, ACCOUNT, "v", variants)
    approve(session, pub, "thumbnail_test", {"video_id": "v", "variant_paths": variants})
    studio.run_thumbnail_test(session, pub, hands, ACCOUNT, "v", variants)
    assert hands.actions[0]["action"] == "start_thumbnail_test"
    learning: dict[str, dict[str, Any]] = {}
    entry = studio.record_thumbnail_winner(hands, ACCOUNT, "v", variants, learning)
    assert entry is not None and learning["v"]["winner_path"] == "b.png"
    assert (
        studio.record_thumbnail_winner(DoneHands(winner=None), ACCOUNT, "v", variants, {}) is None
    )
    with pytest.raises(ops.NotConnected):
        studio.record_thumbnail_winner(hands, OFFLINE, "v", variants, learning)
