# SPDX-License-Identifier: AGPL-3.0-or-later
"""A database made by Reelwright M1 still migrates to head through the merged package."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from spectracut.db.session import alembic_config, get_engine, migrate


@pytest.fixture
def m1_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A SQLite file at the first Reelwright revision, addressed by the pre-merge variable."""
    path = tmp_path / "m1.sqlite"
    monkeypatch.delenv("SPECTRACUT_DB_URL", raising=False)
    monkeypatch.setenv("REELWRIGHT_DB_URL", f"sqlite:///{path}")
    command.upgrade(alembic_config(), "0001")
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO project (title, format, slug, status, created_at) "
                "VALUES ('M1 video', 'long', 'm1-video', 'draft', '2026-01-01 00:00:00')"
            )
        )
    return path


def test_m1_database_upgrades_to_head_and_keeps_rows(m1_db: Path) -> None:
    migrate()
    engine = get_engine()
    assert {"worker", "renderjob", "asset", "transcript"} <= set(inspect(engine).get_table_names())
    with engine.connect() as conn:
        assert conn.execute(text("SELECT slug FROM project")).scalars().all() == ["m1-video"]
        revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert [revision] == ScriptDirectory.from_config(alembic_config()).get_heads()


def test_new_variable_wins_over_the_old_one(m1_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPECTRACUT_DB_URL", f"sqlite:///{m1_db.parent / 'new.sqlite'}")
    assert "new.sqlite" in str(get_engine().url)
