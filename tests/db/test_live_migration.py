# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0017 adds the live-stream hub for #442 and RenderJob.priority, and reverses cleanly."""

from __future__ import annotations

from alembic import command
from sqlalchemy import inspect, text

from spectracut.db.session import alembic_config, get_engine

LIVE_TABLES = {
    "livestream": {"project_id", "vod_id", "scheduled_at", "status", "payload", "payload_hash"},
    "liveapproval": {"stream_id", "approved_by", "approved_at", "payload_hash"},
    "streammarker": {"stream_id", "t_s", "kind", "z", "source"},
    "poststreamrun": {"stream_id", "state", "deadline_at", "job_ids", "draft_ids"},
}


def _columns(table: str) -> set[str]:
    with get_engine().connect() as conn:
        return {c["name"] for c in inspect(conn).get_columns(table)}


def _tables() -> set[str]:
    with get_engine().connect() as conn:
        return set(inspect(conn).get_table_names())


def test_live_migration_upgrades_and_downgrades(tmp_db: str) -> None:
    command.upgrade(alembic_config(), "0016")
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO renderjob (kind, status, min_vram_mb, required_caps, payload,"
                " attempts, outputs, created_at)"
                " VALUES ('render', 'queued', 0, '', '{}', 0, '{}', '2026-12-01 00:00:00')"
            )
        )
    assert not set(LIVE_TABLES) & _tables()

    command.upgrade(alembic_config(), "0017")
    for table, columns in LIVE_TABLES.items():
        assert columns <= _columns(table), table
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT priority FROM renderjob")).scalars().all() == [0]
        fks = {fk["referred_table"] for fk in inspect(conn).get_foreign_keys("livestream")}
        assert fks == {"project"}
        for table in ("liveapproval", "streammarker", "poststreamrun"):
            refs = {fk["referred_table"] for fk in inspect(conn).get_foreign_keys(table)}
            assert refs == {"livestream"}, table

    command.downgrade(alembic_config(), "0016")
    assert not set(LIVE_TABLES) & _tables()
    assert "priority" not in _columns("renderjob")
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM renderjob")).scalar_one() == 1

    command.upgrade(alembic_config(), "head")
    assert set(LIVE_TABLES) <= _tables()
    get_engine().dispose()
