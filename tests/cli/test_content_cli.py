# SPDX-License-Identifier: AGPL-3.0-or-later
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from spectracut.cli.content import content_app as app

runner = CliRunner()


def test_projects_list_empty(tmp_db: str) -> None:
    result = runner.invoke(app, ["projects", "list"])
    assert result.exit_code == 0, result.output
    assert "No projects." in result.output


def test_projects_list_shows_project_created_through_api(client: TestClient) -> None:
    client.post("/api/projects/1/videos", json={"title": "CLI Sees Me", "format": "short"})
    result = runner.invoke(app, ["projects", "list"])
    assert result.exit_code == 0, result.output
    assert "cli-sees-me\tCLI Sees Me\tshort\tdraft" in result.output


def test_migrate_creates_the_schema(tmp_db: str) -> None:
    from sqlalchemy import create_engine, inspect

    result = runner.invoke(app, ["migrate"])
    assert result.exit_code == 0, result.output
    assert "project" in inspect(create_engine(tmp_db)).get_table_names()


def test_scheduler_once_ticks_and_exits(tmp_db: str) -> None:
    result = runner.invoke(app, ["scheduler", "--once"])
    assert result.exit_code == 0, result.output
    assert "scheduler: tick" in result.output


def test_scheduler_tick_runs_the_rank_tracker_on_an_empty_database(
    tmp_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    result = runner.invoke(app, ["scheduler", "--once"])
    assert result.exit_code == 0, result.output
    assert "scheduler: tick" in result.output
    assert "rank tracker" not in result.output  # nothing published, nothing recorded


def test_scheduler_reports_a_missing_youtube_adapter(
    tmp_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "id")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "secret")
    result = runner.invoke(app, ["scheduler", "--once"])
    assert result.exit_code == 0, result.output
    assert "scheduler: rank tracker skipped" in result.output
