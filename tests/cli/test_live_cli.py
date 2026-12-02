# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut live post-stream-tick|status`` and the scheduler's post-stream tick (#478)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session
from typer.testing import CliRunner

from spectracut.cli import live as live_cli
from spectracut.cli.app import app
from spectracut.cli.content import content_app
from spectracut.db.models import LiveStream, LiveStreamStatus, PostStreamRun, Project
from spectracut.db.session import get_engine, migrate
from spectracut.distribution.youtube_channel_ops import Account

runner = CliRunner()
NOW = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)


def _run(missed: bool) -> None:
    migrate()
    with Session(get_engine()) as s:
        project = Project(name="ISD", slug="isd")
        s.add(project)
        s.commit()
        s.refresh(project)
        stream = LiveStream(
            project_id=project.id or 0,
            scheduled_at=NOW - timedelta(hours=9),
            status=LiveStreamStatus.scheduled.value,
            payload="{}",
            payload_hash="",
            vod_id="vod1",
        )
        s.add(stream)
        s.commit()
        s.refresh(stream)
        s.add(
            PostStreamRun(
                stream_id=stream.id or 0,
                state="rendering",
                deadline_at=NOW - timedelta(hours=1),
                draft_ids=json.dumps([]),
                missed_at=NOW if missed else None,
            )
        )
        s.commit()


def test_tick_runs_on_an_empty_database(tmp_db: str) -> None:
    result = runner.invoke(app, ["live", "post-stream-tick"])
    assert result.exit_code == 0, result.output


def test_status_without_runs(tmp_db: str) -> None:
    result = runner.invoke(app, ["live", "post-stream-status"])
    assert result.exit_code == 0, result.output
    assert "No post-stream runs." in result.output


def test_status_exits_1_and_flags_a_missed_run(tmp_db: str) -> None:
    _run(missed=True)
    result = runner.invoke(app, ["live", "post-stream-status"])
    assert result.exit_code == 1, result.output
    assert "MISSED" in result.output and "rendering" in result.output


