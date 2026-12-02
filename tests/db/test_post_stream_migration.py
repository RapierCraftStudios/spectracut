# SPDX-License-Identifier: AGPL-3.0-or-later
"""Migration 0019 adds the post-stream run progress columns (#478) and reverses cleanly."""

from __future__ import annotations

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from spectracut.db.session import alembic_config, get_engine

NEW = {"vod_id", "asset_id", "video_id", "candidates", "error", "missed_at", "finished_at"}


def _columns() -> set[str]:
    with get_engine().connect() as conn:
        return {c["name"] for c in inspect(conn).get_columns("poststreamrun")}


def test_post_stream_run_migration_upgrades_and_downgrades(tmp_db: str) -> None:
    command.upgrade(alembic_config(), "0018")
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
                " created_at, updated_at) VALUES ((SELECT max(id) FROM livestream), 'mining',"
                " '2026-12-01 06:00:00', '[1]', '[]', '2026-12-01 00:00:00',"
                " '2026-12-01 00:00:00')"
            )
        )
    assert not NEW & _columns()

    command.upgrade(alembic_config(), "0019")
    assert NEW <= _columns()
    with get_engine().connect() as conn:
        row = conn.execute(text("SELECT state, job_ids, candidates FROM poststreamrun")).one()
    assert tuple(row) == ("mining", "[1]", "[]")

    command.downgrade(alembic_config(), "0018")
    assert not NEW & _columns()
    with get_engine().connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM poststreamrun")).scalar_one() == 1

    command.upgrade(alembic_config(), "head")
    assert NEW <= _columns()
    get_engine().dispose()


def test_0019_follows_0018_on_a_single_head() -> None:
    script = ScriptDirectory.from_config(alembic_config())
    rev = script.get_revision("0019")
    assert rev is not None and rev.down_revision == "0018"
    assert len(script.get_heads()) == 1
