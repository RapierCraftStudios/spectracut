# SPDX-License-Identifier: AGPL-3.0-or-later
"""A database made by Reelwright M1 still migrates to head through the merged package."""

from __future__ import annotations

import hashlib
import shutil
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import Column, Engine, MetaData, create_engine, inspect, text

from spectracut.db.legacy import OLD_DEFAULT_DB_URL
from spectracut.db.session import alembic_config, database_url, get_engine, migrate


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
        assert conn.execute(text("SELECT slug FROM video")).scalars().all() == ["m1-video"]
        assert conn.execute(text("SELECT slug FROM project")).scalars().all() == ["default"]
        revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert [revision] == ScriptDirectory.from_config(alembic_config()).get_heads()


def test_new_variable_wins_over_the_old_one(m1_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SPECTRACUT_DB_URL", f"sqlite:///{m1_db.parent / 'new.sqlite'}")
    assert "new.sqlite" in str(get_engine().url)


# --- A copy of an M1 database migrates without data loss ---
# Every revision in db/migrations is a Reelwright M1 revision; an install may sit at any of them.
M1_REVISIONS = ["0001", "0004", "0007", "0008"]
Row = dict[str, Any]
# Revision 0015 renamed the video-level ``project`` table to ``video`` (a new ``project`` is the
# brand workspace the videos now sit under).
RENAMED = {"project": "video"}


def _value(table: str, col: Column[Any], seeded: dict[str, Row]) -> Any:
    for fk in col.foreign_keys:
        return seeded[fk.column.table.name][fk.column.name]
    kind = type(col.type).__name__.upper()
    if "INT" in kind:
        return 1
    if kind in ("FLOAT", "REAL", "NUMERIC"):
        return 1.5
    if kind == "BOOLEAN":
        return True
    if kind == "DATETIME":
        return datetime(2026, 1, 1, 12, 30)
    if kind == "DATE":
        return date(2026, 1, 1)
    return f"{table}-{col.name}"


def _seed(engine: Engine) -> dict[str, Row]:
    """One row in every table, every column filled, foreign keys pointing at the seeded parents."""
    meta = MetaData()
    meta.reflect(engine)
    seeded: dict[str, Row] = {}
    with engine.begin() as conn:
        for table in meta.sorted_tables:
            if table.name == "alembic_version":
                continue
            row = {c.name: _value(table.name, c, seeded) for c in table.columns}
            conn.execute(table.insert().values(**row))
            seeded[table.name] = dict(conn.execute(table.select()).mappings().one())
    return seeded


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("revision", M1_REVISIONS)
def test_copy_of_m1_database_migrates_without_data_loss(
    revision: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = tmp_path / "m1.sqlite"
    monkeypatch.delenv("SPECTRACUT_DB_URL", raising=False)
    monkeypatch.setenv("REELWRIGHT_DB_URL", f"sqlite:///{original}")
    command.upgrade(alembic_config(), revision)
    seeded = _seed(get_engine())
    assert seeded, "no tables at the M1 revision"
    get_engine().dispose()
    before = _sha256(original)

    copy = tmp_path / "copy.sqlite"
    shutil.copy2(original, copy)
    monkeypatch.setenv("REELWRIGHT_DB_URL", f"sqlite:///{copy}")
    migrate()

    engine = get_engine()
    after = MetaData()
    after.reflect(engine)
    with engine.connect() as conn:
        for table, row in seeded.items():
            rows = conn.execute(after.tables[RENAMED.get(table, table)].select()).mappings().all()
            assert len(rows) == 1, table
            assert {k: rows[0][k] for k in row} == row, table
        head = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert [head] == ScriptDirectory.from_config(alembic_config()).get_heads()

    assert _sha256(original) == before
    untouched = create_engine(f"sqlite:///{original}")
    with untouched.connect() as conn:
        assert (
            conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == revision
        )
    untouched.dispose()


def test_old_default_path_is_used_when_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SPECTRACUT_DB_URL", raising=False)
    monkeypatch.delenv("REELWRIGHT_DB_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    old_file = Path(OLD_DEFAULT_DB_URL.removeprefix("sqlite:///"))
    old_file.parent.mkdir(parents=True)
    command.upgrade(alembic_config(f"sqlite:///{tmp_path / 'm1.sqlite'}"), "0001")
    shutil.copy2(tmp_path / "m1.sqlite", old_file)
    assert database_url() == OLD_DEFAULT_DB_URL
    migrate()
    assert "renderjob" in inspect(get_engine()).get_table_names()