def test_tick_reports_a_run_that_just_missed_its_deadline(
    tmp_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(missed=False)
    monkeypatch.setattr(live_cli, "clock", lambda: NOW)
    monkeypatch.setattr(live_cli, "accounts_factory", lambda _p: {})
    result = runner.invoke(app, ["live", "post-stream-tick"])
    assert result.exit_code == 0, result.output
    assert "MISSED run 1" in result.output
    again = runner.invoke(app, ["live", "post-stream-tick"])
    assert "MISSED" not in again.output  # surfaced once
    status = runner.invoke(app, ["live", "post-stream-status"])
    assert status.exit_code == 1


def test_a_project_without_a_youtube_handle_is_not_connected() -> None:
    project = Project(name="ISD", slug="isd", platform_accounts=json.dumps({"x": "@isd"}))
    assert not live_cli.connected_accounts(project)["youtube"].connected


def test_scheduler_runs_the_post_stream_tick(tmp_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(live_cli, "run_tick", lambda: calls.append(1))
    result = runner.invoke(content_app, ["scheduler", "--once"])
    assert result.exit_code == 0, result.output
    assert calls == [1]


def test_scheduler_survives_a_failing_post_stream_tick(
    tmp_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom() -> None:
        raise RuntimeError("db locked")

    monkeypatch.setattr(live_cli, "run_tick", boom)
    result = runner.invoke(content_app, ["scheduler", "--once"])
    assert result.exit_code == 0, result.output
    assert "post-stream tick failed (db locked)" in result.output


# --- #479: archive ops behind one approval, recap deadline ----------------------------------


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def update_video(self, video_id: str, title: str, description: str, category_id: str) -> None:
        self.calls.append("videos.update")

    def create_playlist(self, title: str) -> str:
        self.calls.append("playlists.insert")
        return "PL1"

    def add_to_playlist(self, playlist_id: str, video_id: str, position: int) -> None:
        self.calls.append("playlistItems.insert")


def _archived_run() -> str:
    """Run 1 with archive ops drafted; returns their hash."""
    from spectracut.db.models import YoutubeVod
    from spectracut.live import stream_archive

    _run(missed=False)
    with Session(get_engine()) as s:
        run = s.get(PostStreamRun, 1)
        stream = s.get(LiveStream, 1)
        assert run is not None and stream is not None
        vod = YoutubeVod(vod_id="vod1", channel_id="UC1", duration_s=7200.0)
        story = [
            {"segment": k, "start": 1200.0 * i, "end": 1200.0 * (i + 1)}
            for i, k in enumerate(("briefing", "insertion", "first_contact", "climax", "exfil"))
        ]
        stream_archive.set_archive(run, stream_archive.build_archive(s, stream, vod, story), NOW)
        s.add(run)
        s.commit()
        return run.archive_hash or ""


def _connected(project: Project) -> dict[str, Account]:
    return {"youtube": Account(project.slug, project.slug, connected=True)}


def test_archive_apply_without_approval_exits_1_and_calls_nothing(
    tmp_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _archived_run()
    provider = _Recorder()
    monkeypatch.setattr(live_cli, "accounts_factory", _connected)
    monkeypatch.setattr(live_cli, "archive_provider_factory", lambda: provider)
    result = runner.invoke(app, ["live", "archive-apply", "1"])
    assert result.exit_code == 1, result.output
    assert "no approval" in result.output and provider.calls == []


def test_archive_approve_with_a_stale_hash_is_refused(tmp_db: str) -> None:
    _archived_run()
    result = runner.invoke(
        app, ["live", "archive-approve", "1", "--by", "yash", "--hash", "0" * 64]
    )
    assert result.exit_code == 1, result.output
    assert "changed since they were shown" in result.output


def test_archive_show_approve_and_apply_once(tmp_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    digest = _archived_run()
    provider = _Recorder()
    monkeypatch.setattr(live_cli, "clock", lambda: NOW)
    monkeypatch.setattr(live_cli, "accounts_factory", _connected)
    monkeypatch.setattr(live_cli, "archive_provider_factory", lambda: provider)
    shown = runner.invoke(app, ["live", "archive-show", "1"])
    assert (
        shown.exit_code == 0
        and f"hash {digest}" in shown.output
        and "0:00 Briefing" in shown.output
    )
    ok = runner.invoke(app, ["live", "archive-approve", "1", "--by", "yash", "--hash", digest])
    assert ok.exit_code == 0, ok.output
    applied = runner.invoke(app, ["live", "archive-apply", "1"])
    assert applied.exit_code == 0, applied.output
    assert provider.calls == ["videos.update", "playlists.insert", "playlistItems.insert"]
    runner.invoke(app, ["live", "archive-apply", "1"])
    assert len(provider.calls) == 3


def test_archive_apply_on_a_disconnected_account_exits_1(
    tmp_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    digest = _archived_run()
    runner.invoke(app, ["live", "archive-approve", "1", "--by", "yash", "--hash", digest])
    provider = _Recorder()
    monkeypatch.setattr(live_cli, "accounts_factory", lambda _p: {})
    monkeypatch.setattr(live_cli, "archive_provider_factory", lambda: provider)
    result = runner.invoke(app, ["live", "archive-apply", "1"])
    assert result.exit_code == 1 and "not connected" in result.output
    assert provider.calls == []


def test_status_exits_1_and_tick_reports_a_missed_recap(
    tmp_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(missed=False)
    with Session(get_engine()) as s:
        run = s.get(PostStreamRun, 1)
        assert run is not None
        run.missed_at = None
        run.deadline_at = NOW - timedelta(hours=50)  # the Shorts deadline was met long ago
        run.draft_ids = json.dumps([])
        s.add(run)
        s.commit()
    monkeypatch.setattr(live_cli, "clock", lambda: NOW)
    monkeypatch.setattr(live_cli, "accounts_factory", lambda _p: {})
    with Session(get_engine()) as s:  # the Shorts deadline already flagged: only the recap is new
        run = s.get(PostStreamRun, 1)
        assert run is not None
        run.missed_at = NOW - timedelta(hours=49)
        s.add(run)
        s.commit()
    result = runner.invoke(app, ["live", "post-stream-tick"])
    assert "MISSED recap run 1" in result.output, result.output
    again = runner.invoke(app, ["live", "post-stream-tick"])
    assert "MISSED" not in again.output
    status = runner.invoke(app, ["live", "post-stream-status"])
    assert status.exit_code == 1 and "recap waiting" in status.output
