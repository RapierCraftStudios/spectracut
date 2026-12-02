# SPDX-License-Identifier: AGPL-3.0-or-later
"""``spectracut project create|list|use`` end to end against a temp database (#449)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from typer.testing import CliRunner

from spectracut.cli.app import app
from spectracut.db.models import Project
from spectracut.db.session import get_engine

runner = CliRunner()


@pytest.fixture(autouse=True)
def _config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPECTRACUT_CONFIG", str(tmp_path / "cfg" / "config.toml"))
    monkeypatch.delenv("SPECTRACUT_PROJECT", raising=False)


def _create_isd() -> None:
    result = runner.invoke(
        app,
        [
            "project", "create", "isd",
            "--youtube", "UClvM3i497qdOzkgBDad04nQ",
            "--x", "@INSHDivision",
            "--instagram", "@indianspearheaddivison",
        ],
    )  # fmt: skip
    assert result.exit_code == 0, result.output


def test_create_stores_handles(tmp_db: str) -> None:
    _create_isd()
    with Session(get_engine()) as session:
        isd = session.exec(select(Project).where(Project.slug == "isd")).one()
    assert json.loads(isd.platform_accounts) == {
        "youtube": "UClvM3i497qdOzkgBDad04nQ",
        "x": "@INSHDivision",
        "instagram": "@indianspearheaddivison",
    }


def test_duplicate_create_is_refused(tmp_db: str) -> None:
    _create_isd()
    again = runner.invoke(app, ["project", "create", "isd"])
    assert again.exit_code == 1


def test_list_and_use_persist_selection(tmp_db: str) -> None:
    _create_isd()
    listed = runner.invoke(app, ["project", "list"])
    assert "isd" in listed.output and "default" in listed.output
    assert "*\tisd" not in listed.output
    used = runner.invoke(app, ["project", "use", "isd"])
    assert used.exit_code == 0, used.output
    assert "*\tisd" in runner.invoke(app, ["project", "list"]).output


def test_use_unknown_slug_fails_and_keeps_selection(tmp_db: str) -> None:
    _create_isd()
    runner.invoke(app, ["project", "use", "isd"])
    bad = runner.invoke(app, ["project", "use", "nope"])
    assert bad.exit_code == 1
    assert "*\tisd" in runner.invoke(app, ["project", "list"]).output


def test_selection_scopes_projects_list(client: TestClient) -> None:
    client.post("/api/projects/1/videos", json={"title": "Default Video"})
    _create_isd()
    assert "default-video" in runner.invoke(app, ["projects", "list"]).output
    runner.invoke(app, ["project", "use", "isd"])
    out = runner.invoke(app, ["projects", "list"])
    assert "default-video" not in out.output
    runner.invoke(app, ["project", "use", "default"])
    assert "default-video" in runner.invoke(app, ["projects", "list"]).output
