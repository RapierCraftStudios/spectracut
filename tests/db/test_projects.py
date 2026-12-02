# SPDX-License-Identifier: AGPL-3.0-or-later
"""Workspace projects (#447): migration 0015 puts every existing video under a default project."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlmodel import Session, SQLModel

from spectracut.api.projects import ensure_default_project
from spectracut.db.legacy import _OLD_PREFIX
from spectracut.db.models import DEFAULT_PROJECT_SLUG, Project, Video
from spectracut.db.session import alembic_config, get_engine, migrate

M1_REVISIONS = ["0001", "0004", "0007", "0008"]
# Every table whose project_id pointed at the video-level project before 0015.
VIDEO_CHILDREN = [
    "scriptversion",
    "takemark",
    "render",
    "publication",
    "rankobservation",
    "searchtrafficshare",
]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _point_at(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(f"{_OLD_PREFIX}DB_URL", raising=False)
    monkeypatch.setenv("SPECTRACUT_DB_URL", f"sqlite:///{path}")


def _exec(sql: str) -> None:
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(text(sql))
    engine.dispose()


def _insert_videos(n: int) -> None:
    for i in range(1, n + 1):
        _exec(
            "INSERT INTO project (id, title, format, slug, status, created_at) "
            f"VALUES ({i}, 'Video {i}', 'long', 'video-{i}', 'draft', '2026-01-01 00:00:00')"
        )


def _copy_and_migrate(original: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    before = _sha256(original)
    copy = tmp_path / "copy.sqlite"
    shutil.copy2(original, copy)
    _point_at(copy, monkeypatch)
    migrate()
    assert _sha256(original) == before, "the original database was modified"
    return copy


def _default_project_id() -> int:
    engine = get_engine()
    with engine.connect() as conn:
        ids = conn.execute(text("SELECT id, slug FROM project")).all()
    engine.dispose()
    assert [slug for _, slug in ids] == [DEFAULT_PROJECT_SLUG]
    return int(ids[0][0])


@pytest.mark.parametrize("revision", M1_REVISIONS)
def test_m1_copy_keeps_every_video_under_the_default_project(
    revision: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = tmp_path / "m1.sqlite"
    _point_at(original, monkeypatch)
    command.upgrade(alembic_config(), revision)
    _insert_videos(3)

    _copy_and_migrate(original, tmp_path, monkeypatch)

    default_id = _default_project_id()
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, slug, project_id FROM video ORDER BY id")).all()
    engine.dispose()
    assert [(r.id, r.slug) for r in rows] == [(i, f"video-{i}") for i in (1, 2, 3)]
    assert {r.project_id for r in rows} == {default_id}


def _seed_at_0014() -> None:
    """Two videos with scripts, take marks, renders, publications and SEO rows at revision 0014."""
    _insert_videos(2)
    for v in (1, 2):
        _exec(
            "INSERT INTO scriptversion (id, project_id, version, source, created_at) "
            f"VALUES ({v}, {v}, 1, '# s', '2026-01-01 00:00:00')"
        )
        _exec(
            "INSERT INTO takemark (project_id, script_version_id, kind, beat_slug, line_no, "
            f"marked_at, offset_ms, created_at) VALUES ({v}, {v}, 'retake', 'b', 1, "
            "'2026-01-01 00:00:00', 0, "
            "'2026-01-01 00:00:00')"
        )
        _exec(
            "INSERT INTO render (id, project_id, status, otio, fps_num, fps_den, frames, segments, "
            f"job_ids, target_path, created_at) VALUES ({v}, {v}, 'done', '{{}}', 30, 1, 10, 1, "
            "'[]', '/out.mp4', '2026-01-01 00:00:00')"
        )
        _exec(
            "INSERT INTO publication (id, project_id, render_id, platform, status, payload, "
            f"payload_hash, created_at, updated_at) VALUES ({v}, {v}, {v}, 'youtube', 'live', "
            "'{}', 'h', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        )
        _exec(
            "INSERT INTO rankobservation (project_id, publication_id, video_id, query, day, "
            f"checked_at) VALUES ({v}, {v}, 'yt{v}', 'arma', '2026-01-01', '2026-01-01 00:00:00')"
        )
        _exec(
            "INSERT INTO searchtrafficshare (project_id, publication_id, video_id, day, "
            f"search_views, total_views, share, checked_at) VALUES ({v}, {v}, 'yt{v}', "
            "'2026-01-01', 1, 2, 0.5, '2026-01-01 00:00:00')"
        )


def _counts(conn_tables: list[str]) -> dict[str, int]:
    engine = get_engine()
    with engine.connect() as conn:
        out = {t: conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar_one() for t in conn_tables}
    engine.dispose()
    return out


def test_copy_keeps_every_video_publication_and_child_row_under_the_default_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = tmp_path / "pre.sqlite"
    _point_at(original, monkeypatch)
    command.upgrade(alembic_config(), "0014")
    _seed_at_0014()
    before = _counts(["project", *VIDEO_CHILDREN])
    assert all(before.values()), before

    _copy_and_migrate(original, tmp_path, monkeypatch)

    default_id = _default_project_id()
    after = _counts(["video", *VIDEO_CHILDREN])
    assert after == {("video" if t == "project" else t): n for t, n in before.items()}
    engine = get_engine()
    with engine.connect() as conn:
        for table in VIDEO_CHILDREN:
            owners = conn.execute(
                text(
                    f"SELECT video.project_id FROM {table} "
                    f"LEFT JOIN video ON video.id = {table}.project_id"
                )
            ).scalars()
            assert set(owners) == {default_id}, table
        # The children's foreign keys now name the video table, and the data satisfies them.
        insp = inspect(conn)
        for table in VIDEO_CHILDREN:
            targets = {fk["referred_table"] for fk in insp.get_foreign_keys(table)}
            assert "video" in targets and "project" not in targets, table
        assert conn.execute(text("PRAGMA foreign_key_check")).all() == []
    engine.dispose()


def test_downgrade_restores_the_video_level_project_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _point_at(tmp_path / "rt.sqlite", monkeypatch)
    command.upgrade(alembic_config(), "0014")
    _seed_at_0014()
    migrate()
    command.downgrade(alembic_config(), "0014")

    engine = get_engine()
    with engine.connect() as conn:
        assert "video" not in inspect(conn).get_table_names()
        slugs = conn.execute(text("SELECT slug FROM project ORDER BY id")).scalars().all()
        assert slugs == ["video-1", "video-2"]
        fks = {fk["referred_table"] for fk in inspect(conn).get_foreign_keys("publication")}
        assert "project" in fks
    engine.dispose()
    migrate()
    assert _default_project_id()


def test_workspace_project_holds_brand_identity_and_owns_videos(tmp_path: Path) -> None:
    columns = set(Project.model_fields)
    assert {
        "name",
        "slug",
        "voice_guide",
        "house_style",
        "audience",
        "goals",
        "platform_accounts",
        "sources",
    } <= columns
    fks = {(fk.parent.name, fk.column.table.name) for fk in Video.__table__.foreign_keys}  # type: ignore[attr-defined]
    assert fks == {("project_id", "project")}

    engine = create_engine(f"sqlite:///{tmp_path / 'm.sqlite'}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        first = ensure_default_project(session)
        assert ensure_default_project(session).id == first.id
        video = Video(title="v", slug="v", project_id=first.id or 0)
        session.add(video)
        session.commit()
        session.refresh(video)
        assert video.project_id == first.id
    engine.dispose()
