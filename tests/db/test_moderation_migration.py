# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0018 adds the moderation-draft table for #477 and reverses cleanly."""

from __future__ import annotations

from alembic import command
from sqlalchemy import inspect

from spectracut.db.session import alembic_config, get_engine

COLUMNS = {
    "stream_id",
    "at_s",
    "author",
    "message",
    "reason",
    "reply",
    "status",
    "payload_hash",
    "approved_by",
    "approved_at",
}


def _tables() -> set[str]:
    with get_engine().connect() as conn:
        return set(inspect(conn).get_table_names())


def test_moderation_migration_upgrades_and_downgrades(tmp_db: str) -> None:
    command.upgrade(alembic_config(), "0017")
    assert "moderationdraft" not in _tables()

    command.upgrade(alembic_config(), "0018")
    with get_engine().connect() as conn:
        insp = inspect(conn)
        assert COLUMNS <= {c["name"] for c in insp.get_columns("moderationdraft")}
        refs = {fk["referred_table"] for fk in insp.get_foreign_keys("moderationdraft")}
        assert refs == {"livestream"}

    command.downgrade(alembic_config(), "0017")
    assert "moderationdraft" not in _tables()
    assert "livestream" in _tables()

    command.upgrade(alembic_config(), "head")
    assert "moderationdraft" in _tables()
    get_engine().dispose()
