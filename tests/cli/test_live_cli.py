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
