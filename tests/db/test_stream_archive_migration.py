# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0020 adds the archive ops and recap columns and archiveapproval (#479), reversibly."""

from __future__ import annotations

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from spectracut.db.session import alembic_config, get_engine

NEW = {
    "story",
    "archive",
    "archive_hash",
    "archive_result",
    "archive_applied_at",
    "archive_error",
    "recap",
    "recap_deadline_at",
    "recap_missed_at",
}


def _columns() -> set[str]:
    with get_engine().connect() as conn:
        return {c["name"] for c in inspect(conn).get_columns("poststreamrun")}


def _tables() -> set[str]:
    with get_engine().connect() as conn:
        return set(inspect(conn).get_table_names())


def test_stream_archive_migration_upgrades_and_downgrades(tmp_db: str) -> None:
    command.upgrade(alembic_config(), "0019")
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "INSERT INTO project (name, slug, voice_guide, house_style, audience, goals,"
                " platform_accounts, sources, created_at) VALUES ('ISD', 'isd', '', '', '', '',"
                " '{}', '[]', '2026-12-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO livestream (project_id, scheduled_at, status, payload, payload_hash,"
                " created_at, updated_at) VALUES ((SELECT max(id) FROM project),"
                " '2026-12-01 00:00:00', 'scheduled', '{}', '', '2026-12-01 00:00:00',"
                " '2026-12-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO poststreamrun (stream_id, state, deadline_at, job_ids, draft_ids,"
                " candidates, created_at, updated_at) VALUES ((SELECT max(id) FROM livestream),"
                " 'done', '2026-12-01 06:00:00', '[1]', '[2]', '[]', '2026-12-01 00:00:00',"
                " '2026-12-01 00:00:00')"
            )
        )
    assert not NEW & _columns() and "archiveapproval" not in _tables()

    command.upgrade(alembic_config(), "0020")
    assert NEW <= _columns() and "archiveapproval" in _tables()
    with get_engine().connect() as conn:
        row = conn.execute(
            text("SELECT state, story, archive, archive_result, recap FROM poststreamrun")
        ).one()
    assert tuple(row) == ("done", "[]", "{}", "{}", "{}")

    command.downgrade(alembic_config(), "0019")
    assert not NEW & _columns() and "archiveapproval" not in _tables()
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM poststreamrun")).scalar_one() == 1

    command.upgrade(alembic_config(), "head")
    assert NEW <= _columns()
    get_engine().dispose()


def test_0020_follows_0019_on_a_single_head() -> None:
    script = ScriptDirectory.from_config(alembic_config())
    rev = script.get_revision("0020")
    assert rev is not None and rev.down_revision == "0019"
    assert len(script.get_heads()) == 1
